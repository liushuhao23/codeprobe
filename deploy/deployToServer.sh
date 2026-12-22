#!/usr/bin/env bash
set -euo pipefail

projectDir="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
deployEnvFile="$projectDir/deploy/.envDeploy"
if [[ -f "$deployEnvFile" ]]; then
    # 按行加载本机忽略的 deploy/.envDeploy；若命令行已显式传入同名环境变量则保留命令行值。
    while IFS='=' read -r rawKey rawValue || [[ -n "${rawKey:-}" ]]; do
        key="${rawKey//[[:space:]]/}"
        [[ -z "$key" || "$key" == \#* ]] && continue
        value="${rawValue%$'\r'}"
        if [[ ( "$value" == \"*\" && "$value" == *\" ) || ( "$value" == \'*\' && "$value" == *\' ) ]]; then
            value="${value:1:${#value}-2}"
        fi
        if [[ -z "${!key:-}" ]]; then
            export "$key=$value"
        fi
    done <"$deployEnvFile"
fi

keyFile="${DEPLOY_KEY_FILE:?请先设置 DEPLOY_KEY_FILE（可参考 deploy/envDeploy.example 创建 deploy/.envDeploy）}"
serverIp="${DEPLOY_SERVER_IP:?请先设置 DEPLOY_SERVER_IP（可参考 deploy/envDeploy.example 创建 deploy/.envDeploy）}"
serverUser="${DEPLOY_SERVER_USER:-root}"
server="${serverUser}@${serverIp}"
expectedFingerprint="${DEPLOY_SSH_FINGERPRINT:?请先设置 DEPLOY_SSH_FINGERPRINT（可参考 deploy/envDeploy.example 创建 deploy/.envDeploy）}"

for tool in docker gzip shasum rsync ssh ssh-keyscan ssh-keygen; do
    command -v "$tool" >/dev/null || { printf '本机缺少 %s。\n' "$tool" >&2; exit 1; }
done
if [[ ! -r "$keyFile" ]]; then
    printf '找不到部署用的 SSH 私钥：%s\n' "$keyFile" >&2
    exit 1
fi
if ! docker info >/dev/null 2>&1; then
    printf '本机 Docker 未就绪。请打开 Docker Desktop，等 Docker 启动后重试。\n' >&2
    exit 1
fi

umask 077
workDir="$(mktemp -d /tmp/codeprobeImage.XXXXXXXX)"
trap 'find "$workDir" -depth -delete' EXIT
knownHosts="$workDir/knownHosts"
if ! ssh-keyscan -T 8 -t ed25519 "$serverIp" >"$knownHosts" 2>/dev/null; then
    printf '未能获取服务器的 SSH 主机公钥，请检查网络和 SSH 端口。\n' >&2
    exit 1
fi
fingerprint="$(ssh-keygen -lf "$knownHosts" | awk '{print $2}')"
if [[ "$fingerprint" != "$expectedFingerprint" ]]; then
    printf 'SSH 主机指纹不匹配，停止上传；请通过腾讯云控制台重新核验。\n' >&2
    exit 1
fi

sshArgs=(-F /dev/null -i "$keyFile" -o IdentitiesOnly=yes -o BatchMode=yes
    -o ConnectTimeout=8 -o StrictHostKeyChecking=yes -o HostKeyAlgorithms=ssh-ed25519
    -o "UserKnownHostsFile=$knownHosts" -o GlobalKnownHostsFile=/dev/null
    -o UpdateHostKeys=no -o ForwardAgent=no)
printf '检查服务器环境并创建独立发布目录。\n'
releaseDir="$(ssh "${sshArgs[@]}" "$server" 'set -eu
    for tool in rsync docker python3 flock curl sha256sum; do
        command -v "$tool" >/dev/null || { printf "服务器缺少 %s。\n" "$tool" >&2; exit 1; }
    done
    docker compose version >/dev/null
    test -s /opt/codeprobe/.envProd || { printf "请先在服务器配置 /opt/codeprobe/.envProd。\n" >&2; exit 1; }
    umask 077
    mkdir -p /opt/codeprobe/releases
    mktemp -d /opt/codeprobe/releases/release.XXXXXXXX')"
if [[ ! "$releaseDir" =~ ^/opt/codeprobe/releases/release\.[[:alnum:]]{8}$ ]]; then
    printf '服务器未返回预期的发布目录，停止上传。\n' >&2
    exit 1
fi

# 在本机准备不含运行凭据的构建目录；源码目录不会随镜像归档同步到服务器。
buildDir="$workDir/build"
bundleDir="$workDir/bundle"
mkdir -p "$buildDir" "$bundleDir/deploy"
cd "$projectDir"
rsync -rt --relative \
    --exclude='.git' --exclude='.env*' --exclude='.alipay-sandbox*' \
    --exclude='node_modules' --exclude='dist' --exclude='.venv' --exclude='__pycache__' \
    --exclude='.DS_Store' --exclude='*.pem' --exclude='*.key' --exclude='*.p12' --exclude='*.pfx' \
    frontend admin backend deploy/DockerfilePostgres deploy/initializeDatabaseProd.sh "$buildDir/"

buildImage() {
    local service="$1" context="$2" dockerfile="$3" imageRef imageInfo
    imageRef="codeprobeprod-$service:${releaseDir##*/}"
    printf '在本机为 linux/amd64 构建：%s\n' "$service"
    docker buildx build --platform linux/amd64 --load --tag "$imageRef" \
        --file "$buildDir/$context/$dockerfile" "$buildDir/$context"
    imageInfo="$(docker image inspect --platform linux/amd64 --format '{{.Os}}/{{.Architecture}} {{.Id}}' "$imageRef")"
    if [[ ! "$imageInfo" =~ ^linux/amd64\ sha256:[[:xdigit:]]{64}$ ]]; then
        printf '镜像平台或标识不符合预期：%s\n' "$imageRef" >&2
        exit 1
    fi
    printf '%s %s\n' "$service" "${imageInfo#* }" >>"$bundleDir/imageIds.txt"
    images+=("$imageRef")
}

images=()
buildImage postgres deploy DockerfilePostgres
buildImage backend backend Dockerfile
buildImage admin admin Dockerfile
buildImage gateway frontend DockerfileProd

cp composeProd.yaml "$bundleDir/composeProd.yaml"
cp deploy/deployOnServer.sh "$bundleDir/deploy/deployOnServer.sh"
printf '打包本次发布的四个镜像。\n'
(
    cd "$bundleDir"
    docker image save --platform linux/amd64 "${images[@]}" | gzip -1 >images.tar.gz
    shasum -a 256 images.tar.gz >images.sha256
)

# 上传成功后清理本机本次构建的发布镜像；清理失败仅提示，不阻断服务器发布。
cleanupLocalImages() {
    if (( ${#images[@]} == 0 )); then
        return 0
    fi
    printf '清理本机本次构建的临时发布镜像。\n'
    if ! docker image rm -- "${images[@]}" >/dev/null; then
        printf '提示：本机临时发布镜像未能全部清理，可稍后手动删除：%s\n' "${images[*]}" >&2
    fi
}

# 把参数统一转义给 rsync 解析，保持与前置 SSH 检查相同的身份校验。
printf -v remoteShell '"%s" ' ssh "${sshArgs[@]}"
printf '上传镜像归档和发布配置。\n'
rsync -rt --rsh="$remoteShell" "$bundleDir/" "$server:$releaseDir/"
cleanupLocalImages

printf '上传完成，开始服务器公网发布。\n'
ssh "${sshArgs[@]}" "$server" "bash '$releaseDir/deploy/deployOnServer.sh'"
