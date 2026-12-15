#!/bin/bash
set -euo pipefail

cd -- "$(dirname -- "$0")"
backendPid=
frontendPid=
adminPid=

# 将错误写到终端并结束启动。
fail() {
  printf '启动失败：%s\n' "$1" >&2
  exit 1
}

# 三个本机服务各用独立进程组，结束时一并停止它们的重载子进程。
cleanup() {
  local pid deadline active
  for pid in "$backendPid" "$frontendPid" "$adminPid"; do
    if [ -n "$pid" ]; then
      kill -TERM -- "-$pid" 2>/dev/null || true
    fi
  done
  deadline=$((SECONDS + 3))
  while [ "$SECONDS" -lt "$deadline" ]; do
    active=
    for pid in "$backendPid" "$frontendPid" "$adminPid"; do
      if [ -n "$pid" ] && kill -0 -- "-$pid" 2>/dev/null; then
        active=1
      fi
    done
    [ -n "$active" ] || break
    sleep 0.2
  done
  for pid in "$backendPid" "$frontendPid" "$adminPid"; do
    if [ -n "$pid" ]; then
      # 重载进程可能在组长退出后仍存活，只对本次脚本创建的组兜底。
      if kill -0 -- "-$pid" 2>/dev/null; then
        kill -KILL -- "-$pid" 2>/dev/null || true
      fi
      wait "$pid" 2>/dev/null || true
    fi
  done
}

# 任一服务异常退出时，结束整次开发会话并清理其他服务。
checkServices() {
  kill -0 "$backendPid" 2>/dev/null || fail '后端已退出，请查看上方日志。'
  kill -0 "$frontendPid" 2>/dev/null || fail '用户端前端已退出，请查看上方日志。'
  kill -0 "$adminPid" 2>/dev/null || fail '运营后台前端已退出，请查看上方日志。'
}

for tool in docker make uv node npm curl lsof; do
  command -v "$tool" >/dev/null || fail "找不到 $tool，请先准备本机开发依赖。"
done
[ -r backend/.env ] || fail '缺少可读取的 backend/.env，请按 README 配置。'
[ -x backend/.venv/bin/uvicorn ] || fail '后端依赖未安装，请先在 backend 目录运行 uv sync --locked。'
[ -x frontend/node_modules/.bin/vite ] || fail '用户端依赖未安装，请先在 frontend 目录运行 npm ci。'
[ -x admin/node_modules/.bin/vite ] || fail '管理端依赖未安装，请先在 admin 目录运行 npm install。'
for port in 8000 5173 5174; do
  if lsof -nP -iTCP:"$port" -sTCP:LISTEN >/dev/null 2>&1; then
    fail "本机端口 $port 已被占用，请先停止原终端里的开发服务。"
  fi
done

# 固定使用本机 Docker Desktop，不误操作其他 Docker 上下文。
if ! docker --context desktop-linux info >/dev/null 2>&1; then
  printf '%s\n' '正在启动 Docker Desktop…'
  docker desktop start --timeout 120 || fail 'Docker Desktop 未能启动，请检查桌面提示。'
  deadline=$((SECONDS + 30))
  until docker --context desktop-linux info >/dev/null 2>&1; do
    [ "$SECONDS" -lt "$deadline" ] || fail 'Docker 引擎尚未就绪。'
    sleep 1
  done
fi

printf '%s\n' '正在确认 PostgreSQL 就绪…'
docker --context desktop-linux compose -f compose.yaml -f composeDev.yaml up -d --wait --wait-timeout 90 postgres ||
  fail 'PostgreSQL 未能就绪，请检查上方的 Compose 日志。'

set -m
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
(cd backend && UV_NO_SYNC=1 UV_PYTHON_DOWNLOADS=never exec make dev) &
backendPid=$!
(cd frontend && exec npm run dev) &
frontendPid=$!
(cd admin && exec npm run dev) &
adminPid=$!

deadline=$((SECONDS + 45))
while :; do
  checkServices
  if curl -fsS --max-time 2 http://127.0.0.1:5173/api/m0/health 2>/dev/null |
    grep -Eq '"ready"[[:space:]]*:[[:space:]]*true' &&
    curl -fsS --max-time 2 http://127.0.0.1:5174/api/m0/health 2>/dev/null |
    grep -Eq '"ready"[[:space:]]*:[[:space:]]*true'; then
    break
  fi
  [ "$SECONDS" -lt "$deadline" ] || fail '开发页未就绪，请检查前后端日志和数据库迁移。'
  sleep 1
done
checkServices
printf '%s\n' \
  '开发环境已就绪：' \
  '  用户端前端：http://127.0.0.1:5173' \
  '  独立运营后台：http://127.0.0.1:5174' \
  '按 Ctrl+C 一并停止本机前后端与管理端，Docker 和数据库会继续运行。'

while :; do
  sleep 1
  checkServices
done
