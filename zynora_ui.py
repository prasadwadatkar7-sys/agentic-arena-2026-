from __future__ import annotations

from fastapi import APIRouter
from fastapi.responses import HTMLResponse

router = APIRouter()

DASHBOARD_HTML = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width,initial-scale=1" />
  <title>ZYNORA · INFRA-01 · FRIDAY Talking AI</title>
  <style>
    :root{
      --bg:#070c1a;--panel:#10192d;--panel2:#0c1426;--line:#223254;--text:#e8eefc;
      --muted:#96a8cf;--accent:#3b82f6;--cyan:#22d3ee;--ok:#16a34a;--warn:#d97706;--bad:#dc2626;
    }
    *{box-sizing:border-box;font-family:Segoe UI,system-ui,-apple-system,sans-serif}
    body{margin:0;background:radial-gradient(circle at top right,#112142 0%,var(--bg) 52%);color:var(--text);padding:16px}
    .wrap{max-width:1360px;margin:0 auto}
    a{color:#93c5fd;text-decoration:none}
    a:hover{text-decoration:underline}
    .top{display:flex;flex-wrap:wrap;justify-content:space-between;gap:12px;align-items:center;margin-bottom:14px}
    h1{margin:0;font-size:21px;letter-spacing:.4px;display:flex;align-items:center;gap:10px}
    .sub{color:var(--muted);font-size:12px;margin-top:3px}
    .pill{display:inline-flex;align-items:center;gap:6px;padding:4px 10px;border-radius:999px;font-size:11px;font-weight:700;letter-spacing:.4px}
    .p-live{background:#052e16;color:#86efac;border:1px solid #166534}
    .p-off{background:#450a0a;color:#fca5a5;border:1px solid #991b1b}
    .p-sim{background:#172554;color:#93c5fd;border:1px solid #1d4ed8}
    .dot{width:8px;height:8px;border-radius:50%;background:currentColor}
    .pulse{animation:pulse 1.4s infinite}
    @keyframes pulse{0%,100%{opacity:1;transform:scale(1)}50%{opacity:.45;transform:scale(1.25)}}

    .friday-bar{
      background:linear-gradient(135deg,#0f1f40,#10192d);border:1px solid #2b4a87;
      border-radius:12px;padding:12px 14px;margin-bottom:14px;
      display:flex;flex-direction:column;gap:10px;
    }
    .friday-top{display:flex;flex-wrap:wrap;align-items:center;gap:10px}
    .orb{
      width:34px;height:34px;border-radius:50%;
      background:radial-gradient(circle at 30% 30%,#67e8f9,#2563eb 65%,#0f172a);
      box-shadow:0 0 12px rgba(34,211,238,.35);flex-shrink:0;
    }
    .orb.speaking{animation:orbGlow .8s infinite alternate}
    @keyframes orbGlow{from{box-shadow:0 0 10px rgba(34,211,238,.4);transform:scale(1)}to{box-shadow:0 0 24px rgba(34,211,238,.95);transform:scale(1.08)}}
    .friday-text{flex:1;min-width:220px}
    .friday-label{font-size:11px;color:var(--cyan);font-weight:700;letter-spacing:.7px;text-transform:uppercase}
    .friday-msg{font-size:14px;color:var(--text);margin-top:2px}
    .friday-controls{display:flex;flex-wrap:wrap;gap:6px;align-items:center}
    .cmd-row{display:flex;gap:8px;flex-wrap:wrap;align-items:center}
    .cmd-row input[type=text]{
      flex:1;min-width:220px;background:#070c1a;color:var(--text);
      border:1px solid var(--line);border-radius:8px;padding:8px 11px;font-size:13px;
    }
    select{
      background:#070c1a;color:var(--text);border:1px solid var(--line);
      border-radius:8px;padding:7px 9px;font-size:12px;
    }

    button{
      background:var(--panel2);color:var(--text);border:1px solid var(--line);
      padding:7px 11px;border-radius:8px;cursor:pointer;font-weight:600;font-size:12px;
      transition:border-color .15s,background .15s;
    }
    button:hover{border-color:#60a5fa;background:#162442}
    button:disabled{opacity:.55;cursor:wait}
    button.pri{background:#1d4ed8;border-color:#2563eb}
    button.ok{border-color:#166534;color:#bbf7d0}
    button.warn{border-color:#b45309;color:#fde68a}
    button.bad{border-color:#991b1b;color:#fecaca}
    button.cyan{border-color:#0e7490;color:#67e8f9}
    button.active{background:#0e7490;border-color:#22d3ee;color:#ecfeff}

    .toolbar{
      display:flex;flex-wrap:wrap;justify-content:space-between;align-items:center;
      gap:10px;background:var(--panel);border:1px solid var(--line);border-radius:10px;
      padding:10px 12px;margin-bottom:14px;
    }
    .group{display:flex;flex-wrap:wrap;gap:6px;align-items:center}

    .cloud-grid{display:grid;grid-template-columns:repeat(3,minmax(260px,1fr));gap:12px;margin-bottom:14px}
    .card{background:var(--panel);border:1px solid var(--line);border-radius:11px;padding:13px}
    .cloud-card{cursor:pointer;transition:border-color .15s,box-shadow .15s}
    .cloud-card.selected{border-color:var(--cyan);box-shadow:0 0 0 1px rgba(34,211,238,.25)}
    .card-hd{display:flex;justify-content:space-between;align-items:flex-start;gap:8px;margin-bottom:8px}
    .k{font-size:11px;color:var(--muted);text-transform:uppercase;letter-spacing:.6px;font-weight:700}
    .title-md{font-size:15px;font-weight:700;margin-top:2px}
    .metrics{display:grid;grid-template-columns:repeat(4,1fr);gap:6px;margin:8px 0}
    .mbox{background:var(--panel2);border:1px solid #1b2844;border-radius:7px;padding:6px;text-align:center}
    .mval{font-size:14px;font-weight:700}
    .mlbl{font-size:10px;color:var(--muted);text-transform:uppercase}
    .hbar{height:6px;background:#0a1222;border-radius:999px;overflow:hidden;margin:6px 0 8px}
    .hfill{height:100%;border-radius:999px;transition:width .3s}
    .cloud-actions{display:flex;flex-wrap:wrap;gap:5px;margin-top:8px}

    .badge{display:inline-block;padding:2px 8px;border-radius:999px;font-size:11px;font-weight:700}
    .b-ok{background:#052e16;color:#86efac}
    .b-warn{background:#451a03;color:#fcd34d}
    .b-bad{background:#450a0a;color:#fca5a5}
    .b-info{background:#172554;color:#93c5fd}

    .two{display:grid;grid-template-columns:1.2fr 1fr;gap:12px;margin-bottom:14px}
    .three{display:grid;grid-template-columns:1fr 1fr;gap:12px;margin-bottom:14px}
    .chart-grid{display:grid;grid-template-columns:repeat(3,1fr);gap:8px;margin-top:8px}
    .chart-box{background:var(--panel2);border:1px solid #1b2844;border-radius:8px;padding:8px}
    svg.spark{width:100%;height:68px;display:block;margin-top:4px}

    .list{display:flex;flex-direction:column;gap:7px;max-height:260px;overflow:auto}
    .item{background:var(--panel2);border:1px solid #1b2844;border-radius:8px;padding:8px 10px;font-size:12px}
    .item-hd{display:flex;justify-content:space-between;align-items:center;gap:6px;margin-bottom:4px}
    .muted{color:var(--muted);font-size:11px}

    table{width:100%;border-collapse:collapse;font-size:12px}
    th,td{padding:7px 8px;border-bottom:1px solid #1b2844;text-align:left;vertical-align:top}
    th{color:var(--muted);font-weight:600;position:sticky;top:0;background:var(--panel)}
    .tbl-wrap{max-height:270px;overflow:auto}
    pre{
      margin:0;background:#070c1a;border:1px solid #1b2844;border-radius:8px;
      padding:10px;font-size:11px;overflow:auto;max-height:270px;white-space:pre-wrap;
    }
    .err{color:#fca5a5;font-size:12px;min-height:16px;margin-bottom:6px}
    @media(max-width:1020px){
      .cloud-grid,.two,.three,.chart-grid{grid-template-columns:1fr}
    }
  </style>
</head>
<body>
<div class="wrap">
  <div class="top">
    <div>
      <h1>
        ZYNORA · INFRA-01 · FRIDAY
        <span class="pill p-sim">SIMULATION-SAFE</span>
        <span class="pill p-off" id="sse_pill"><span class="dot"></span><span id="sse_label">CONNECTING</span></span>
      </h1>
      <div class="sub">Multi-Cloud Autonomous Self-Healing · On-Prem + AWS + Azure · Past-Incident Learning AI · Predictive Alerts</div>
    </div>
    <div class="sub">
      <a href="/health">/health</a> ·
      <a href="/clouds">/clouds</a> ·
      <a href="/alerts">/alerts</a> ·
      <a href="/ai/memory">/ai/memory</a> ·
      <a href="/incidents">/incidents</a> ·
      <a href="/docs">/docs</a>
    </div>
  </div>

  <!-- FRIDAY TALKING AI -->
  <div class="friday-bar">
    <div class="friday-top">
      <div class="orb" id="friday_orb"></div>
      <div class="friday-text">
        <div class="friday-label">FRIDAY Talking AI · Live Updates &amp; Change Narrator</div>
        <div class="friday-msg" id="briefing">FRIDAY: Initializing multi-cloud monitor...</div>
      </div>
      <div class="friday-controls">
        <button id="voice_btn" class="cyan" onclick="toggleVoice()">🔊 Voice: ON</button>
        <button id="mic_btn" onclick="startVoiceInput()">🎙️ Talk</button>
        <select id="voice_rate" title="Speech speed">
          <option value="0.9">0.9x</option>
          <option value="1.0" selected>1.0x</option>
          <option value="1.15">1.15x</option>
          <option value="1.3">1.3x</option>
        </select>
        <button onclick="speakCurrent()">Replay</button>
      </div>
    </div>
    <form class="cmd-row" onsubmit="sendCommand(event)">
      <input id="cmd_input" type="text" placeholder="Ask FRIDAY (e.g. 'status', 'predict risks', 'aws ecs crash', 'azure sql deadlock', 'learned history', 'auto heal off')" />
      <select id="brain_sel" title="AI Brain Provider">
        <option value="auto" selected>Brain: Auto</option>
        <option value="local">Local Learning AI</option>
        <option value="claude">Claude (if key set)</option>
        <option value="gpt">GPT (if key set)</option>
      </select>
      <label style="display:flex;align-items:center;gap:5px;font-size:12px;color:var(--muted)">
        <input id="cmd_approve" type="checkbox" /> Approve high-risk
      </label>
      <button type="submit" class="pri">Send</button>
    </form>
  </div>

  <!-- SELF-AUTO RECOVERY & QUICK CONTROLS -->
  <div class="toolbar">
    <div class="group">
      <span class="k">Self Auto-Recovery:</span>
      <button id="auto_heal_btn" class="ok" onclick="toggleAutoHeal()">Auto-Heal: ON</button>
      <select id="interval_sel" onchange="changeInterval()">
        <option value="2">Every 2s</option>
        <option value="4" selected>Every 4s</option>
        <option value="8">Every 8s</option>
        <option value="15">Every 15s</option>
      </select>
      <button onclick="runAction('/monitor/tick', 'POST', {})">Run Tick</button>
      <span class="sub" id="monitor_meta">Ticks: 0 · Auto-heals: 0</span>
    </div>
    <div class="group">
      <button onclick="checkoutProbe()">Checkout Probe</button>
      <button class="warn" onclick="runAction('/agent/partial-recover', 'POST', {})">On-Prem Partial</button>
      <button onclick="refreshAll()">Refresh</button>
    </div>
  </div>

  <div class="err" id="error_box"></div>

  <!-- MULTI-CLOUD CARDS (ON-PREM, AWS, AZURE) -->
  <div class="cloud-grid" id="cloud_grid"></div>

  <!-- REAL-TIME MONITORING + PREDICTIVE ALERTS -->
  <div class="two">
    <div class="card">
      <div class="card-hd">
        <div>
          <div class="k">Real-Time Telemetry Trends</div>
          <div class="title-md">Target: <span id="chart_target_label">ON-PREM</span></div>
        </div>
        <div class="group">
          <button onclick="selectTarget('on-prem')" id="tab_onprem">On-Prem</button>
          <button onclick="selectTarget('aws')" id="tab_aws">AWS</button>
          <button onclick="selectTarget('azure')" id="tab_azure">Azure</button>
        </div>
      </div>
      <div class="chart-grid">
        <div class="chart-box">
          <div class="k">Latency (ms)</div>
          <div class="mval" id="cur_lat">-</div>
          <svg class="spark" id="svg_lat" viewBox="0 0 220 68" preserveAspectRatio="none"></svg>
        </div>
        <div class="chart-box">
          <div class="k">Queue Depth</div>
          <div class="mval" id="cur_q">-</div>
          <svg class="spark" id="svg_q" viewBox="0 0 220 68" preserveAspectRatio="none"></svg>
        </div>
        <div class="chart-box">
          <div class="k">Error Rate (%)</div>
          <div class="mval" id="cur_err">-</div>
          <svg class="spark" id="svg_err" viewBox="0 0 220 68" preserveAspectRatio="none"></svg>
        </div>
      </div>
      <div style="margin-top:10px;display:flex;flex-wrap:wrap;gap:6px;align-items:center" id="checks_bar"></div>
    </div>

    <div class="card">
      <div class="card-hd">
        <div>
          <div class="k">Predictive Alerts &amp; Risk Forecast</div>
          <div class="title-md">Proactive Warnings (<span id="alert_count">0</span> active)</div>
        </div>
        <button onclick="runAction('/ai/predict', 'GET', null)">Recalculate</button>
      </div>
      <div class="list" id="alerts_list"></div>
    </div>
  </div>

  <!-- LEARNING AI MEMORY + FRIDAY CHANGE FEED -->
  <div class="three">
    <div class="card">
      <div class="card-hd">
        <div>
          <div class="k">Past-Incident Learning AI</div>
          <div class="title-md">Learned Playbook Memory (<span id="mem_count">0</span>)</div>
        </div>
      </div>
      <div class="tbl-wrap">
        <table>
          <thead><tr><th>Target</th><th>Fault</th><th>Best Action</th><th>Seen</th><th>Success</th><th>Conf</th></tr></thead>
          <tbody id="mem_rows"></tbody>
        </table>
      </div>
    </div>

    <div class="card">
      <div class="card-hd">
        <div>
          <div class="k">FRIDAY Change &amp; Update Feed</div>
          <div class="title-md">Live Before → After Diffs</div>
        </div>
      </div>
      <div class="list" id="changes_list"></div>
    </div>
  </div>

  <!-- AUDIT TRAIL + RAW JSON -->
  <div class="three">
    <div class="card">
      <div class="card-hd">
        <div>
          <div class="k">Incident Audit Trail</div>
          <div class="title-md">Multi-Cloud History</div>
        </div>
      </div>
      <div class="tbl-wrap">
        <table>
          <thead><tr><th>ID</th><th>Target</th><th>Fault</th><th>State</th><th>Result</th><th>Action</th></tr></thead>
          <tbody id="audit_rows"></tbody>
        </table>
      </div>
    </div>
    <div class="card">
      <div class="card-hd">
        <div>
          <div class="k">Latest API Response</div>
          <div class="title-md">Diagnostic Payload</div>
        </div>
      </div>
      <pre id="raw_json">Loading...</pre>
    </div>
  </div>
</div>

<script>
const STATE_UI = {
  selectedTarget: 'on-prem',
  voiceEnabled: true,
  lastSpoken: '',
  lastChangeId: 0,
  autoHealEnabled: true,
  sse: null,
  clouds: {},
  predictions: [],
  initialized: false,
};

function esc(v) {
  return String(v ?? '').replace(/[&<>"']/g, ch => ({
    '&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'
  }[ch]));
}

function badgeClass(val) {
  const s = String(val || '').toUpperCase();
  if (s === 'HEALTHY' || s === 'RESOLVED' || s === 'NOMINAL' || s === 'PASS' || s === 'INFO') return 'badge b-ok';
  if (s.includes('PENDING') || s.includes('PARTIAL') || s === 'WARNING' || s === 'DEGRADED') return 'badge b-warn';
  if (s.includes('FAIL') || s.includes('CRITICAL') || s.includes('ESCALAT') || s.includes('LOCK')) return 'badge b-bad';
  return 'badge b-info';
}

function healthColor(score) {
  if (score >= 85) return '#16a34a';
  if (score >= 60) return '#d97706';
  return '#dc2626';
}

function setError(msg) {
  document.getElementById('error_box').textContent = msg || '';
}

function setBriefing(text, shouldSpeak = true) {
  if (!text) return;
  document.getElementById('briefing').textContent = text;
  if (shouldSpeak && text !== STATE_UI.lastSpoken) {
    STATE_UI.lastSpoken = text;
    speakText(text);
  }
}

function speakText(text) {
  if (!STATE_UI.voiceEnabled || !('speechSynthesis' in window) || !text) return;
  try {
    window.speechSynthesis.cancel();
    const u = new SpeechSynthesisUtterance(text);
    u.rate = parseFloat(document.getElementById('voice_rate').value || '1.0');
    const orb = document.getElementById('friday_orb');
    u.onstart = () => orb.classList.add('speaking');
    u.onend = () => orb.classList.remove('speaking');
    u.onerror = () => orb.classList.remove('speaking');
    window.speechSynthesis.speak(u);
  } catch (_) {}
}

function speakCurrent() {
  const txt = document.getElementById('briefing').textContent;
  STATE_UI.voiceEnabled = true;
  document.getElementById('voice_btn').textContent = '🔊 Voice: ON';
  speakText(txt);
}

function toggleVoice() {
  STATE_UI.voiceEnabled = !STATE_UI.voiceEnabled;
  const btn = document.getElementById('voice_btn');
  btn.textContent = STATE_UI.voiceEnabled ? '🔊 Voice: ON' : '🔇 Voice: OFF';
  btn.classList.toggle('active', !STATE_UI.voiceEnabled);
  if (!STATE_UI.voiceEnabled && 'speechSynthesis' in window) {
    window.speechSynthesis.cancel();
    document.getElementById('friday_orb').classList.remove('speaking');
  }
}

function startVoiceInput() {
  const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!SR) {
    setError('Voice recognition is not supported in this browser (try Chrome/Edge).');
    return;
  }
  const btn = document.getElementById('mic_btn');
  const rec = new SR();
  rec.lang = 'en-IN';
  rec.interimResults = false;
  rec.maxAlternatives = 1;
  btn.textContent = '🎙️ Listening...';
  btn.classList.add('active');
  rec.onresult = (ev) => {
    const transcript = ev.results?.[0]?.[0]?.transcript || '';
    if (transcript) {
      document.getElementById('cmd_input').value = transcript;
      sendCommand(null, transcript);
    }
  };
  rec.onerror = (ev) => setError(`Voice input error: ${ev.error}`);
  rec.onend = () => {
    btn.textContent = '🎙️ Talk';
    btn.classList.remove('active');
  };
  rec.start();
}

function selectTarget(target) {
  STATE_UI.selectedTarget = target;
  document.getElementById('chart_target_label').textContent = target.toUpperCase();
  ['on-prem', 'aws', 'azure'].forEach(t => {
    const el = document.getElementById(t === 'on-prem' ? 'tab_onprem' : `tab_${t}`);
    if (el) el.classList.toggle('active', t === target);
  });
  renderClouds(STATE_UI.clouds, STATE_UI.predictions);
  loadTelemetry();
}

function renderSparkline(svgId, values, color, minFloor = 0) {
  const svg = document.getElementById(svgId);
  if (!svg) return;
  if (!values || values.length === 0) {
    svg.innerHTML = `<text x="6" y="38" fill="#64748b" font-size="11">Collecting samples...</text>`;
    return;
  }
  const w = 220, h = 68, pad = 6;
  const minV = Math.min(minFloor, ...values);
  const maxV = Math.max(minV + 1, ...values);
  const pts = values.map((v, i) => {
    const x = values.length === 1 ? w / 2 : pad + (i / (values.length - 1)) * (w - pad * 2);
    const y = h - pad - ((v - minV) / (maxV - minV)) * (h - pad * 2);
    return `${x.toFixed(1)},${y.toFixed(1)}`;
  });
  const area = `${pad},${h - pad} ${pts.join(' ')} ${w - pad},${h - pad}`;
  svg.innerHTML = `
    <polygon points="${area}" fill="${color}" fill-opacity="0.16"></polygon>
    <polyline points="${pts.join(' ')}" fill="none" stroke="${color}" stroke-width="2" stroke-linejoin="round" stroke-linecap="round"></polyline>
  `;
}

async function loadTelemetry() {
  try {
    const res = await fetch(`/telemetry?target=${encodeURIComponent(STATE_UI.selectedTarget)}&limit=28`);
    if (!res.ok) return;
    const data = await res.json();
    const list = data.samples?.[STATE_UI.selectedTarget] || [];
    const lat = list.map(s => s.latency_ms);
    const q = list.map(s => s.queue_depth);
    const err = list.map(s => s.error_rate);
    const last = list[list.length - 1];
    document.getElementById('cur_lat').textContent = last ? `${last.latency_ms} ms` : '-';
    document.getElementById('cur_q').textContent = last ? `${last.queue_depth}` : '-';
    document.getElementById('cur_err').textContent = last ? `${last.error_rate}%` : '-';
    renderSparkline('svg_lat', lat, '#22d3ee', 0);
    renderSparkline('svg_q', q, '#f59e0b', 0);
    renderSparkline('svg_err', err, '#f43f5e', 0);
  } catch (_) {}
}

function renderClouds(clouds, predictions = []) {
  const grid = document.getElementById('cloud_grid');
  const predMap = {};
  (predictions || []).forEach(p => { predMap[p.target] = p; });
  const order = ['on-prem', 'aws', 'azure'];

  grid.innerHTML = order.filter(k => clouds[k]).map(k => {
    const c = clouds[k];
    const p = predMap[k];
    const isSel = STATE_UI.selectedTarget === k;
    const faultBtns = (c.available_faults || []).map(f =>
      `<button class="bad" onclick="event.stopPropagation(); injectCloudFault('${esc(k)}', '${esc(f.mode)}')">${esc(f.label)}</button>`
    ).join('');
    const pendingVal = k === 'on-prem' ? (c.pending_orders ?? 0) + (c.delayed_burst ?? 0) : (c.pending_messages ?? 0);
    const modeTag = c.mode_label === 'configured' ? 'b-ok' : 'b-info';
    return `
      <div class="card cloud-card ${isSel ? 'selected' : ''}" onclick="selectTarget('${esc(k)}')">
        <div class="card-hd">
          <div>
            <div class="k">${esc(k.toUpperCase())} · ${esc(c.region)}</div>
            <div class="title-md">${esc(c.display_name)}</div>
          </div>
          <div style="display:flex;flex-direction:column;align-items:flex-end;gap:4px">
            <span class="${badgeClass(c.status)}">${esc(c.status)}</span>
            <span class="badge ${modeTag}">${esc(c.mode_label)}</span>
          </div>
        </div>
        <div class="muted">Fault: <strong style="color:var(--text)">${esc(c.fault_mode)}</strong> · Risk: <strong>${esc(p ? p.risk_score : '-')}/100</strong></div>
        <div class="hbar"><div class="hfill" style="width:${esc(c.health_score)}%;background:${healthColor(c.health_score)}"></div></div>
        <div class="metrics">
          <div class="mbox"><div class="mval">${esc(c.health_score)}</div><div class="mlbl">Health</div></div>
          <div class="mbox"><div class="mval">${esc(c.latency_ms)}ms</div><div class="mlbl">Latency</div></div>
          <div class="mbox"><div class="mval">${esc(c.error_rate)}%</div><div class="mlbl">Errors</div></div>
          <div class="mbox"><div class="mval">${esc(pendingVal)}</div><div class="mlbl">Queue</div></div>
        </div>
        <div class="muted">CPU ${esc(c.cpu_pct)}% · RAM ${esc(c.memory_pct)}% · ${esc((c.services || []).slice(0, 3).join(', '))}</div>
        <div class="cloud-actions">
          ${faultBtns}
          <button class="pri" onclick="event.stopPropagation(); healCloud('${esc(k)}', false)">Heal</button>
          <button class="ok" onclick="event.stopPropagation(); healCloud('${esc(k)}', true)">Approve</button>
          <button onclick="event.stopPropagation(); injectCloudFault('${esc(k)}', 'none')">Reset</button>
        </div>
      </div>
    `;
  }).join('');
}

function renderAlerts(alerts, predictions) {
  document.getElementById('alert_count').textContent = String((alerts || []).length);
  const el = document.getElementById('alerts_list');
  const rows = (alerts || []).length ? alerts : (predictions || []).filter(p => p.severity !== 'INFO');
  if (!rows.length) {
    el.innerHTML = `<div class="item"><span class="badge b-ok">ALL CLEAR</span> <span class="muted">No predictive outage risks detected across On-Prem, AWS, or Azure.</span></div>`;
    return;
  }
  el.innerHTML = rows.map(a => `
    <div class="item">
      <div class="item-hd">
        <div>
          <span class="${badgeClass(a.severity)}">${esc(a.severity)}</span>
          <strong>${esc(String(a.target || '').toUpperCase())}</strong> · ${esc(a.predicted_fault)}
        </div>
        <div class="group">
          <span class="muted">Risk ${esc(a.risk_score)} · Conf ${esc(Math.round((a.confidence || 0) * 100))}%</span>
          ${a.id ? `<button onclick="ackAlert('${esc(a.id)}')">Ack</button>` : ''}
          <button class="pri" onclick="healCloud('${esc(a.target)}', false)">Fix</button>
        </div>
      </div>
      <div>${esc(a.message)}</div>
      <div class="muted">Recommended: <code>${esc(a.recommended_action)}</code>${a.eta_minutes !== null && a.eta_minutes !== undefined ? ` · ETA: ${esc(a.eta_minutes)}m` : ''}${a.past_incident_ref ? ` · Past ref: ${esc(a.past_incident_ref)}` : ''}</div>
    </div>
  `).join('');
}

function renderMemory(memory) {
  document.getElementById('mem_count').textContent = String((memory || []).length);
  const tbody = document.getElementById('mem_rows');
  if (!memory || !memory.length) {
    tbody.innerHTML = `<tr><td colspan="6" class="muted">No learned patterns yet.</td></tr>`;
    return;
  }
  tbody.innerHTML = memory.map(m => `
    <tr>
      <td>${esc(m.target)}</td>
      <td>${esc(m.fault_mode)}</td>
      <td><code>${esc(m.action)}</code></td>
      <td>${esc(m.seen_count)}</td>
      <td>${esc(m.success_rate_pct)}%</td>
      <td><span class="badge ${m.learned_confidence >= 0.8 ? 'b-ok' : 'b-warn'}">${esc(Math.round(m.learned_confidence * 100))}%</span></td>
    </tr>
  `).join('');
}

function renderChanges(changes) {
  const el = document.getElementById('changes_list');
  if (!changes || !changes.length) {
    el.innerHTML = `<div class="item muted">No state changes recorded yet.</div>`;
    return;
  }
  el.innerHTML = changes.map(c => {
    const diffEntries = Object.entries(c.diff || {}).map(([k, v]) => {
      if (v && typeof v === 'object' && 'from' in v && 'to' in v) {
        return `${esc(k)}: ${esc(v.from)} → ${esc(v.to)}`;
      }
      return `${esc(k)}: ${esc(v)}`;
    }).join(' · ');
    return `
      <div class="item">
        <div class="item-hd">
          <div><span class="badge b-info">${esc(c.target)}</span> <strong>${esc(c.summary)}</strong></div>
          <span class="muted">${esc(c.source)} · ${esc((c.ts_iso || '').slice(11, 19))}</span>
        </div>
        ${diffEntries ? `<div class="muted">${diffEntries}</div>` : ''}
      </div>
    `;
  }).join('');
}

function renderChecks(health) {
  const bar = document.getElementById('checks_bar');
  const checks = health?.checks || {};
  const badges = Object.entries(checks).map(([k, ok]) =>
    `<span class="badge ${ok ? 'b-ok' : 'b-bad'}">${ok ? '✓' : '✗'} ${esc(k.replace(/_/g, ' '))}</span>`
  ).join('');
  const extra = (health?.remaining_issues || []).length
    ? `<span class="muted" style="color:#fca5a5">${esc(health.remaining_issues.join(' · '))}</span>`
    : `<span class="badge b-ok">JOURNEY VERIFIED PASS</span>`;
  bar.innerHTML = `<span class="k">On-Prem Checks:</span>${badges}${extra}`;
}

function renderMonitor(mon) {
  if (!mon) return;
  STATE_UI.autoHealEnabled = !!mon.auto_heal_enabled;
  const btn = document.getElementById('auto_heal_btn');
  btn.textContent = mon.auto_heal_enabled ? 'Auto-Heal: ON' : 'Auto-Heal: OFF';
  btn.className = mon.auto_heal_enabled ? 'ok' : 'bad';
  document.getElementById('interval_sel').value = String(Math.round(mon.interval_seconds || 4));
  document.getElementById('monitor_meta').textContent =
    `Ticks: ${mon.tick_count ?? 0} · Auto-heals: ${mon.auto_heals_triggered ?? 0}${mon.webhook_configured ? ' · Webhook ON' : ''}`;
}

function applySnapshot(snap, narrateNew = false) {
  if (!snap) return;
  STATE_UI.clouds = snap.clouds || {};
  STATE_UI.predictions = snap.predictions || [];
  renderClouds(STATE_UI.clouds, STATE_UI.predictions);
  renderAlerts(snap.alerts || [], STATE_UI.predictions);
  renderMemory(snap.memory || []);
  renderChanges(snap.changes || []);
  renderChecks(snap.health);
  renderMonitor(snap.monitor);
  if (narrateNew && snap.changes && snap.changes.length) {
    const newest = snap.changes[0];
    if (STATE_UI.initialized && newest.id > STATE_UI.lastChangeId) {
      STATE_UI.lastChangeId = newest.id;
      setBriefing(newest.spoken_text || newest.summary, true);
    } else if (!STATE_UI.initialized) {
      STATE_UI.lastChangeId = newest.id;
      setBriefing(newest.spoken_text || 'FRIDAY: All monitors online. On-Prem, AWS, and Azure ready.', false);
    }
  } else if (!STATE_UI.initialized) {
    setBriefing('FRIDAY: All monitors online. On-Prem, AWS, and Azure ready.', false);
  }
  STATE_UI.initialized = true;
}

async function loadIncidents() {
  try {
    const res = await fetch('/incidents?limit=20');
    if (!res.ok) return;
    const items = await res.json();
    const tbody = document.getElementById('audit_rows');
    tbody.innerHTML = items.length ? items.map(r => `
      <tr>
        <td>${esc(r.incident_id ?? r.id ?? '-')}</td>
        <td>${esc(r.target ?? 'on-prem')}</td>
        <td>${esc(r.fault_mode ?? '-')}</td>
        <td><span class="${badgeClass(r.lifecycle_state)}">${esc(r.lifecycle_state ?? '-')}</span></td>
        <td><span class="${badgeClass(r.verification_result)}">${esc(r.verification_result ?? '-')}</span></td>
        <td><code>${esc(r.authorized_action ?? r.proposed_action ?? '-')}</code></td>
      </tr>
    `).join('') : `<tr><td colspan="6" class="muted">No incidents yet.</td></tr>`;
  } catch (_) {}
}

async function runAction(url, method = 'POST', body = null) {
  setError('');
  try {
    const opts = { method, headers: {} };
    if (body !== null) {
      opts.headers['Content-Type'] = 'application/json';
      opts.body = JSON.stringify(body);
    }
    const res = await fetch(url, opts);
    const data = await res.json();
    document.getElementById('raw_json').textContent = JSON.stringify(data, null, 2);
    if (!res.ok) {
      setError(`${method} ${url} failed (${res.status}): ${data.detail || 'error'}`);
      return;
    }
    if (data.spoken_text) setBriefing(data.spoken_text, true);
    else if (data.friday_briefing) setBriefing(data.friday_briefing, true);
    await refreshAll(false);
  } catch (e) {
    setError(String(e));
  }
}

function injectCloudFault(provider, mode) {
  return runAction(`/clouds/${encodeURIComponent(provider)}/fault`, 'POST', {
    mode,
    pending_messages: mode === 'none' ? 0 : 12,
  });
}

function healCloud(provider, approve_high_risk) {
  const preferred_brain = document.getElementById('brain_sel').value;
  return runAction(`/clouds/${encodeURIComponent(provider)}/heal`, 'POST', {
    approve_high_risk,
    preferred_brain,
    force_partial_after_fix: false,
  });
}

function toggleAutoHeal() {
  return runAction('/monitor/config', 'POST', { auto_heal_enabled: !STATE_UI.autoHealEnabled });
}

function changeInterval() {
  const interval_seconds = parseFloat(document.getElementById('interval_sel').value || '4');
  return runAction('/monitor/config', 'POST', { interval_seconds });
}

function ackAlert(id) {
  return runAction(`/alerts/${encodeURIComponent(id)}/ack`, 'POST', {});
}

function checkoutProbe() {
  const id = `ORD-${Date.now().toString(36).toUpperCase()}`;
  return runAction('/sim/checkout', 'POST', { order_id: id, idempotency_key: `key-${id}` });
}

function sendCommand(ev, overrideText = null) {
  if (ev) ev.preventDefault();
  const input = document.getElementById('cmd_input');
  const command = (overrideText ?? input.value).trim();
  if (!command) {
    setError('Enter or speak a FRIDAY command first.');
    return;
  }
  const approve_high_risk = document.getElementById('cmd_approve').checked;
  const preferred_brain = document.getElementById('brain_sel').value;
  runAction('/friday/chat', 'POST', { command, approve_high_risk, preferred_brain });
}

async function refreshAll(showRaw = true) {
  try {
    const [cRes, hRes, aRes, mRes, chRes, monRes] = await Promise.all([
      fetch('/clouds'),
      fetch('/health'),
      fetch('/alerts'),
      fetch('/ai/memory'),
      fetch('/changes?limit=20'),
      fetch('/monitor/status'),
    ]);
    const cloudsData = await cRes.json();
    const health = await hRes.json();
    const alerts = await aRes.json();
    const memory = await mRes.json();
    const changes = await chRes.json();
    const monitor = await monRes.json();

    applySnapshot({
      clouds: cloudsData.providers,
      predictions: cloudsData.predictions,
      health,
      alerts,
      memory: memory.patterns,
      changes,
      monitor,
    }, false);
    if (showRaw) {
      document.getElementById('raw_json').textContent = JSON.stringify(health, null, 2);
    }
    await Promise.all([loadIncidents(), loadTelemetry()]);
  } catch (e) {
    setError(String(e));
  }
}

function connectSSE() {
  if (STATE_UI.sse) {
    try { STATE_UI.sse.close(); } catch (_) {}
  }
  const pill = document.getElementById('sse_pill');
  const lbl = document.getElementById('sse_label');
  const es = new EventSource('/events/stream');
  STATE_UI.sse = es;

  es.onopen = () => {
    pill.className = 'pill p-live';
    lbl.textContent = 'LIVE SSE';
  };
  es.addEventListener('snapshot', (ev) => {
    try {
      applySnapshot(JSON.parse(ev.data), false);
      loadTelemetry();
      loadIncidents();
    } catch (_) {}
  });
  es.addEventListener('state', (ev) => {
    try {
      applySnapshot(JSON.parse(ev.data), true);
      loadIncidents();
    } catch (_) {}
  });
  es.addEventListener('change', (ev) => {
    try {
      const ch = JSON.parse(ev.data);
      if (ch.id > STATE_UI.lastChangeId) {
        STATE_UI.lastChangeId = ch.id;
        setBriefing(ch.spoken_text || ch.summary, true);
      }
    } catch (_) {}
  });
  es.addEventListener('tick', (ev) => {
    try {
      const t = JSON.parse(ev.data);
      STATE_UI.clouds = t.clouds || STATE_UI.clouds;
      STATE_UI.predictions = t.predictions || STATE_UI.predictions;
      renderClouds(STATE_UI.clouds, STATE_UI.predictions);
      renderMonitor(t.monitor);
      loadTelemetry();
      if (t.auto_heals && t.auto_heals.length) {
        refreshAll(false);
      }
    } catch (_) {}
  });
  es.onerror = () => {
    pill.className = 'pill p-off';
    lbl.textContent = 'RECONNECTING';
  };
}

selectTarget('on-prem');
refreshAll(true);
connectSSE();
</script>
</body>
</html>"""


@router.get("/", response_class=HTMLResponse)
@router.get("/ui", response_class=HTMLResponse)
@router.get("/ui-dash", response_class=HTMLResponse)
def mission_ui() -> str:
    return DASHBOARD_HTML
