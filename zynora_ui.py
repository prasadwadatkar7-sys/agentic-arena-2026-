from fastapi import APIRouter
from fastapi.responses import HTMLResponse

router = APIRouter()


@router.get("/ui", response_class=HTMLResponse)
def mission_ui():
    return """<!doctype html>
<html>
<head><meta charset="utf-8"><title>ZYNORA INFRA-01</title></head>
<body style="font-family:monospace;background:#0f172a;color:#e2e8f0;padding:24px">
  <h2>ZYNORA // INFRA-01</h2>
  <button onclick="hit('/sim/fault','POST',{mode:'db_lock_corruption'})">Inject DB Lock</button>
  <button onclick="hit('/agent/heal','POST',{approve_high_risk:false})">Heal (Gate)</button>
  <button onclick="hit('/agent/heal','POST',{approve_high_risk:true})">Heal (Approved)</button>
  <button onclick="loadHealth()">Refresh</button>
  <pre id="out" style="background:#1e293b;padding:16px;margin-top:16px;border-radius:8px"></pre>
  <script>
    async function loadHealth() {
      const r = await fetch('/health');
      document.getElementById('out').textContent = JSON.stringify(await r.json(), null, 2);
    }
    async function hit(url, method, body) {
      const r = await fetch(url, {
        method,
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify(body)
      });
      document.getElementById('out').textContent = JSON.stringify(await r.json(), null, 2);
    }
    loadHealth();
  </script>
</body>
</html>"""
