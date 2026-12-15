.PHONY: dev

# 用 uv 加载本机配置并启动自动重载。
dev:
	@test -f .env || { printf '%s\n' '缺少 .env，请参考 .env.example 配置本机开发环境。' >&2; exit 1; }
	CODEPROBE_LOCAL_DEV=1 uv run --locked --env-file .env uvicorn main:app --reload
