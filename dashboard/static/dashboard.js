const $ = id => document.getElementById(id);
const setText = (id, value) => { if ($(id)) $(id).textContent = value; };
let all = [];
let lastModel;
let lastHealth;
const main = document.querySelector("main[data-page]");
let activePage = main.dataset.page;
let selected = "";

const modelSelect = $("modelSelect");
let preferenceTimer;
let preferenceWrite = Promise.resolve();
function savePreferences() {
 clearTimeout(preferenceTimer);
 preferenceTimer = setTimeout(() => {
  const payload = {station: selected || null, model_key: modelSelect.value || "random_forest"};
  // Serialize saves so a slow earlier request cannot overwrite the newest choice.
  preferenceWrite = preferenceWrite.catch(() => {}).then(async () => {
   const response = await fetch("/api/v1/preferences", {
    method: "PUT", headers: {"Content-Type": "application/json"}, body: JSON.stringify(payload)
   });
   setText("preferenceStatus", response.ok ? "Đã lưu lựa chọn của bạn" : "Chưa lưu được lựa chọn");
  }).catch(() => setText("preferenceStatus", "Chưa lưu được lựa chọn"));
 }, 350);
}

const sidebarToggle = $("sidebarToggle");
const sidebarLayout = $("dashboardLayout");
const narrow = window.matchMedia("(max-width: 760px)");
function setSidebarCollapsed(collapsed) {
 sidebarLayout.classList.toggle("sidebar-collapsed", collapsed);
 sidebarToggle.setAttribute("aria-expanded", String(!collapsed));
 sidebarToggle.setAttribute("aria-label", collapsed ? "Mở thanh điều hướng" : "Thu gọn thanh điều hướng");
}
setSidebarCollapsed(narrow.matches || localStorage.getItem("da3-sidebar-collapsed") === "true");
sidebarToggle.addEventListener("click", () => {
 const collapsed = !sidebarLayout.classList.contains("sidebar-collapsed");
 setSidebarCollapsed(collapsed);
 if (!narrow.matches) localStorage.setItem("da3-sidebar-collapsed", String(collapsed));
});
let requestingLogin = false;
const get = async path => {
 const response = await fetch(path, {cache: "no-store"});
 if (response.status === 401 && !requestingLogin) {
  requestingLogin = true;
  window.location.replace("/login");
 }
 if (!response.ok) throw Error(response.status);
 return response.json();
};
const fmt=x=>x==null?"--":Number(x).toFixed(1);
const localTime = (value, options) => new Intl.DateTimeFormat("vi-VN", options).format(new Date(value));
const observationTime = value => localTime(/(?:Z|[+-]\d{2}:\d{2})$/.test(value) ? value : value + "+08:00", {
 timeZone: "Asia/Shanghai", hour: "2-digit", minute: "2-digit", day: "2-digit", month: "2-digit", hourCycle: "h23"
});

function draw() {
 const forecast = all.find(row => row.station === selected);
 setText("stationCount", all.length);
 if (activePage !== "forecast") return;
 $("observed").textContent = fmt(forecast?.observed_pm25);
 $("predicted").textContent = fmt(forecast?.predicted_pm25);
 $("horizon").textContent = forecast?.horizon_hours ?? "—";
 const body = $("forecastRows");
 body.replaceChildren();
 for (const row of all) {
  const tr = body.insertRow();
  for (const value of [row.station, observationTime(row.observation_time), fmt(row.observed_pm25), fmt(row.predicted_pm25)]) {
   tr.insertCell().textContent = value;
  }
 }
 if (!all.length) {
  const empty = body.insertRow().insertCell();
  empty.colSpan = 4;
  empty.textContent = "Chưa có dự báo.";
 }
}
function showModelMetrics(model) {
 const root = $("metrics");
 if (!root) return;
 const metrics = model.metrics || {};
 const selected = model.key;
 const number = (value, digits) => Number.isFinite(value) ? value.toFixed(digits) : "—";
 const summary = document.createElement("p");
 const test = metrics.test_by_model?.find(row => row.model === selected) ||
  (metrics.selected_model === selected ? metrics.test : undefined);
 summary.textContent = (model.model_version ? "Phiên bản " + model.model_version + " · " : "") +
  (test ? "Tập test: MAE " + number(test.mae, 2) + " · RMSE " +
   number(test.rmse, 2) + " µg/m³ · R² " + number(test.r2, 3) : "Chưa có chỉ số tập test.");
 root.replaceChildren(summary);
 const results = metrics["validation"];
 if (!Array.isArray(results) || !results.length) return;
 const table = document.createElement("table");
 table.createCaption().textContent = "So sánh trên tập validation (MAE và RMSE tính bằng µg/m³)";
 const header = table.createTHead().insertRow();
 for (const label of ["Mô hình", "MAE", "RMSE", "R²"]) {
  const cell = document.createElement("th");
  cell.scope = "col";
  cell.textContent = label;
  header.append(cell);
 }
 const body = table.createTBody();
 for (const result of results) {
  const row = body.insertRow();
  for (const value of [result.model + (result.model === selected ? " (đang dùng)" : ""),
   number(result.mae, 2), number(result.rmse, 2), number(result.r2, 3)]) {
   row.insertCell().textContent = value;
  }
 }
 root.append(table);
}

function drawEvaluation(model, health) {
  setText("modelName", model.label);
  setText("systemStatus", "Model: " + model.loaded + " | Consumer: " + health.consumer_connected +
   " | Session: " + (health.source_session_id || "—") + " | Sequence: " + (health.last_sequence ?? "—") +
   " | Lỗi: " + (health.last_error || "Không"));
  showModelMetrics(model);
}

let refreshing = false;
let modelSelection = 0;
async function refresh() {
 if (refreshing || requestingLogin) return;
 refreshing = true;
 const selection = modelSelection;
 const key = $("modelSelect").value;
 $("refresh").disabled = true;
 try {
  const [health, latest] = await Promise.all([
   get("/health"), get("/api/v1/forecasts/latest?" + new URLSearchParams(key ? {model: key} : {}))
  ]);
  if (selection !== modelSelection) return;
  const model = latest.model;
  lastModel = model;
  all = latest.forecasts || [];
  $("connection").textContent = health.consumer_connected ? "Realtime đang kết nối" : "Đang kết nối lại";
  lastHealth = health;
  if (activePage === "evaluation") drawEvaluation(model, health);
  const stations = [...new Set(all.map(row => row.station))].sort();
  if (stations.length && $("stationSelect")) {
   if (!stations.includes(selected)) selected = stations[0];
   $("stationSelect").replaceChildren(...stations.map(station => new Option(station, station)));
   $("stationSelect").value = selected;
  }
  $("updatedAt").textContent = "Cập nhật " + localTime(Date.now(), {
   timeZone: "Asia/Ho_Chi_Minh", hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23"
  });
  draw();
  if (activePage === "history") await refreshHistory();
 } catch {
  if (selection !== modelSelection) return;
  $("connection").textContent = requestingLogin ? "Đang chuyển đến trang đăng nhập…" :
   "Chưa nhận được dự báo từ mô hình đã chọn";
  $("updatedAt").textContent = "Chưa cập nhật được dữ liệu";
 } finally {
  refreshing = false;
  $("refresh").disabled = false;
  if (selection !== modelSelection) refresh();
 }
}

let comparisonRequested = false;
async function showStationComparison() {
 if (comparisonRequested) return;
 comparisonRequested = true;
 const panel = $("metrics").parentElement;
 const section = document.createElement("section");
 section.setAttribute("aria-label", "Đánh giá mô hình huấn luyện tốt nhất theo trạm");
 panel.append(section);
 try {
  const {items} = await get("/api/v1/model/station-metrics");
  if (!items.length) return;
  const table = document.createElement("table");
  const isCurrent = items.every(item => item.baseline === "current_pm25");
  table.createCaption().textContent = "Mô hình huấn luyện tốt nhất · Tập test theo trạm · baseline: PM2.5 " +
   (isCurrent ? "tại giờ phát dự báo" : "ở giờ trước thời điểm phát dự báo");
  const header = table.createTHead().insertRow();
  for (const label of ["Trạm", "MAE mô hình", "MAE baseline", "RMSE mô hình", "RMSE baseline"]) {
   const cell = document.createElement("th");
   cell.scope = "col";
   cell.textContent = label;
   header.append(cell);
  }
  const body = table.createTBody();
  for (const item of items) {
   const row = body.insertRow();
   for (const value of [item.station, fmt(item.model_mae), fmt(item.baseline_mae),
    fmt(item.model_rmse), fmt(item.baseline_rmse)]) row.insertCell().textContent = value;
  }
  section.append(table);
 } catch {
  section.remove();
  comparisonRequested = false;
 }
}
let chartScript;
function loadChart() {
 if (window.Chart) return Promise.resolve();
 if (!chartScript) {
  chartScript = new Promise((resolve, reject) => {
   const script = document.createElement("script");
   script.src = "https://cdn.jsdelivr.net/npm/chart.js";
   script.onload = resolve;
   script.onerror = () => { script.remove(); reject(Error("Chart.js")); };
   document.head.append(script);
  }).catch(error => { chartScript = undefined; throw error; });
 }
 return chartScript;
}

let historyChart;
let historyRequest = 0;

async function refreshHistory() {
 if (activePage !== "history") return;
 const request = ++historyRequest;
 const station = selected;
 const status = $("historyStatus");
 const body = $("historyRows");
 if (!station) {
  historyChart?.destroy();
  historyChart = undefined;
  body.replaceChildren();
  status.textContent = "Chọn một trạm để xem lịch sử.";
  return;
 }
 try {
  const latest = all.find(row => row.station === station);
  const query = new URLSearchParams({limit: "48"});
  if (latest) {
   query.set("through", latest.forecast_time.slice(0, 19));
   query.set("model_version", latest.model_version);
  }
  const {items} = await get("/api/v1/forecasts/history/" + encodeURIComponent(station) + "?" + query);
  if (request !== historyRequest) return;
  body.replaceChildren();
  const matched = items.filter(row => Number.isFinite(row.absolute_error));
  const mae = matched.reduce((total, row) => total + row.absolute_error, 0) / matched.length;
  status.textContent = items.length ? station + " · " + matched.length + "/" + items.length +
   " dự báo đã có số đo cùng giờ" + (matched.length ? " · MAE " + fmt(mae) + " µg/m³" : "") :
   "Chưa có lịch sử cho trạm " + station + ".";
  for (const row of items) {
   const tr = body.insertRow();
   for (const value of [row.forecast_time.replace("T", " "), fmt(row.predicted_pm25),
    fmt(row.actual_pm25), fmt(row.absolute_error), row.model_version]) {
    tr.insertCell().textContent = value;
   }
  }
  if (!items.length) {
   historyChart?.destroy();
   historyChart = undefined;
  }
  if (items.length) {
   try {
    await loadChart();
   } catch {
    return;
   }
   if (request !== historyRequest || activePage !== "history") return;
   const rows = [...items].reverse();
   const data = {
     labels: rows.map(row => observationTime(row.forecast_time)),
     datasets: [
      {label: "Quan trắc", data: rows.map(row => row.actual_pm25), borderColor: "#3679dc", backgroundColor: "#dceaff", tension: .18},
      {label: "Dự báo +1h", data: rows.map(row => row.predicted_pm25), borderColor: "#e49a13", backgroundColor: "#fff0c7", tension: .18}
     ]
   };
   if (historyChart) {
    historyChart.data = data;
    historyChart.update("none");
   } else {
    historyChart = new Chart($("historyChart"), {type: "line", data,
     options: {responsive: true, maintainAspectRatio: false,
      interaction: {mode: "index", intersect: false},
      scales: {x: {ticks: {maxTicksLimit: 14}}, y: {beginAtZero: true,
       title: {display: true, text: "PM2.5 (µg/m³)"}}}}});
   }
  }
 } catch {
  if (request !== historyRequest) return;
  historyChart?.destroy();
  historyChart = undefined;
  body.replaceChildren();
  status.textContent = "Chưa tải được lịch sử dự báo.";
 }
}
$("stationSelect")?.addEventListener("change", event => {
 selected = event.target.value;
 savePreferences();
 draw();
 refreshHistory();
});
$("modelSelect").addEventListener("change", event => {
 savePreferences();
 modelSelection += 1;
 historyRequest += 1;
 all = [];
 lastModel = undefined;
 draw();
 historyChart?.destroy();
 historyChart = undefined;
 $("historyRows")?.replaceChildren();
 setText("historyStatus", "Đang tải lịch sử…");
 setText("metrics", "Đang tải đánh giá…");
 setText("modelName", event.target.selectedOptions[0].textContent);
 $("updatedAt").textContent = "Đang tải dự báo…";
 refresh();
});
const pages = {
 "/": ["forecast", "Dự báo thời gian thực"],
 "/history": ["history", "Lịch sử dự báo"],
 "/evaluation": ["evaluation", "Đánh giá mô hình"],
};
const sidebarLinks = Array.from($("sidebarNav").querySelectorAll("a"));

function showPage(path) {
 const [page, title] = pages[path];
 if (page === activePage) return;
 activePage = page;
 main.dataset.page = page;
 historyRequest += 1;
 main.querySelectorAll("[data-view]").forEach(view => {
  view.hidden = view.dataset.view !== page;
 });
 $("stationFilter").hidden = page === "evaluation";
 sidebarLinks.forEach(link => {
  if (link.pathname === path) link.setAttribute("aria-current", "page");
  else link.removeAttribute("aria-current");
 });
 document.querySelector("h1").textContent = title;
 document.title = title + " · DA3";
 window.scrollTo(0, 0);
 draw();
 if (page === "history") refreshHistory();
 if (page === "evaluation") {
  if (lastModel && lastHealth) drawEvaluation(lastModel, lastHealth);
  showStationComparison();
 }
}

$("sidebarNav").addEventListener("click", event => {
 const link = event.target.closest("a");
 if (!link || event.defaultPrevented || event.button !== 0 ||
     event.metaKey || event.ctrlKey || event.shiftKey || event.altKey || !pages[link.pathname]) return;
 event.preventDefault();
 if (location.pathname === link.pathname) return;
 history.pushState(null, "", link.pathname);
 showPage(link.pathname);
});
window.addEventListener("popstate", () => {
 if (pages[location.pathname]) showPage(location.pathname);
});

$("refresh").addEventListener("click", refresh);
if (activePage === "evaluation") showStationComparison();
async function startDashboard() {
 try {
  const preferences = await get("/api/v1/preferences");
  selected = preferences.station || "";
  if (Array.from(modelSelect.options).some(option => option.value === preferences.model_key)) {
   modelSelect.value = preferences.model_key;
  }
 } catch {
  setText("preferenceStatus", "Chưa tải được lựa chọn đã lưu");
 }
 await refresh();
 setInterval(refresh, 5000);
}
startDashboard();
