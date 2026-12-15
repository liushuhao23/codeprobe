# 日常开发：数据库在 Docker，前后端在本机

正式服务器的双入口部署见 [生产部署说明](deploy/productionDeployment.md)。下文配置只用于本机开发和验收。

## 首次拉取配置清单（Git 忽略文件）

仓库已忽略含密钥、本机路径或服务器地址的配置文件，新拉取代码后请按需参考模板在本地创建（切勿提交真实密钥）：

| 本地文件 | 场景 | 模板与详细说明 |
| --- | --- | --- |
| `backend/.env` | **本地开发必填** | 复制 [backend/.env.example](backend/.env.example) 为 `backend/.env`；完整变量说明见 [后端配置说明](backend/readme.md) |
| `backend/.alipay-sandbox.json` | 本地联调支付宝沙箱时必填（可选） | 不调试支付时在 `backend/.env` 设 `ALIPAY_ENABLED=0`；字段格式见 [后端配置说明](backend/readme.md) |
| `deploy/.envDeploy` | 仅本机执行一键公网发布时需要 | 复制 [deploy/envDeploy.example](deploy/envDeploy.example) 为 `deploy/.envDeploy`，填入 `DEPLOY_KEY_FILE`、`DEPLOY_SERVER_IP`、`DEPLOY_SERVER_USER`、`DEPLOY_SSH_FINGERPRINT` |
| `/opt/codeprobe/.envProd` | 仅生产服务器部署时需要 | 服务器端创建并设权限 `600`，参考 [deploy/envProd.example](deploy/envProd.example) 与 [生产部署说明](deploy/productionDeployment.md) |

用户端前端（`frontend/`）与运营管理端（`admin/`）**无需**手工创建 `.env` 文件，安装依赖后即可直接启动；仅修改本地后端代理地址时，才需按需设置 `API_TARGET`（默认 `http://127.0.0.1:8000`）。

## 一键启动（推荐）

Mac 开机并登录后，在项目根目录执行：

```sh
./startDev.sh
```

即使 Docker Desktop 没打开，脚本也会先启动它，等 Docker 和 PostgreSQL 就绪后，再启动本机后端和 Vite。看到「开发环境已就绪」后打开 [本机首页](http://127.0.0.1:5173/)，或直接进入[登录页](http://127.0.0.1:5173/login)。按 `Ctrl+C` 只停止脚本启动的前后端；Docker、PostgreSQL 和已有 pgAdmin 都不受影响，脚本不主动启动 pgAdmin。

首次使用前，按下方步骤配置后端 `.env`、安装前后端依赖并执行所需迁移。脚本不会自行安装依赖、执行迁移或清理数据卷。如果前后端已经由其他终端启动，先在原终端按 `Ctrl+C`，再运行一键脚本。

## 手动启动（排查时使用）

### 1. 启动数据库

在项目根目录执行。若之前运行的是整套容器，先停掉容器里的前后端，再启动数据库：

```sh
docker compose -f compose.yaml -f composeDev.yaml stop frontend backend
docker compose -f compose.yaml -f composeDev.yaml up -d --wait postgres
```

开发配置只把 PostgreSQL 映射到本机的 `127.0.0.1:15432`。首次添加映射会重建 PostgreSQL 容器，但会复用原数据卷。数据库已运行时，无需每天重启。已配置的 [pgAdmin](http://127.0.0.1:5050) 用于查看数据，不是应用启动的依赖。

### 2. 启动后端

尚未安装后端依赖时，先在后端目录运行 `uv sync --locked`。仅当还没有 `.env` 时，从后端目录把 `.env.example` 复制为 `.env`，按 [后端配置说明](backend/readme.md) 填入开发数据库两个角色的密码及所需开关；不要覆盖已有配置。`.env` 不提交、也不进入后端镜像。首次用本机方式启动或项目有新迁移时，在后端目录先执行以下命令。它们可重复运行，不必每次开发都执行：

```sh
uv run --locked --env-file .env python migrateBusiness.py
uv run --locked --env-file .env python migrateCheckpoint.py
```
从项目根目录，在第一个终端执行：

```sh
cd backend
make dev
```
`make dev` 自动读取 `.env`，启用 Python 重载，无需手动导出变量。

### 3. 启动前端

从项目根目录，在第二个终端执行。首次使用且尚未安装前端依赖时，先在前端目录运行 `npm ci`。

```sh
cd frontend
npm run dev
```
打开 [本机首页](http://127.0.0.1:5173/)，或直接进入[登录页](http://127.0.0.1:5173/login)。Vite 会把 `/api` 转发到 `127.0.0.1:8000`，需要改后端地址时可设置前端的 `API_TARGET`。浏览器使用的地址必须与后端 `AUTH_APP_ORIGIN` 一致。不再开发时，在前后端各自终端按 `Ctrl+C`，数据库可以继续运行。

日常开发访问 `5173`；`4173` 仅在启动整套容器验收时可用。同一浏览器访问两个入口时，同一主机的登录 Cookie 不按端口隔离。用默认 Compose 重新创建 PostgreSQL 容器会移除本机端口映射，需要保留时应继续带上开发覆盖配置。

### 4. 启动运营后台（可选）

如需本地调试独立运营后台，先在 `backend/` 目录初始化本地管理员账号（用户名可替换）：

```sh
cd backend
uv run --locked --env-file .env python createAdmin.py siteAdmin
```

再启动管理端开发服务（默认监听 `http://127.0.0.1:5174`，代理 `/api` 到 `127.0.0.1:8000`）：

```sh
cd admin
npm ci
npm run dev
```

## 整套容器启动与验收

在项目根目录执行：

```sh
docker compose up --build -d
```
打开 [本地首页](http://127.0.0.1:4173/)，或从 [本地账号页](http://127.0.0.1:4173/login) 注册和登录；[M0 验证页](http://127.0.0.1:4173/m0) 保留「重新检查」入口。若更换前端来源（协议、主机或端口），须同时把后端的 `AUTH_APP_ORIGIN` 设为相同的浏览器来源。只有本机回环地址允许 HTTP；其他环境使用 HTTPS。默认的本机代理按后端看到的连接地址共享来源额度；对外试用前须在可信代理边界验证实际客户端地址和限流效果。

使用**独立的测试实例和数据卷**执行功能测试：

```sh
python3 verifyAuth.py
docker compose exec -T -e AUTH_TEST_DATABASE=1 backend .venv/bin/python -m unittest discover -s tests -v
python3 verifyM0.py
cd frontend/tests
npm ci
npm exec -- playwright install chromium
npm test
```
认证 HTTP 和浏览器测试会创建测试账号；前端不是默认端口时，可为它们设置 `AUTH_TEST_URL`。只有确认当前 Compose 项目可重启时，才在测试实例上用 `AUTH_TEST_RESTART=1` 启用登录会话的重启续接用例。M0 验收脚本也会重启后端，请勿对正在使用的实例运行。

验收脚本通过前端同源代理创建验证会话，记录题目，保留数据库并重启后端，核对同一会话返回的题目标识和题面，再提交答案。脚本也验证两个数据库角色无法读取对方的 schema，以及空白答案、旧题标识和重复续答不会推进会话。

业务迁移使用 Alembic，检查点使用 AsyncPostgresSaver 的公开初始化接口；两个命令分别执行。容器重启会重新运行初始化，但不会清除数据。结束本地验证时运行 `docker compose down`，此命令不删除数据库卷。

## 项目文字识别接口（后端）

`POST /api/v1/projects/parse` 接收一个字段 `text`（1～6000 个字符），以 Cookie 会话识别当前账号，并校验请求来源。返回项目名称、描述、技术栈、本人工作内容、工作成果的原文候选。状态为 `noProject` 或 `multipleProjects` 时不回填字段。识别不创建项目、不保存输入与候选结果；数据库只保留鉴权和限额所需的数据。

默认不连接模型。本机后端通过 `backend/.env` 读取 `SILICONFLOW_BASE_URL` 和 `PROJECT_PARSE_MODEL`，示例配置使用硅基流动和 GLM-5.3-Flash。确认供应商数据处理及留存后，才在受控环境填入服务端 `SILICONFLOW_API_KEY`、设置 `PROJECT_PARSE_ENABLED=1` 并重启后端。启用后，提交的项目文本会发送到配置的服务，请仅提交脱敏的单项目片段。未启用、未配置或识别暂不可用时返回 `503`。试用限额为账号 10 次、全站 100 次，每个额度窗口 24 小时；失败也占用已预留次数，不自动重试。
