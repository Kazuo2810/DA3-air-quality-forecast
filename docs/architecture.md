# DA3 — kiến trúc mô đun và đối chiếu yêu cầu

## Ranh giới triển khai

| Mô đun | Trách nhiệm | Dữ liệu/cấu hình riêng |
|---|---|---|
| Shared Auth | Đăng ký, mật khẩu, đăng nhập, phiên SSO, thu hồi phiên | Database `shared_auth`; đăng ký client từng dự án |
| DA3 Gateway + Dashboard | Tiêu thụ observation, tạo feature, gọi mô hình, phục vụ giao diện | Client `da3-web`; database `da3_database`; user ID nội bộ |
| Random Forest API | Nạp và chạy artifact Random Forest | `MODEL_KEY=random_forest`, artifact và service token riêng |
| Voting API | Nạp và chạy Voting | `MODEL_KEY=voting`, artifact và service token riêng |
| Stacking API | Nạp và chạy Stacking | `MODEL_KEY=stacking`, artifact và service token riêng |
| Observation Simulator | Replay dữ liệu quan trắc UCI theo luồng dùng chung | Session/sequence của nguồn; không phải cảm biến trực tiếp |

```mermaid
flowchart TD
    UI["Dashboard"] --> GW["DA3 Gateway"]
    GW --> IDP["Shared Auth"]
    GW --> DB["da3_database"]
    SOURCE["Observation Simulator"] --> GW
    GW --> RF["Random Forest API"]
    GW --> VOTE["Voting API"]
    GW --> STACK["Stacking API"]
```

Các API mô hình không truy cập mật khẩu, database xác thực hoặc database nghiệp vụ.
Gateway quyết định khi nào đọc/ghi dữ liệu; model API chỉ nhận feature đã kiểm tra và trả dự đoán.
Các database độc lập về logic trên cùng một máy chủ PostgreSQL; không tuyên bố cách ly máy chủ vật lý.

## Một danh tính chung, nhiều tài khoản ứng dụng

1. Trình duyệt chuyển đến Shared Auth bằng Authorization Code + S256 PKCE.
2. Shared Auth tái sử dụng phiên trung tâm còn hiệu lực. Mỗi dự án có client, scope và callback riêng.
3. Gateway đổi code ở backend, lưu access token trong cookie HttpOnly/Secure/SameSite=Lax.
4. Mỗi request được introspect để kiểm tra phiên hiện hành; DA3 kiểm tra `client_id`, scope và subject.
5. `UserStore.resolve()` ánh xạ `(identity_issuer, identity_subject)` sang UUID riêng tại `da3_app_users.id`.
6. `/api/auth/me` trả `id` nội bộ, `identity_subject`, `identity_issuer` và `client_id` tách biệt.
7. `da3_user_preferences.user_id` tham chiếu ID nội bộ; lựa chọn trạm/mô hình thuộc từng người dùng.

Không liên kết bằng tên đăng nhập hoặc email, không lưu mật khẩu tại DA3, không tạo khóa ngoại qua database IdP.
Lịch sử quan trắc/dự báo là dữ liệu chung của trạm; không biến dữ liệu chung thành lịch sử cá nhân giả.

## Database và quyền

- `Database` quản lý pool 1–4 kết nối mặc định, checkout timeout 5 giây, statement timeout 5 giây, lock timeout 3 giây.
- `ForecastHistory` và `UserStore` dùng cùng pool của riêng DA3, truy vấn tham số hóa.
- Role `da3_runtime`: SELECT/INSERT lịch sử; SELECT/INSERT/UPDATE người dùng và tùy chọn; không có quyền quản trị role/database.
- Migration thêm bảng/index bằng advisory lock, không xóa lịch sử hoặc đổi ID cũ.
- Sau provisioning, chỉ giữ URL của role runtime trên web service, tắt migration khi khởi động. Credential quản trị không được giữ trong runtime.
- `DA3_DB_POOL_MAX` áp dụng theo process; chạy nhiều worker phải tính tổng kết nối.

## Train, deploy và bảo trì

Train riêng: `python training/train_models.py --model random_forest` (hoặc `voting`, `stacking`).
Workflow `train-models.yml` cũng cho chọn từng mô hình; xuất artifact + metrics theo mô hình.
Huấn luyện đủ các mô hình vẫn hỗ trợ so sánh validation, chọn mô hình và báo cáo test.

Mỗi Model API chạy `uvicorn app.model_api:app --host 0.0.0.0 --port $PORT` với `MODEL_KEY` riêng.
Build Model API có thể dùng `pip install -r requirements-model.txt`; Gateway dùng `requirements.txt`.
scikit-learn được cố định bằng phiên bản của artifact hiện có để tránh lệch train/serve.
Startup chỉ nạp artifact; không train hoặc tải toàn bộ dữ liệu UCI.

Model API có `/health`, `/model`, `/predict`, `/predict/batch`, `/evaluation`.
Các endpoint mô hình ngoài health yêu cầu service token. Gateway kiểm tra tên/phiên bản model và số lượng dự đoán.
Thay một artifact và triển khai service tương ứng không yêu cầu đổi client đăng nhập hoặc schema database.
Vẫn dùng chung repository và feature contract; thay đổi contract/dependencies chung cần kiểm thử phối hợp.

## Tối ưu và minh chứng

- Một batch cho nhiều trạm thay vì gọi từng trạm; model tải một lần khi startup.
- Cache theo session/sequence và khóa từng mô hình để tránh tính trùng khi nhiều người cùng chọn.
- Buffer có giới hạn; WebSocket + HTTP backfill; loại event trùng; reconnect lùi theo cấp số nhân.
- Lưu DB ngoài event loop, insert chống trùng, giới hạn truy vấn lịch sử và index theo trạm/thời gian.
- Người dùng nội bộ chỉ cập nhật `last_seen_at` tối đa khoảng 5 phút/lần, trừ khi hồ sơ thay đổi.
- `/health` là liveness; `/ready` kiểm tra model/consumer/buffer/dữ liệu mới, không làm restart dịch vụ chỉ vì warming up.
- `/api/v1/operations` chỉ cho admin: thống kê p50/p95 trên tối đa 512 request gần nhất và pool. Dữ liệu mất khi restart; không coi là giám sát dài hạn.
- `tools/benchmark_apis.py` đo HTTPS batch và từng mẫu với feature tổng hợp; không dùng để tuyên bố độ chính xác.

MAE/RMSE/R² trong `artifacts/metrics.json` là kết quả được lưu từ pipeline hiện có.
Random Forest có RMSE test khoảng 21,51; Stacking khoảng 21,89. Stacking được chọn theo validation,
không được dùng test để chọn lại rồi tuyên bố test còn độc lập. Ensemble không luôn tốt hơn Random Forest.
`metrics_by_station.json` chứa baseline và chỉ số từng trạm; cần phân biệt model được chọn khi train với model đang phục vụ.

## Điều chỉnh so với da3.pdf

Bản PDF 47 trang mô tả giai đoạn API và model chung một Web Service (trang 38–46).
Kiến trúc hiện tại bổ sung ba Model API riêng, database riêng, Shared Auth và tài khoản nội bộ DA3.
Không dùng tên “realtime” để khẳng định dữ liệu môi trường hiện tại: đây là replay dữ liệu lịch sử theo thời gian thực mô phỏng.
Trang 44 của PDF có tiêu đề “không dùng HTML/JavaScript” trái với nội dung Jinja2/HTML/JavaScript; triển khai hiện tại vẫn dùng các công nghệ đó.

## Kiểm thử và giới hạn

CI chạy PostgreSQL 18 riêng để kiểm thử ánh xạ đồng thời, phân tách tùy chọn, migration và quyền role hạn chế.
Unit/API tests kiểm tra PKCE, state, client/scope sai, thiếu subject, lỗi DB, chống ghi khác origin,
feature/model API, cache và readiness. Báo cáo hoàn thành chỉ ghi kết quả quan sát được, không suy ra từ việc có file test.

Gói Free có cold start; ba Model API tiết kiệm RAM theo tiến trình nhưng tăng số lần gọi mạng và số dịch vụ phải đánh thức.
Không xem số service nhiều hơn là tự động tối ưu hơn. Dùng benchmark có ngày đo, số mẫu và giới hạn để giải thích lựa chọn.

## Phát hành và cập nhật một mô hình

Trong GitHub Actions, chạy **Train air-quality models** và chọn một trong ba
mô hình. Workflow kiểm tra artifact, giữ bản tải về của lượt chạy và tạo một
GitHub Release với bundle, schema, chỉ số của chính mô hình và `SHA256SUMS`.

Để chuyển phiên bản, cấu hình `MODEL_RELEASE_URL` và `MODEL_RELEASE_SHA256`
trên dịch vụ Model API tương ứng. Startup xác minh SHA-256 trước khi nạp model.
Gateway và các Model API còn lại tiếp tục dùng cấu hình riêng. Kiểm tra
`/health` và `model_version` sau khi cập nhật. Có thể quay lại bundle trước bằng
cặp URL/checksum tương ứng. Khi để trống URL, dịch vụ dùng artifact tích hợp
trong repository. Luồng thử nghiệm vẫn dùng replay quan trắc lịch sử.

Gateway tái sử dụng kết nối HTTPS giữa các batch và đóng các client khi dừng.
Nếu deploy Gateway ở chế độ remote, `requirements-gateway.txt` đủ để chạy
gateway và tạo feature. `requirements-model.txt` dùng cho Model API.
`requirements.txt` cài cả hai để chạy thử hoặc huấn luyện. Cấu hình build hiện
hữu cũng chấp nhận tệp tổng hợp này.

## Đối chiếu replay và dự báo 3–6 giờ

Dashboard chụp cùng một snapshot khi so sánh Random Forest, Voting, Stacking
và mốc giữ nguyên số đo PM2.5. Dự báo được đối chiếu với số đo gốc theo phiên,
trạm và giờ mục tiêu. Số đo thiếu được bỏ qua; bảng và biểu đồ hiển thị MAE trên
các cặp đã ghép. Đối chiếu theo phiên dùng bộ nhớ giới hạn của Gateway; người
dùng vẫn có thể mở lịch sử dự báo 1 giờ đã lưu trong PostgreSQL.

Với 3 và 6 giờ, Model API Random Forest cũng cung cấp hai mô hình Ridge trực
tiếp, mỗi mô hình được fit và đánh giá riêng. Gateway chọn chúng theo khoảng
dự báo. Chạy `python training/download_dataset.py` rồi
`python -m training.train_horizons` để tái tạo `artifacts/direct_horizons.json`.
Tập huấn luyện chứa nhãn trước 2016-01-01; gốc dự báo trên tập test bắt đầu từ
2016-09-01. Nhãn ở giờ mục tiêu lấy từ số đo gốc, bỏ mẫu thiếu nhãn.

| Khoảng | Mẫu test | MAE Ridge / mốc giữ nguyên | RMSE Ridge / mốc giữ nguyên |
|---|---:|---:|---:|
| 3 giờ | 51.027 | 24,49 / 24,93 | 42,74 / 45,92 |
| 6 giờ | 50.991 | 37,12 / 38,45 | 59,39 / 66,13 |

Đơn vị MAE và RMSE là µg/m³. Tin cảnh báo chỉ xuất hiện trong dashboard khi
dự báo mô phỏng vượt ngưỡng. Ngưỡng được lưu theo tài khoản, theo trạm trên
trình duyệt đang dùng. Bản đồ dùng lưới tọa độ xấp xỉ, với 12 vị trí từ
[bảng S1 của Zhang và cộng sự](https://aaqr.org/articles/aaqr-20-03-baq-0108_suppl.pdf#page=6).

## Trang quản trị

`/admin` chỉ mở khi Shared Auth xác nhận quyền quản trị của phiên DA3.
Danh sách tài khoản được truy vấn từ Shared Auth. Lịch sử dự báo PostgreSQL
có bộ lọc trạm, phiên bản mô hình, ngày mục tiêu và phân trang. Dự báo chung
của trạm không được gán cho tài khoản. Xóa theo lô chỉ thực thi nếu role CSDL
có quyền DELETE trên bảng lịch sử, với xác nhận và rollback nếu thiếu một bản
ghi. Cấu hình runtime DA3 hiện hành chỉ có quyền đọc/ghi thêm lịch sử.

## So sánh trạm, mô hình và chất lượng nguồn

- Trang Dự báo có bản đồ tô màu theo PM2.5 dự báo, đồng bộ với mốc 1/3/6 giờ, và biểu đồ hai trạm trên cùng trục giờ. Màu trên bản đồ biểu thị nồng độ, không dùng làm phân loại AQI.
- Chế độ “Dự báo rồi mở đáp án” dùng các giờ mẫu cách đều trong tập kiểm tra, tối đa sáu mẫu mỗi trạm và khoảng dự báo. API trả dự báo đã tính trước, rồi cung cấp số đo gốc khi người dùng chọn mở đáp án. Tính lại bundle Random Forest, điểm đánh giá và các mẫu demo bằng `python -m training.train_horizons` sau khi tải bộ dữ liệu UCI.
- Cùng hai tập kiểm tra ở trên, Random Forest trực tiếp đạt MAE/RMSE lần lượt 24,24/43,07 µg/m³ ở 3 giờ và 36,39/60,29 µg/m³ ở 6 giờ. Random Forest có MAE thấp hơn Ridge ở hai mốc, còn Ridge có RMSE thấp hơn. Dashboard tiếp tục dùng Ridge cho bảng dự báo xa mặc định và chạy cả hai trong phần so sánh.
- Đánh giá vượt ngưỡng dùng điều kiện “lớn hơn ngưỡng” cho cả dự báo và số đo. Chỉ các cặp đã ghép trong bộ nhớ của phiên hiện tại được đếm. Các mô hình có thể có số cặp khác nhau tùy theo số lần chạy dự báo.
- Bảng chất lượng nguồn đếm giờ trống và giờ trùng trong bộ đệm từng trạm, đồng thời tách số giờ đã nhận khỏi số giờ có PM2.5 hợp lệ trong 25 giờ gần nhất của trạm. Chỉ số mô tả dữ liệu gốc trước khi tiền xử lý.
