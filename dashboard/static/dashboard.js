const guestMode = location.pathname.startsWith("/guest");
const guestThresholds = new Map();
const $ = id => document.getElementById(id);
const setText = (id, value) => { if ($(id)) $(id).textContent = value; };
let all = [];
let lastModel;
let lastHealth;
const main = document.querySelector("main[data-page]");
let activePage = main.dataset.page;
let selected = "";
const horizonSelect = $("horizonSelect");
const currentHours = () => horizonSelect.value;
const alertKey = station => "da3:threshold:" + $("dashboardLayout").dataset.userId + ":" + station;
const mapCoordinates = {
 Aotizhongxin: [116.407, 40.003], Changping: [116.230, 40.195], Dingling: [116.170, 40.287],
 Dongsi: [116.434, 39.952], Guanyuan: [116.361, 39.943], Gucheng: [116.225, 39.928],
 Huairou: [116.644, 40.394], Nongzhanguan: [116.473, 39.972], Shunyi: [116.720, 40.144],
 Tiantan: [116.434, 39.875], Wanliu: [116.315, 39.993], Wanshouxigong: [116.366, 39.867]
};
const mapButtons = new Map();
let comparisonRows = [];
let comparisonRequest = 0;
let comparisonPending = false;


const modelSelect = $("modelSelect");
let preferenceTimer;
let preferenceWrite = Promise.resolve();
function savePreferences() {
 if (guestMode) return;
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
const get = async (path, options) => {
 if (guestMode) path = path.replace("/api/v1/", "/api/guest/");
 const response = await fetch(path, {credentials: guestMode ? "omit" : "same-origin", cache: "no-store", ...options});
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
 setText("forecastColumn", "Dự báo +" + currentHours() + " giờ");
 drawMap(forecast);
 drawTwoStations();
 drawAlert(forecast);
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
 const test = (selected.startsWith("ridge-") ? metrics : null) || metrics.test_by_model?.find(row => row.model === selected) ||
  (metrics.selected_model === selected ? metrics.test : undefined);
 summary.textContent = (model.model_version ? "Phiên bản " + model.model_version + " · " : "") +
  (test ? "Tập test: MAE " + number(test.mae, 2) + " · RMSE " +
   number(test.rmse, 2) + " µg/m³ · R² " + number(test.r2, 3) : "Chưa có chỉ số tập test.");
 root.replaceChildren(summary);
 if (test?.baseline) {
  const baseline = document.createElement("p");
  baseline.textContent = "Mốc giữ nguyên PM2.5 · MAE " + number(test.baseline.mae, 2) +
   " · RMSE " + number(test.baseline.rmse, 2) + " µg/m³ · " + test.count + " mẫu test.";
  root.append(baseline);
 }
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
async function refresh(record = false) {
 if (guestMode) record = false;
 if (activePage === "about") return;
 if (activePage === "forecast" || activePage === "evaluation") refreshDiagnostics();
 if (refreshing || requestingLogin) return;
 refreshing = true;
 const selection = modelSelection;
 const key = $("modelSelect").value;
 const hours = currentHours();
 const params = new URLSearchParams(key ? {model: key, hours} : {hours});
 if (record && selected) params.set("station", selected);
 const forecastPath = record ? "/api/v1/forecasts/refresh?" : "/api/v1/forecasts/latest?";
 const options = record ? {method: "POST", headers: {"X-DA3-Forecast-Request": "1"}} : undefined;
 $("refresh").disabled = true;
 try {
  const [health, latest] = await Promise.all([
   get("/health"), get(forecastPath + params, options)
  ]);
  if (selection !== modelSelection) return;
  if (record) setText("refreshStatus", latest.activity_saved ? "Đã lưu vào lịch sử dự báo." : "Đã cập nhật dự báo. Chưa lưu được lịch sử.");
  const model = latest.model;
  lastModel = model;
  all = latest.forecasts || [];
  $("connection").textContent = health.consumer_connected ? "Phiên mô phỏng đang kết nối" : "Đang kết nối lại";
  if (guestMode && !all.length && activePage === "forecast") {
   $("connection").textContent = "Đang chờ dữ liệu trạm. Bạn có thể thử mục Dự báo rồi mở đáp án bên dưới.";
  }
  lastHealth = health;
  if (activePage === "evaluation") drawEvaluation(model, health);
  const stations = [...new Set(all.map(row => row.station))].sort();
  if (stations.length && $("stationSelect")) {
   if (!selected) selectStation(stations[0], false);
   $("stationSelect").replaceChildren(...[...new Set([...Object.keys(mapCoordinates), ...stations])].sort().map(station => new Option(station, station)));
   $("stationSelect").value = selected;
  }
  $("updatedAt").textContent = "Cập nhật " + localTime(Date.now(), {
   timeZone: "Asia/Ho_Chi_Minh", hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23"
  });
  draw();
  if (activePage === "history") await refreshHistory();
  if (activePage === "forecast" && comparisonPending) await updateComparison();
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
   script.onload = () => {
    Chart.defaults.color = "#b2c2d1";
    Chart.defaults.borderColor = "#344858";
    resolve();
   };
   script.onerror = () => { script.remove(); reject(Error("Chart.js")); };
   document.head.append(script);
  }).catch(error => { chartScript = undefined; throw error; });
 }
 return chartScript;
}

let historyChart;
let historyRequest = 0;

async function refreshHistory() {
 if (guestMode) return;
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
  const stored = $("historySource").value === "database";
  const hours = stored ? "1" : currentHours();
  const query = new URLSearchParams(stored ? {limit: "200"} : {hours});
  if (!stored && latest?.model_version) query.set("model_version", latest.model_version);
  const location = stored ? "/api/v1/forecasts/history/" : "/api/v1/verification/";
  const report = await get(location + encodeURIComponent(station) + "?" + query);
  const items = report.items.filter(row => stored || row.model_version === latest?.model_version)
   .sort((left, right) => right.forecast_time.localeCompare(left.forecast_time));
  if (request !== historyRequest) return;
  body.replaceChildren();
  const matched = items.filter(row => Number.isFinite(row.absolute_error));
  const mae = matched.reduce((total, row) => total + row.absolute_error, 0) / matched.length;
  const modelCounts = ["random_forest", "voting", "stacking"].map(key =>
   key.replace("_", " ") + ": " + items.filter(row => row.model_version.toLowerCase().includes(key)).length
  );
  status.textContent = items.length ? station + " · " + items.length + " dự báo · " +
   matched.length + "/" + items.length + " dự báo đã có số đo cùng giờ" +
   (stored ? " · " + modelCounts.join(" · ") : (matched.length ? " · MAE " + fmt(mae) + " µg/m³" : "")) :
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
    let data;
    if (stored) {
     const times = [...new Set(rows.map(row => row.forecast_time))].sort();
     const actualByTime = new Map();
     const modelValues = {random_forest: new Map(), voting: new Map(), stacking: new Map()};
     for (const row of rows) {
      if (row.actual_pm25 != null && !actualByTime.has(row.forecast_time)) actualByTime.set(row.forecast_time, row.actual_pm25);
      const key = ["random_forest", "voting", "stacking"].find(name => row.model_version.toLowerCase().includes(name));
      if (key) modelValues[key].set(row.forecast_time, row.predicted_pm25);
     }
     const series = [
      ["random_forest", "Random Forest", "#f5c581"],
      ["voting", "Voting Ensemble", "#9bd3ae"],
      ["stacking", "Stacking Ensemble", "#c6a7eb"]
     ];
     data = {labels: times.map(observationTime), datasets: [
      {label: "Quan trắc", data: times.map(time => actualByTime.get(time) ?? null), borderColor: "#8bc6ee", backgroundColor: "#dceaff", tension: .18},
      ...series.map(([key, label, color]) => ({label, data: times.map(time => modelValues[key].get(time) ?? null), borderColor: color, backgroundColor: color, tension: .18, spanGaps: false}))
     ]};
    } else {
     data = {labels: rows.map(row => observationTime(row.forecast_time)), datasets: [
      {label: "Quan trắc", data: rows.map(row => row.actual_pm25), borderColor: "#8bc6ee", backgroundColor: "#dceaff", tension: .18},
      {label: "Dự báo +" + hours + " giờ", data: rows.map(row => row.predicted_pm25), borderColor: "#f5c581", backgroundColor: "#fff0c7", tension: .18}
     ]};
    }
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
function selectStation(station, persist = true) {
 if (station !== selected) {
  selected = station;
  resetComparison();
  refreshStationOptions();
  if (activePage === "forecast") loadDemoCases();
  $("threshold").value = (guestMode ? guestThresholds.get(selected) : localStorage.getItem(alertKey(selected))) || "";
 }
 if (persist) {
  $("stationSelect").value = selected;
  savePreferences();
  draw();
  refreshHistory();
 }
}

function drawMap(forecast) {
 for (const [name, [longitude, latitude]] of Object.entries(mapCoordinates)) {
  let button = mapButtons.get(name);
  if (!button) {
   button = document.createElement("button");
   button.type = "button";
   button.className = "map-station";
   button.setAttribute("aria-label", name);
   button.style.left = (8 + (longitude - 116.17) / .55 * 84) + "%";
   button.style.top = (10 + (40.394 - latitude) / .527 * 80) + "%";
   button.onclick = () => selectStation(name);
   $("stationMap").append(button);
   mapButtons.set(name, button);
  }
  const row = all.find(item => item.station === name);
  button.title = name + " · Đo " + fmt(row?.observed_pm25) + " · Dự báo " + fmt(row?.predicted_pm25);
  button.setAttribute("aria-label", button.title);
  button.setAttribute("aria-pressed", String(name === selected));
  button.dataset.available = String(Boolean(row));
  const pm25 = row?.predicted_pm25;
  button.dataset.band = !Number.isFinite(pm25) ? "missing" :
   pm25 < 25 ? "low" : pm25 < 50 ? "medium" : pm25 < 100 ? "high" : "very-high";
 }
 setText("mapDetail", forecast
  ? selected + " · Quan trắc " + fmt(forecast.observed_pm25) + " lúc " + observationTime(forecast.observation_time) +
    " · Dự báo " + fmt(forecast.predicted_pm25) + " µg/m³ lúc " + observationTime(forecast.forecast_time)
  : (selected ? selected + " · Chưa có số liệu cho lần cập nhật này." : "Chọn một trạm."));
}

function drawAlert(forecast) {
 const threshold = Number((guestMode ? guestThresholds.get(selected) : localStorage.getItem(alertKey(selected))));
 const exceeded = Boolean(forecast && threshold > 0 && forecast.predicted_pm25 > threshold);
 $("alertStatus").classList.toggle("alert-exceeded", exceeded);
 setText("alertStatus", !threshold ? "Đặt ngưỡng để theo dõi dự báo mô phỏng." :
  !forecast ? "Chưa có dự báo để so với ngưỡng." :
  exceeded ? "Cảnh báo mô phỏng: dự báo " + fmt(forecast.predicted_pm25) + " vượt ngưỡng " + threshold + " µg/m³." :
  "Dự báo mô phỏng chưa vượt ngưỡng " + threshold + " µg/m³.");
}

$("thresholdForm").onsubmit = event => {
 event.preventDefault();
 if (!selected) return;
 const value = $("threshold").value;
 if (guestMode) guestThresholds.set(selected, value);
 else if (value) localStorage.setItem(alertKey(selected), value);
 else localStorage.removeItem(alertKey(selected));
 drawAlert(all.find(row => row.station === selected));
};

function renderComparison() {
 const body = $("compareRows");
 body.replaceChildren();
 for (const row of comparisonRows) {
  const tr = body.insertRow();
  for (const value of [row.label, fmt(row.predicted_pm25), fmt(row.actual_pm25), fmt(row.absolute_error)]) {
   tr.insertCell().textContent = value;
  }
 }
}

async function updateComparison() {
 if (!comparisonPending || !selected) return;
 const request = comparisonRequest;
 try {
  const query = new URLSearchParams({target: comparisonRows[0].forecast_time, hours: currentHours()});
  const {items} = await get("/api/v1/verification/" + encodeURIComponent(selected) + "?" + query);
  if (request !== comparisonRequest) return;
  comparisonRows = comparisonRows.map(row => {
   const match = items.find(item => item.forecast_time === row.forecast_time &&
    item.source_session_id === row.source_session_id && item.model_version === row.model_version);
   return match ? {...row, actual_pm25: match.actual_pm25, absolute_error: match.absolute_error} : row;
  });
  renderComparison();
  comparisonPending = comparisonRows.some(row => row.actual_pm25 == null);
  if (comparisonPending && diagnosticsSession && comparisonRows[0].source_session_id !== diagnosticsSession) {
   comparisonPending = false;
   setText("compareStatus", "Phiên replay đã đổi. Chạy lại để đối chiếu trong phiên hiện tại.");
  }
 } catch {}
}

$("compareModels").onclick = async () => {
 if (!selected) return;
 const request = ++comparisonRequest;
 const button = $("compareModels");
 button.disabled = true;
 setText("compareStatus", "Đang chạy các mô hình trên cùng một snapshot…");
 try {
  const {items, unavailable} = await get("/api/v1/comparison/" + encodeURIComponent(selected) + "?hours=" + currentHours());
  if (request !== comparisonRequest) return;
  comparisonRows = items;
  comparisonPending = !guestMode && items.length > 0;
  renderComparison();
  setText("compareStatus", (items.length ? "Dự báo tới " + observationTime(items[0].forecast_time) +
   (guestMode ? ". Không lưu kết quả so sánh." : ". Thực đo sẽ tự bổ sung khi đến đúng giờ trong cùng phiên.") : "Chưa nhận được dự báo.") +
   (unavailable.length ? " API chưa phản hồi: " + unavailable.join(", ") + "." : ""));
  await updateComparison();
 } catch {
  if (request === comparisonRequest) setText("compareStatus", "Chưa chạy được so sánh. Hãy thử lại.");
 } finally {
  if (request === comparisonRequest) button.disabled = false;
 }
};

function resetComparison() {
 comparisonRequest += 1;
 comparisonRows = [];
 comparisonPending = false;
 $("compareRows").replaceChildren();
 $("compareModels").disabled = !selected;
 $("compareModels").textContent = "So sánh mô hình +" + currentHours() + " giờ";
 setText("compareStatus", "Chọn trạm rồi chạy so sánh.");
}

$("mapHours").addEventListener("change", event => {
 horizonSelect.value = event.target.value;
 horizonSelect.dispatchEvent(new Event("change"));
});

function replaceRows(id, rows) {
 const body = $(id);
 body.replaceChildren();
 for (const values of rows) {
  const row = body.insertRow();
  for (const value of values) row.insertCell().textContent = value;
 }
}

function refreshStationOptions() {
 const stations = Object.keys(mapCoordinates).sort();
 const evaluation = $("evaluationStation");
 const evaluated = evaluation.value;
 evaluation.replaceChildren(...stations.map(station => new Option(station, station)));
 if (stations.includes(evaluated || selected)) evaluation.value = evaluated || selected;
}

let diagnosticsPending = false;
let recentStations = [];
let diagnosticsSession;
async function refreshDiagnostics() {
 if (diagnosticsPending) return;
 diagnosticsPending = true;
 try {
  const {stations, session} = await get("/api/v1/stations/diagnostics");
  diagnosticsSession = session;
  recentStations = stations;
  const byStation = new Map(stations.map(row => [row.station, row]));
  replaceRows("qualityRows", Object.keys(mapCoordinates).sort().map(station => {
   const row = byStation.get(station);
   return row ? [station, observationTime(row.latest_hour), row.missing_hours, row.duplicates,
    row.missing_pm25, row.last_25_present + "/25", row.last_25_valid + "/25"]
    : [station, "Chưa nhận", "—", "—", "—", "0/25", "0/25"];
  }));
  setText("qualityStatus", stations.length + "/12 trạm đã nhận dữ liệu trong phiên.");
  drawTwoStations();
 } catch {
  setText("qualityStatus", "Chưa tải được chất lượng dữ liệu.");
 } finally {
  diagnosticsPending = false;
 }
}

let twoStationChart;
let twoStationRequest = 0;
async function drawTwoStations() {
 if (activePage !== "forecast") return;
 const request = ++twoStationRequest;
 const stations = [$("firstStation").value, $("secondStation").value];
 if (stations.some(station => !station)) {
  twoStationChart?.destroy();
  twoStationChart = undefined;
  $("twoStationPlot").hidden = true;
  setText("twoStationStatus", "Chọn hai trạm khác nhau để xem biểu đồ.");
  return;
 }
 const times = new Set();
 const datasets = [];
 stations.forEach((station, index) => {
  const observations = recentStations.find(row => row.station === station)?.observations || [];
  const forecast = all.find(row => row.station === station);
  const color = index === 0 ? "#8bc6ee" : "#f5c581";
  const observed = new Map(observations.map(row => [row.hour, row.pm25]));
  const predicted = new Map();
  if (forecast && forecast.source_session_id === diagnosticsSession && observed.has(forecast.observation_time)) {
   predicted.set(forecast.observation_time, observed.get(forecast.observation_time));
   predicted.set(forecast.forecast_time, forecast.predicted_pm25);
  }
  for (const hour of [...observed.keys(), ...predicted.keys()]) times.add(hour);
  datasets.push({label: station + " · Quan trắc", data: observed, borderColor: color, pointRadius: 2});
  datasets.push({label: station + " · Dự báo +" + currentHours() + " giờ", data: predicted,
   borderColor: color, borderDash: [5, 4], pointRadius: 4, spanGaps: true});
 });
 const hours = [...times].sort();
 if (!hours.length) {
  twoStationChart?.destroy();
  twoStationChart = undefined;
  $("twoStationPlot").hidden = true;
  setText("twoStationStatus", "Đang chờ quan trắc của hai trạm.");
  return;
 }
 try {
  await loadChart();
  if (request !== twoStationRequest || activePage !== "forecast") return;
  const data = {
   labels: hours.map(observationTime),
   datasets: datasets.map(dataset => ({...dataset, data: hours.map(hour => dataset.data.get(hour) ?? null)}))
  };
  $("twoStationPlot").hidden = false;
  stations.forEach((station, index) => setText("legendStation" + index, station));
  const legendButtons = $("twoStationLegend").querySelectorAll("button");
  for (const button of legendButtons) {
   const index = Number(button.dataset.series);
   if (index % 2) button.textContent = "Dự báo +" + currentHours() + " giờ";
   button.setAttribute("aria-label", data.datasets[index].label);
   button.setAttribute("aria-pressed", String(twoStationChart?.isDatasetVisible(index) ?? true));
  }
  if (twoStationChart) {
   twoStationChart.data = data;
   twoStationChart.update("none");
  } else {
   twoStationChart = new Chart($("twoStationChart"), {type: "line", data, options: {
    responsive: true, maintainAspectRatio: false, animation: false,
    plugins: {legend: {display: false}},
    scales: {y: {beginAtZero: true, title: {display: true, text: "PM2.5 (µg/m³)"}}}
   }});
  }
  const pending = stations.filter((station, index) => station && !datasets[index * 2 + 1].data.size);
  setText("twoStationStatus", pending.length ? "Chưa có điểm dự báo khớp cửa sổ cho " + pending.join(", ") + "." : "");
 } catch {
  if (request === twoStationRequest) setText("twoStationStatus", "Chưa tải được biểu đồ.");
 }
}
$("twoStationLegend").addEventListener("click", event => {
 const button = event.target.closest("button[data-series]");
 if (!button || !twoStationChart) return;
 const index = Number(button.dataset.series);
 const visible = !twoStationChart.isDatasetVisible(index);
 twoStationChart.setDatasetVisibility(index, visible);
 button.setAttribute("aria-pressed", String(visible));
 twoStationChart.update("none");
});

const comparisonStationSelects = [$("firstStation"), $("secondStation")];
for (const select of comparisonStationSelects) {
 select.replaceChildren(new Option("Chọn trạm", ""), ...Object.keys(mapCoordinates).sort().map(name => new Option(name, name)));
 select.addEventListener("change", () => {
  for (const [index, input] of comparisonStationSelects.entries()) {
   const otherStation = comparisonStationSelects[1 - index].value;
   for (const option of input.options) {
    option.disabled = Boolean(otherStation) && option.value === otherStation;
   }
  }
  drawTwoStations();
 });
}

let demoCaseRequest = 0;
let lockedDemoCase;
async function loadDemoCases() {
 const request = ++demoCaseRequest;
 const cases = $("demoCase");
 cases.replaceChildren();
 resetDemo();
 if (!selected) {
  setText("demoStatus", "Chọn trạm để xem các thời điểm lịch sử.");
  return;
 }
 const query = new URLSearchParams({station: selected, hours: $("demoHours").value});
 try {
  const rows = await get("/api/v1/demo/cases?" + query);
  if (request !== demoCaseRequest) return;
  cases.replaceChildren(...rows.map(row => new Option(observationTime(row.observation_time), row.id)));
  resetDemo();
 } catch {
  if (request === demoCaseRequest) setText("demoStatus", "Chưa tải được dữ liệu lịch sử cho trạm này.");
 }
}
function resetDemo() {
 lockedDemoCase = undefined;
 $("lockDemoCase").disabled = !$("demoCase").value;
 $("revealDemoCase").disabled = true;
 replaceRows("demoRows", []);
 setText("demoStatus", $("demoCase").value ? "Sẵn sàng chốt dự báo." : "Chưa có thời điểm để chọn.");
}
function renderDemo(row) {
 replaceRows("demoRows", row.predictions.map(model => [
  model.label, fmt(model.pm25), fmt(row.actual_pm25),
  fmt(row.actual_pm25 == null ? null : Math.abs(model.pm25 - row.actual_pm25))
 ]));
 setText("demoStatus", row.station + " · Phát dự báo " + observationTime(row.observation_time) +
  " · Giờ mục tiêu " + observationTime(row.forecast_time) +
  (row.actual_pm25 == null ? " · Đã chốt dự báo." : " · Đã mở số đo gốc."));
}
$("demoHours").addEventListener("change", loadDemoCases);
$("demoCase").addEventListener("change", resetDemo);
$("lockDemoCase").onclick = async () => {
 const id = $("demoCase").value;
 const request = demoCaseRequest;
 $("lockDemoCase").disabled = true;
 try {
  const row = await get("/api/v1/demo/cases/" + id);
  if (request !== demoCaseRequest || id !== $("demoCase").value) return;
  lockedDemoCase = {id, row};
  renderDemo(row);
  $("revealDemoCase").disabled = false;
 } catch {
  if (request === demoCaseRequest && id === $("demoCase").value) {
   setText("demoStatus", "Chưa chốt được dự báo. Hãy thử lại.");
   $("lockDemoCase").disabled = false;
  }
 }
};
$("revealDemoCase").onclick = async () => {
 const locked = lockedDemoCase;
 if (!locked) return;
 $("revealDemoCase").disabled = true;
 try {
  const answer = await get("/api/v1/demo/cases/" + locked.id + "?reveal=true");
  if (locked === lockedDemoCase) renderDemo({...locked.row, actual_pm25: answer.actual_pm25});
 } catch {
  if (locked === lockedDemoCase) {
   $("revealDemoCase").disabled = false;
   setText("demoStatus", "Chưa tải được số đo gốc. Hãy thử lại.");
  }
 }
};

let directMetricsLoaded = false;
async function showDirectMetrics() {
 if (directMetricsLoaded) return;
 try {
  const horizons = await get("/api/v1/evaluation/direct");
  replaceRows("directMetricsRows", Object.entries(horizons).flatMap(([hours, scores]) =>
   [["Ridge", scores], ["Random Forest", scores.random_forest], ["Giữ nguyên PM2.5", scores.baseline]]
    .filter(([, score]) => score)
    .map(([label, score]) => [hours + " giờ", label, scores.count, fmt(score.mae), fmt(score.rmse)])));
  setText("directMetricsStatus", "");
  directMetricsLoaded = true;
 } catch {
  setText("directMetricsStatus", "Chưa tải được kết quả đánh giá 3 và 6 giờ.");
 }
}
$("thresholdEvaluationForm").onsubmit = async event => {
 event.preventDefault();
 const button = event.submitter;
 const station = $("evaluationStation").value;
 const hours = currentHours();
 const threshold = $("evaluationThreshold").value;
 const query = new URLSearchParams({hours, threshold});
 if (button) button.disabled = true;
 try {
  const {items} = await get("/api/v1/evaluation/threshold/" + encodeURIComponent(station) + "?" + query);
  replaceRows("thresholdEvaluationRows", items.map(row => [
   row.label, row.matched, row.hits, row.false_alarms, row.misses, row.correct_negatives
  ]));
  setText("thresholdEvaluationStatus", station + " · +" + hours + " giờ · Ngưỡng " + threshold +
   " µg/m³" + (items.length ? "." : " · Chưa có cặp dự báo và thực đo đã ghép."));
 } catch {
  replaceRows("thresholdEvaluationRows", []);
  setText("thresholdEvaluationStatus", "Chưa tính được kết quả vượt ngưỡng.");
 } finally {
  if (button) button.disabled = false;
 }
};

$("stationSelect")?.addEventListener("change", event => selectStation(event.target.value));
$("historySource").addEventListener("change", refreshHistory);
horizonSelect.addEventListener("change", () => {
 $("mapHours").value = currentHours();
 resetComparison();
 modelSelect.disabled = currentHours() !== "1";
 modelSelection += 1;
 historyRequest += 1;
 all = [];
 lastModel = undefined;
 draw();
 refresh();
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
 "/": ["about", "Giới thiệu"],
 "/forecast": ["forecast", "Dự báo PM2.5"],
 "/history": ["history", "Lịch sử dự báo"],
 "/evaluation": ["evaluation", "Đánh giá mô hình"],
};
const sidebarLinks = Array.from($("sidebarNav").querySelectorAll("a"));

function showPage(path) {
 const [page, title] = pages[path];
 if (page === activePage) return;
 const leavingAbout = activePage === "about";
 activePage = page;
 main.dataset.page = page;
 historyRequest += 1;
 main.querySelectorAll("[data-view]").forEach(view => {
  view.hidden = view.dataset.view !== page;
 });
 $("stationFilter").hidden = page === "evaluation";
 $("dashboardFilters").hidden = page === "about";
 $("connection").hidden = page === "about";
 sidebarLinks.forEach(link => {
  if (link.pathname === path) link.setAttribute("aria-current", "page");
  else link.removeAttribute("aria-current");
 });
 document.body.dataset.page = page;
 document.querySelector("h1").textContent = page === "about" ? "Chất lượng không khí Bắc Kinh" : title;
 $("heroDescription").textContent = $("heroDescription").dataset[page];
 document.querySelector(".hero-action").hidden = page !== "about";
 document.title = title + " · DA3";
 window.scrollTo(0, 0);
 if (page === "about") return;
 if (leavingAbout) refresh();
 draw();
 if (page === "history") refreshHistory();
 if (page === "forecast") loadDemoCases();
 if (page === "evaluation") {
  if (lastModel && lastHealth) drawEvaluation(lastModel, lastHealth);
  showStationComparison();
  showDirectMetrics();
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

$("refresh").addEventListener("click", () => refresh(true));
refreshStationOptions();
resetComparison();
if (activePage === "evaluation") {
 showStationComparison();
 showDirectMetrics();
}
async function startDashboard() {
 try {
  const preferences = guestMode ? {} : await get("/api/v1/preferences");
  if (guestMode && activePage === "forecast") {
   // The historical demo works even while the observation service is waking up.
   const stations = Object.keys(mapCoordinates).sort();
   $("stationSelect").replaceChildren(...stations.map(name => new Option(name, name)));
   selectStation(stations[0], false);
  } else {
   selectStation(preferences.station || "", false);
  }
  if (Array.from(modelSelect.options).some(option => option.value === preferences.model_key)) {
   modelSelect.value = preferences.model_key;
  }
 } catch {
  setText("preferenceStatus", "Chưa tải được lựa chọn đã lưu");
 }
 await refresh();
 if (activePage === "forecast" && !demoCaseRequest) loadDemoCases();
 setInterval(() => refresh(), 5000);
}
startDashboard();
