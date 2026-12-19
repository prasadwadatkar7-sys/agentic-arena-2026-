from __future__ import annotations

import json
import math
import os
import random
import re
import sqlite3
import threading
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timezone
from typing import Any

from zynora_cloud import CLOUD_CATALOG


def _utc_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def extract_json_object(raw_text: str) -> dict[str, Any] | None:
    """Safely parse JSON from LLM output, stripping markdown code fences if present."""
    if not raw_text:
        return None
    text = raw_text.strip()
    fence_match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, flags=re.DOTALL | re.IGNORECASE)
    if fence_match:
        text = fence_match.group(1)
    else:
        brace_start = text.find("{")
        brace_end = text.rfind("}")
        if brace_start != -1 and brace_end > brace_start:
            text = text[brace_start : brace_end + 1]
    try:
        parsed = json.loads(text)
    except ValueError:
        return None
    return parsed if isinstance(parsed, dict) else None


def validate_brain_plan(plan: dict[str, Any] | None) -> dict[str, Any] | None:
    """Validate LLM plan schema so missing keys or wrong types never crash healing."""
    if not isinstance(plan, dict):
        return None
    action = plan.get("action")
    hypothesis = plan.get("hypothesis")
    if not isinstance(action, str) or not action.strip():
        return None
    if not isinstance(hypothesis, str) or not hypothesis.strip():
        return None
    try:
        confidence = float(plan.get("confidence", 0.75))
    except (TypeError, ValueError):
        confidence = 0.75
    confidence = max(0.0, min(1.0, confidence))
    requires_approval = bool(plan.get("requires_approval", False))
    return {
        "hypothesis": hypothesis.strip(),
        "confidence": round(confidence, 3),
        "action": action.strip(),
        "requires_approval": requires_approval,
    }


def _linear_slope(values: list[float]) -> float:
    """Simple least-squares slope per sample index."""
    n = len(values)
    if n < 2:
        return 0.0
    x_mean = (n - 1) / 2.0
    y_mean = sum(values) / n
    num = sum((i - x_mean) * (v - y_mean) for i, v in enumerate(values))
    den = sum((i - x_mean) ** 2 for i in range(n))
    return (num / den) if den > 1e-9 else 0.0


def _infer_fault_from_action(action: str | None) -> str:
    if not action:
        return "unknown"
    mapping = {
        "reset_schema_migration": "db_lock_corruption",
        "replay_idempotent_batch": "replay_burst",
        "drain_stuck_queue": "stuck_queue",
        "pause_retry_storm": "silent_ticket_drop",
        "restart_ecs_task": "ecs_task_crash",
        "redrive_sqs_dlq": "sqs_dlq_spike",
        "scale_lambda_concurrency": "lambda_throttle",
        "failover_rds_writer": "rds_failover_lock",
        "restart_aks_deployment": "aks_pod_eviction",
        "drain_service_bus_dlq": "service_bus_backlog",
        "warm_azure_function_pool": "function_cold_latency",
        "reset_azure_sql_pool": "azure_sql_deadlock",
    }
    return mapping.get(action, "unknown")


class LearningMemoryStore:
    """SQLite-backed AI memory that learns from past incidents and outcomes."""

    def __init__(self, conn: sqlite3.Connection, lock: threading.RLock) -> None:
        self._conn = conn
        self._lock = lock
        self._ensure_tables()
        self.hydrate_from_incidents()

    def _ensure_tables(self) -> None:
        with self._lock:
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS incident_memory (
                    target TEXT NOT NULL,
                    fault_mode TEXT NOT NULL,
                    action TEXT NOT NULL,
                    seen_count INTEGER NOT NULL DEFAULT 0,
                    success_count INTEGER NOT NULL DEFAULT 0,
                    partial_count INTEGER NOT NULL DEFAULT 0,
                    failure_count INTEGER NOT NULL DEFAULT 0,
                    approval_count INTEGER NOT NULL DEFAULT 0,
                    avg_mttr_ms REAL NOT NULL DEFAULT 0.0,
                    last_incident_id TEXT,
                    last_lesson TEXT,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (target, fault_mode, action)
                )
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS telemetry_samples (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    target TEXT NOT NULL,
                    ts REAL NOT NULL,
                    ts_iso TEXT NOT NULL,
                    latency_ms REAL NOT NULL,
                    error_rate REAL NOT NULL,
                    queue_depth INTEGER NOT NULL,
                    cpu_pct REAL NOT NULL,
                    memory_pct REAL NOT NULL,
                    health_score REAL NOT NULL,
                    fault_mode TEXT NOT NULL
                )
                """
            )
            self._conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_telemetry_target_ts ON telemetry_samples(target, ts)"
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS predictive_alerts (
                    id TEXT PRIMARY KEY,
                    target TEXT NOT NULL,
                    severity TEXT NOT NULL,
                    metric TEXT NOT NULL,
                    predicted_fault TEXT NOT NULL,
                    eta_minutes REAL,
                    risk_score REAL NOT NULL,
                    confidence REAL NOT NULL,
                    recommended_action TEXT NOT NULL,
                    message TEXT NOT NULL,
                    acknowledged INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                )
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS change_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts_iso TEXT NOT NULL,
                    source TEXT NOT NULL,
                    target TEXT NOT NULL,
                    category TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    spoken_text TEXT NOT NULL,
                    diff_json TEXT NOT NULL
                )
                """
            )
            self._conn.commit()

    def hydrate_from_incidents(self) -> int:
        """Seed incident_memory from historical incidents if memory table is empty."""
        with self._lock:
            existing = int(self._conn.execute("SELECT COUNT(*) FROM incident_memory").fetchone()[0])
            if existing > 0:
                return 0
            rows = self._conn.execute("SELECT id, state, payload_json FROM incidents ORDER BY rowid ASC").fetchall()
            imported = 0
            for inc_id, state, raw in rows:
                try:
                    data = json.loads(raw)
                except ValueError:
                    continue
                lifecycle = str(data.get("lifecycle_state") or state or "").upper()
                if lifecycle == "NOMINAL":
                    continue
                target = str(data.get("target") or "on-prem")
                action = str(data.get("authorized_action") or data.get("proposed_action") or "")
                fault = str(data.get("fault_mode") or _infer_fault_from_action(action))
                if not action and fault != "unknown":
                    meta = CLOUD_CATALOG.get(target, {}).get("fault_catalog", {}).get(fault)
                    action = meta["action"] if meta else "investigate"
                if not action or fault == "unknown":
                    continue
                self.record_outcome(
                    target=target,
                    fault_mode=fault,
                    action=action,
                    lifecycle_state=lifecycle,
                    incident_id=str(data.get("incident_id") or inc_id),
                    mttr_ms=float(data.get("mttr_ms", 420.0)),
                    lesson=data.get("operator_explanation") or f"Learned from historical {lifecycle} incident {inc_id}.",
                )
                imported += 1
            return imported

    def record_outcome(
        self,
        target: str,
        fault_mode: str,
        action: str,
        lifecycle_state: str,
        incident_id: str,
        mttr_ms: float = 0.0,
        lesson: str | None = None,
    ) -> None:
        if fault_mode in ("none", "", "nominal"):
            return
        state_up = lifecycle_state.upper()
        is_ok = 1 if state_up == "RESOLVED" else 0
        is_partial = 1 if state_up == "PARTIAL_RECOVERED" else 0
        is_fail = 1 if state_up == "ESCALATED" else 0
        is_approval = 1 if state_up == "PENDING_APPROVAL" else 0
        now_iso = _utc_iso()
        clean_lesson = lesson or (
            f"Action '{action}' resolved '{fault_mode}' cleanly."
            if is_ok
            else f"Action '{action}' ended in {state_up} for '{fault_mode}'."
        )

        with self._lock:
            row = self._conn.execute(
                """
                SELECT seen_count, success_count, partial_count, failure_count, approval_count, avg_mttr_ms
                FROM incident_memory
                WHERE target = ? AND fault_mode = ? AND action = ?
                """,
                (target, fault_mode, action),
            ).fetchone()
            if row is None:
                self._conn.execute(
                    """
                    INSERT INTO incident_memory (
                        target, fault_mode, action, seen_count, success_count, partial_count,
                        failure_count, approval_count, avg_mttr_ms, last_incident_id, last_lesson, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        target,
                        fault_mode,
                        action,
                        1,
                        is_ok,
                        is_partial,
                        is_fail,
                        is_approval,
                        round(max(0.0, mttr_ms), 1),
                        incident_id,
                        clean_lesson,
                        now_iso,
                    ),
                )
            else:
                seen, succ, part, fail, appr, avg_mttr = row
                new_seen = seen + 1
                new_succ = succ + is_ok
                new_part = part + is_partial
                new_fail = fail + is_fail
                new_appr = appr + is_approval
                new_mttr = (
                    ((avg_mttr * max(1, succ) + mttr_ms) / new_succ)
                    if is_ok and mttr_ms > 0
                    else avg_mttr
                )
                self._conn.execute(
                    """
                    UPDATE incident_memory
                    SET seen_count = ?, success_count = ?, partial_count = ?, failure_count = ?,
                        approval_count = ?, avg_mttr_ms = ?, last_incident_id = ?, last_lesson = ?, updated_at = ?
                    WHERE target = ? AND fault_mode = ? AND action = ?
                    """,
                    (
                        new_seen,
                        new_succ,
                        new_part,
                        new_fail,
                        new_appr,
                        round(new_mttr, 1),
                        incident_id,
                        clean_lesson,
                        now_iso,
                        target,
                        fault_mode,
                        action,
                    ),
                )
            self._conn.commit()

    def recommend(self, target: str, fault_mode: str) -> dict[str, Any] | None:
        """Pick the highest-scoring learned remediation for (target, fault_mode)."""
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT action, seen_count, success_count, partial_count, failure_count,
                       approval_count, avg_mttr_ms, last_incident_id, last_lesson
                FROM incident_memory
                WHERE target = ? AND fault_mode = ?
                """,
                (target, fault_mode),
            ).fetchall()
        if not rows:
            return None

        best: dict[str, Any] | None = None
        for action, seen, succ, part, fail, appr, avg_mttr, last_id, lesson in rows:
            outcomes = succ + part + fail
            # Laplace-smoothed success probability (avoids 0% or 100% overfitting on tiny counts)
            smoothed_rate = (succ + 0.5 * part + 1.0) / (outcomes + 2.0)
            sample_boost = min(0.12, math.log1p(seen) * 0.04)
            confidence = round(min(0.99, max(0.35, smoothed_rate + sample_boost)), 3)
            score = smoothed_rate * (1.0 + sample_boost)
            entry = {
                "action": action,
                "seen_count": seen,
                "success_count": succ,
                "partial_count": part,
                "failure_count": fail,
                "approval_count": appr,
                "success_rate_pct": round((succ / outcomes) * 100.0, 1) if outcomes > 0 else 0.0,
                "avg_mttr_ms": round(avg_mttr, 1),
                "confidence": confidence,
                "last_incident_id": last_id,
                "last_lesson": lesson,
                "_score": score,
            }
            if best is None or entry["_score"] > best["_score"]:
                best = entry
        if best:
            best.pop("_score", None)
        return best

    def list_memory(self, limit: int = 50) -> list[dict[str, Any]]:
        safe_limit = max(1, min(limit, 200))
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT target, fault_mode, action, seen_count, success_count, partial_count,
                       failure_count, approval_count, avg_mttr_ms, last_incident_id, last_lesson, updated_at
                FROM incident_memory
                ORDER BY seen_count DESC, updated_at DESC
                LIMIT ?
                """,
                (safe_limit,),
            ).fetchall()
        out: list[dict[str, Any]] = []
        for target, fault, action, seen, succ, part, fail, appr, avg_mttr, last_id, lesson, updated_at in rows:
            outcomes = succ + part + fail
            smoothed = (succ + 0.5 * part + 1.0) / (outcomes + 2.0)
            out.append({
                "target": target,
                "fault_mode": fault,
                "action": action,
                "seen_count": seen,
                "success_count": succ,
                "partial_count": part,
                "failure_count": fail,
                "approval_count": appr,
                "success_rate_pct": round((succ / outcomes) * 100.0, 1) if outcomes > 0 else 0.0,
                "learned_confidence": round(min(0.99, max(0.35, smoothed + min(0.12, math.log1p(seen) * 0.04))), 3),
                "avg_mttr_ms": round(avg_mttr, 1),
                "last_incident_id": last_id,
                "last_lesson": lesson,
                "updated_at": updated_at,
            })
        return out

    def record_telemetry(self, snapshot: dict[str, dict[str, Any]]) -> None:
        now = time.time()
        now_iso = _utc_iso()
        with self._lock:
            for target, st in snapshot.items():
                jitter = random.uniform(-1.8, 2.2) if st.get("fault_mode") == "none" else random.uniform(-4.0, 8.0)
                lat = max(12.0, round(float(st.get("latency_ms", 45.0)) + jitter, 1))
                err = max(0.0, round(float(st.get("error_rate", 0.1)) + (random.uniform(-0.05, 0.08) if st.get("fault_mode") == "none" else random.uniform(-0.3, 0.8)), 2))
                q = max(0, int(st.get("pending_messages", 0)))
                cpu = max(5.0, min(99.0, round(float(st.get("cpu_pct", 25.0)) + random.uniform(-1.5, 2.0), 1)))
                mem = max(10.0, min(99.0, round(float(st.get("memory_pct", 40.0)) + random.uniform(-0.8, 1.2), 1)))
                score = max(0.0, min(100.0, round(float(st.get("health_score", 95.0)), 1)))
                self._conn.execute(
                    """
                    INSERT INTO telemetry_samples (
                        target, ts, ts_iso, latency_ms, error_rate, queue_depth,
                        cpu_pct, memory_pct, health_score, fault_mode
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (target, now, now_iso, lat, err, q, cpu, mem, score, str(st.get("fault_mode", "none"))),
                )
            # Keep last 300 samples per target to avoid unbounded DB growth
            for target in snapshot.keys():
                self._conn.execute(
                    """
                    DELETE FROM telemetry_samples
                    WHERE target = ? AND id NOT IN (
                        SELECT id FROM telemetry_samples WHERE target = ? ORDER BY id DESC LIMIT 300
                    )
                    """,
                    (target, target),
                )
            self._conn.commit()

    def get_telemetry(self, target: str | None = None, limit: int = 30) -> dict[str, list[dict[str, Any]]]:
        safe_limit = max(5, min(limit, 120))
        targets = [target] if target else list(CLOUD_CATALOG.keys())
        result: dict[str, list[dict[str, Any]]] = {}
        with self._lock:
            for t in targets:
                rows = self._conn.execute(
                    """
                    SELECT ts_iso, latency_ms, error_rate, queue_depth, cpu_pct, memory_pct, health_score, fault_mode
                    FROM telemetry_samples
                    WHERE target = ?
                    ORDER BY id DESC
                    LIMIT ?
                    """,
                    (t, safe_limit),
                ).fetchall()
                result[t] = [
                    {
                        "ts_iso": r[0],
                        "latency_ms": r[1],
                        "error_rate": r[2],
                        "queue_depth": r[3],
                        "cpu_pct": r[4],
                        "memory_pct": r[5],
                        "health_score": r[6],
                        "fault_mode": r[7],
                    }
                    for r in reversed(rows)
                ]
        return result

    def predict_risks(self, snapshot: dict[str, dict[str, Any]], persist_alerts: bool = False) -> list[dict[str, Any]]:
        """Analyze recent telemetry trends and predict impending incidents per target."""
        telemetry = self.get_telemetry(limit=12)
        predictions: list[dict[str, Any]] = []
        now_iso = _utc_iso()

        for target, st in snapshot.items():
            samples = telemetry.get(target, [])
            fault = str(st.get("fault_mode", "none"))
            q_now = int(st.get("pending_messages", 0))
            lat_now = float(st.get("latency_ms", 45.0))
            err_now = float(st.get("error_rate", 0.1))
            cpu_now = float(st.get("cpu_pct", 25.0))

            lat_vals = [float(s["latency_ms"]) for s in samples] + [lat_now]
            err_vals = [float(s["error_rate"]) for s in samples] + [err_now]
            q_vals = [float(s["queue_depth"]) for s in samples] + [float(q_now)]

            lat_slope = _linear_slope(lat_vals[-8:])
            err_slope = _linear_slope(err_vals[-8:])
            q_slope = _linear_slope(q_vals[-8:])

            risk = 5.0
            metric = "stability"
            predicted_fault = "none"
            eta_minutes: float | None = None
            recommended_action = "monitor"
            severity = "INFO"
            message = f"{target}: telemetry stable."

            if fault != "none":
                meta = CLOUD_CATALOG.get(target, {}).get("fault_catalog", {}).get(fault, {})
                is_crit = meta.get("severity") == "critical"
                risk = 94.0 if is_crit else 78.0
                severity = "CRITICAL" if is_crit else "WARNING"
                metric = "error_rate" if err_now >= 10 else "queue_depth"
                predicted_fault = fault
                recommended_action = meta.get("action", "investigate")
                eta_minutes = 0.0
                message = (
                    f"{target}: active '{fault}' ({meta.get('label', fault)}) driving "
                    f"latency {lat_now:.0f}ms, errors {err_now:.1f}%, queue {q_now}."
                )
            elif q_now >= 3 or q_slope >= 1.2:
                risk = min(88.0, 42.0 + q_now * 6.0 + max(0.0, q_slope) * 8.0)
                severity = "WARNING"
                metric = "queue_depth"
                predicted_fault = "stuck_queue" if target == "on-prem" else ("sqs_dlq_spike" if target == "aws" else "service_bus_backlog")
                eta_minutes = round(max(1.0, (25.0 - q_now) / max(0.5, q_slope if q_slope > 0 else 1.5)), 1)
                recommended_action = CLOUD_CATALOG[target]["fault_catalog"][predicted_fault]["action"]
                message = f"{target}: queue depth rising ({q_now}, slope +{q_slope:.1f}/tick). Saturation predicted in ~{eta_minutes}m."
            elif lat_now >= 180.0 or lat_slope >= 12.0 or cpu_now >= 75.0:
                risk = min(85.0, 38.0 + max(0.0, lat_now - 100.0) * 0.25 + max(0.0, lat_slope) * 1.4)
                severity = "WARNING"
                metric = "latency_ms"
                predicted_fault = "replay_burst" if target == "on-prem" else ("lambda_throttle" if target == "aws" else "function_cold_latency")
                eta_minutes = round(max(1.5, (500.0 - lat_now) / max(8.0, lat_slope if lat_slope > 0 else 15.0)), 1)
                recommended_action = CLOUD_CATALOG[target]["fault_catalog"][predicted_fault]["action"]
                message = f"{target}: latency rising ({lat_now:.0f}ms, slope +{lat_slope:.1f}ms/tick). Breach predicted in ~{eta_minutes}m."
            elif err_now >= 2.5 or err_slope >= 0.6:
                risk = min(82.0, 36.0 + err_now * 6.5 + max(0.0, err_slope) * 9.0)
                severity = "WARNING"
                metric = "error_rate"
                predicted_fault = "silent_ticket_drop" if target == "on-prem" else ("ecs_task_crash" if target == "aws" else "aks_pod_eviction")
                eta_minutes = round(max(1.5, (20.0 - err_now) / max(0.4, err_slope if err_slope > 0 else 0.8)), 1)
                recommended_action = CLOUD_CATALOG[target]["fault_catalog"][predicted_fault]["action"]
                message = f"{target}: error rate creeping up ({err_now:.2f}%). Outage risk in ~{eta_minutes}m."

            learned = self.recommend(target, predicted_fault) if predicted_fault != "none" else None
            confidence = round(learned["confidence"], 3) if learned else round(min(0.95, 0.52 + risk / 220.0), 3)
            if learned:
                recommended_action = learned["action"]

            pred = {
                "target": target,
                "severity": severity,
                "risk_score": round(risk, 1),
                "confidence": confidence,
                "metric": metric,
                "predicted_fault": predicted_fault,
                "eta_minutes": eta_minutes,
                "recommended_action": recommended_action,
                "learned_from_history": bool(learned),
                "past_incident_ref": learned["last_incident_id"] if learned else None,
                "message": message,
                "slopes": {
                    "latency_ms": round(lat_slope, 2),
                    "error_rate": round(err_slope, 2),
                    "queue_depth": round(q_slope, 2),
                },
            }
            predictions.append(pred)

            if persist_alerts and severity in ("WARNING", "CRITICAL"):
                self._persist_alert_dedup(pred, now_iso)

        return predictions

    def _persist_alert_dedup(self, pred: dict[str, Any], now_iso: str) -> dict[str, Any] | None:
        with self._lock:
            existing = self._conn.execute(
                """
                SELECT id FROM predictive_alerts
                WHERE target = ? AND predicted_fault = ? AND acknowledged = 0
                ORDER BY rowid DESC LIMIT 1
                """,
                (pred["target"], pred["predicted_fault"]),
            ).fetchone()
            if existing:
                self._conn.execute(
                    """
                    UPDATE predictive_alerts
                    SET severity = ?, risk_score = ?, confidence = ?, eta_minutes = ?, message = ?
                    WHERE id = ?
                    """,
                    (
                        pred["severity"],
                        pred["risk_score"],
                        pred["confidence"],
                        pred["eta_minutes"],
                        pred["message"],
                        existing[0],
                    ),
                )
                self._conn.commit()
                return None

            alert_id = f"ALT-{uuid.uuid4().hex[:8].upper()}"
            self._conn.execute(
                """
                INSERT INTO predictive_alerts (
                    id, target, severity, metric, predicted_fault, eta_minutes,
                    risk_score, confidence, recommended_action, message, acknowledged, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?)
                """,
                (
                    alert_id,
                    pred["target"],
                    pred["severity"],
                    pred["metric"],
                    pred["predicted_fault"],
                    pred["eta_minutes"],
                    pred["risk_score"],
                    pred["confidence"],
                    pred["recommended_action"],
                    pred["message"],
                    now_iso,
                ),
            )
            self._conn.commit()
            return {"id": alert_id, **pred, "acknowledged": False, "created_at": now_iso}

    def list_alerts(self, include_ack: bool = False, limit: int = 30) -> list[dict[str, Any]]:
        safe_limit = max(1, min(limit, 100))
        with self._lock:
            if include_ack:
                rows = self._conn.execute(
                    """
                    SELECT id, target, severity, metric, predicted_fault, eta_minutes,
                           risk_score, confidence, recommended_action, message, acknowledged, created_at
                    FROM predictive_alerts
                    ORDER BY acknowledged ASC, rowid DESC
                    LIMIT ?
                    """,
                    (safe_limit,),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    """
                    SELECT id, target, severity, metric, predicted_fault, eta_minutes,
                           risk_score, confidence, recommended_action, message, acknowledged, created_at
                    FROM predictive_alerts
                    WHERE acknowledged = 0
                    ORDER BY rowid DESC
                    LIMIT ?
                    """,
                    (safe_limit,),
                ).fetchall()
        return [
            {
                "id": r[0],
                "target": r[1],
                "severity": r[2],
                "metric": r[3],
                "predicted_fault": r[4],
                "eta_minutes": r[5],
                "risk_score": r[6],
                "confidence": r[7],
                "recommended_action": r[8],
                "message": r[9],
                "acknowledged": bool(r[10]),
                "created_at": r[11],
            }
            for r in rows
        ]

    def ack_alert(self, alert_id: str) -> bool:
        with self._lock:
            cur = self._conn.execute(
                "UPDATE predictive_alerts SET acknowledged = 1 WHERE id = ?",
                (alert_id,),
            )
            self._conn.commit()
            return cur.rowcount > 0

    def ack_alerts_for_target(self, target: str) -> int:
        with self._lock:
            cur = self._conn.execute(
                "UPDATE predictive_alerts SET acknowledged = 1 WHERE target = ? AND acknowledged = 0",
                (target,),
            )
            self._conn.commit()
            return cur.rowcount

    def record_change(
        self,
        source: str,
        target: str,
        category: str,
        summary: str,
        spoken_text: str,
        diff: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        ts_iso = _utc_iso()
        diff_obj = diff or {}
        with self._lock:
            cur = self._conn.execute(
                """
                INSERT INTO change_events (ts_iso, source, target, category, summary, spoken_text, diff_json)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (ts_iso, source, target, category, summary, spoken_text, json.dumps(diff_obj)),
            )
            self._conn.execute(
                """
                DELETE FROM change_events
                WHERE id NOT IN (SELECT id FROM change_events ORDER BY id DESC LIMIT 150)
                """
            )
            self._conn.commit()
            event_id = int(cur.lastrowid)
        return {
            "id": event_id,
            "ts_iso": ts_iso,
            "source": source,
            "target": target,
            "category": category,
            "summary": summary,
            "spoken_text": spoken_text,
            "diff": diff_obj,
        }

    def list_changes(self, limit: int = 30) -> list[dict[str, Any]]:
        safe_limit = max(1, min(limit, 100))
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT id, ts_iso, source, target, category, summary, spoken_text, diff_json
                FROM change_events
                ORDER BY id DESC
                LIMIT ?
                """,
                (safe_limit,),
            ).fetchall()
        items: list[dict[str, Any]] = []
        for row_id, ts_iso, source, target, category, summary, spoken, raw_diff in rows:
            try:
                diff = json.loads(raw_diff)
            except ValueError:
                diff = {}
            items.append({
                "id": row_id,
                "ts_iso": ts_iso,
                "source": source,
                "target": target,
                "category": category,
                "summary": summary,
                "spoken_text": spoken,
                "diff": diff,
            })
        return items


class AutonomousBrain:
    """Multi-provider SRE reasoning brain with persistent past-incident learning."""

    def __init__(self, memory: LearningMemoryStore | None = None) -> None:
        self.memory = memory

    def attach_memory(self, memory: LearningMemoryStore) -> None:
        self.memory = memory

    def reason(
        self,
        telemetry: dict[str, Any],
        preferred: str = "auto",
        target: str = "on-prem",
    ) -> tuple[str, dict[str, Any]]:
        learned = self.memory.recommend(target, telemetry.get("fault_mode", "none")) if self.memory else None
        prompt_payload = {
            "target": target,
            "telemetry": telemetry,
            "learned_history": learned,
        }
        prompt = (
            "You are ZYNORA INFRA-01 SRE brain (FRIDAY). Return ONLY valid JSON with keys: "
            "hypothesis (string), confidence (0..1 float), action (string), requires_approval (bool). "
            "Context: " + json.dumps(prompt_payload)
        )

        fallback_reasons: list[str] = []
        if preferred in ("auto", "claude"):
            if os.getenv("ANTHROPIC_API_KEY"):
                res = self._call_claude(prompt)
                if res:
                    res["learned_from_history"] = bool(learned)
                    res["past_incident_ref"] = learned["last_incident_id"] if learned else None
                    return "claude", res
                fallback_reasons.append("claude_unavailable_or_invalid_json")
            elif preferred == "claude":
                fallback_reasons.append("missing_ANTHROPIC_API_KEY")

        if preferred in ("auto", "gpt"):
            if os.getenv("OPENAI_API_KEY"):
                res = self._call_gpt(prompt)
                if res:
                    res["learned_from_history"] = bool(learned)
                    res["past_incident_ref"] = learned["last_incident_id"] if learned else None
                    return "gpt", res
                fallback_reasons.append("gpt_unavailable_or_invalid_json")
            elif preferred == "gpt":
                fallback_reasons.append("missing_OPENAI_API_KEY")

        plan = self._local(telemetry, target=target, learned=learned)
        if fallback_reasons:
            plan["fallback_reason"] = ", ".join(fallback_reasons)
        return "local-learning-brain", plan

    def _call_claude(self, prompt: str) -> dict[str, Any] | None:
        body = json.dumps({
            "model": os.getenv("ZYNORA_CLAUDE_MODEL", "claude-sonnet-4-5"),
            "max_tokens": 300,
            "messages": [{"role": "user", "content": prompt}],
        }).encode()
        req = urllib.request.Request(
            "https://api.anthropic.com/v1/messages",
            data=body,
            headers={
                "x-api-key": os.environ["ANTHROPIC_API_KEY"],
                "anthropic-version": "2023-06-01",
                "content-type": "application/json",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=8) as r:
                data = json.loads(r.read().decode())
                txt = "".join(b.get("text", "") for b in data.get("content", []))
                return validate_brain_plan(extract_json_object(txt))
        except (urllib.error.URLError, TimeoutError, ValueError, KeyError, TypeError):
            return None

    def _call_gpt(self, prompt: str) -> dict[str, Any] | None:
        body = json.dumps({
            "model": os.getenv("ZYNORA_GPT_MODEL", "gpt-4o-mini"),
            "messages": [{"role": "user", "content": prompt}],
            "response_format": {"type": "json_object"},
        }).encode()
        req = urllib.request.Request(
            "https://api.openai.com/v1/chat/completions",
            data=body,
            headers={
                "Authorization": f"Bearer {os.environ['OPENAI_API_KEY']}",
                "Content-Type": "application/json",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=8) as r:
                data = json.loads(r.read().decode())
                txt = data["choices"][0]["message"]["content"]
                return validate_brain_plan(extract_json_object(txt))
        except (urllib.error.URLError, TimeoutError, ValueError, KeyError, TypeError, IndexError):
            return None

    def _local(
        self,
        telemetry: dict[str, Any],
        target: str = "on-prem",
        learned: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        mode = str(telemetry.get("fault_mode", "none"))
        meta = CLOUD_CATALOG.get(target, {}).get("fault_catalog", {}).get(mode)

        if meta:
            base = {
                "hypothesis": meta["hypothesis"],
                "confidence": 0.92,
                "action": meta["action"],
                "requires_approval": bool(meta["requires_approval"]),
            }
        elif int(telemetry.get("delayed_burst", 0) or 0) > 0:
            base = {
                "hypothesis": "Replay burst saturating ticket queue.",
                "confidence": 0.94,
                "action": "replay_idempotent_batch",
                "requires_approval": False,
            }
        elif int(telemetry.get("pending_orders", 0) or 0) > 0 or int(telemetry.get("pending_messages", 0) or 0) > 0:
            base = {
                "hypothesis": "Confirmed orders/messages stuck without completion.",
                "confidence": 0.91,
                "action": "drain_stuck_queue" if target == "on-prem" else ("redrive_sqs_dlq" if target == "aws" else "drain_service_bus_dlq"),
                "requires_approval": False,
            }
        else:
            base = {
                "hypothesis": "Silent ticket drop after checkout.",
                "confidence": 0.93,
                "action": "pause_retry_storm",
                "requires_approval": False,
            }

        if learned:
            base["confidence"] = learned["confidence"]
            base["learned_from_history"] = True
            base["past_incident_ref"] = learned["last_incident_id"]
            base["past_success_rate_pct"] = learned["success_rate_pct"]
            base["past_seen_count"] = learned["seen_count"]
            base["avg_mttr_ms"] = learned["avg_mttr_ms"]
            # Respect safety governance even when memory exists
            if not base["requires_approval"] and learned.get("success_count", 0) >= 1:
                base["action"] = learned["action"]
            base["hypothesis"] = (
                f"{base['hypothesis']} (Matched {learned['seen_count']} past incident(s), "
                f"{learned['success_rate_pct']}% success, ref {learned['last_incident_id']})."
            )
        else:
            base["learned_from_history"] = False
            base["past_incident_ref"] = None
        return base
