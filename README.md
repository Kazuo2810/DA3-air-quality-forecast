# DA3 - Air Quality Forecast Platform

Dự báo PM2.5 sau 1 giờ cho 12 trạm Beijing Multi-Site bằng Random Forest, Voting Ensemble và Stacking Ensemble.

## Huấn luyện (Windows)

1. Tạo môi trường: `python -m venv .venv`
2. Kích hoạt: `.venv\\Scripts\\Activate.ps1`
3. Cài gói: `pip install -r requirements.txt`
4. Tải dữ liệu: `python training/download_dataset.py`
5. Tạo feature: `python training/prepare_training_data.py`
6. Huấn luyện: `python training/train_models.py`
7. Đánh giá: `python training/evaluate.py`

Bộ dữ liệu sử dụng là Beijing Multi-Site Air Quality từ UCI, gồm dữ liệu theo giờ của 12 trạm quan trắc từ 01/03/2013 đến 28/02/2017.

## Chạy

`uvicorn app.main:app --reload --port 8100`

Dashboard: http://127.0.0.1:8100/ ; API docs: /docs

## Render

Repository dùng branch `main`, root directory để trống. Blueprint `render.yaml` mô tả Gateway/Dashboard và ba Model API độc lập.

- Gateway build: `pip install -r requirements-gateway.txt`; start: `uvicorn app.main:app --host 0.0.0.0 --port $PORT`; health: `/health`.
- Mỗi Model API build: `pip install -r requirements-model.txt`; start: `uvicorn app.model_api:app --host 0.0.0.0 --port $PORT`; health: `/health`.
- Gateway dùng `DA3_MODEL_API_URLS` (JSON map 3 model URLs) và `DA3_MODEL_API_TOKENS` (JSON map token tương ứng). Mỗi API cần `MODEL_KEY` và `MODEL_API_TOKEN` riêng.
- Gateway cần `DA3_DATABASE_URL`, OAuth client `da3-web`, `PUBLIC_BASE_URL` và các biến Shared Auth. Secrets chỉ đặt trong Render Environment.
- `DA3_MIGRATIONS_ENABLED=0` chỉ dùng sau khi schema/role đã được provision bằng tài khoản có quyền phù hợp.

## GitHub Actions

Workflow `.github/workflows/train-models.yml` tự tải dữ liệu UCI, tiền xử lý, huấn luyện ba mô hình, đánh giá và commit các tệp mô hình vào `artifacts/`.


## Shared Auth
DA3 uses the central Identity Provider through OAuth 2.0 Authorization Code + PKCE. The web service stores the access token in an HttpOnly cookie and introspects it with the IdP before serving dashboard APIs. Set `AUTH_SERVICE_URL`, `IDP_ISSUER`, `OAUTH_CLIENT_ID`, `OAUTH_CLIENT_SECRET`, `OAUTH_REQUIRED_SCOPE`, `PUBLIC_BASE_URL` and `COOKIE_SECURE` in Render.

DA3 has its own application user UUID, mapped from the central `(issuer, subject)` in `da3_app_users`.
`GET/PUT /api/v1/preferences` stores station/model choices against that local ID.
Configure `DA3_DATABASE_URL` for `da3_database` with a dedicated runtime role; keep the IdP database separate.
The web service shares a bounded connection pool between local users and forecast history.
Disable startup migrations with `DA3_MIGRATIONS_ENABLED=0` after privileged provisioning.

The deployed architecture uses a Gateway/Dashboard plus three independent Model API services.
Each Model API selects its own artifact with `MODEL_KEY` and requires its own `MODEL_API_TOKEN`.
Use `requirements-model.txt` for lean model-only deployments; full Gateway dependencies are in `requirements.txt`.

See [architecture and requirement mapping](docs/architecture.md) for responsibilities, independent training,
database privileges, limitations, verification and corrections to the original PDF.
\n## Blueprint và dịch vụ hiện có\n\n`render.yaml` là cấu hình Blueprint trong repository. Các service đang tồn tại được tạo trực tiếp trên Render; cập nhật YAML không tự thay đổi service trực tiếp nếu chưa liên kết/đồng bộ Blueprint. Trước khi áp dụng Blueprint cần xem plan để tránh tạo tài nguyên trùng.\n