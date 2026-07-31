// dashboard.js - NetGuardian AI Phase 4: dashboard behavior

const token = localStorage.getItem('netguardian_token');
if (!token) {
  window.location.href = 'login.html';
}

// Show the username stored in the JWT payload (decoded client-side, not verified -
// verification always happens server-side on every API call).
try {
  const payload = JSON.parse(atob(token.split('.')[1]));
  document.getElementById('usernameLabel').textContent = payload.username || 'Admin';
} catch (e) { /* ignore decode issues, keep default label */ }

let currentDevices = [];
let currentAlerts = [];
let selectedDeviceId = null;
let trendChart = null;
let ws = null;

// ---------- Fetch wrapper ----------
async function api(path, options = {}) {
  const res = await fetch(`${API_BASE}${path}`, {
    ...options,
    headers: {
      'Content-Type': 'application/json',
      'Authorization': `Bearer ${token}`,
      ...(options.headers || {}),
    },
  });
  if (res.status === 401) {
    localStorage.removeItem('netguardian_token');
    window.location.href = 'login.html';
    return null;
  }
  return res.json();
}

// ---------- Rendering: Summary ----------
function renderSummary(summary) {
  const grid = document.getElementById('summaryGrid');
  const cards = [
    { val: `${summary.health_score}/100`, lbl: 'Health Score', cls: summary.health_score >= 80 ? 'healthy' : summary.health_score >= 50 ? 'warning' : 'critical' },
    { val: summary.overall_status, lbl: 'Overall Status', cls: summary.overall_status.toLowerCase() },
    { val: summary.total_devices, lbl: 'Total Devices', cls: '' },
    { val: summary.healthy, lbl: 'Healthy', cls: 'healthy' },
    { val: summary.warning, lbl: 'Warning', cls: 'warning' },
    { val: summary.critical, lbl: 'Critical', cls: 'critical' },
  ];
  grid.innerHTML = cards.map(c => `
    <div class="stat-card ${c.cls}">
      <div class="val">${c.val}</div>
      <div class="lbl">${c.lbl}</div>
    </div>
  `).join('');
  document.getElementById('summaryUpdated').textContent = `Updated ${new Date().toLocaleTimeString()}`;
}

// ---------- Rendering: Device table ----------
function renderTable(devices, searchText = '', filterType = 'All') {
  const body = document.getElementById('deviceTableBody');

  let filtered = devices.filter(d =>
    d.name.toLowerCase().includes(searchText.toLowerCase()) ||
    d.type.toLowerCase().includes(searchText.toLowerCase())
  );

  if (filterType === 'Critical') {
    filtered = filtered.filter(d => d.status === 'Critical');
  } else if (filterType !== 'All') {
    filtered = filtered.filter(d => d.type === filterType);
  }

  if (filtered.length === 0) {
    body.innerHTML = `<tr><td colspan="7" class="empty-state">No devices match the current search/filter</td></tr>`;
    return;
  }

  body.innerHTML = filtered.map(d => `
    <tr data-id="${d.id}">
      <td>${d.name}</td>
      <td>${d.type}</td>
      <td>${d.cpu != null ? d.cpu.toFixed(1) + '%' : '—'}</td>
      <td>${d.memory != null ? d.memory.toFixed(1) + '%' : '—'}</td>
      <td>${d.latency != null ? d.latency.toFixed(1) + ' ms' : '—'}</td>
      <td>${d.packet_loss != null ? d.packet_loss.toFixed(1) + '%' : '—'}</td>
      <td><span class="status-badge ${d.status || 'Offline'}"><span class="status-dot ${d.status || 'Offline'}"></span>${d.status || 'Offline'}</span></td>
    </tr>
  `).join('');

  body.querySelectorAll('tr[data-id]').forEach(row => {
    row.addEventListener('click', () => openDeviceModal(parseInt(row.dataset.id)));
  });
}

// ---------- Rendering: Topology ----------
function renderTopology(devices) {
  const svg = document.getElementById('topologySvg');
  if (devices.length === 0) { svg.innerHTML = ''; return; }

  // Simple layered layout: routers/servers on top row (hubs), everything else below,
  // each connected to the first hub. Works for any device count/type mix.
  const hubs = devices.filter(d => d.type === 'Router' || d.type === 'Server');
  const leaves = devices.filter(d => !(d.type === 'Router' || d.type === 'Server'));
  const hub = hubs[0] || devices[0];
  const others = devices.filter(d => d.id !== hub.id);

  const width = 700, hubY = 60, leafY = 190;
  const hubX = width / 2;
  const spacing = width / (others.length + 1);

  let svgContent = '';

  // links (drawn first so nodes sit on top)
  others.forEach((d, i) => {
    const x = spacing * (i + 1);
    const pulseClass = d.status === 'Critical' ? '' : 'pulse';
    svgContent += `<line x1="${hubX}" y1="${hubY}" x2="${x}" y2="${leafY}" class="topo-link ${pulseClass}"/>`;
  });

  // hub node
  svgContent += nodeSvg(hub, hubX, hubY);

  // leaf nodes
  others.forEach((d, i) => {
    const x = spacing * (i + 1);
    svgContent += nodeSvg(d, x, leafY);
  });

  svg.innerHTML = svgContent;

  svg.querySelectorAll('[data-node-id]').forEach(el => {
    el.style.cursor = 'pointer';
    el.addEventListener('click', () => openDeviceModal(parseInt(el.dataset.nodeId)));
  });
}

function statusColor(status) {
  return { Healthy: 'var(--healthy)', Warning: 'var(--warning)', Critical: 'var(--critical)' }[status] || 'var(--offline)';
}

function nodeSvg(d, x, y) {
  const color = statusColor(d.status);
  return `
    <g data-node-id="${d.id}">
      <circle cx="${x}" cy="${y}" r="22" fill="#0D1420" stroke="${color}" stroke-width="2.5"/>
      <text x="${x}" y="${y + 5}" text-anchor="middle" class="topo-node-label" font-size="16">${iconFor(d.type)}</text>
      <text x="${x}" y="${y + 40}" text-anchor="middle" class="topo-node-label">${d.name}</text>
    </g>
  `;
}

function iconFor(type) {
  return { Router: '📡', Switch: '🔀', AccessPoint: '📶', Server: '🖥' }[type] || '🖧';
}

// ---------- Rendering: Alerts ----------
function renderAlerts(alerts) {
  const list = document.getElementById('alertsList');
  if (!alerts || alerts.length === 0) {
    list.innerHTML = '<div class="empty-state">No alerts yet</div>';
    updateNotifBadge(0);
    return;
  }
  list.innerHTML = alerts.map(a => `
    <div class="alert-item">
      <span class="status-dot ${a.severity === 'critical' ? 'Critical' : a.severity === 'warning' ? 'Warning' : 'Healthy'} dot"></span>
      <div>
        <div class="msg">${a.message}</div>
        <div class="time">${new Date(a.created_at).toLocaleTimeString()}</div>
      </div>
    </div>
  `).join('');
  updateNotifBadge(alerts.filter(a => a.severity !== 'info').length);
}

function updateNotifBadge(count) {
  const badge = document.getElementById('notifBadge');
  if (count > 0) {
    badge.style.display = 'flex';
    badge.textContent = count > 9 ? '9+' : count;
  } else {
    badge.style.display = 'none';
  }
}

// ---------- Rendering: Availability ----------
function renderAvailability(devices) {
  const online = devices.filter(d => d.status !== 'Offline').length;
  const offline = devices.filter(d => d.status === 'Offline');
  const box = document.getElementById('availabilityBox');
  box.innerHTML = `
    <div class="modal-grid" style="margin-bottom:${offline.length ? '10px' : '0'}">
      <div><div class="mi-lbl">Online</div><div class="mi-val" style="color:var(--healthy)">${online}</div></div>
      <div><div class="mi-lbl">Offline</div><div class="mi-val" style="color:${offline.length ? 'var(--critical)' : 'var(--text)'}">${offline.length}</div></div>
    </div>
    ${offline.length ? `<div style="font-size:12px;color:var(--text-dim)">Recently disconnected: ${offline.map(d => d.name).join(', ')}</div>` : ''}
  `;
}

// ---------- Rendering: AI Predictions ----------
function renderPredictions(predictions) {
  const box = document.getElementById('predictionBox');
  if (!predictions || predictions.length === 0) {
    box.innerHTML = '<div class="empty-state">No prediction data</div>';
    return;
  }
  // Show highest-risk devices first
  const sorted = [...predictions].sort((a, b) => b.failure_probability - a.failure_probability);
  box.innerHTML = sorted.map(p => {
    const color = p.failure_probability >= 70 ? 'var(--critical)' : p.failure_probability >= 35 ? 'var(--warning)' : 'var(--healthy)';
    return `
      <div class="predict-item">
        <div class="pi-top">
          <span class="pi-name">${p.device_name}</span>
          <span class="pi-prob" style="color:${color}">${p.failure_probability}%</span>
        </div>
        <div class="pi-bar-track"><div class="pi-bar-fill" style="width:${p.failure_probability}%; background:${color}"></div></div>
        <div class="pi-eta">${p.estimated_minutes_to_failure != null ? `Est. failure in ~${p.estimated_minutes_to_failure} min (trend: ${p.trend})` : `Trend: ${p.trend}`}</div>
      </div>
    `;
  }).join('');
}

// ---------- Rendering: Root Cause Analysis + Recommended Actions ----------
function renderRootCause(predictions) {
  const list = document.getElementById('rcaList');
  const withIssues = predictions.filter(p => p.root_causes && p.root_causes.length > 0);
  if (withIssues.length === 0) {
    list.innerHTML = '<div class="empty-state">All devices operating normally</div>';
    return;
  }
  list.innerHTML = withIssues.map(p => `
    <div class="rca-card">
      <div class="rca-device">🖧 ${p.device_name}</div>
      <div class="rca-section">Possible Causes</div>
      <div class="rca-tags">${p.root_causes.map(c => `<span class="rca-tag">${c}</span>`).join('')}</div>
      <div class="rca-section">Recommended Actions</div>
      <ul class="rca-actions">${p.recommended_actions.map(a => `<li>${a}</li>`).join('')}</ul>
    </div>
  `).join('');
}

// ---------- Rendering: Performance Metrics ----------
function renderPerformance(perf) {
  const grid = document.getElementById('perfGrid');
  if (!perf) { grid.innerHTML = '<div class="empty-state">No data</div>'; return; }
  const items = [
    { lbl: 'Avg CPU', val: perf.avg_cpu != null ? perf.avg_cpu + '%' : '—' },
    { lbl: 'Avg Memory', val: perf.avg_memory != null ? perf.avg_memory + '%' : '—' },
    { lbl: 'Avg Latency', val: perf.avg_latency != null ? perf.avg_latency + ' ms' : '—' },
    { lbl: 'Avg Packet Loss', val: perf.avg_packet_loss != null ? perf.avg_packet_loss + '%' : '—' },
  ];
  grid.innerHTML = items.map(i => `
    <div><div class="mi-lbl">${i.lbl}</div><div class="mi-val">${i.val}</div></div>
  `).join('');
}

// ---------- Rendering: Health History ----------
let healthChart = null;
function renderHealthHistory(history) {
  if (!history || history.length === 0) return;
  const ctx = document.getElementById('healthHistoryChart');
  const labels = history.map(h => new Date(h.recorded_at).toLocaleTimeString());
  const scores = history.map(h => h.health_score);

  if (healthChart) healthChart.destroy();
  healthChart = new Chart(ctx, {
    type: 'line',
    data: { labels, datasets: [{ label: 'Health Score', data: scores, borderColor: '#22D3EE', backgroundColor: 'rgba(34,211,238,0.08)', fill: true, tension: 0.3, pointRadius: 0 }] },
    options: {
      responsive: true, maintainAspectRatio: false,
      plugins: { legend: { display: false } },
      scales: {
        x: { ticks: { color: '#8B95A7', font: { size: 9 }, maxTicksLimit: 6 }, grid: { color: '#1F2937' } },
        y: { min: 0, max: 100, ticks: { color: '#8B95A7' }, grid: { color: '#1F2937' } },
      },
    },
  });
}

// ---------- Device modal ----------
async function openDeviceModal(id) {
  const device = currentDevices.find(d => d.id === id);
  if (!device) return;
  selectedDeviceId = id;

  document.getElementById('modalDeviceName').textContent = `${device.name} — ${device.type}`;
  document.getElementById('modalGrid').innerHTML = `
    <div><div class="mi-lbl">IP / Target</div><div class="mi-val">${device.target}</div></div>
    <div><div class="mi-lbl">Status</div><div class="mi-val" style="color:${statusColor(device.status)}">${device.status || 'Offline'}</div></div>
    <div><div class="mi-lbl">CPU</div><div class="mi-val">${device.cpu != null ? device.cpu.toFixed(1) + '%' : '—'}</div></div>
    <div><div class="mi-lbl">Memory</div><div class="mi-val">${device.memory != null ? device.memory.toFixed(1) + '%' : '—'}</div></div>
    <div><div class="mi-lbl">Latency</div><div class="mi-val">${device.latency != null ? device.latency.toFixed(1) + ' ms' : '—'}</div></div>
    <div><div class="mi-lbl">Packet Loss</div><div class="mi-val">${device.packet_loss != null ? device.packet_loss.toFixed(1) + '%' : '—'}</div></div>
  `;
  document.getElementById('modalOverlay').classList.add('open');

  // sync the chart dropdown to this device and load its trend
  document.getElementById('chartDeviceSelect').value = id;
  loadTrend(id);
}

document.getElementById('modalClose').addEventListener('click', () => {
  document.getElementById('modalOverlay').classList.remove('open');
});
document.getElementById('modalOverlay').addEventListener('click', (e) => {
  if (e.target.id === 'modalOverlay') e.target.classList.remove('open');
});

// ---------- Trend chart ----------
async function loadTrend(deviceId) {
  const history = await api(`/api/devices/${deviceId}/history?limit=30`);
  if (!history) return;

  const labels = history.map(h => new Date(h.recorded_at).toLocaleTimeString());
  const cpuData = history.map(h => h.cpu);
  const latencyData = history.map(h => h.latency);

  const ctx = document.getElementById('trendChart');
  if (trendChart) trendChart.destroy();
  trendChart = new Chart(ctx, {
    type: 'line',
    data: {
      labels,
      datasets: [
        { label: 'CPU %', data: cpuData, borderColor: '#22D3EE', tension: 0.3, spanGaps: true, pointRadius: 0 },
        { label: 'Latency (ms)', data: latencyData, borderColor: '#F59E0B', tension: 0.3, spanGaps: true, pointRadius: 0, yAxisID: 'y1' },
      ],
    },
    options: {
      responsive: true, maintainAspectRatio: false,
      plugins: { legend: { labels: { color: '#8B95A7', font: { family: 'JetBrains Mono', size: 11 } } } },
      scales: {
        x: { ticks: { color: '#8B95A7', font: { size: 9 } }, grid: { color: '#1F2937' } },
        y: { ticks: { color: '#8B95A7' }, grid: { color: '#1F2937' } },
        y1: { position: 'right', ticks: { color: '#8B95A7' }, grid: { display: false } },
      },
    },
  });
}

function populateChartDeviceSelect(devices) {
  const select = document.getElementById('chartDeviceSelect');
  const prevValue = select.value;
  select.innerHTML = devices.map(d => `<option value="${d.id}">${d.name}</option>`).join('');
  if (prevValue) select.value = prevValue;
}
document.getElementById('chartDeviceSelect').addEventListener('change', (e) => {
  loadTrend(parseInt(e.target.value));
});

// ---------- Search & Filter ----------
document.getElementById('searchInput').addEventListener('input', () => {
  renderTable(currentDevices, document.getElementById('searchInput').value, document.getElementById('filterSelect').value);
});
document.getElementById('filterSelect').addEventListener('change', () => {
  renderTable(currentDevices, document.getElementById('searchInput').value, document.getElementById('filterSelect').value);
});

// ---------- Export ----------
document.getElementById('exportJson').addEventListener('click', () => {
  downloadFile('netguardian-devices.json', JSON.stringify(currentDevices, null, 2), 'application/json');
});
document.getElementById('exportCsv').addEventListener('click', () => {
  const headers = ['name', 'type', 'cpu', 'memory', 'latency', 'packet_loss', 'status'];
  const rows = currentDevices.map(d => headers.map(h => d[h]).join(','));
  downloadFile('netguardian-devices.csv', [headers.join(','), ...rows].join('\n'), 'text/csv');
});
function downloadFile(filename, content, mime) {
  const blob = new Blob([content], { type: mime });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url; a.download = filename; a.click();
  URL.revokeObjectURL(url);
}

// Server-generated exports need the auth header, so fetch as a blob rather than
// linking directly to the URL (a plain <a href> wouldn't send the JWT).
async function downloadFromApi(path, filename) {
  const res = await fetch(`${API_BASE}${path}`, { headers: { 'Authorization': `Bearer ${token}` } });
  if (!res.ok) { alert('Export failed'); return; }
  const blob = await res.blob();
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url; a.download = filename; a.click();
  URL.revokeObjectURL(url);
}
document.getElementById('exportPdf').addEventListener('click', () => downloadFromApi('/api/export/pdf', 'netguardian-report.pdf'));
document.getElementById('exportExcel').addEventListener('click', () => downloadFromApi('/api/export/excel', 'netguardian-report.xlsx'));

document.getElementById('notifBtn').addEventListener('click', () => {
  document.getElementById('alertsList').scrollIntoView({ behavior: 'smooth', block: 'center' });
});

// ---------- AI Chat Assistant ----------
function appendChatMessage(text, sender) {
  const log = document.getElementById('chatLog');
  const div = document.createElement('div');
  div.className = `chat-msg ${sender}`;
  div.textContent = text;
  log.appendChild(div);
  log.scrollTop = log.scrollHeight;
}

async function sendChatMessage() {
  const input = document.getElementById('chatInput');
  const text = input.value.trim();
  if (!text) return;
  appendChatMessage(text, 'user');
  input.value = '';

  const typing = document.createElement('div');
  typing.className = 'chat-msg bot';
  typing.textContent = '...';
  document.getElementById('chatLog').appendChild(typing);

  try {
    const res = await api('/api/chat', { method: 'POST', body: JSON.stringify({ message: text }) });
    typing.remove();
    appendChatMessage(res ? res.reply : 'Something went wrong.', 'bot');
  } catch (e) {
    typing.remove();
    appendChatMessage('Could not reach the server.', 'bot');
  }
}

document.getElementById('chatSendBtn').addEventListener('click', sendChatMessage);
document.getElementById('chatInput').addEventListener('keydown', (e) => {
  if (e.key === 'Enter') sendChatMessage();
});

// ---------- Logout ----------
document.getElementById('logoutBtn').addEventListener('click', () => {
  localStorage.removeItem('netguardian_token');
  if (ws) ws.close();
  window.location.href = 'login.html';
});

// ---------- Initial load ----------
async function initialLoad() {
  const [devices, summary, alerts, predictions, perf, healthHist] = await Promise.all([
    api('/api/devices'),
    api('/api/summary'),
    api('/api/alerts?limit=15'),
    api('/api/predictions'),
    api('/api/performance'),
    api('/api/health-history?limit=30'),
  ]);
  if (!devices) return; // 401 redirect already handled by api()

  currentDevices = devices;
  currentAlerts = alerts || [];

  renderSummary(summary);
  renderTable(devices, '', 'All');
  renderTopology(devices);
  renderAlerts(currentAlerts);
  renderAvailability(devices);
  renderPredictions(predictions);
  renderRootCause(predictions || []);
  renderPerformance(perf);
  renderHealthHistory(healthHist);
  populateChartDeviceSelect(devices);
  if (devices.length) loadTrend(devices[0].id);
}

// ---------- WebSocket live feed ----------
function connectWebSocket() {
  ws = new WebSocket(`${WS_BASE}/ws/live?token=${token}`);

  ws.onopen = () => setLiveIndicator(true);
  ws.onclose = () => {
    setLiveIndicator(false);
    setTimeout(connectWebSocket, 3000); // auto-reconnect
  };
  ws.onerror = () => ws.close();

  ws.onmessage = (event) => {
    const data = JSON.parse(event.data);
    currentDevices = data.devices;
    currentAlerts = data.alerts || currentAlerts;

    renderSummary(data.summary);
    renderTable(currentDevices, document.getElementById('searchInput').value, document.getElementById('filterSelect').value);
    renderTopology(currentDevices);
    renderAlerts(currentAlerts);
    renderAvailability(currentDevices);
    populateChartDeviceSelect(currentDevices);
    if (data.predictions) {
      renderPredictions(data.predictions);
      renderRootCause(data.predictions);
    }
    renderPerformance(computeClientPerformance(currentDevices));
  };
}

// Performance Metrics recomputed client-side from the live device snapshot on
// every WebSocket tick (avoids a 5th REST round-trip every 5 seconds).
function computeClientPerformance(devices) {
  const avg = (arr) => arr.length ? Math.round((arr.reduce((a, b) => a + b, 0) / arr.length) * 10) / 10 : null;
  return {
    avg_cpu: avg(devices.map(d => d.cpu).filter(v => v != null)),
    avg_memory: avg(devices.map(d => d.memory).filter(v => v != null)),
    avg_latency: avg(devices.map(d => d.latency).filter(v => v != null)),
    avg_packet_loss: avg(devices.map(d => d.packet_loss).filter(v => v != null)),
  };
}

// Health History changes about once per poll cycle - a light periodic refetch
// (rather than every WS tick) keeps that chart current without extra chatter.
setInterval(async () => {
  const hist = await api('/api/health-history?limit=30');
  if (hist) renderHealthHistory(hist);
}, 30000);

function setLiveIndicator(isLive) {
  const dot = document.getElementById('liveDot');
  const label = document.getElementById('liveLabel');
  dot.classList.toggle('offline', !isLive);
  label.textContent = isLive ? 'Live' : 'Reconnecting...';
}

initialLoad();
connectWebSocket();