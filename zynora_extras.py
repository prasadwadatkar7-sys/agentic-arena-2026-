from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter
from pydantic import BaseModel, Field

import zynora

router = APIRouter()


class CheckoutIn(BaseModel):
    order_id: str = Field(min_length=1)
    idempotency_key: str = Field(min_length=1)


class FridayCommandIn(BaseModel):
    command: str = Field(min_length=1)
    approve_high_risk: bool = False
    preferred_brain: Literal["auto", "claude", "gpt", "local"] = "auto"


@router.post("/sim/checkout")
def sim_checkout(req: CheckoutIn) -> dict[str, Any]:
    with zynora._state_lock:
        zynora.STATE["checkout_confirmations"] += 1
        fault = zynora.STATE["fault_mode"]
        if fault in ("silent_ticket_drop", "db_lock_corruption", "stuck_queue", "replay_burst"):
            zynora.STATE["pending_orders"] += 1
            pending = zynora.STATE["pending_orders"]
            zynora._emit_change(
                "checkout",
                "on-prem",
                "checkout_drop",
                f"Checkout {req.order_id} confirmed without ticket ({fault})",
                f"Warning. Checkout order {req.order_id} was confirmed, but ticket issuance failed due to {fault.replace('_', ' ')}.",
                {"order_id": req.order_id, "pending_orders": pending},
            )
            return {
                "checkout_page": "CONFIRMED",
                "ticket_issued": False,
                "silent_failure": True,
                "reason": fault,
            }
    created = zynora._issue_ticket_idempotent(req.idempotency_key, req.order_id)
    return {
        "checkout_page": "CONFIRMED",
        "ticket_issued": True,
        "deduplicated": not created,
        "order_id": req.order_id,
    }


def _handle_friday_nl(req: FridayCommandIn) -> dict[str, Any]:
    cmd = req.command.strip().lower()
    target = "aws" if "aws" in cmd else ("azure" if "azure" in cmd else "on-prem")

    # Conversational / read-only intents (no spurious NOMINAL incident logged)
    if any(k in cmd for k in ("status", "health", "update", "report", "kaisa", "kya hua", "batao")):
        snap = zynora._build_full_snapshot()
        clouds = snap["clouds"]
        degraded = [f"{p.upper()} ({st['fault_mode']})" for p, st in clouds.items() if st["status"] != "HEALTHY"]
        alerts = snap["alerts"]
        if degraded:
            spoken = (
                f"Status update. {len(degraded)} target(s) need attention: {', '.join(degraded)}. "
                f"There are {len(alerts)} active predictive alert(s). Auto-recovery is "
                f"{'ON' if snap['monitor']['auto_heal_enabled'] else 'OFF'}."
            )
        else:
            spoken = (
                f"All three targets—On-Prem, AWS, and Azure—are healthy. "
                f"AI memory has learned {len(snap['memory'])} incident pattern(s). "
                f"Auto-recovery is {'ON' if snap['monitor']['auto_heal_enabled'] else 'OFF'}."
            )
        return {"command": req.command, "agent": "FRIDAY", "reply": spoken, "spoken_text": spoken, "snapshot": snap}

    if any(k in cmd for k in ("predict", "alert", "risk", "forecast")):
        clouds = zynora._snapshot_clouds()
        preds = zynora.MEMORY.predict_risks(clouds, False)
        risky = [p for p in preds if p["severity"] in ("WARNING", "CRITICAL")]
        if risky:
            spoken = "Predictive alert summary: " + " ".join(p["message"] for p in risky)
        else:
            spoken = "No outage risks predicted right now across On-Prem, AWS, or Azure."
        return {"command": req.command, "agent": "FRIDAY", "reply": spoken, "spoken_text": spoken, "predictions": preds}

    if any(k in cmd for k in ("history", "memory", "learn", "past", "purane")):
        mem = zynora.MEMORY.list_memory(10)
        if not mem:
            spoken = "AI incident memory is empty so far. Once incidents occur, I will learn from their outcomes."
        else:
            top = mem[0]
            spoken = (
                f"I have learned {len(mem)} incident patterns from past site incidents. "
                f"Most frequent is {top['fault_mode'].replace('_', ' ')} on {top['target']}, "
                f"resolved with {top['action'].replace('_', ' ')} at {top['success_rate_pct']}% success rate."
            )
        return {"command": req.command, "agent": "FRIDAY", "reply": spoken, "spoken_text": spoken, "memory": mem}

    if "auto heal off" in cmd or "pause auto" in cmd or "disable auto" in cmd:
        res = zynora.monitor_config(zynora.MonitorConfigIn(auto_heal_enabled=False))
        return {"command": req.command, "agent": "FRIDAY", "reply": res["spoken_text"], "spoken_text": res["spoken_text"], "monitor": res["monitor"]}

    if "auto heal on" in cmd or "enable auto" in cmd or "resume auto" in cmd:
        res = zynora.monitor_config(zynora.MonitorConfigIn(auto_heal_enabled=True))
        return {"command": req.command, "agent": "FRIDAY", "reply": res["spoken_text"], "spoken_text": res["spoken_text"], "monitor": res["monitor"]}

    if "reset" in cmd or "clear" in cmd:
        if target == "on-prem":
            res = zynora.sim_fault(zynora.FaultIn(mode="none", pending_orders=0, delayed_burst=0))
        else:
            res = zynora.cloud_fault(target, zynora.CloudFaultIn(mode="none", pending_messages=0))
        return {"command": req.command, "agent": "FRIDAY", "reply": res["spoken_text"], "spoken_text": res["spoken_text"], "result": res}

    # Action intents: optionally inject fault for cloud/on-prem, then heal
    if target == "aws":
        if "ecs" in cmd or "crash" in cmd:
            zynora.cloud_fault("aws", zynora.CloudFaultIn(mode="ecs_task_crash"))
        elif "sqs" in cmd or "dlq" in cmd:
            zynora.cloud_fault("aws", zynora.CloudFaultIn(mode="sqs_dlq_spike"))
        elif "lambda" in cmd or "throttle" in cmd:
            zynora.cloud_fault("aws", zynora.CloudFaultIn(mode="lambda_throttle"))
        elif "rds" in cmd or "lock" in cmd or "db" in cmd:
            zynora.cloud_fault("aws", zynora.CloudFaultIn(mode="rds_failover_lock"))
        report = zynora._heal_cloud_target(
            "aws",
            zynora.HealIn(approve_high_risk=req.approve_high_risk, preferred_brain=req.preferred_brain),
            source="friday-voice",
        )
    elif target == "azure":
        if "aks" in cmd or "pod" in cmd:
            zynora.cloud_fault("azure", zynora.CloudFaultIn(mode="aks_pod_eviction"))
        elif "bus" in cmd or "dlq" in cmd or "backlog" in cmd:
            zynora.cloud_fault("azure", zynora.CloudFaultIn(mode="service_bus_backlog"))
        elif "function" in cmd or "latency" in cmd:
            zynora.cloud_fault("azure", zynora.CloudFaultIn(mode="function_cold_latency"))
        elif "sql" in cmd or "deadlock" in cmd or "lock" in cmd:
            zynora.cloud_fault("azure", zynora.CloudFaultIn(mode="azure_sql_deadlock"))
        report = zynora._heal_cloud_target(
            "azure",
            zynora.HealIn(approve_high_risk=req.approve_high_risk, preferred_brain=req.preferred_brain),
            source="friday-voice",
        )
    else:
        if "silent" in cmd or "drop" in cmd:
            zynora.sim_fault(zynora.FaultIn(mode="silent_ticket_drop"))
        elif "stuck" in cmd or "queue" in cmd:
            zynora.sim_fault(zynora.FaultIn(mode="stuck_queue"))
        elif "replay" in cmd or "burst" in cmd:
            zynora.sim_fault(zynora.FaultIn(mode="replay_burst"))
        elif "lock" in cmd or "schema" in cmd:
            zynora.sim_fault(zynora.FaultIn(mode="db_lock_corruption"))
        report = zynora.agent_heal(
            zynora.HealIn(approve_high_risk=req.approve_high_risk, preferred_brain=req.preferred_brain),
            source="friday-voice",
        )

    spoken = report.get("friday_briefing", "FRIDAY: Command completed.")
    return {"command": req.command, "agent": "FRIDAY", "reply": spoken, "spoken_text": spoken, "report": report}


@router.post("/friday/command")
def friday_command(req: FridayCommandIn) -> dict[str, Any]:
    return _handle_friday_nl(req)


@router.post("/friday/chat")
def friday_chat(req: FridayCommandIn) -> dict[str, Any]:
    return _handle_friday_nl(req)


@router.get("/incidents")
def list_incidents(limit: int = 20) -> list[dict[str, Any]]:
    return zynora._recent_incidents(limit)
