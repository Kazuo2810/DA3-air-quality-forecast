const $=x=>document.getElementById(x);let chart,all=[],selected="";
const get=async p=>{let r=await fetch(p,{cache:"no-store"});if(!r.ok)throw Error(r.status);return r.json()};const fmt=x=>x==null?"--":Number(x).toFixed(1);
function draw(rows){$("stationCount").textContent=rows.length;$("observed").textContent=rows.length?fmt(rows[0].observed_pm25):"--";$("predicted").textContent=rows.length?fmt(rows[0].predicted_pm25):"--";$("forecastRows").innerHTML=rows.map(x=>"<tr><td>"+x.station+"</td><td>"+new Date(x.observation_time).toLocaleString("vi-VN")+"</td><td>"+fmt(x.observed_pm25)+"</td><td>"+fmt(x.predicted_pm25)+"</td></tr>").join("")||'<tr><td colspan="4">Chưa có dự báo - warming_up.</td></tr>';if(chart)chart.destroy();if(window.Chart)chart=new Chart($("forecastChart"),{type:"bar",data:{labels:rows.map(x=>x.station),datasets:[{label:"Quan trắc",data:rows.map(x=>x.observed_pm25),backgroundColor:"#4e91c7"},{label:"Dự báo +1h",data:rows.map(x=>x.predicted_pm25),backgroundColor:"#45b99a"}]},options:{responsive:true,maintainAspectRatio:false}})}

function showModelMetrics(model) {
 const root = $("metrics");
 const metrics = model.metrics || {};
 const selected = metrics.selected_model;
 const number = (value, digits) => Number.isFinite(value) ? value.toFixed(digits) : "—";
 const summary = document.createElement("p");
 const test = metrics.test;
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

async function refresh(){try{let [h,p,m]=await Promise.all([get("/health"),get("/api/v1/forecasts/latest"),get("/api/v1/model")]);all=p.forecasts||[];$("connection").textContent=h.consumer_connected?"Realtime đang kết nối":"Đang kết nối lại";$("warmup").textContent=all.length?"Đã có dự báo":"Warming up · "+h.buffer_ready_stations+" trạm đủ dữ liệu";$("modelName").textContent=m.metrics?.selected_model|| (m.loaded?"Đã nạp":"Chưa có model");$("systemStatus").textContent="Model: "+h.model_loaded+" | Consumer: "+h.consumer_connected+" | Session: "+(h.source_session_id||"--")+" | Sequence: "+(h.last_sequence??"--")+" | Lỗi: "+(h.last_error||"Không");showModelMetrics(m);let stations=[...new Set(all.map(x=>x.station))].sort();$("stationSelect").innerHTML='<option value="">Tất cả trạm</option>'+stations.map(x=>'<option>'+x+'</option>').join("");$("stationSelect").value=selected;draw(selected?all.filter(x=>x.station===selected):all)}catch(e){$("connection").textContent="API chưa phản hồi";$("warmup").textContent="Đang chờ dịch vụ: "+e.message}}
$("stationSelect").onchange=e=>{selected=e.target.value;draw(selected?all.filter(x=>x.station===selected):all)};refresh();setInterval(refresh,5000);

async function showStationComparison() {
 const panel = $("metrics").parentElement;
 const section = document.createElement("section");
 section.setAttribute("aria-label", "Đánh giá theo trạm");
 panel.append(section);
 try {
  const {items} = await get("/api/v1/model/station-metrics");
  if (!items.length) return;
  const table = document.createElement("table");
  const isCurrent = items.every(item => item.baseline === "current_pm25");
  table.createCaption().textContent = "Tập test theo trạm · baseline: PM2.5 " +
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
  section.textContent = "Chưa tải được kết quả đánh giá theo trạm.";
 }
}
showStationComparison();

let historyChart;
let historyRequest = 0;

async function refreshHistory() {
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
  const {items} = await get("/api/v1/forecasts/history/" + encodeURIComponent(station) + "?limit=48");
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
  historyChart?.destroy();
  historyChart = undefined;
  if (window.Chart && items.length) {
   const rows = [...items].reverse();
   historyChart = new Chart($("historyChart"), {
    type: "line",
    data: {
     labels: rows.map(row => row.forecast_time.replace("T", " ")),
     datasets: [
      {label: "Dự báo", data: rows.map(row => row.predicted_pm25), borderColor: "#147797"},
      {label: "Thực đo", data: rows.map(row => row.actual_pm25), borderColor: "#257d52"}
     ]
    },
    options: {responsive: true, maintainAspectRatio: false,
     scales: {y: {title: {display: true, text: "PM2.5 (µg/m³)"}}}}
   });
  }
 } catch {
  if (request !== historyRequest) return;
  historyChart?.destroy();
  historyChart = undefined;
  body.replaceChildren();
  status.textContent = "Chưa tải được lịch sử dự báo.";
 }
}
$("stationSelect").addEventListener("change", refreshHistory);
setInterval(() => { if (selected) refreshHistory(); }, 10000);
