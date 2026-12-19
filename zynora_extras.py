from __future__ import annotations

import json
from typing import Any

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
    preferred_brain: str = "auto"


@router.post("/sim/checkout")
def sim_checkout(req: CheckoutIn) -> dict[str, Any]:
    zynora.STATE["checkout_confirmations"] += 1
    if zynora.STATE["fault_mode"] in ("silent_ticket_drop", "db_lock_corruption"):
        zynora.STATE["pending_orders"] += 1
        return {
            "checkout_page": "CONFIRMED",
            "ticket_issued": False,
            "silent_failure": True,
            "reason": zynora.STATE["fault_mode"],
        }
    created = zynora._issue_ticket_idempotent(req.idempotency_key, req.order_id)
    return {
        "checkout_page": "CONFIRMED",
        "ticket_issued": True,
        "deduplicated": not created,
        "order_id": req.order_id,
    }


@router.post("/friday/command")
def friday_command(req: FridayCommandIn) -> dict[str, Any]:
    cmd = req.command.lower()
    if "silent" in cmd or "drop" in cmd:
        zynora.sim_fault(zynora.FaultIn(mode="silent_ticket_drop"))
    elif "replay" in cmd or "burst" in cmd:
        zynora.sim_fault(zynora.FaultIn(mode="replay_burst"))
    elif "lock" in cmd or "schema" in cmd:
        zynora.sim_fault(zynora.FaultIn(mode="db_lock_corruption"))

    report = zynora.agent_heal(
        zynora.HealIn(
            approve_high_risk=req.approve_high_risk,
            preferred_brain=req.preferred_brain,  # type: ignore[arg-type]
        )
    )
    return {"command": req.command, "agent": "FRIDAY", "report": report}


@router.get("/incidents")
def list_incidents(limit: int = 10) -> list[dict[str, Any]]:
    rows = zynora.conn.execute(
        "SELECT payload_json FROM incidents ORDER BY rowid DESC LIMIT ?",
        (limit,),
    ).fetchall()
    return [json.loads(row[0]) for row in rows]
