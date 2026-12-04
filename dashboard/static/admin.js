const $ = id => document.getElementById(id);
const da3 = document.body.dataset.project === "DA3";
const paging = {users: {page: 1, request: 0}, logs: {page: 1, request: 0}};
let canDelete = false;
let deleting = false;
const picked = new Map();
const usersColumns = [["id", "ID Shared Auth"], ["username", "Tài khoản"], ["name", "Họ tên"],
 ["is_admin", "Quản trị"], ["created_at", "Ngày tạo"]];
const logColumns = da3
 ? [["station", "Trạm"], ["forecast_time", "Giờ mục tiêu"], ["model_version", "Mô hình"],
    ["predicted_pm25", "Dự báo PM2.5"], ["observed_pm25", "PM2.5 tại giờ nguồn"]]
 : [["created_at", "Thời điểm UTC"], ["user_id", "ID Shared Auth"], ["activity", "Hoạt động"], ["label", "Nội dung"]];
const activityNames = {search: "Tìm phim", movie: "Phim tương tự", user: "Hồ sơ MovieLens", favorites: "Gợi ý cá nhân"};

function format(key, value) {
 if (value == null) return "—";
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
 $("delete-logs").disabled = deleting || !canDelete || !picked.size;
}

function render(kind, rows) {
 const table = $(kind + "-table");
 const columns = kind === "users" ? usersColumns : logColumns;
 table.replaceChildren();
 const head = table.createTHead().insertRow();
 for (const label of [...(kind === "logs" && canDelete ? ["Chọn"] : []), ...columns.map(col => col[1])]) {
  const cell = document.createElement("th");
  cell.scope = "col";
  cell.textContent = label;
  head.append(cell);
 }
 const body = table.createTBody();
 for (const item of rows) {
  const row = body.insertRow();
  if (kind === "logs" && canDelete) {
   const reference = da3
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
   row.insertCell().append(box);
  }
  for (const [key] of columns) {
   const cell = row.insertCell();
   cell.textContent = format(key, item[key]);
   if (!da3 && kind === "users" && key === "id" && item.id) {
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = "Xem lịch sử";
    button.onclick = () => {
     $("logs-form").elements.user_id.value = item.id;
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
  canDelete = false;
  updateDelete();
 }
 $(kind + "-status").textContent = "Đang tải…";
 $(kind + "-table").replaceChildren();
 $(kind + "-prev").disabled = true;
 $(kind + "-next").disabled = true;
 const params = new URLSearchParams(new FormData($(kind + "-form")));
 params.set("page", page);
 try {
  const data = await request("/api/admin/" + kind + "?" + params);
  if (revision !== state.request) return;
  const maxPage = Math.max(1, Math.ceil(data.total / data.size));
  if (page > maxPage) return load(kind, maxPage);
  state.page = page;
  if (kind === "logs") canDelete = data.can_delete === true;
  render(kind, data.items);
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

for (const kind of Object.keys(paging)) {
 $(kind + "-form").onsubmit = event => { event.preventDefault(); load(kind, 1); };
 $(kind + "-prev").onclick = () => load(kind, paging[kind].page - 1);
 $(kind + "-next").onclick = () => load(kind, paging[kind].page + 1);
 load(kind, 1);
}

$("delete-logs").onclick = async () => {
 if (deleting || !canDelete || !picked.size || !window.confirm("Xóa " + picked.size + " bản ghi đã chọn?")) return;
 const items = [...picked.values()];
 deleting = true;
 updateDelete();
 try {
  const data = await request("/api/admin/logs", {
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
