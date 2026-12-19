from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from zynora_ai import AutonomousBrain, LearningMemoryStore
from zynora_cloud import CLOUD_CATALOG, CloudRegistry
from zynora_monitor import EventHub, RealTimeMonitor, dispatch_webhook

DB_PATH = Path(os.getenv("ZYNORA_DB_PATH", str(Path(__file__).resolve().parent / "zynora_infra01.db")))
_db_lock = threading.RLock()
_state_lock = threading.RLock()

conn = sqlite3.connect(str(DB_PATH), check_same_thread=False)
with _db_lock:
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS tickets (
            idempotency_key TEXT PRIMARY KEY,
            order_id TEXT NOT NULL,
            status TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS incidents (
            id TEXT PRIMARY KEY,
            state TEXT NOT NULL,
            brain_provider TEXT NOT NULL,
            payload_json TEXT NOT NULL
        )
        """
    )
    conn.commit()
    _initial_tickets = int(conn.execute("SELECT COUNT(*) FROM tickets").fetchone()[0])

STATE: dict[str, Any] = {
    "simulation_only": True,
    "health_http_status": 200,
    "fault_mode": "none",
    "checkout_confirmations": 0,
    "tickets_issued": _initial_tickets,
    "pending_orders": 0,
    "delayed_burst": 0,
    "duplicate_replays_blocked": 0,
    "approved_high_risk": False,
    "flap_count": 0,
}

CLOUDS = CloudRegistry()
MEMORY = LearningMemoryStore(conn, _db_lock)
BRAIN = AutonomousBrain(MEMORY)
HUB = EventHub()


def _snapshot_clouds() -> dict[str, dict[str, Any]]:
    with _state_lock:
        state_copy = dict(STATE)
    return CLOUDS.snapshot_all(state_copy)


def _auto_heal_target(target: str) -> dict[str, Any] | None:
    if target == "on-prem":
        return agent_heal(HealIn(approve_high_risk=False, preferred_brain="auto"), source="auto-healer")
    return _heal_cloud_target(target, HealIn(approve_high_risk=False, preferred_brain="auto"), source="auto-healer")


MONITOR = RealTimeMonitor(
    snapshot_fn=_snapshot_clouds,
    record_telemetry_fn=MEMORY.record_telemetry,
    predict_fn=MEMORY.predict_risks,
    auto_heal_fn=_auto_heal_target,
    hub=HUB,
)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    await MONITOR.start()
    try:
        yield
    finally:
        await MONITOR.stop()


app = FastAPI(title="ZYNORA · INFRA-01 Self-Healing (FRIDAY)", lifespan=lifespan)


class FaultIn(BaseModel):
    mode: Literal["none", "silent_ticket_drop", "stuck_queue", "replay_burst", "db_lock_corruption"]
    pending_orders: int = Field(default=12, ge=0, le=500)
    delayed_burst: int = Field(default=6, ge=0, le=200)


class CloudFaultIn(BaseModel):
    mode: str = Field(min_length=1)
    pending_messages: int = Field(default=12, ge=0, le=500)


class HealIn(BaseModel):
    approve_high_risk: bool = False
    preferred_brain: Literal["auto", "claude", "gpt", "local"] = "auto"
    force_partial_after_fix: bool = False


class MonitorConfigIn(BaseModel):
    auto_heal_enabled: bool | None = None
    interval_seconds: float | None = Field(default=None, ge=1.0, le=60.0)


def _issue_ticket_idempotent(key: str, order_id: str) -> bool:
    with _db_lock, _state_lock:
        if conn.execute("SELECT 1 FROM tickets WHERE idempotency_key = ?", (key,)).fetchone():
            STATE["duplicate_replays_blocked"] += 1
            return False
        conn.execute("INSERT INTO tickets VALUES (?, ?, ?)", (key, order_id, "ISSUED"))
        conn.commit()
        STATE["tickets_issued"] += 1
        return True


def _recent_incidents(limit: int = 20) -> list[dict[str, Any]]:
    safe_limit = max(1, min(limit, 100))
    with _db_lock:
        rows = conn.execute(
            "SELECT payload_json FROM incidents ORDER BY rowid DESC LIMIT ?",
            (safe_limit,),
        ).fetchall()
    items: list[dict[str, Any]] = []
    for (raw,) in rows:
        try:
            items.append(json.loads(raw))
        except ValueError:
            continue
    return items


def _record_incident(inc_id: str, report: dict[str, Any]) -> None:
    with _db_lock:
        conn.execute(
            "INSERT OR REPLACE INTO incidents VALUES (?, ?, ?, ?)",
            (
                inc_id,
                report["lifecycle_state"],
                report.get("brain_provider", "local"),
                json.dumps(report),
            ),
        )
        conn.commit()


def _emit_change(
    source: str,
    target: str,
    category: str,
    summary: str,
    spoken_text: str,
    diff: dict[str, Any] | None = None,
) -> dict[str, Any]:
    event = MEMORY.record_change(source, target, category, summary, spoken_text, diff)
    HUB.publish("change", event)
    if category in ("approval_required", "alert", "auto_heal"):
        dispatch_webhook(category, spoken_text, {"target": target, "diff": diff or {}})
    return event


def _healthy() -> bool:
    with _state_lock:
        return (
            STATE["fault_mode"] == "none"
            and STATE["pending_orders"] == 0
            and STATE["delayed_burst"] == 0
        )


def _compute_diff(before: dict[str, Any], after: dict[str, Any], keys: tuple[str, ...]) -> dict[str, Any]:
    diff: dict[str, Any] = {}
    for k in keys:
        if before.get(k) != after.get(k):
            diff[k] = {"from": before.get(k), "to": after.get(k)}
    return diff


def evaluate_journey_health(state: dict[str, Any], incidents: list[dict[str, Any]]) -> dict[str, Any]:
    pending = int(state.get("pending_orders", 0) or 0)
    delayed = int(state.get("delayed_burst", 0) or 0)
    fault_mode = str(state.get("fault_mode", "none") or "none")

    unresolved_high_risk: list[dict[str, Any]] = []
    for row in incidents:
        row_state = str(row.get("lifecycle_state") or row.get("state") or "").upper()
        if row_state in {"RESOLVED", "NOMINAL"}:
            break
        if row_state in {"PENDING_APPROVAL", "PARTIAL_RECOVERED", "ESCALATED"}:
            unresolved_high_risk.append(row)

    checks = {
        "checkout_queue_drained": pending == 0,
        "delayed_tickets_reconciled": delayed == 0,
        "no_active_fault_injection": fault_mode in {"none", "nominal", "clear"},
        "no_blocking_approval_gate": len(unresolved_high_risk) == 0,
    }
    journey_verified = all(checks.values())

    remaining_issues: list[str] = []
    if not checks["checkout_queue_drained"]:
        remaining_issues.append(f"pending_orders={pending} still stuck in checkout")
    if not checks["delayed_tickets_reconciled"]:
        remaining_issues.append(f"delayed_burst={delayed} awaiting reconciliation")
    if not checks["no_active_fault_injection"]:
        remaining_issues.append(f"active fault_mode={fault_mode}")
    if not checks["no_blocking_approval_gate"]:
        remaining_issues.append(f"{len(unresolved_high_risk)} incident(s) require operator action")

    return {
        "journey_verified": journey_verified,
        "verification_result": "PASS" if journey_verified else "PARTIAL",
        "checks": checks,
        "remaining_issues": remaining_issues,
    }


def _build_full_snapshot() -> dict[str, Any]:
    with _state_lock:
        state_copy = dict(STATE)
    clouds = CLOUDS.snapshot_all(state_copy)
    return {
        "health": evaluate_journey_health(state_copy, _recent_incidents(20)),
        "state": state_copy,
        "clouds": clouds,
        "predictions": MEMORY.predict_risks(clouds, False),
        "alerts": MEMORY.list_alerts(include_ack=False, limit=20),
        "memory": MEMORY.list_memory(20),
        "changes": MEMORY.list_changes(20),
        "monitor": MONITOR.status(),
    }


@app.get("/health")
def health() -> dict[str, Any]:
    with _state_lock:
        state_copy = dict(STATE)
        healthy = _healthy()
    verification = evaluate_journey_health(state_copy, _recent_incidents(20))
    clouds = CLOUDS.snapshot_all(state_copy)
    degraded_clouds = [p for p, st in clouds.items() if st.get("status") != "HEALTHY"]
    return {
        "http_status": 200,
        "component_health": "UP",
        "journey_healthy": healthy,
        "fault_mode": state_copy["fault_mode"],
        "simulation_only": True,
        "state": state_copy,
        "degraded_clouds": degraded_clouds,
        "monitor": MONITOR.status(),
        **verification,
    }


@app.post("/sim/fault")
def sim_fault(req: FaultIn) -> dict[str, Any]:
    with _state_lock:
        before = dict(STATE)
        was_unhealthy = not _healthy()
        STATE["fault_mode"] = req.mode
        STATE["approved_high_risk"] = False
        STATE["pending_orders"] = 0 if req.mode == "none" else max(req.pending_orders, 6)
        if req.mode == "none":
            STATE["delayed_burst"] = 0
        elif req.mode == "replay_burst":
            STATE["delayed_burst"] = max(req.delayed_burst, 4)
        else:
            STATE["delayed_burst"] = req.delayed_burst if req.delayed_burst != 6 else 0
        after = dict(STATE)

    MONITOR.clear_gate_flag("on-prem")
    diff = _compute_diff(before, after, ("fault_mode", "pending_orders", "delayed_burst", "approved_high_risk"))

    if req.mode == "none":
        MEMORY.ack_alerts_for_target("on-prem")
        if was_unhealthy:
            inc_id = f"INC-{uuid.uuid4().hex[:8].upper()}"
            _record_incident(
                inc_id,
                {
                    "incident_id": inc_id,
                    "target": "on-prem",
                    "brain_provider": "operator",
                    "fault_mode": "none",
                    "lifecycle_state": "NOMINAL",
                    "authorized_action": "manual_reset",
                    "verification_result": "PASS",
                    "operator_explanation": "Operator reset simulation state.",
                    "friday_briefing": "FRIDAY: Reset complete. All clear on On-Prem Core.",
                },
            )
        spoken = "On-Prem Core has been reset to nominal. All pending orders and faults are cleared."
        _emit_change("operator", "on-prem", "reset", "Reset On-Prem Core to nominal", spoken, diff)
    else:
        spoken = (
            f"Alert. Fault {req.mode.replace('_', ' ')} injected on On-Prem Core with "
            f"{after['pending_orders']} pending orders and {after['delayed_burst']} delayed messages."
        )
        _emit_change("simulator", "on-prem", "fault_injected", f"Injected {req.mode}", spoken, diff)

    HUB.publish("state", _build_full_snapshot())
    return {"injected": req.mode, "state": after, "spoken_text": spoken, "diff": diff}


@app.post("/agent/heal")
def agent_heal(req: HealIn | None = None, source: str = "operator") -> dict[str, Any]:
    req = req or HealIn()
    t0 = time.perf_counter()
    inc_id = f"INC-{uuid.uuid4().hex[:8].upper()}"

    with _state_lock:
        before = dict(STATE)
        active_fault = STATE["fault_mode"]
        telemetry = {
            "fault_mode": active_fault,
            "pending_orders": STATE["pending_orders"],
            "delayed_burst": STATE["delayed_burst"],
        }
        already_healthy = _healthy()

    if already_healthy:
        report: dict[str, Any] = {
            "incident_id": inc_id,
            "target": "on-prem",
            "brain_provider": "local-learning-brain",
            "fault_mode": active_fault,
            "lifecycle_state": "NOMINAL",
            "verification_result": "PASS",
            "friday_briefing": "FRIDAY: All clear. On-Prem journey verified PASS.",
        }
        spoken = "All systems on On-Prem Core are already nominal. No changes were needed."
        _record_incident(inc_id, report)
        return report

    brain_used, plan = BRAIN.reason(telemetry, req.preferred_brain, target="on-prem")
    action = plan["action"]
    learned_note = ""
    if plan.get("learned_from_history") and plan.get("past_incident_ref"):
        learned_note = f" Learned from past incident {plan['past_incident_ref']} ({plan.get('past_success_rate_pct', 0)}% success)."

    with _state_lock:
        needs_approval = bool(plan["requires_approval"]) and not (req.approve_high_risk or STATE["approved_high_risk"])
        if needs_approval:
            STATE["flap_count"] += 1
            after = dict(STATE)
            explanation = f"High-risk '{action}' needs operator approval before schema/lock reset.{learned_note}"
            spoken = (
                f"Holding for your approval on On-Prem Core. Detected {active_fault.replace('_', ' ')}. "
                f"Proposed high-risk action is {action.replace('_', ' ')}. Click Approve and Heal to proceed."
            )
            report = {
                "incident_id": inc_id,
                "target": "on-prem",
                "brain_provider": brain_used,
                "fault_mode": active_fault,
                "lifecycle_state": "PENDING_APPROVAL",
                "proposed_action": action,
                "confidence": plan.get("confidence", 0.9),
                "learned_from_history": plan.get("learned_from_history", False),
                "past_incident_ref": plan.get("past_incident_ref"),
                "fallback_reason": plan.get("fallback_reason"),
                "verification_result": "FAIL",
                "operator_explanation": explanation,
                "friday_briefing": f"FRIDAY: Holding for human approval. {explanation}",
            }
            diff = _compute_diff(before, after, ("flap_count",))
            category = "approval_required"
        else:
            # Single-use high-risk approval: consume immediately after executing
            STATE["approved_high_risk"] = False
            STATE["pending_orders"] = 3 if req.force_partial_after_fix else 0
            STATE["delayed_burst"] = 0
            STATE["fault_mode"] = "none"
            probe_ok = _issue_ticket_idempotent(f"verify-{inc_id}", f"VERIFY-{inc_id}")
            mttr_ms = round((time.perf_counter() - t0) * 1000.0, 1)
            after = dict(STATE)
            is_clean = probe_ok and (STATE["fault_mode"] == "none" and STATE["pending_orders"] == 0 and STATE["delayed_burst"] == 0)

            if is_clean:
                state_val, ver, exp = "RESOLVED", "PASS", None
                MEMORY.ack_alerts_for_target("on-prem")
                MONITOR.clear_gate_flag("on-prem")
                spoken = (
                    f"{'Auto-recovery' if source == 'auto-healer' else 'Recovery'} complete on On-Prem Core. "
                    f"Executed {action.replace('_', ' ')}. Pending orders dropped from {before['pending_orders']} to 0. "
                    f"Verification passed."
                )
            elif probe_ok:
                state_val, ver, exp = "PARTIAL_RECOVERED", "PARTIAL", f"{STATE['pending_orders']} orders still pending."
                spoken = (
                    f"Partial recovery on On-Prem Core using {action.replace('_', ' ')}. "
                    f"{STATE['pending_orders']} orders are still pending and need another heal pass."
                )
            else:
                state_val, ver, exp = "ESCALATED", "FAIL", "Synthetic verification probe failed."
                spoken = f"Escalation required on On-Prem Core. Verification probe failed after {action.replace('_', ' ')}."

            report = {
                "incident_id": inc_id,
                "target": "on-prem",
                "brain_provider": brain_used,
                "fault_mode": active_fault,
                "lifecycle_state": state_val,
                "authorized_action": action,
                "confidence": plan.get("confidence", 0.9),
                "mttr_ms": mttr_ms,
                "learned_from_history": plan.get("learned_from_history", False),
                "past_incident_ref": plan.get("past_incident_ref"),
                "fallback_reason": plan.get("fallback_reason"),
                "verification_result": ver,
                "operator_explanation": (f"{exp}{learned_note}" if exp else (learned_note.strip() or None)),
                "friday_briefing": f"FRIDAY: {state_val} ({ver})." + (f" {exp}" if exp else f" Flow verified.{learned_note}"),
                "source": source,
            }
            diff = _compute_diff(before, after, ("fault_mode", "pending_orders", "delayed_burst", "tickets_issued"))
            category = "auto_heal" if source == "auto-healer" else "heal"

    mttr_val = float(report.get("mttr_ms", 0.0))
    MEMORY.record_outcome(
        target="on-prem",
        fault_mode=active_fault,
        action=action,
        lifecycle_state=report["lifecycle_state"],
        incident_id=inc_id,
        mttr_ms=mttr_val,
        lesson=report.get("operator_explanation"),
    )
    _record_incident(inc_id, report)
    _emit_change(
        source=source,
        target="on-prem",
        category=category,
        summary=f"{report['lifecycle_state']}: {action} ({active_fault})",
        spoken_text=spoken,
        diff=diff,
    )
    HUB.publish("state", _build_full_snapshot())
    return report


@app.post("/agent/approve-heal")
def agent_approve_heal(req: HealIn | None = None) -> dict[str, Any]:
    req = req or HealIn()
    return agent_heal(
        HealIn(
            approve_high_risk=True,
            preferred_brain=req.preferred_brain,
            force_partial_after_fix=req.force_partial_after_fix,
        ),
        source="operator-approved",
    )


@app.post("/agent/partial-recover")
def agent_partial_recover(req: HealIn | None = None) -> dict[str, Any]:
    req = req or HealIn()
    return agent_heal(
        HealIn(
            approve_high_risk=req.approve_high_risk,
            preferred_brain=req.preferred_brain,
            force_partial_after_fix=True,
        ),
        source="operator-partial",
    )


def _heal_cloud_target(provider: str, req: HealIn, source: str = "operator") -> dict[str, Any]:
    if provider == "on-prem":
        return agent_heal(req, source=source)
    if provider not in ("aws", "azure"):
        raise HTTPException(status_code=404, detail=f"Unknown cloud provider '{provider}'")

    t0 = time.perf_counter()
    st = CLOUDS.get_cloud_state(provider)
    active_fault = st["fault_mode"]
    inc_id = f"INC-{uuid.uuid4().hex[:8].upper()}"

    if active_fault == "none" and int(st.get("pending_messages", 0)) == 0:
        return {
            "incident_id": inc_id,
            "target": provider,
            "brain_provider": "local-learning-brain",
            "fault_mode": "none",
            "lifecycle_state": "NOMINAL",
            "verification_result": "PASS",
            "friday_briefing": f"FRIDAY: {provider.upper()} is healthy. No action required.",
        }

    brain_used, plan = BRAIN.reason(st, req.preferred_brain, target=provider)
    action = plan["action"]
    learned_note = ""
    if plan.get("learned_from_history") and plan.get("past_incident_ref"):
        learned_note = f" Learned from {plan['past_incident_ref']} ({plan.get('past_success_rate_pct', 0)}% success)."

    needs_approval = bool(plan["requires_approval"]) and not req.approve_high_risk
    if needs_approval:
        explanation = f"{provider.upper()} high-risk action '{action}' requires operator approval.{learned_note}"
        spoken = (
            f"Approval needed for {provider.upper()}. Detected {active_fault.replace('_', ' ')}. "
            f"Proposed action is {action.replace('_', ' ')}. Please approve to execute."
        )
        report = {
            "incident_id": inc_id,
            "target": provider,
            "brain_provider": brain_used,
            "fault_mode": active_fault,
            "lifecycle_state": "PENDING_APPROVAL",
            "proposed_action": action,
            "confidence": plan.get("confidence", 0.9),
            "learned_from_history": plan.get("learned_from_history", False),
            "past_incident_ref": plan.get("past_incident_ref"),
            "verification_result": "FAIL",
            "operator_explanation": explanation,
            "friday_briefing": f"FRIDAY: Holding {provider.upper()} for approval. {explanation}",
            "source": source,
        }
        diff = {}
        category = "approval_required"
    else:
        before, after = CLOUDS.resolve_fault(provider, action=action, partial=req.force_partial_after_fix)
        mttr_ms = round((time.perf_counter() - t0) * 1000.0, 1)
        if req.force_partial_after_fix:
            state_val, ver, exp = "PARTIAL_RECOVERED", "PARTIAL", f"{after['pending_messages']} messages still queued on {provider.upper()}."
            spoken = f"Partial recovery on {provider.upper()}. {after['pending_messages']} messages remain queued."
        else:
            state_val, ver, exp = "RESOLVED", "PASS", None
            MEMORY.ack_alerts_for_target(provider)
            MONITOR.clear_gate_flag(provider)
            spoken = (
                f"{'Auto-recovery' if source == 'auto-healer' else 'Recovery'} succeeded on {provider.upper()}. "
                f"Executed {action.replace('_', ' ')}. Health score jumped from {before['health_score']} to {after['health_score']}."
            )
        report = {
            "incident_id": inc_id,
            "target": provider,
            "brain_provider": brain_used,
            "fault_mode": active_fault,
            "lifecycle_state": state_val,
            "authorized_action": action,
            "confidence": plan.get("confidence", 0.9),
            "mttr_ms": mttr_ms,
            "learned_from_history": plan.get("learned_from_history", False),
            "past_incident_ref": plan.get("past_incident_ref"),
            "verification_result": ver,
            "operator_explanation": (f"{exp}{learned_note}" if exp else (learned_note.strip() or None)),
            "friday_briefing": f"FRIDAY: {provider.upper()} {state_val} ({ver})." + (f" {exp}" if exp else f" Verified.{learned_note}"),
            "source": source,
            "cloud_state": after,
        }
        diff = _compute_diff(before, after, ("fault_mode", "status", "pending_messages", "health_score"))
        category = "auto_heal" if source == "auto-healer" else "heal"

    MEMORY.record_outcome(
        target=provider,
        fault_mode=active_fault,
        action=action,
        lifecycle_state=report["lifecycle_state"],
        incident_id=inc_id,
        mttr_ms=float(report.get("mttr_ms", 0.0)),
        lesson=report.get("operator_explanation"),
    )
    _record_incident(inc_id, report)
    _emit_change(
        source=source,
        target=provider,
        category=category,
        summary=f"{provider.upper()} {report['lifecycle_state']}: {action}",
        spoken_text=spoken,
        diff=diff,
    )
    HUB.publish("state", _build_full_snapshot())
    return report


@app.get("/clouds")
def list_clouds() -> dict[str, Any]:
    clouds = _snapshot_clouds()
    return {
        "providers": clouds,
        "predictions": MEMORY.predict_risks(clouds, False),
        "simulation_only": True,
    }


@app.get("/clouds/{provider}/health")
def cloud_health(provider: str) -> dict[str, Any]:
    if provider not in CLOUD_CATALOG:
        raise HTTPException(status_code=404, detail=f"Unknown provider '{provider}'")
    clouds = _snapshot_clouds()
    return {"provider": provider, **clouds[provider]}


@app.post("/clouds/{provider}/fault")
def cloud_fault(provider: str, req: CloudFaultIn) -> dict[str, Any]:
    if provider == "on-prem":
        try:
            fault_in = FaultIn(mode=req.mode, pending_orders=req.pending_messages)  # type: ignore[arg-type]
        except Exception as exc:
            raise HTTPException(status_code=422, detail=str(exc))
        return sim_fault(fault_in)
    try:
        before, after = CLOUDS.inject_fault(provider, req.mode, req.pending_messages)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    MONITOR.clear_gate_flag(provider)
    diff = _compute_diff(before, after, ("fault_mode", "status", "pending_messages", "health_score"))
    if req.mode == "none":
        MEMORY.ack_alerts_for_target(provider)
        spoken = f"{provider.upper()} has been reset to healthy."
        _emit_change("operator", provider, "reset", f"Reset {provider.upper()} to healthy", spoken, diff)
    else:
        spoken = (
            f"Alert on {provider.upper()}. Injected {req.mode.replace('_', ' ')} "
            f"with {after['pending_messages']} pending items and health score {after['health_score']}."
        )
        _emit_change("simulator", provider, "fault_injected", f"{provider.upper()} fault: {req.mode}", spoken, diff)

    HUB.publish("state", _build_full_snapshot())
    return {"provider": provider, "injected": req.mode, "state": after, "spoken_text": spoken, "diff": diff}


@app.post("/clouds/{provider}/heal")
def cloud_heal(provider: str, req: HealIn | None = None) -> dict[str, Any]:
    return _heal_cloud_target(provider, req or HealIn(), source="operator")


@app.get("/monitor/status")
def monitor_status() -> dict[str, Any]:
    return MONITOR.status()


@app.post("/monitor/config")
def monitor_config(req: MonitorConfigIn) -> dict[str, Any]:
    st = MONITOR.configure(
        auto_heal_enabled=req.auto_heal_enabled,
        interval_seconds=req.interval_seconds,
    )
    spoken = (
        f"Autonomous auto-recovery is now {'enabled' if st['auto_heal_enabled'] else 'paused'}, "
        f"checking every {int(st['interval_seconds'])} seconds."
    )
    _emit_change("operator", "system", "monitor_config", spoken, spoken, st)
    HUB.publish("state", _build_full_snapshot())
    return {"monitor": st, "spoken_text": spoken}


@app.post("/monitor/tick")
def monitor_tick() -> dict[str, Any]:
    return MONITOR.run_tick()


@app.get("/telemetry")
def get_telemetry(target: str | None = None, limit: int = 30) -> dict[str, Any]:
    if target and target not in CLOUD_CATALOG:
        raise HTTPException(status_code=404, detail=f"Unknown target '{target}'")
    return {"samples": MEMORY.get_telemetry(target=target, limit=limit)}


@app.get("/alerts")
def get_alerts(include_ack: bool = False, limit: int = 30) -> list[dict[str, Any]]:
    return MEMORY.list_alerts(include_ack=include_ack, limit=limit)


@app.post("/alerts/{alert_id}/ack")
def ack_alert(alert_id: str) -> dict[str, Any]:
    ok = MEMORY.ack_alert(alert_id)
    if not ok:
        raise HTTPException(status_code=404, detail=f"Alert '{alert_id}' not found")
    _emit_change("operator", "system", "alert_ack", f"Acknowledged alert {alert_id}", f"Alert {alert_id} acknowledged.", {"alert_id": alert_id})
    HUB.publish("state", _build_full_snapshot())
    return {"acknowledged": True, "alert_id": alert_id}


@app.get("/ai/memory")
def get_ai_memory(limit: int = 50) -> dict[str, Any]:
    items = MEMORY.list_memory(limit)
    return {"count": len(items), "patterns": items}


@app.get("/ai/predict")
def get_ai_predictions() -> dict[str, Any]:
    clouds = _snapshot_clouds()
    return {"predictions": MEMORY.predict_risks(clouds, False)}


@app.get("/changes")
def get_changes(limit: int = 30) -> list[dict[str, Any]]:
    return MEMORY.list_changes(limit)


@app.get("/events/stream")
async def events_stream() -> StreamingResponse:
    return StreamingResponse(
        HUB.stream(initial_payload=_build_full_snapshot()),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


from zynora_extras import router as extras_router
from zynora_ui import router as ui_router

app.include_router(extras_router)
app.include_router(ui_router)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("zynora:app", host="127.0.0.1", port=8000, reload=True)
