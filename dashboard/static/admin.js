const $ = id => document.getElementById(id);
const da3 = document.body.dataset.project === "DA3";
const paging = {users: {page: 1, request: 0}, logs: {page: 1, request: 0}};
let canDelete = false;
let deleting = false;
let exporting = false;
let appliedLogFilters = null;
let hasLogResults = false;
let logSource = "system";
const rowChecks = [];
let selectAll;
const picked = new Map();
const usersColumns = [["id", "ID Shared Auth"], ["username", "Tài khoản"], ["name", "Họ tên"],
 ["is_admin", "Quản trị"], ["created_at", "Ngày tạo"]];
const logColumns = da3
 ? [["station", "Trạm"], ["forecast_time", "Giờ mục tiêu"], ["model_version", "Mô hình"],
    ["predicted_pm25", "Dự báo PM2.5"], ["observed_pm25", "PM2.5 tại giờ nguồn"]]
 : [["created_at", "Thời điểm"], ["user_id", "ID Shared Auth"], ["activity", "Hoạt động"], ["label", "Nội dung"]];
const accountLogColumns = [["created_at", "Lúc cập nhật"], ["user_id", "ID Shared Auth"],
 ["station", "Trạm"], ["forecast_time", "Giờ mục tiêu"], ["model_version", "Mô hình"],
 ["hours", "Tầm dự báo (giờ)"], ["predicted_pm25", "Dự báo PM2.5"]];
const activityNames = {selection: "Phim đã chọn", search: "Tìm phim", movie: "Phim tương tự", user: "Hồ sơ MovieLens", favorites: "Gợi ý cá nhân"};

function format(key, value) {
 if (value == null) return "—";
 if (["created_at", "forecast_time", "observation_time"].includes(key)) {
  const raw = String(value);
  const timestamp = /(?:Z|[+-]\d{2}:\d{2})$/.test(raw) ? raw : raw.replace(" ", "T") + (da3 && key === "forecast_time" ? "+08:00" : "Z");
  const date = new Date(timestamp);
  return Number.isNaN(+date) ? raw : date.toLocaleString("vi-VN", {timeZone: "Asia/Ho_Chi_Minh"});
 }
 if (key === "is_admin") return value ? "Quản trị" : "Người dùng";
 if (key === "method") return {hybrid: "Hybrid", adjusted: "Adjusted Cosine"}[value] || value;
 if (key === "activity") return activityNames[value] || value;
 if (typeof value === "boolean") return value ? "Có" : "Không";
 if (typeof value === "number" && key.endsWith("pm25")) return value.toFixed(1);
 return String(value);
}

async function request(url, options) {
 const response = await fetch(url, {cache: "no-store", ...options});
 if (response.status === 401) window.location.assign("/login");
 const data = await response.json();
 if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Không xử lý được yêu cầu.");
 return data;
}

function updateDelete() {
 $("delete-logs").disabled = deleting || exporting || !canDelete || !picked.size;
 $("delete-all-logs").disabled = deleting || exporting || !canDelete;
 $("export-logs").disabled = exporting || deleting || !hasLogResults;
 $("selection-count").textContent = "Đã chọn " + picked.size + " / " + rowChecks.length + " bản ghi trên trang";
 for (const {box} of rowChecks) box.disabled = deleting;
 if (selectAll) {
  selectAll.disabled = deleting || !rowChecks.length;
  selectAll.checked = rowChecks.length > 0 && picked.size === rowChecks.length;
  selectAll.indeterminate = picked.size > 0 && picked.size < rowChecks.length;
 }
}

function render(kind, rows) {
 const table = $(kind + "-table");
 const columns = kind === "users" ? usersColumns : logSource === "account" ? accountLogColumns : logColumns;
 table.replaceChildren();
 const head = table.createTHead().insertRow();
 for (const label of [...(kind === "logs" && canDelete ? ["Chọn"] : []), ...columns.map(col => col[1])]) {
  const cell = document.createElement("th");
  cell.scope = "col";
  cell.textContent = label;
  head.append(cell);
 }
 if (kind === "logs" && canDelete) {
  selectAll = document.createElement("input");
  selectAll.type = "checkbox";
  selectAll.setAttribute("aria-label", "Chọn tất cả bản ghi trên trang");
  selectAll.onchange = () => {
   picked.clear();
   for (const {box, key, reference} of rowChecks) {
    box.checked = selectAll.checked;
    if (box.checked) picked.set(key, reference);
   }
   updateDelete();
  };
  head.cells[0].replaceChildren(selectAll, " Chọn tất cả");
 }
 const body = table.createTBody();
 for (const item of rows) {
  const row = body.insertRow();
  if (kind === "logs" && canDelete) {
   const reference = logSource === "account" ? {event_id: item.event_id} : da3
    ? {station: item.station, forecast_time: item.forecast_time, model_version: item.model_version}
    : {da4_user_id: item.da4_user_id, event_id: item.event_id};
   const key = JSON.stringify(reference);
   const box = document.createElement("input");
   box.type = "checkbox";
   box.setAttribute("aria-label", "Chọn bản ghi " + (item.event_id || item.station + " " + item.forecast_time));
   box.onchange = () => {
    if (box.checked) picked.set(key, reference);
    else picked.delete(key);
    updateDelete();
   };
   rowChecks.push({box, key, reference});
   row.insertCell().append(box);
  }
  for (const [key] of columns) {
   const cell = row.insertCell();
   cell.textContent = format(key, item[key]);
   if (kind === "users" && key === "id" && item.id) {
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = "Xem lịch sử";
    button.onclick = () => {
     if (da3) {
      $("logs-form").elements.source.value = "account";
      $("logs-form").elements.user_id.disabled = false;
     }
     $("logs-form").elements.user_id.value = item.id;
     document.getElementById("predictions").scrollIntoView({block: "start"});
     load("logs", 1);
    };
    cell.append(" ", button);
   }
  }
 }
}

async function load(kind, page) {
 const state = paging[kind];
 const revision = ++state.request;
 if (kind === "logs") {
  picked.clear();
  rowChecks.length = 0;
  selectAll = undefined;
  canDelete = false;
  hasLogResults = false;
  appliedLogFilters = null;
  updateDelete();
 }
 $(kind + "-status").textContent = "Đang tải…";
 $(kind + "-table").replaceChildren();
 $(kind + "-prev").disabled = true;
 $(kind + "-next").disabled = true;
 const params = new URLSearchParams(
  [...new FormData($(kind + "-form"))].filter(([, value]) => value.trim() !== "")
 );
 params.set("page", page);
 try {
  const data = await request("/api/admin/" + kind + "?" + params);
  if (revision !== state.request) return;
  const maxPage = Math.max(1, Math.ceil(data.total / data.size));
  if (page > maxPage) return load(kind, maxPage);
  state.page = page;
  if (kind === "logs") {
   logSource = params.get("source") || "system";
   canDelete = data.can_delete === true;
  }
  if (kind === "logs") {
   appliedLogFilters = params;
   hasLogResults = data.total > 0;
  }
  render(kind, data.items);
  if (kind === "users") {
   const admins = data.items.filter(account => account.is_admin === true).length;
   window.dispatchEvent(new CustomEvent("admin:accounts", {
    detail: {total: data.total, admins, members: data.items.length - admins},
   }));
  }
  if (kind === "logs") updateDelete();
  $(kind + "-status").textContent = data.total + " bản ghi" +
   (kind === "logs" && !canDelete ? " · CSDL đang cấp quyền xem." : "");
  $(kind + "-page").textContent = "Trang " + page + "/" + maxPage;
  $(kind + "-prev").disabled = page <= 1;
  $(kind + "-next").disabled = page >= maxPage;
 } catch (error) {
  if (revision === state.request) {
   $(kind + "-status").textContent = error.message;
   $(kind + "-page").textContent = "";
  }
 }
}

if (da3) {
 const filters = $("logs-form").elements;
 filters.source.onchange = () => {
  filters.user_id.disabled = filters.source.value !== "account";
  load("logs", 1);
 };
}
for (const kind of Object.keys(paging)) {
 $(kind + "-form").onsubmit = event => { event.preventDefault(); load(kind, 1); };
 $(kind + "-prev").onclick = () => load(kind, paging[kind].page - 1);
 $(kind + "-next").onclick = () => load(kind, paging[kind].page + 1);
 load(kind, 1);
}

$("delete-logs").onclick = async () => {
 if (deleting || !canDelete || !picked.size || !window.confirm("Xóa " + picked.size + " bản ghi đã chọn? Thao tác này không thể hoàn tác.")) return;
 const items = [...picked.values()];
 deleting = true;
 updateDelete();
 try {
  const data = await request(logSource === "account" ? "/api/admin/account-logs" : "/api/admin/logs", {
   method: "DELETE", headers: {"Content-Type": "application/json", "X-DA-Admin-Request": "1"},
   body: JSON.stringify({items, confirm: true})
  });
  $("delete-status").textContent = "Đã xóa " + data.deleted + " bản ghi.";
  await load("logs", paging.logs.page);
 } catch (error) {
  $("delete-status").textContent = error.message;
 } finally {
  deleting = false;
  updateDelete();
 }
};

function downloadHistoryCsv(filename, rows) {
 const csvCell = value => {
  const text = String(value ?? "");
  const safe = /^\s*[=+@-]|^[\t\r\n]/.test(text) ? "'" + text : text;
  return '"' + safe.replaceAll('"', '""') + '"';
 };
 const blob = new Blob(["\uFEFF", rows.map(row => row.map(csvCell).join(",")).join("\r\n")],
                       {type: "text/csv;charset=utf-8"});
 const link = document.createElement("a");
 link.href = URL.createObjectURL(blob);
 link.download = filename;
 link.click();
 setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}

$("export-logs").onclick = async () => {
 if (exporting || deleting || !hasLogResults ||
     !window.confirm("Tải CSV chứa tất cả bản ghi khớp bộ lọc hiện tại?")) return;
 const params = new URLSearchParams(appliedLogFilters);
 params.set("size", "100");
 const columns = logSource === "account" ? accountLogColumns : logColumns;
 const rows = [columns.map(([, label]) => label)];
 exporting = true;
 updateDelete();
 try {
  for (let page = 1, pages = 1; page <= pages; page++) {
   params.set("page", page);
   const result = await request("/api/admin/logs?" + params);
   if (page === 1) pages = Math.ceil(result.total / result.size);
   rows.push(...result.items.map(item => columns.map(([key]) => format(key, item[key]))));
  }
  if (rows.length > 1) downloadHistoryCsv("da3-lich-su.csv", rows);
  else $("delete-status").textContent = "Không còn bản ghi khớp bộ lọc.";
 } catch (error) {
  $("delete-status").textContent = error.message;
 } finally {
  exporting = false;
  updateDelete();
 }
};

$("delete-all-logs").onclick = async () => {
 if (deleting || exporting || !canDelete) return;
 const scope = logSource === "account" ? "lịch sử dự báo theo tài khoản DA3" : "lịch sử dự báo toàn hệ thống DA3";
 if (!window.confirm("Xóa toàn bộ " + scope + ", kể cả ngoài bộ lọc hiện tại? Thao tác này không thể hoàn tác.")) return;
 deleting = true;
 updateDelete();
 try {
  const result = await request("/api/admin/logs/all?" + new URLSearchParams({source: logSource}), {
   method: "DELETE", headers: {"Content-Type": "application/json", "X-DA-Admin-Request": "1"}, body: JSON.stringify({confirm: true})
  });
  $("delete-status").textContent = "Đã xóa " + result.deleted + " bản ghi.";
  await load("logs", 1);
 } catch (error) {
  $("delete-status").textContent = error.message;
 } finally {
  deleting = false;
  updateDelete();
 }
};
