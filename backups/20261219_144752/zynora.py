from __future__ import annotations

import json
import os
import sqlite3
import urllib.error
import urllib.request
import uuid
from typing import Any, Literal

from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

app = FastAPI(title="ZYNORA · INFRA-01 Self-Healing (FRIDAY)")
from zynora_extras import router as extras_router
app.include_router(extras_router)

conn = sqlite3.connect("zynora_infra01.db", check_same_thread=False)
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

STATE: dict[str, Any] = {
    "simulation_only": True,
    "health_http_status": 200,
    "fault_mode": "none",
    "checkout_confirmations": 0,
    "tickets_issued": 0,
    "pending_orders": 0,
    "delayed_burst": 0,
    "duplicate_replays_blocked": 0,
    "approved_high_risk": False,
    "flap_count": 0,
}


class FaultIn(BaseModel):
    mode: Literal["none", "silent_ticket_drop", "stuck_queue", "replay_burst", "db_lock_corruption"]
    pending_orders: int = Field(default=12, ge=0, le=500)
    delayed_burst: int = Field(default=6, ge=0, le=200)


class HealIn(BaseModel):
    approve_high_risk: bool = False
    preferred_brain: Literal["auto", "claude", "gpt", "local"] = "auto"
    force_partial_after_fix: bool = False


class AutonomousBrain:
    def reason(self, telemetry: dict[str, Any], preferred: str = "auto") -> tuple[str, dict[str, Any]]:
        prompt = (
            "You are ZYNORA INFRA-01 SRE brain. Return JSON with keys: "
            "hypothesis, confidence, action, requires_approval. Telemetry: " + json.dumps(telemetry)
        )
        if preferred in ("auto", "claude") and os.getenv("ANTHROPIC_API_KEY"):
            res = self._call_claude(prompt)
            if res:
                return "claude", res
        if preferred in ("auto", "gpt") and os.getenv("OPENAI_API_KEY"):
            res = self._call_gpt(prompt)
            if res:
                return "gpt", res
        return "local-autonomous-brain", self._local(telemetry)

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
                return json.loads(txt)
        except (urllib.error.URLError, TimeoutError, ValueError, KeyError):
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
                return json.loads(data["choices"][0]["message"]["content"])
        except (urllib.error.URLError, TimeoutError, ValueError, KeyError):
            return None

    def _local(self, telemetry: dict[str, Any]) -> dict[str, Any]:
        mode = telemetry["fault_mode"]
        if mode == "db_lock_corruption":
            return {"hypothesis": "HTTP 200 masks schema/lock failure.", "confidence": 0.93, "action": "reset_schema_migration", "requires_approval": True}
        if mode == "replay_burst" or telemetry["delayed_burst"] > 0:
            return {"hypothesis": "Replay burst saturating ticket queue.", "confidence": 0.94, "action": "replay_idempotent_batch", "requires_approval": False}
        if mode == "stuck_queue" or telemetry["pending_orders"] >= 5:
            return {"hypothesis": "Confirmed orders stuck without tickets.", "confidence": 0.91, "action": "drain_stuck_queue", "requires_approval": False}
        return {"hypothesis": "Silent ticket drop after checkout.", "confidence": 0.95, "action": "pause_retry_storm", "requires_approval": False}


BRAIN = AutonomousBrain()


def _issue_ticket_idempotent(key: str, order_id: str) -> bool:
    if conn.execute("SELECT 1 FROM tickets WHERE idempotency_key = ?", (key,)).fetchone():
        STATE["duplicate_replays_blocked"] += 1
        return False
    conn.execute("INSERT INTO tickets VALUES (?, ?, ?)", (key, order_id, "ISSUED"))
    conn.commit()
    STATE["tickets_issued"] += 1
    return True


def _healthy() -> bool:
    return STATE["fault_mode"] == "none" and STATE["pending_orders"] == 0 and STATE["delayed_burst"] == 0


@app.get("/health")
def health() -> dict[str, Any]:
    return {"http_status": 200, "component_health": "UP", "journey_healthy": _healthy(), "fault_mode": STATE["fault_mode"], "simulation_only": True}


@app.post("/sim/fault")
def sim_fault(req: FaultIn) -> dict[str, Any]:
    STATE["fault_mode"] = req.mode
    STATE["approved_high_risk"] = False
    STATE["pending_orders"] = 0 if req.mode == "none" else max(req.pending_orders, 6)
    STATE["delayed_burst"] = max(req.delayed_burst, 4) if req.mode == "replay_burst" else 0
    return {"injected": req.mode, "state": dict(STATE)}


@app.post("/agent/heal")
def agent_heal(req: HealIn | None = None) -> dict[str, Any]:
    req = req or HealIn()
    inc_id = f"INC-{uuid.uuid4().hex[:8].upper()}"
    telemetry = {"fault_mode": STATE["fault_mode"], "pending_orders": STATE["pending_orders"], "delayed_burst": STATE["delayed_burst"]}

    if _healthy():
        report = {"incident_id": inc_id, "lifecycle_state": "NOMINAL", "verification_result": "PASS", "friday_briefing": "FRIDAY: All clear. Journey verified PASS."}
    else:
        brain_used, plan = BRAIN.reason(telemetry, req.preferred_brain)
        action = plan["action"]
        if plan["requires_approval"] and not (req.approve_high_risk or STATE["approved_high_risk"]):
            STATE["flap_count"] += 1
            explanation = f"High-risk '{action}' needs operator approval before schema/lock reset."
            report = {
                "incident_id": inc_id,
                "brain_provider": brain_used,
                "lifecycle_state": "PENDING_APPROVAL",
                "verification_result": "FAIL",
                "operator_explanation": explanation,
                "friday_briefing": f"FRIDAY: Holding for human approval. {explanation}",
            }
        else:
            if action == "reset_schema_migration":
                STATE["approved_high_risk"] = True
            STATE["pending_orders"] = 3 if req.force_partial_after_fix else 0
            STATE["delayed_burst"] = 0
            STATE["fault_mode"] = "none"
            probe_ok = _issue_ticket_idempotent(f"verify-{inc_id}", f"VERIFY-{inc_id}")
            if probe_ok and _healthy():
                state, ver, exp = "RESOLVED", "PASS", None
            elif probe_ok:
                state, ver, exp = "PARTIAL_RECOVERED", "PARTIAL", f"{STATE['pending_orders']} orders still pending."
            else:
                state, ver, exp = "ESCALATED", "FAIL", "Synthetic verification probe failed."
            report = {
                "incident_id": inc_id,
                "brain_provider": brain_used,
                "lifecycle_state": state,
                "authorized_action": action,
                "verification_result": ver,
                "operator_explanation": exp,
                "friday_briefing": f"FRIDAY: {state} ({ver})." + (f" {exp}" if exp else " Flow verified."),
            }

    conn.execute("INSERT OR REPLACE INTO incidents VALUES (?, ?, ?, ?)", (inc_id, report["lifecycle_state"], report.get("brain_provider", "local"), json.dumps(report)))
    conn.commit()
    return report


@app.get("/ui", response_class=HTMLResponse)
def ui() -> str:
    return """
    <html><body style="font-family:sans-serif;background:#0b1020;color:#e6edf3;padding:24px;">
      <h2>ZYNORA · INFRA-01 · FRIDAY</h2>
      <button onclick="fault('silent_ticket_drop')">Inject Silent Drop</button>
      <button onclick="fault('replay_burst')">Inject Replay Burst</button>
      <button onclick="fault('db_lock_corruption')">Inject DB Lock</button>
      <button onclick="heal(false,false)">FRIDAY Heal</button>
      <button onclick="heal(true,false)">Approve & Heal</button>
      <button onclick="heal(false,true)">Partial Recovery</button>
      <h3 id="banner">FRIDAY: Ready</h3>
      <pre id="out"></pre>
      <script>
        async function fault(mode){ const r = await fetch('/sim/fault',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({mode})}); document.getElementById('out').textContent = JSON.stringify(await r.json(),null,2); }
        async function heal(approve_high_risk,force_partial_after_fix){ const r = await fetch('/agent/heal',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({approve_high_risk,force_partial_after_fix})}); const d = await r.json(); document.getElementById('banner').textContent = d.friday_briefing; document.getElementById('out').textContent = JSON.stringify(d,null,2); }
      </script>
    </body></html>
    """


from zynora_ui import router as ui_router
app.include_router(ui_router)

import sqlite3
from datetime import datetime, timezone

def _audit_conn():
    conn = sqlite3.connect("zynora_infra01.db")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS incident_audit (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            incident_id TEXT NOT NULL,
            fault_mode TEXT NOT NULL,
            lifecycle_state TEXT NOT NULL,
            verification_result TEXT,
            created_at TEXT NOT NULL
        )
        """
    )
    return conn

@app.get("/incidents")
def get_incidents(limit: int = 20):
    with _audit_conn() as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT * FROM incident_audit ORDER BY id DESC LIMIT ?",
            (max(1, min(limit, 100)),),
        ).fetchall()
    return {"count": len(rows), "items": [dict(r) for r in rows]}
