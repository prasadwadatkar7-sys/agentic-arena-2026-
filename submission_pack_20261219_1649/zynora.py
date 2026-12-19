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


def evaluate_journey_health(state: dict, incidents: list[dict]) -> dict:
    pending = int(state.get("pending_orders", 0) or 0)
    delayed = int(state.get("delayed_burst", 0) or 0)
    fault_mode = str(state.get("fault_mode", "none") or "none")

    unresolved_high_risk = [
        row for row in incidents
        if str(row.get("state", "")).upper() in {"PENDING_APPROVAL", "PARTIAL_RECOVERED"}
    ]

    checks = {
        "checkout_queue_drained": pending == 0,
        "delayed_tickets_reconciled": delayed == 0,
        "no_active_fault_injection": fault_mode in {"none", "nominal", "clear"},
        "no_blocking_approval_gate": len(unresolved_high_risk) == 0,
    }
    journey_verified = all(checks.values())

    remaining_issues = []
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
    <script>
const ACTION_CONFIG = {
  silent_drop: { url: "/sim/fault", body: { mode: "silent_drop", pending_orders: 15, delayed_burst: 0 } },
  replay_burst: { url: "/sim/fault", body: { mode: "replay_burst", pending_orders: 12, delayed_burst: 6 } },
  db_lock: { url: "/sim/fault", body: { mode: "db_lock", pending_orders: 20, delayed_burst: 4 } },
  friday_heal: { url: "/agent/heal", body: { approve_high_risk: false, preferred_brain: "auto", force_partial_after_fix: false } },
  approve_heal: { url: "/agent/heal", body: { approve_high_risk: true, preferred_brain: "auto", force_partial_after_fix: false } },
  partial_recovery: { url: "/agent/heal", body: { approve_high_risk: false, preferred_brain: "auto", force_partial_after_fix: true } },
};

function renderTopCards(data, rows = []) {
  const latest = rows[0] || {};
  const setText = (id, val) => { const el = document.getElementById(id); if (el) el.textContent = String(val); };
  setText("card-fault-mode", data?.fault_mode ?? latest?.fault_mode ?? "none");
  setText("card-lifecycle", data?.lifecycle_state ?? latest?.state ?? "NOMINAL");
  setText("card-verification", data?.verification_result ?? (data?.journey_verified === true ? "PASS" : latest?.result ?? "PENDING"));
  setText("card-pending", data?.remaining_issues?.length ?? data?.pending_orders ?? 0);
}

async function runAction(actionKey) {
  const cfg = ACTION_CONFIG[actionKey];
  const jsonBox = document.getElementById("latest-json");
  if (!cfg) return;
  try {
    const res = await fetch(cfg.url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(cfg.body),
    });
    const data = await res.json();
    if (jsonBox) jsonBox.textContent = JSON.stringify(data, null, 2);
    await loadIncidents(data);
  } catch (err) {
    if (jsonBox) jsonBox.textContent = JSON.stringify({ error: String(err) }, null, 2);
  }
}

async function loadIncidents(latestActionData = null) {
  const res = await fetch("/incidents");
  const rows = await res.json();
  const list = Array.isArray(rows) ? rows : (rows.incidents || []);
  renderTopCards(latestActionData, list);
}

window.addEventListener("DOMContentLoaded", () => loadIncidents(null));
</script>
<script>
(function () {
  function fixAuditTable() {
    const tbody = document.querySelector("table tbody");
    if (!tbody) return;
    const rows = Array.from(tbody.querySelectorAll("tr"));
    rows.forEach((tr) => {
      const cells = Array.from(tr.children);
      if (cells.length < 4) return;
      const actionCell = cells[3];
      const txt = (actionCell.textContent || "").trim();
      if (!txt || txt === "undefined" || txt === "null") {
        actionCell.textContent = "-";
      }
    });
  }
  const origFetch = window.fetch;
  window.fetch = async function (...args) {
    const res = await origFetch.apply(this, args);
    setTimeout(fixAuditTable, 80);
    return res;
  };
  document.addEventListener("DOMContentLoaded", () => setTimeout(fixAuditTable, 120));
})();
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

from fastapi.responses import HTMLResponse

@app.get("/ui-dash", response_class=HTMLResponse)
def zynora_dashboard():
    return """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width,initial-scale=1" />
  <title>ZYNORA · INFRA-01 · FRIDAY</title>
  <style>
    :root{--bg:#0b1020;--panel:#131b31;--line:#263354;--text:#e8eefc;--muted:#9fb0d4;--info:#2563eb;}
    *{box-sizing:border-box;font-family:Segoe UI,system-ui,sans-serif}
    body{margin:0;background:var(--bg);color:var(--text);padding:20px}
    .wrap{max-width:1160px;margin:0 auto}
    .top{display:flex;flex-wrap:wrap;justify-content:space-between;gap:12px;align-items:center;margin-bottom:16px}
    h1{margin:0;font-size:22px;letter-spacing:.5px}
    .sub{color:var(--muted);font-size:13px}
    .btns{display:flex;flex-wrap:wrap;gap:8px;margin-bottom:16px}
    button{background:var(--panel);color:var(--text);border:1px solid var(--line);padding:9px 13px;border-radius:8px;cursor:pointer;font-weight:600}
    button.pri{background:var(--info);border-color:var(--info)}
    .grid{display:grid;grid-template-columns:repeat(4,minmax(180px,1fr));gap:12px;margin-bottom:16px}
    .card{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:14px}
    .k{font-size:12px;color:var(--muted);text-transform:uppercase}
    .v{font-size:22px;font-weight:700;margin-top:6px}
    .badge{display:inline-block;padding:3px 9px;border-radius:999px;font-size:12px;font-weight:700}
    .ok{background:#14532d;color:#86efac}.warn{background:#451a03;color:#fcd34d}.bad{background:#450a0a;color:#fca5a5}.info{background:#172554;color:#93c5fd}
    .two{display:grid;grid-template-columns:1fr 1.4fr;gap:12px}
    table{width:100%;border-collapse:collapse;font-size:13px}
    th,td{padding:8px 10px;border-bottom:1px solid var(--line);text-align:left}
    th{color:var(--muted);font-weight:600}
    pre{margin:0;background:#090d1a;border:1px solid var(--line);border-radius:8px;padding:12px;font-size:12px;overflow:auto;max-height:300px}
    @media(max-width:900px){.grid,.two{grid-template-columns:1fr}}
  </style>
</head>
<body>
<div class="wrap">
  <div class="top">
    <div>
      <h1>ZYNORA · INFRA-01 · FRIDAY</h1>
      <div class="sub" id="briefing">FRIDAY: Ready</div>
    </div>
    <div class="sub">DB: <code>zynora_infra01.db</code> · Audit: <a href="/incidents" style="color:#93c5fd">/incidents</a></div>
  </div>
  <div class="btns">
    <button onclick="runAction('/sim/fault?mode=silent_drop','POST')">Inject Silent Drop</button>
    <button onclick="runAction('/sim/fault?mode=replay_burst','POST')">Inject Replay Burst</button>
    <button onclick="runAction('/sim/fault?mode=db_lock','POST')">Inject DB Lock</button>
    <button class="pri" onclick="runAction('/agent/heal','POST')">FRIDAY Heal</button>
    <button onclick="runAction('/agent/approve-heal','POST')">Approve &amp; Heal</button>
    <button onclick="runAction('/agent/partial-recover','POST')">Partial Recovery</button>
    <button onclick="refreshAll()">Refresh</button>
  </div>
  <div class="grid">
    <div class="card"><div class="k">Fault Mode</div><div class="v" id="fault_mode">-</div></div>
    <div class="card"><div class="k">Lifecycle State</div><div class="v" id="lifecycle_state">-</div></div>
    <div class="card"><div class="k">Verification</div><div class="v" id="verification">-</div></div>
    <div class="card"><div class="k">Pending / Delayed</div><div class="v" id="orders">-</div></div>
  </div>
  <div class="two">
    <div class="card">
      <div class="k" style="margin-bottom:8px">Latest Response JSON</div>
      <pre id="raw_json">Loading...</pre>
    </div>
    <div class="card">
      <div class="k" style="margin-bottom:8px">Incident Audit Trail</div>
      <table>
        <thead><tr><th>ID</th><th>State</th><th>Result</th><th>Action</th></tr></thead>
        <tbody id="audit_rows"></tbody>
      </table>
    </div>
  </div>
</div>
<script>
function badgeClass(val){
  const s = String(val||'').toUpperCase();
  if(s.includes('NOMINAL')||s.includes('RESOLVED')||s==='PASS') return 'badge ok';
  if(s.includes('PENDING')||s.includes('PARTIAL')) return 'badge warn';
  if(s.includes('FAIL')||s.includes('LOCK')||s.includes('ERROR')) return 'badge bad';
  return 'badge info';
}
async function runAction(url, method='GET'){
  try{
    const res = await fetch(url, {method});
    const data = await res.json();
    document.getElementById('raw_json').textContent = JSON.stringify(data, null, 2);
    if(data.friday_briefing) document.getElementById('briefing').textContent = data.friday_briefing;
    const st = data.state || data;
    if(st.fault_mode) document.getElementById('fault_mode').textContent = st.fault_mode;
    if(data.lifecycle_state) document.getElementById('lifecycle_state').innerHTML = `<span class="${badgeClass(data.lifecycle_state)}">${data.lifecycle_state}</span>`;
    if(data.verification_result) document.getElementById('verification').innerHTML = `<span class="${badgeClass(data.verification_result)}">${data.verification_result}</span>`;
    if(st.pending_orders !== undefined) document.getElementById('orders').textContent = `${st.pending_orders} / ${st.delayed_burst ?? 0}`;
    await loadIncidents();
  }catch(e){ document.getElementById('raw_json').textContent = String(e); }
}
async function loadIncidents(){
  try{
    const res = await fetch('/incidents?limit=12');
    const data = await res.json();
    const items = Array.isArray(data) ? data : (data.items || []);
    document.getElementById('audit_rows').innerHTML = items.map(r => `
      <tr>
        <td>${r.incident_id ?? r.id ?? '-'}</td>
        <td><span class="${badgeClass(r.lifecycle_state)}">${r.lifecycle_state ?? '-'}</span></td>
        <td><span class="${badgeClass(r.verification_result)}">${r.verification_result ?? '-'}</span></td>
        <td>${r.authorized_action ?? r.action ?? '-'}</td>
      </tr>
    `).join('');
  }catch(_){}
}
function refreshAll(){ loadIncidents(); }
refreshAll();
</script>
</body>
</html>"""
