#!/usr/bin/env bash
set -euo pipefail
umask 077

releaseDir="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
deployDir="$(cd "$releaseDir/../.." && pwd)"
envFile="$deployDir/.envProd"
projectName="codeprobeprod"
releaseTag="${releaseDir##*/}"
overlayFile="$releaseDir/releaseImages.yaml"

fail() {
    printf '%s\n' "$1" >&2
    exit 1
}

compose() {
    docker compose --project-name "$projectName" --project-directory "$releaseDir" --env-file "$envFile" \
        -f "$releaseDir/composeProd.yaml" -f "$overlayFile" "$@"
}

[[ -s "$envFile" && "$(stat -c '%u:%a' "$envFile")" == '0:600' ]] ||
    fail "请先准备仅 root 可读写的 ${envFile}（权限 600）。"
exec 9>"$deployDir/.deployLock"
flock -n 9 || fail '其它发布正在执行，本次停止。'
[[ "$releaseTag" =~ ^release\.[[:alnum:]]{8}$ ]] || fail '发布版本目录名不符合预期。'
[[ -s "$releaseDir/images.tar.gz" && -s "$releaseDir/images.sha256" && -s "$releaseDir/imageIds.txt" ]] ||
    fail '缺少镜像归档、校验和或镜像标识。'

# 只加载本次从 Mac 上传的版本；生产 Compose 仍保留原有的手动构建方式。
services=(postgres backend admin gateway)
{
    printf 'services:\n'
    for service in "${services[@]}"; do
        printf '  %s:\n    build: !reset null\n    image: codeprobeprod-%s:%s\n    pull_policy: never\n' \
            "$service" "$service" "$releaseTag"
    done
} >"$overlayFile"

# 检查 Compose 解析后的端口和证书挂载，确保仅网关以公网 0.0.0.0 暴露 80/443，且其它服务不对外映射端口。
webPort="$(compose config --format json | python3 -c '
import json
from pathlib import Path
import sys

config = json.load(sys.stdin)
services = config["services"]
if set(services) != {"postgres", "backend", "admin", "gateway"} or any(
    service.get("build") or service.get("pull_policy") != "never" for service in services.values()
):
    sys.exit("发布配置必须只使用四个已上传的镜像，禁止服务器构建或拉取。")
gateway = services["gateway"]
ports = gateway.get("ports", [])
httpsPorts = [item for item in ports if item.get("target") == 443]
if (
    not httpsPorts
    or any(item.get("target") not in {80, 443} or item.get("host_ip") not in {"0.0.0.0", "", None} for item in ports)
    or any(service.get("ports") for name, service in services.items() if name != "gateway")
):
    sys.exit("脚本用于公网生产发布；请确认 WEB_BIND_ADDRESS=0.0.0.0 且仅网关暴露 80/443 端口。")
tls = next(Path(item["source"]) for item in gateway["volumes"] if item["target"] == "/etc/nginx/tls")
for site in ("site", "admin"):
    for name in ("fullchain.pem", "privkey.pem"):
        cert = tls / site / name
        if not cert.is_file() or not cert.stat().st_size:
            sys.exit(f"缺少证书文件：{cert}")
print(httpsPorts[0]["published"])
')"

volumes="$(docker volume ls -q --filter "label=com.docker.compose.project=$projectName" \
    --filter label=com.docker.compose.volume=databaseData)"
if [[ -n "$volumes" ]]; then
    postgresId="$(compose ps --status running -q postgres)"
    [[ -n "$postgresId" ]] || fail '找到现有生产数据卷，但数据库未运行；请先启动原数据库再发布。'
    backupDir="$deployDir/backups/${releaseDir##*/}"
    mkdir -p "$backupDir"
    compose images --format json >"$backupDir/previousImages.json"
fi

printf '校验并加载本机构建的镜像；成功前不停止旧服务。\n'
(cd "$releaseDir" && sha256sum --check --status images.sha256) || fail '镜像归档校验失败，停止发布。'
docker image load --input "$releaseDir/images.tar.gz"
for service in "${services[@]}"; do
    expectedId="$(awk -v service="$service" '$1 == service {print $2}' "$releaseDir/imageIds.txt")"
    actualImage="$(docker image inspect --platform linux/amd64 --format '{{.Os}}/{{.Architecture}} {{.Id}}' \
        "codeprobeprod-$service:$releaseTag")"
    if [[ ! "$expectedId" =~ ^sha256:[[:xdigit:]]{64}$ || "$actualImage" != "linux/amd64 $expectedId" ]]; then
        fail "镜像平台或标识不符合预期：${service}。"
    fi
done

if [[ -n "$volumes" ]]; then
    # 镜像已就绪，此时停止后端写入，避免备份之后还有写入再执行迁移。
    compose stop backend
    printf '备份数据库到 %s。\n' "$backupDir"
    docker exec "$postgresId" pg_dump -U postgres -d codeprobe -Fc >"$backupDir/codeprobe.dump"
    docker exec "$postgresId" pg_dumpall -U postgres --globals-only >"$backupDir/roles.sql"
    docker exec -i "$postgresId" pg_restore --list <"$backupDir/codeprobe.dump" >/dev/null
    [[ -s "$backupDir/roles.sql" ]] || fail '数据库角色备份为空，停止发布。'
fi

compose up -d --wait --wait-timeout 120 --no-build --pull never postgres
printf '执行数据库迁移；迁移失败不会启动新版。\n'
compose run --rm -T --no-deps --pull never backend \
    sh -ec '.venv/bin/python migrateBusiness.py && .venv/bin/python migrateCheckpoint.py'
compose up -d --wait --wait-timeout 120 --no-build --pull never

for host in codeprode.cn admin.codeprode.cn; do
    httpStatus="$(curl --noproxy '*' --silent --show-error --max-time 12 \
        --resolve "$host:$webPort:127.0.0.1" "https://$host:$webPort/login" \
        --output /dev/null --write-out '%{http_code}')" || fail "无法通过 HTTPS 访问 ${host}。"
    [[ "$httpStatus" == '200' ]] || fail "$host 的登录页返回 HTTP ${httpStatus}，未通过验收。"
    printf 'HTTPS 入口检查通过：%s\n' "$host"
done
unlink "$releaseDir/images.tar.gz"
printf '公网生产发布完成：%s。\n' "$releaseDir"
