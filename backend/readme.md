# CodeProbe 后端开发与环境变量配置

本目录包含 FastAPI 后端服务、PostgreSQL 业务迁移（Alembic）与 LangGraph 检查点初始化。由于 `.env` 与 `.alipay-sandbox.json` 已被 Git 忽略，新拉取代码后请按本文完成本地配置。

## 1. 快速初始化

```sh
cd backend
uv sync --locked
cp .env.example .env
```

随后按需修改 `backend/.env`（若尚未启动本机 PostgreSQL，请先在项目根目录执行 `docker compose -f compose.yaml -f composeDev.yaml up -d --wait postgres`）。

首次运行或有新迁移时，执行业务库与检查点库初始化（可重复执行）：

```sh
uv run --locked --env-file .env python migrateBusiness.py
uv run --locked --env-file .env python migrateCheckpoint.py
```

如需本地登录独立运营后台（`admin/`），创建或重置本地管理员账号：

```sh
uv run --locked --env-file .env python createAdmin.py siteAdmin
```

启动本地开发服务（自动加载 `.env` 并开启热重载）：

```sh
make dev
```

## 2. `backend/.env` 环境变量清单

> 切勿将真实密钥、线上数据库口令或 `backend/.env` 提交到 Git 仓库。生产环境配置请见 [生产部署说明](../deploy/productionDeployment.md) 与 [deploy/envProd.example](../deploy/envProd.example)。

### 2.1 基础与数据库配置

| 变量名 | 是否必填 | 默认值 / 本地示例 | 说明 |
| --- | --- | --- | --- |
| `BUSINESS_DATABASE_URL` | **必填** | `postgresql+psycopg://business:businessLocal@127.0.0.1:15432/codeprobe` | 业务库连接串；本地 Docker 容器初始化密码见 [initializeDatabase.sql](../initializeDatabase.sql) |
| `CHECKPOINT_DATABASE_URL` | **必填** | `postgresql://checkpoint:checkpointLocal@127.0.0.1:15432/codeprobe` | LangGraph 检查点库连接串，与业务库同实例按 schema 逻辑隔离 |
| `AUTH_APP_ORIGIN` | 推荐填写 | `http://127.0.0.1:5173,http://localhost:5173` | 允许访问用户端写接口的浏览器来源（逗号分隔），须与前端访问地址一致 |
| `ADMIN_APP_ORIGIN` | 可选 | `http://127.0.0.1:5174,http://localhost:5174` | 允许访问运营后台写接口的浏览器来源（逗号分隔），修改后台端口或域名时配置 |
| `UVICORN_HOST` | 可选 | `127.0.0.1` | `make dev` 启动 Uvicorn 的监听地址 |
| `UVICORN_PORT` | 可选 | `8000` | `make dev` 启动 Uvicorn 的监听端口 |
| `POINTS_QUOTE_SECRET` | 生产必填 / 本地推荐 | 用 `openssl rand -hex 32` 生成 | 积分报告解锁报价签名密钥；未设置时本机会派生临时密钥并打印警告，多 Worker 与生产环境必须显式配置 |

### 2.2 AI 模型与项目解析 / 深度诊断

| 变量名 | 是否必填 | 默认值 / 示例 | 说明 |
| --- | --- | --- | --- |
| `PROJECT_PARSE_ENABLED` | 可选 | `0` | 模型调用总开关；`0` 关闭，`1` 开启项目解析、简历识别与深度诊断模型调用 |
| `SILICONFLOW_BASE_URL` | 开启模型时必填 | `https://api.siliconflow.cn/v1` | OpenAI 兼容模型接口基地址 |
| `PROJECT_PARSE_MODEL` | 开启模型时必填 | `zai-org/GLM-5.3-Flash` | 调用的模型名称 |
| `SILICONFLOW_API_KEY` | 开启模型时必填 | 留空 | 模型服务商 API Key |
| `CLAIM_PREEXTRACT_ENABLED` | 可选 | `1` | 保存项目后是否在后台预提取技术考察点；设 `0` 可关闭 |

### 2.3 支付宝网页收款配置

| 变量名 | 是否必填 | 默认值 / 示例 | 说明 |
| --- | --- | --- | --- |
| `ALIPAY_ENABLED` | 可选 | `0`（不调试支付建议关） | 在线支付功能开关；`1` 开启，`0` 关闭 |
| `ALIPAY_ENV` | 开启支付时必填 | `sandbox` | `sandbox` 读取 `backend/.alipay-sandbox.json`；`production` 读取下方正式环境变量 |
| `ALIPAY_RETURN_URL` | 可选 | 默认取 `AUTH_APP_ORIGIN` 首项 + `/payments/alipay/return` | 支付完成后前端回跳地址 |
| `ALIPAY_NOTIFY_URL` | 生产推荐必填 | 留空 | 支付宝异步通知回调地址（需以 `http://` 或 `https://` 开头） |
| `ALIPAY_APP_ID` | `production` 必填 | 留空 | 支付宝正式应用 APPID |
| `ALIPAY_APP_PRIVATE_KEY` | `production` 必填 | 留空 | 应用私钥（不带 PEM 头尾的原始单行字符串） |
| `ALIPAY_ALIPAY_PUBLIC_KEY` | `production` 必填 | 留空 | 支付宝公钥（不带 PEM 头尾的原始单行字符串） |
| `ALIPAY_SELLER_ID` | 可选 | 留空 | 收款方商户 UID（回调核验用） |
| `ALIPAY_SELLER_EMAIL` | 可选 | 留空 | 收款方支付宝账号（回调核验用） |
| `ALIPAY_GATEWAY_URL` | 可选 | `https://openapi.alipay.com/gateway.do` | 支付宝网关地址 |
| `ALIPAY_GATEWAY_TIMEOUT_SECONDS` | 可选 | `15` | 支付宝 SDK 单次请求超时秒数（最小 3） |
| `ALIPAY_ASYNC_TIMEOUT_SECONDS` | 可选 | `18` | 异步封装调用支付宝网关的总超时秒数 |

> **沙箱文件说明**：`backend/.alipay-sandbox.json` 同样被 `backend/.gitignore` 忽略。如果本机不联调支付宝支付，请将 `ALIPAY_ENABLED=0`；若需联调沙箱，需在 `backend/` 下放置 `.alipay-sandbox.json`，其中 `appIds[0]` 须包含 `appId`、`appPrivatePkcsKey`（PKCS#1 原始密钥，不含 PEM 头尾）和 `alipayPublicKey`。

### 2.4 本地调试与追踪（默认关闭）

| 变量名 | 是否必填 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `LANGSMITH_TRACING_ENABLED` | 可选 | `0` | 设 `1` 且配置了 `LANGSMITH_API_KEY` 时启用 LangSmith 链路追踪 |
| `LANGSMITH_PROJECT` | 可选 | `codeprobe-dev` | LangSmith 项目名称 |
| `LANGSMITH_API_KEY` | 可选 | 留空 | LangSmith API Key |
| `RESUME_DEBUG_PAYLOAD` | 可选 | 未设置 | 仅在 `CODEPROBE_LOCAL_DEV=1`（`make dev` 自动注入）且设为 `1` 时输出简历解析调试信息 |

## 3. 本地最小可运行示例

不接入外部模型与支付宝时，可直接用下面配置跑通登录、项目管理、积分与运营后台联调：

```dotenv
BUSINESS_DATABASE_URL=postgresql+psycopg://business:businessLocal@127.0.0.1:15432/codeprobe
CHECKPOINT_DATABASE_URL=postgresql://checkpoint:checkpointLocal@127.0.0.1:15432/codeprobe
AUTH_APP_ORIGIN=http://127.0.0.1:5173,http://localhost:5173
ADMIN_APP_ORIGIN=http://127.0.0.1:5174,http://localhost:5174
UVICORN_HOST=127.0.0.1
UVICORN_PORT=8000
POINTS_QUOTE_SECRET=replace-with-32-byte-random-hex
PROJECT_PARSE_ENABLED=0
ALIPAY_ENABLED=0
```
