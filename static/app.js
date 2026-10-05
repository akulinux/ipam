const state = {
  view: "dashboard",
  assetStatus: "",
  assetSort: "sequence",
  assetSortOrder: "asc",
  assetPage: 1,
  assetPageSize: 50,
  search: "",
  selectedAssets: new Set(),
  selectedScans: new Set(),
  selectedAlerts: new Set(),
  authenticated: false,
};

const deviceTypeOptions = ["服务器", "虚拟机", "电脑", "存储", "交换机", "路由器", "防火墙", "打印机", "其他"];

const labels = {
  dashboard: "资源总览",
  assets: "资产清单",
  networks: "网段管理",
  scans: "扫描任务",
  alerts: "安全告警",
};

const app = document.querySelector("#app");
const modalBackdrop = document.querySelector("#modal-backdrop");
const modal = document.querySelector("#modal");
const loginScreen = document.querySelector("#login-screen");
const loginForm = document.querySelector("#login-form");
const loginError = document.querySelector("#login-error");
const appShell = document.querySelector(".app-shell");

async function api(path, options = {}) {
  const response = await fetch(path, {
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    credentials: "same-origin",
    ...options,
  });
  if (!response.ok) {
    let detail = "请求失败";
    try { detail = (await response.json()).detail || detail; } catch {}
    if (response.status === 401) showLogin(detail);
    throw new Error(detail);
  }
  return response.json();
}

function esc(value) {
  return String(value ?? "").replace(/[&<>"']/g, (char) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#039;",
  }[char]));
}

function timeAgo(value) {
  if (!value) return "尚未扫描";
  const date = new Date(value);
  const minutes = Math.max(0, Math.floor((Date.now() - date.getTime()) / 60000));
  if (minutes < 2) return "刚刚";
  if (minutes < 60) return `${minutes} 分钟前`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours} 小时前`;
  return `${Math.floor(hours / 24)} 天前`;
}

function statusPill(status, online = false, unknown = false, conflict = false, scanned = false) {
  const map = {
    在用: ["status-inuse", "在用"],
    闲置: ["status-idle", "闲置"],
    预留: ["status-reserved", "预留"],
  };
  const [adminClass, adminText] = map[status] || ["status-idle", status || "未知"];
  if (conflict) return `<span class="status-pill status-conflict">${esc(adminText)} · 冲突</span>`;
  if (unknown) return `<span class="status-pill status-unknown">${esc(adminText)} · 陌生</span>`;
  if (scanned) {
    return `<span class="status-pill ${online ? "status-online" : "status-offline"}">${esc(adminText)} · ${online ? "在线" : "离线"}</span>`;
  }
  return `<span class="status-pill ${adminClass}">${esc(adminText)}</span>`;
}

function pageHeading(eyebrow, title, description, actions = "") {
  return `<div class="page-heading">
    <div><h1>${title}</h1><p>${description}</p></div>
    <div class="heading-actions">${actions}</div>
  </div>`;
}

function setShellTitle() {
  document.querySelector("#breadcrumb-current").textContent = labels[state.view];
  document.querySelectorAll(".nav-item").forEach((item) => item.classList.toggle("active", item.dataset.view === state.view));
  const isAssetView = state.view === "assets";
  const searchMount = document.querySelector("#global-search-mount");
  if (searchMount) {
    searchMount.innerHTML = isAssetView ? `<label class="search-box" id="global-search-box">
      <span aria-hidden="true">⌕</span>
      <input id="global-search" type="search" aria-label="搜索资产" value="${esc(state.search)}" placeholder="搜索 IP、设备、责任人..." />
    </label>` : "";
  }
}

function statCard(icon, tone, label, value, meta, accent = "") {
  return `<article class="stat-card tone-card-${tone || "teal"}">
    <div class="stat-top"><span>${label}</span><span class="stat-icon">${icon}</span></div>
    <div class="stat-value">${value}</div>
    <div class="stat-meta">${accent ? `<em>${accent}</em>` : ""}${meta}</div>
  </article>`;
}

function stateTiles(items) {
  return items.map((item) => `<div class="state-tile tone-${item.tone}">
    <span>${esc(item.label)}</span>
    <strong>${Number(item.value || 0).toLocaleString()}</strong>
  </div>`).join("");
}

function typeBars(items) {
  return items.map((item) => `<div class="type-row">
    <div class="type-label"><span>${esc(item.label)}</span><strong>${item.value}</strong></div>
    <div class="bar-track"><div class="bar-fill" style="width:${Math.max(item.percent, 3)}%"></div></div>
  </div>`).join("");
}

function severityStrip(items) {
  return items.map((item) => `<div class="severity-item tone-${item.tone}">
    <span>${esc(item.label)}</span><strong>${item.value}</strong>
  </div>`).join("");
}

function sortHeader(field, label) {
  const active = state.assetSort === field;
  const marker = active ? (state.assetSortOrder === "asc" ? "↑" : "↓") : "";
  return `<button class="th-sort ${active ? "active" : ""}" data-sort-field="${field}" title="按${label}排序">${label}<span>${marker}</span></button>`;
}

function paginationControls(data) {
  const totalPages = Number(data.total_pages || 1);
  const page = Number(data.page || 1);
  const pageSize = Number(data.page_size || state.assetPageSize);
  const start = data.total ? (page - 1) * pageSize + 1 : 0;
  const end = data.total ? Math.min(page * pageSize, data.total) : 0;
  const sizes = [25, 50, 100, 200, 500];
  return `<div class="pagination-bar">
    <div class="page-size-control"><span>每页</span><select id="asset-page-size">${sizes.map((size) => `<option value="${size}" ${pageSize === size ? "selected" : ""}>${size}</option>`).join("")}</select><span>条</span></div>
    <div class="page-range">${start}-${end} / ${data.total}</div>
    <div class="page-nav">
      <button class="page-btn" data-page-action="first" ${page <= 1 ? "disabled" : ""} title="首页">«</button>
      <button class="page-btn" data-page-action="prev" ${page <= 1 ? "disabled" : ""} title="上一页">‹</button>
      <span class="page-current" data-total-pages="${totalPages}">${page} / ${totalPages}</span>
      <button class="page-btn" data-page-action="next" ${page >= totalPages ? "disabled" : ""} title="下一页">›</button>
      <button class="page-btn" data-page-action="last" ${page >= totalPages ? "disabled" : ""} title="末页">»</button>
    </div>
  </div>`;
}

function networkChoiceList(networks, selectedIds = new Set()) {
  if (!networks.length) return '<div class="empty-inline">暂无已保存网段</div>';
  return networks.map((network) => `<label class="check-row">
    <input type="checkbox" name="network_ids" value="${network.id}" ${selectedIds.has(String(network.id)) ? "checked" : ""} />
    <span><strong>${esc(network.name)}</strong><em>${esc(network.cidr)}</em></span>
  </label>`).join("");
}

function selectedNetworkIds(root) {
  return [...root.querySelectorAll('input[name="network_ids"]:checked')].map((input) => Number(input.value));
}

function showLogin(message = "") {
  state.authenticated = false;
  closeSessionMenu();
  appShell.classList.add("hidden");
  loginScreen.classList.remove("hidden");
  loginError.textContent = message;
}

function closeSessionMenu() {
  const session = document.querySelector(".topbar-session");
  const trigger = document.querySelector(".session-trigger");
  session?.classList.remove("open");
  trigger?.setAttribute("aria-expanded", "false");
}

function toggleSessionMenu() {
  const session = document.querySelector(".topbar-session");
  const trigger = document.querySelector(".session-trigger");
  if (!session || !trigger) return;
  const isOpen = !session.classList.contains("open");
  session.classList.toggle("open", isOpen);
  trigger.setAttribute("aria-expanded", String(isOpen));
}

function showApp(username = "admin") {
  state.authenticated = true;
  document.querySelectorAll(".avatar").forEach((avatar) => { avatar.textContent = username.charAt(0).toUpperCase(); });
  const sessionName = document.querySelector(".session-name");
  if (sessionName) sessionName.textContent = username;
  loginScreen.classList.add("hidden");
  appShell.classList.remove("hidden");
}

function selectedAssetIds() {
  return [...state.selectedAssets].map((value) => Number(value));
}

function selectedScanIds() {
  return [...state.selectedScans].map((value) => Number(value));
}

function selectedAlertIds() {
  return [...state.selectedAlerts].map((value) => Number(value));
}

function updateBulkControls() {
  const count = state.selectedAssets.size;
  const countNode = document.querySelector("#asset-selected-count");
  if (countNode) countNode.textContent = `已选 ${count} 条`;
  document.querySelectorAll("[data-bulk-action]").forEach((button) => { button.disabled = count === 0; });

  const checks = [...document.querySelectorAll(".asset-select")];
  const selectAll = document.querySelector("#asset-select-all");
  if (selectAll) {
    const checkedCount = checks.filter((input) => input.checked).length;
    selectAll.checked = checks.length > 0 && checkedCount === checks.length;
    selectAll.indeterminate = checkedCount > 0 && checkedCount < checks.length;
  }
}

function updateScanControls() {
  const count = state.selectedScans.size;
  const countNode = document.querySelector("#scan-selected-count");
  if (countNode) countNode.textContent = `已选 ${count} 条`;
  document.querySelectorAll("[data-scan-bulk-action]").forEach((button) => { button.disabled = count === 0; });

  const checks = [...document.querySelectorAll(".scan-select")];
  const selectAll = document.querySelector("#scan-select-all");
  if (selectAll) {
    const checkedCount = checks.filter((input) => input.checked).length;
    selectAll.checked = checks.length > 0 && checkedCount === checks.length;
    selectAll.indeterminate = checkedCount > 0 && checkedCount < checks.length;
  }
}

function updateAlertControls() {
  const count = state.selectedAlerts.size;
  const countNode = document.querySelector("#alert-selected-count");
  if (countNode) countNode.textContent = `已选 ${count} 条`;
  document.querySelectorAll("[data-alert-bulk-action]").forEach((button) => { button.disabled = count === 0; });

  const checks = [...document.querySelectorAll(".alert-select")];
  const selectAll = document.querySelector("#alert-select-all");
  if (selectAll) {
    const checkedCount = checks.filter((input) => input.checked).length;
    selectAll.checked = checks.length > 0 && checkedCount === checks.length;
    selectAll.indeterminate = checkedCount > 0 && checkedCount < checks.length;
  }
}

function scanResultMessage(result) {
  const items = result.items || [];
  const online = items.reduce((sum, item) => sum + Number(item.online || 0), 0);
  const added = items.reduce((sum, item) => sum + Number(item.new_unknown || 0), 0);
  const warning = result.warnings?.length ? `${result.warnings[0]} ` : "";
  const count = items.length > 1 ? `${items.length} 个任务，` : "";
  return `${warning}扫描完成：${count}在线 ${online}，新增待确认 ${added}`;
}

async function renderDashboard() {
  const data = await api("/api/dashboard");
  const { summary, networks, scans, alerts, visuals } = data;
  document.querySelector("#nav-asset-count").textContent = summary.used;
  document.querySelector("#nav-alert-count").textContent = summary.open_alerts;
  const bars = networks.map((network, index) => {
    const color = ["", "amber", "blue", "red"][index % 4];
    return `<div><div class="bar-label"><span>${esc(network.name)}</span><span>${network.utilization}%</span></div><div class="bar-track"><div class="bar-fill ${color}" style="width:${Math.max(network.utilization, 2)}%"></div></div></div>`;
  }).join("");
  const alertRows = alerts.length ? alerts.map((alert) => `
    <div class="feed-item">
      <span class="feed-mark ${alert.severity}">${alert.severity === "critical" ? "!" : "·"}</span>
      <div><div class="feed-title">${esc(alert.title)}</div><div class="feed-desc">${esc(alert.description)}</div></div>
      <span class="feed-time">${timeAgo(alert.created_at)}</span>
    </div>`).join("") : '<div class="empty-state">当前没有待处理告警</div>';
  const scanRows = scans.map((scan) => `
    <tr><td class="mono">${esc(scan.target)}</td><td>实时 · ${esc(scan.scan_type)}</td><td>${scan.online}</td><td>${scan.new_unknown}</td><td>${timeAgo(scan.started_at)}</td></tr>
  `).join("");
  app.innerHTML = pageHeading("RESOURCE OVERVIEW", "资源总览", `最后同步于 ${new Date().toLocaleString("zh-CN", { hour12: false })}`) + `
  <section class="stats-grid">
    ${statCard("▦", "blue", "地址总量", summary.total_addresses.toLocaleString(), "个可管理地址", "↑ 12")}
    ${statCard("●", "teal", "在线设备", summary.online.toLocaleString(), `已登记 ${summary.used} 个`, "↑ 5.8%")}
    ${statCard("!", "amber", "待处理告警", summary.open_alerts, `${summary.unknown} 个待确认 IP · ${summary.conflicts} 个冲突`, summary.open_alerts ? "需要关注" : "")}
    ${statCard("◒", "cyan", "资产利用率", `${summary.utilization}%`, "在用地址 / 可用地址", "本月")}
  </section>
  <section class="visual-grid">
    <article class="panel visual-panel panel-tint-teal">
      <div class="panel-header"><div><h2>设备状态图</h2><p>扫描结果与安全态势</p></div></div>
      <div class="state-grid">${stateTiles(visuals.device_state)}</div>
    </article>
    <article class="panel visual-panel panel-tint-blue">
      <div class="panel-header"><div><h2>IP状态分布</h2><p>在用、闲置、预留</p></div></div>
      <div class="state-grid state-grid-compact">${stateTiles(visuals.asset_status)}</div>
    </article>
    <article class="panel visual-panel panel-tint-cyan">
      <div class="panel-header"><div><h2>设备类型分布</h2><p>按资产类型聚合</p></div></div>
      <div class="type-list">${typeBars(visuals.device_types)}</div>
    </article>
  </section>
  <section class="dashboard-grid">
    <article class="panel chart-panel panel-tint-teal">
      <div class="panel-header"><div><h2>地址使用率</h2><p>按网段查看 IP 使用情况</p></div><button class="panel-link" data-view="networks">查看全部 →</button></div>
      <div class="utilization-layout"><div class="donut" style="background:conic-gradient(var(--teal) 0deg ${Math.min(summary.utilization * 3.6, 359)}deg, #dce9e7 ${Math.min(summary.utilization * 3.6, 359)}deg 360deg)"><div class="donut-content"><strong>${summary.utilization}%</strong><span>总体使用率</span></div></div><div class="network-bars">${bars}</div></div>
    </article>
    <article class="panel panel-tint-amber">
      <div class="panel-header"><div><h2>安全动态</h2><p>需要网络管理员关注的事件</p></div><button class="panel-link" data-view="alerts">全部告警 →</button></div>
      <div class="severity-strip">${severityStrip(visuals.alert_severity)}</div>
      <div class="feed-list">${alertRows}</div>
    </article>
  </section>
  <article class="panel panel-tint-blue" style="margin-top:18px">
    <div class="panel-header"><div><h2>最近扫描任务</h2><p>周期任务与手动扫描记录</p></div><button class="panel-link" data-view="scans">任务中心 →</button></div>
    <table class="scan-table"><thead><tr><th>扫描目标</th><th>探测方式</th><th>在线</th><th>新增待确认</th><th>完成时间</th></tr></thead><tbody>${scanRows || '<tr><td colspan="5"><div class="empty-state">暂无扫描记录</div></td></tr>'}</tbody></table>
  </article>`;
}

async function renderAssets() {
  const data = await api(`/api/assets?search=${encodeURIComponent(state.search)}&status=${encodeURIComponent(state.assetStatus)}&sort=${encodeURIComponent(state.assetSort)}&order=${encodeURIComponent(state.assetSortOrder)}&page=${state.assetPage}&page_size=${state.assetPageSize}`);
  state.assetPage = Number(data.page || state.assetPage);
  state.assetPageSize = Number(data.page_size || state.assetPageSize);
  const visibleIds = data.items.map((asset) => String(asset.id));
  const selectedCount = state.selectedAssets.size;
  const rows = data.items.map((asset) => `
    <tr>
      <td class="select-cell"><input class="asset-select" type="checkbox" value="${asset.id}" ${state.selectedAssets.has(String(asset.id)) ? "checked" : ""} /></td>
      <td>${asset.sequence}</td>
      <td class="mono">${esc(asset.ip_address.split("/")[0])}</td>
      <td>${statusPill(asset.status, asset.is_online, asset.is_unknown, asset.is_conflict, Boolean(asset.last_scan_at))}</td>
      <td class="mono">${esc(asset.mask)}</td>
      <td class="mono">${esc(asset.gateway)}</td>
      <td class="mono">${esc(asset.mac)}</td>
      <td>${esc(asset.vlan)}</td>
      <td>${esc(asset.device_type)}</td>
      <td>${esc(asset.location)}</td>
      <td>${esc(asset.purpose)}</td>
      <td>${esc(asset.owner)}</td>
      <td class="notes-cell">${esc(asset.notes)}</td>
      <td><div class="row-actions"><button class="row-action" title="编辑资产" data-action="edit-asset" data-id="${asset.id}">✎</button></div></td>
    </tr>`).join("");
  app.innerHTML = pageHeading("ASSET INVENTORY", "资产清单", `共 ${data.total} 条记录，字段按 IP 地址、设备归属和责任信息维护`, `
    <button class="btn" data-action="open-bulk-edit" data-bulk-action ${selectedCount ? "" : "disabled"}>✎ <span>批量编辑</span></button>
    <button class="btn btn-danger" data-action="bulk-delete-assets" data-bulk-action ${selectedCount ? "" : "disabled"}>× <span>删除选中</span></button>
    <button class="btn" data-action="import">⇧ <span>批量导入</span></button>
    <button class="btn" data-action="export">⇩ <span>导出清单</span></button>
    <button class="btn btn-primary" data-action="open-add-asset">＋ <span>新增资产</span></button>
  `) + `
  <div class="toolbar"><div class="asset-controls"><div class="filter-group">
    ${["", "在用", "闲置", "预留"].map((filter) => `<button class="filter-chip ${state.assetStatus === filter ? "active" : ""}" data-status="${filter}">${filter || "全部"}</button>`).join("")}
  </div><span class="bulk-count" id="asset-selected-count">已选 ${selectedCount} 条</span></div><div class="kpi-inline"><strong>${data.total}</strong> 条资产 · 最近更新 ${new Date().toLocaleDateString("zh-CN")}</div></div>
  <article class="panel table-panel"><div class="asset-table-wrap"><table class="asset-table"><thead><tr><th class="select-cell"><input id="asset-select-all" type="checkbox" ${visibleIds.length && visibleIds.every((id) => state.selectedAssets.has(id)) ? "checked" : ""} /></th><th>${sortHeader("sequence", "序号")}</th><th>${sortHeader("ip", "IP地址")}</th><th>状态</th><th>掩码</th><th>网关</th><th>MAC</th><th>VLAN</th><th>所属设备类型</th><th>所属设备位置</th><th>用途</th><th>责任人</th><th>备注</th><th></th></tr></thead><tbody>${rows || '<tr><td colspan="14"><div class="empty-state">没有匹配的资产</div></td></tr>'}</tbody></table></div>${paginationControls(data)}</article>`;
  updateBulkControls();
}

async function renderNetworks() {
  const { items } = await api("/api/networks");
  const cards = items.map((network, index) => `
    <article class="network-card tone-card-${["teal", "blue", "cyan", "amber"][index % 4]}">
      <div class="network-card-head"><div><div class="network-name">${esc(network.name)}</div><div class="network-cidr">${esc(network.cidr)}</div></div><span class="status-pill ${network.enabled ? "status-online" : "status-idle"}">${network.enabled ? "周期扫描中" : "已停用"}</span></div>
      <div class="network-desc">${esc(network.description || "暂无网段描述")}</div>
      <div class="bar-label"><span>资产使用率</span><span>${network.utilization}%</span></div><div class="bar-track"><div class="bar-fill ${["", "amber", "blue", "red"][index % 4]}" style="width:${Math.max(network.utilization, 2)}%"></div></div>
      <div class="network-metrics"><div class="network-metric"><strong>${network.total.toLocaleString()}</strong><span>可用地址</span></div><div class="network-metric"><strong>${network.used}</strong><span>已登记</span></div><div class="network-metric"><strong>${network.online}</strong><span>当前在线</span></div></div>
      <div class="network-card-foot"><span>每 ${network.scan_interval} 分钟 · ${timeAgo(network.last_scan_at)}</span><div class="network-actions"><button class="btn btn-small" data-action="scan-network" data-id="${network.id}">◌ 扫描</button><button class="btn btn-small" data-action="edit-network" data-id="${network.id}">✎ 编辑</button><button class="btn btn-small btn-danger" data-action="delete-network" data-id="${network.id}" data-name="${esc(network.name)}">× 删除</button></div></div>
    </article>`).join("");
  app.innerHTML = pageHeading("NETWORK SEGMENTS", "网段管理", "维护网段边界、扫描策略与整体使用率", `<button class="btn btn-primary" data-action="open-add-network">＋ <span>新增网段</span></button>`) + `<div class="network-grid">${cards}</div>`;
}

async function renderScans() {
  const { items } = await api("/api/scans");
  const visibleIds = items.map((scan) => String(scan.id));
  [...state.selectedScans].forEach((id) => { if (!visibleIds.includes(id)) state.selectedScans.delete(id); });
  const rows = items.map((scan) => `<tr><td class="select-cell"><input class="scan-select" type="checkbox" value="${scan.id}" ${state.selectedScans.has(String(scan.id)) ? "checked" : ""} /></td><td class="mono">${esc(scan.target)}</td><td>实时扫描</td><td>${scan.total}</td><td>${scan.online}</td><td>${scan.offline}</td><td>${scan.new_unknown}</td><td>${scan.conflicts}</td><td>${timeAgo(scan.started_at)}</td></tr>`).join("");
  app.innerHTML = pageHeading("SCAN CENTER", "扫描任务", "ICMP 不可达时自动回退 TCP 探测，兼容禁 Ping 环境", `<button class="btn btn-primary" data-action="open-run-scan">◌ <span>发起扫描</span></button>`) + `
  <section class="scan-layout"><article class="panel run-panel"><h2>快速扫描</h2><p>可填单个 IP 或 CIDR；留空时使用已选网段。</p><div class="form-field"><label>自定义扫描目标</label><input id="quick-scan-custom" placeholder="192.168.1.100 或 10.0.0.0/24" /></div><div class="form-field"><label>已保存网段</label><div class="check-list" id="quick-scan-networks"></div></div><button class="btn btn-primary" data-action="run-quick-scan">▶ 开始扫描</button><div class="scan-note">实时扫描会把新发现的 IP 按资产模板加入资产清单；在线默认在用，离线默认闲置，并先标记为陌生待确认。</div></article><article class="panel scan-history"><div class="panel-header"><div><h2>扫描历史</h2><p>最近扫描任务</p></div><div class="scan-actions"><span class="bulk-count" id="scan-selected-count">已选 ${state.selectedScans.size} 条</span><button class="btn btn-small btn-danger" data-action="delete-selected-scans" data-scan-bulk-action ${state.selectedScans.size ? "" : "disabled"}>× 删除选中</button><button class="btn btn-small btn-danger" data-action="delete-all-scans" ${items.length ? "" : "disabled"}>清空历史</button></div></div><div class="asset-table-wrap"><table class="asset-table"><thead><tr><th class="select-cell"><input id="scan-select-all" type="checkbox" ${visibleIds.length && visibleIds.every((id) => state.selectedScans.has(id)) ? "checked" : ""} /></th><th>目标</th><th>类型</th><th>地址数</th><th>在线</th><th>离线</th><th>新增待确认</th><th>冲突</th><th>时间</th></tr></thead><tbody>${rows || '<tr><td colspan="9"><div class="empty-state">暂无任务</div></td></tr>'}</tbody></table></div></article></section>`;
  const networks = await api("/api/networks");
  const selectedIds = new Set(networks.items[0] ? [String(networks.items[0].id)] : []);
  document.querySelector("#quick-scan-networks").innerHTML = networkChoiceList(networks.items, selectedIds);
  updateScanControls();
}

async function renderAlerts() {
  const { items } = await api("/api/alerts", { method: "GET" });
  const visibleIds = items.map((alert) => String(alert.id));
  [...state.selectedAlerts].forEach((id) => { if (!visibleIds.includes(id)) state.selectedAlerts.delete(id); });
  document.querySelector("#nav-alert-count").textContent = items.length;
  const cards = items.map((alert) => `<article class="alert-card severity-${alert.severity}">
    <label class="alert-select-cell" title="选择告警"><input class="alert-select" type="checkbox" value="${alert.id}" ${state.selectedAlerts.has(String(alert.id)) ? "checked" : ""} /></label>
    <div class="alert-icon ${alert.severity}">${alert.severity === "critical" ? "!" : "⚠"}</div>
    <div><h3>${esc(alert.title)}</h3><p>${esc(alert.description)}</p><div class="alert-meta">${esc(alert.ip_cidr)} · ${timeAgo(alert.created_at)}</div></div>
    <button class="btn btn-small" data-action="resolve-alert" data-id="${alert.id}">标记已处理</button>
  </article>`).join("");
  const toolbar = items.length ? `<div class="alert-toolbar">
    <label class="alert-select-all"><input id="alert-select-all" type="checkbox" ${visibleIds.length && visibleIds.every((id) => state.selectedAlerts.has(id)) ? "checked" : ""} /> <span>全选</span></label>
    <span class="bulk-count" id="alert-selected-count">已选 ${state.selectedAlerts.size} 条</span>
    <button class="btn btn-small" data-action="resolve-selected-alerts" data-alert-bulk-action ${state.selectedAlerts.size ? "" : "disabled"}>✓ 标记为已处理</button>
  </div>` : "";
  app.innerHTML = pageHeading("SECURITY WATCH", "安全告警", `${items.length} 个待处理事件，持续关注待确认 IP 与地址冲突`) + toolbar + `<div class="alerts-list">${cards || '<div class="panel"><div class="empty-state">所有告警都已处理，网络很安静</div></div>'}</div>`;
  updateAlertControls();
}

async function render() {
  if (!state.authenticated) return;
  setShellTitle();
  try {
    if (state.view === "dashboard") await renderDashboard();
    if (state.view === "assets") await renderAssets();
    if (state.view === "networks") await renderNetworks();
    if (state.view === "scans") await renderScans();
    if (state.view === "alerts") await renderAlerts();
  } catch (error) {
    app.innerHTML = `<div class="panel"><div class="empty-state">加载失败：${esc(error.message)}</div></div>`;
  }
}

function openModal(content) {
  modal.innerHTML = content;
  modalBackdrop.classList.remove("hidden");
}

function closeModal() {
  modalBackdrop.classList.add("hidden");
  modal.innerHTML = "";
}

function assetForm(asset = null) {
  const editing = Boolean(asset);
  const value = (key) => esc(asset?.[key] ?? "");
  const selected = (key, option) => (asset?.[key] || "闲置") === option ? "selected" : "";
  const deviceType = asset?.device_type || "其他";
  return `<div class="modal-head"><h2>${editing ? "编辑 IP 资产" : "新增 IP 资产"}</h2><button class="icon-btn" data-action="close-modal">×</button></div><form id="asset-form" data-asset-id="${asset?.id || ""}"><div class="modal-body"><div class="form-grid">
    <div class="form-field"><label>IP地址 *</label><input name="ip_address" value="${editing ? esc(asset.ip_address.split("/")[0]) : ""}" placeholder="10.24.8.50" required /></div>
    <div class="form-field"><label>掩码</label><input name="mask" value="${value("mask")}" placeholder="255.255.255.0 或 24" /></div>
    <div class="form-field"><label>状态</label><select name="status"><option ${selected("status", "在用")}>在用</option><option ${selected("status", "闲置")}>闲置</option><option ${selected("status", "预留")}>预留</option></select></div>
    <div class="form-field"><label>网关</label><input name="gateway" value="${value("gateway")}" placeholder="10.24.8.1" /></div>
    <div class="form-field"><label>MAC</label><input name="mac" value="${value("mac")}" placeholder="00:25:96:FF:18:42" /></div>
    <div class="form-field"><label>VLAN</label><input name="vlan" value="${value("vlan")}" placeholder="VLAN 108" /></div>
    <div class="form-field"><label>所属设备类型</label><select name="device_type">
      ${deviceTypeOptions.map((option) => `<option ${deviceType === option ? "selected" : ""}>${option}</option>`).join("")}
    </select></div>
    <div class="form-field"><label>所属设备位置</label><input name="location" value="${value("location")}" placeholder="A栋 3F · 机房 01" /></div>
    <div class="form-field"><label>用途</label><input name="purpose" value="${value("purpose")}" placeholder="业务用途" /></div>
    <div class="form-field"><label>责任人</label><input name="owner" value="${value("owner")}" placeholder="姓名" /></div>
    <div class="form-field full"><label>备注</label><textarea name="notes" placeholder="补充说明">${value("notes")}</textarea></div>
  </div></div><div class="modal-foot"><button type="button" class="btn" data-action="close-modal">取消</button><button type="submit" class="btn btn-primary">${editing ? "保存修改" : "保存资产"}</button></div></form>`;
}

function bulkAssetForm() {
  const options = deviceTypeOptions.map((option) => `<option>${option}</option>`).join("");
  const row = (field, label, control) => `<div class="bulk-field"><label><input type="checkbox" name="fields" value="${field}" /> <span>${label}</span></label>${control}</div>`;
  return `<div class="modal-head"><h2>批量编辑 IP 资产</h2><button class="icon-btn" data-action="close-modal">×</button></div><form id="bulk-asset-form"><div class="modal-body"><div class="bulk-note">当前已选择 ${state.selectedAssets.size} 条资产。只会修改左侧已勾选的字段。</div><div class="bulk-grid">
    ${row("status", "状态", '<select name="status"><option>在用</option><option>闲置</option><option>预留</option></select>')}
    ${row("mask", "掩码", '<input name="mask" placeholder="255.255.255.0 或 24" />')}
    ${row("gateway", "网关", '<input name="gateway" placeholder="192.168.1.1" />')}
    ${row("mac", "MAC", '<input name="mac" placeholder="00:25:96:FF:18:42" />')}
    ${row("vlan", "VLAN", '<input name="vlan" placeholder="VLAN 10" />')}
    ${row("device_type", "所属设备类型", `<select name="device_type">${options}</select>`)}
    ${row("location", "所属设备位置", '<input name="location" placeholder="A栋 3F 机房" />')}
    ${row("purpose", "用途", '<input name="purpose" placeholder="业务用途" />')}
    ${row("owner", "责任人", '<input name="owner" placeholder="姓名" />')}
    ${row("notes", "备注", '<textarea name="notes" placeholder="补充说明"></textarea>')}
  </div></div><div class="modal-foot"><button type="button" class="btn" data-action="close-modal">取消</button><button type="submit" class="btn btn-primary">保存批量修改</button></div></form>`;
}

function networkForm(network = null) {
  const editing = Boolean(network);
  const value = (key) => esc(network?.[key] ?? "");
  return `<div class="modal-head"><h2>${editing ? "编辑网段" : "新增网段"}</h2><button class="icon-btn" data-action="close-modal">×</button></div><form id="network-form" data-network-id="${network?.id || ""}"><div class="modal-body"><div class="form-grid">
    <div class="form-field"><label>网段名称 *</label><input name="name" value="${value("name")}" placeholder="办公核心网" required /></div>
    <div class="form-field"><label>CIDR *</label><input name="cidr" value="${value("cidr")}" placeholder="10.24.8.0/24" required /></div>
    <div class="form-field"><label>网关</label><input name="gateway" value="${value("gateway")}" placeholder="10.24.8.1" /></div>
    <div class="form-field"><label>VLAN</label><input name="vlan" value="${value("vlan")}" placeholder="VLAN 108" /></div>
    <div class="form-field"><label>扫描间隔（分钟）</label><input name="scan_interval" type="number" min="5" value="${network?.scan_interval || 60}" /></div>
    <label class="toggle-row"><input type="checkbox" name="enabled" ${network?.enabled === false ? "" : "checked"} /><span>启用周期扫描</span></label>
    <div class="form-field full"><label>描述</label><textarea name="description" placeholder="网段用途与边界说明">${value("description")}</textarea></div>
  </div></div><div class="modal-foot"><button type="button" class="btn" data-action="close-modal">取消</button><button type="submit" class="btn btn-primary">${editing ? "保存修改" : "保存网段"}</button></div></form>`;
}

async function scanModal(selectedId = "") {
  const networks = await api("/api/networks");
  const selectedIds = selectedId ? new Set([String(selectedId)]) : new Set(networks.items[0] ? [String(networks.items[0].id)] : []);
  openModal(`<div class="modal-head"><h2>发起扫描</h2><button class="icon-btn" data-action="close-modal">×</button></div><form id="scan-form"><div class="modal-body"><div class="form-field"><label>自定义扫描目标</label><input name="target" placeholder="192.168.1.100 或 10.0.0.0/24" /></div><div class="form-field"><label>已保存网段</label><div class="check-list">${networkChoiceList(networks.items, selectedIds)}</div></div><div class="scan-note">自定义目标优先执行；留空时使用勾选的已保存网段。实时扫描发现的新 IP 会自动入库并标记为陌生待确认。</div></div><div class="modal-foot"><button type="button" class="btn" data-action="close-modal">取消</button><button type="submit" class="btn btn-primary">开始扫描</button></div></form>`);
}

function showToast(message) {
  const toast = document.createElement("div");
  toast.className = "toast";
  toast.textContent = message;
  document.body.appendChild(toast);
  setTimeout(() => toast.remove(), 2600);
}

async function refreshCurrentView(trigger) {
  const button = trigger?.closest("[data-action='refresh']");
  if (button) {
    button.disabled = true;
    button.classList.add("is-loading");
  }
  try {
    await render();
    showToast("数据已刷新");
  } finally {
    if (button) {
      button.disabled = false;
      button.classList.remove("is-loading");
    }
  }
}

document.addEventListener("click", async (event) => {
  const sessionToggle = event.target.closest("[data-action='toggle-session']");
  if (sessionToggle) {
    toggleSessionMenu();
    return;
  }
  if (!event.target.closest(".topbar-session")) closeSessionMenu();

  const selectAll = event.target.closest("#asset-select-all");
  if (selectAll) {
    document.querySelectorAll(".asset-select").forEach((input) => {
      input.checked = selectAll.checked;
      if (input.checked) state.selectedAssets.add(input.value);
      else state.selectedAssets.delete(input.value);
    });
    updateBulkControls();
    return;
  }
  const assetSelect = event.target.closest(".asset-select");
  if (assetSelect) {
    if (assetSelect.checked) state.selectedAssets.add(assetSelect.value);
    else state.selectedAssets.delete(assetSelect.value);
    updateBulkControls();
    return;
  }
  const scanSelectAll = event.target.closest("#scan-select-all");
  if (scanSelectAll) {
    document.querySelectorAll(".scan-select").forEach((input) => {
      input.checked = scanSelectAll.checked;
      if (input.checked) state.selectedScans.add(input.value);
      else state.selectedScans.delete(input.value);
    });
    updateScanControls();
    return;
  }
  const scanSelect = event.target.closest(".scan-select");
  if (scanSelect) {
    if (scanSelect.checked) state.selectedScans.add(scanSelect.value);
    else state.selectedScans.delete(scanSelect.value);
    updateScanControls();
    return;
  }
  const alertSelectAll = event.target.closest("#alert-select-all");
  if (alertSelectAll) {
    document.querySelectorAll(".alert-select").forEach((input) => {
      input.checked = alertSelectAll.checked;
      if (input.checked) state.selectedAlerts.add(input.value);
      else state.selectedAlerts.delete(input.value);
    });
    updateAlertControls();
    return;
  }
  const alertSelect = event.target.closest(".alert-select");
  if (alertSelect) {
    if (alertSelect.checked) state.selectedAlerts.add(alertSelect.value);
    else state.selectedAlerts.delete(alertSelect.value);
    updateAlertControls();
    return;
  }
  const viewTarget = event.target.closest("[data-view]");
  if (viewTarget) {
    state.view = viewTarget.dataset.view;
    await render();
    return;
  }
  const statusTarget = event.target.closest("[data-status]");
  if (statusTarget) {
    state.assetStatus = statusTarget.dataset.status;
    state.assetPage = 1;
    state.selectedAssets.clear();
    await renderAssets();
    return;
  }
  const sortTarget = event.target.closest("[data-sort-field]");
  if (sortTarget) {
    const nextSort = sortTarget.dataset.sortField;
    if (state.assetSort === nextSort) {
      state.assetSortOrder = state.assetSortOrder === "asc" ? "desc" : "asc";
    } else {
      state.assetSort = nextSort;
      state.assetSortOrder = "asc";
    }
    state.assetPage = 1;
    state.selectedAssets.clear();
    await renderAssets();
    return;
  }
  const pageTarget = event.target.closest("[data-page-action]");
  if (pageTarget) {
    const action = pageTarget.dataset.pageAction;
    const totalPages = Number(document.querySelector(".page-current")?.dataset.totalPages || 1);
    if (action === "first") state.assetPage = 1;
    if (action === "prev") state.assetPage = Math.max(1, state.assetPage - 1);
    if (action === "next") state.assetPage = Math.min(totalPages, state.assetPage + 1);
    if (action === "last") state.assetPage = totalPages;
    await renderAssets();
    return;
  }
  const action = event.target.closest("[data-action]")?.dataset.action;
  if (!action) return;
  try {
    if (action === "logout") {
      closeSessionMenu();
      await api("/api/auth/logout", { method: "POST" });
      state.selectedAssets.clear();
      state.selectedScans.clear();
      state.selectedAlerts.clear();
      showLogin();
      return;
    }
    if (action === "refresh") {
      await refreshCurrentView(event.target);
      return;
    }
    if (action === "open-add-asset") openModal(assetForm());
    if (action === "edit-asset") {
      const asset = await api(`/api/assets/${event.target.closest("[data-id]").dataset.id}`);
      openModal(assetForm(asset));
    }
    if (action === "open-bulk-edit") {
      if (!state.selectedAssets.size) return showToast("请先选择资产");
      openModal(bulkAssetForm());
    }
    if (action === "bulk-delete-assets") {
      const ids = selectedAssetIds();
      if (!ids.length) return showToast("请先选择资产");
      if (!window.confirm(`确认删除选中的 ${ids.length} 条 IP 资产？此操作不可撤销。`)) return;
      const result = await api("/api/assets/bulk", { method: "DELETE", body: JSON.stringify({ ids }) });
      ids.forEach((id) => state.selectedAssets.delete(String(id)));
      showToast(`已删除 ${result.deleted} 条资产`);
      await renderAssets();
    }
    if (action === "open-add-network") openModal(networkForm());
    if (action === "edit-network") {
      const network = await api(`/api/networks/${event.target.closest("[data-id]").dataset.id}`);
      openModal(networkForm(network));
    }
    if (action === "delete-network") {
      const target = event.target.closest("[data-id]");
      const name = target.dataset.name || "该网段";
      if (!window.confirm(`确认删除「${name}」？已登记的 IP 资产会保留。`)) return;
      const result = await api(`/api/networks/${target.dataset.id}`, { method: "DELETE" });
      showToast(`网段已删除，保留资产 ${result.detached_assets} 条`);
      await renderNetworks();
    }
    if (action === "open-run-scan") await scanModal();
    if (action === "scan-network") await scanModal(event.target.closest("[data-id]").dataset.id);
    if (action === "close-modal") closeModal();
    if (action === "export") window.location.href = "/api/export/assets";
    if (action === "export-template") window.location.href = "/api/export/assets?template=true";
    if (action === "import") document.querySelector("#import-file").click();
    if (action === "delete-selected-scans") {
      const ids = selectedScanIds();
      if (!ids.length) return showToast("请先选择扫描任务");
      if (!window.confirm(`确认删除选中的 ${ids.length} 条扫描历史？`)) return;
      const result = await api("/api/scans/bulk", { method: "DELETE", body: JSON.stringify({ ids }) });
      ids.forEach((id) => state.selectedScans.delete(String(id)));
      showToast(`已删除 ${result.deleted} 条扫描历史`);
      await renderScans();
    }
    if (action === "delete-all-scans") {
      if (!window.confirm("确认清空全部扫描历史？此操作不可撤销。")) return;
      const result = await api("/api/scans/bulk", { method: "DELETE", body: JSON.stringify({ all: true }) });
      state.selectedScans.clear();
      showToast(`已清空 ${result.deleted} 条扫描历史`);
      await renderScans();
    }
    if (action === "resolve-alert") {
      await api(`/api/alerts/${event.target.closest("[data-id]").dataset.id}/resolve`, { method: "PATCH" });
      showToast("告警已标记为处理");
      await render();
    }
    if (action === "resolve-selected-alerts") {
      const ids = selectedAlertIds();
      if (!ids.length) return showToast("请先选择告警");
      const result = await api("/api/alerts/bulk/resolve", { method: "PATCH", body: JSON.stringify({ ids }) });
      state.selectedAlerts.clear();
      showToast(`已处理 ${result.resolved} 条告警`);
      await renderAlerts();
    }
    if (action === "run-quick-scan") {
      const panel = document.querySelector(".run-panel");
      const target = document.querySelector("#quick-scan-custom").value.trim();
      const network_ids = selectedNetworkIds(panel);
      const result = await api("/api/scans/run", { method: "POST", body: JSON.stringify({ target, network_ids, mode: "live" }) });
      showToast(scanResultMessage(result));
      await renderScans();
    }
  } catch (error) {
    showToast(error.message);
  }
});

document.addEventListener("keydown", (event) => {
  if (event.key === "Escape") closeSessionMenu();
});

document.addEventListener("change", async (event) => {
  if (event.target.id === "asset-page-size") {
    state.assetPageSize = Number(event.target.value);
    state.assetPage = 1;
    state.selectedAssets.clear();
    await renderAssets();
  }
});

document.addEventListener("submit", async (event) => {
  if (event.target.id === "login-form") {
    event.preventDefault();
    const payload = Object.fromEntries(new FormData(event.target).entries());
    loginError.textContent = "";
    try {
      const session = await api("/api/auth/login", { method: "POST", body: JSON.stringify(payload) });
      showApp(session.username);
      await render();
    } catch (error) {
      loginError.textContent = error.message;
    }
    return;
  }
  if (event.target.id === "asset-form") {
    event.preventDefault();
    const payload = Object.fromEntries(new FormData(event.target).entries());
    const assetId = event.target.dataset.assetId;
    const endpoint = assetId ? `/api/assets/${assetId}` : "/api/assets";
    const method = assetId ? "PATCH" : "POST";
    try { await api(endpoint, { method, body: JSON.stringify(payload) }); closeModal(); showToast(assetId ? "资产修改已保存" : "资产已保存"); state.view = "assets"; await render(); } catch (error) { showToast(error.message); }
  }
  if (event.target.id === "network-form") {
    event.preventDefault();
    const payload = Object.fromEntries(new FormData(event.target).entries());
    payload.scan_interval = Number(payload.scan_interval);
    payload.enabled = event.target.elements.enabled.checked;
    const networkId = event.target.dataset.networkId;
    const endpoint = networkId ? `/api/networks/${networkId}` : "/api/networks";
    const method = networkId ? "PATCH" : "POST";
    try { await api(endpoint, { method, body: JSON.stringify(payload) }); closeModal(); showToast(networkId ? "网段修改已保存" : "网段已保存"); state.view = "networks"; await render(); } catch (error) { showToast(error.message); }
  }
  if (event.target.id === "bulk-asset-form") {
    event.preventDefault();
    const fields = [...event.target.querySelectorAll('input[name="fields"]:checked')].map((input) => input.value);
    if (!fields.length) return showToast("请选择至少一个要批量修改的字段");
    const values = {};
    for (const field of fields) values[field] = event.target.elements[field]?.value ?? "";
    try {
      const result = await api("/api/assets/bulk", { method: "PATCH", body: JSON.stringify({ ids: selectedAssetIds(), values }) });
      state.selectedAssets.clear();
      closeModal();
      showToast(`已批量修改 ${result.updated} 条资产`);
      await renderAssets();
    } catch (error) { showToast(error.message); }
  }
  if (event.target.id === "scan-form") {
    event.preventDefault();
    const payload = {
      target: event.target.elements.target.value.trim(),
      network_ids: selectedNetworkIds(event.target),
      mode: "live",
    };
    try { const result = await api("/api/scans/run", { method: "POST", body: JSON.stringify(payload) }); closeModal(); showToast(scanResultMessage(result)); state.view = "scans"; await render(); } catch (error) { showToast(error.message); }
  }
});

document.querySelector("#import-file").addEventListener("change", async (event) => {
  const [file] = event.target.files;
  if (!file) return;
  const form = new FormData();
  form.append("file", file);
  try {
    const result = await fetch("/api/import/assets", { method: "POST", body: form, credentials: "same-origin" });
    const data = await result.json();
    if (result.status === 401) showLogin(data.detail || "请先登录");
    if (!result.ok) throw new Error(data.detail || "导入失败");
    showToast(`导入完成：新增 ${data.created}，跳过 ${data.skipped}`);
    state.view = "assets";
    await render();
  } catch (error) { showToast(error.message); }
  event.target.value = "";
});

document.addEventListener("input", async (event) => {
  if (event.target.id !== "global-search") return;
  state.search = event.target.value;
  state.assetPage = 1;
  state.selectedAssets.clear();
  if (state.view === "assets") await renderAssets();
});

modalBackdrop.addEventListener("click", (event) => {
  if (event.target === modalBackdrop) closeModal();
});

async function boot() {
  try {
    const session = await api("/api/auth/me");
    if (session.authenticated) {
      showApp(session.username);
      await render();
    } else {
      showLogin();
    }
  } catch {
    showLogin();
  }
}

boot();
