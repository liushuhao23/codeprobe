# CodeProbe 生产部署

适用于单机部署，默认使用新数据库。入口为 `https://codeprode.cn` 和 `https://admin.codeprode.cn`，真实充值暂不开放。开发配置和开发数据库卷不参与部署。服务器运维目录是 `/opt/codeprobe`，使用 root 运维。

## 1. 准备环境和证书

- 一键发布只上传本机构建的镜像和运行所需的发布文件，不上传源码目录、生产环境文件、私钥或开发数据库。本机构建上下文也会排除运行凭据、支付宝沙箱配置、依赖目录和旧构建产物。
- 确认 Docker 网段 `172.30.254.0/28` 不与服务器已有网络重叠。网关使用独立于动态地址池的固定地址，后端只采信来自该地址的代理头。
- 参考本地 `deploy/envProd.example`，在服务器上创建 `/opt/codeprobe/.envProd`，属主为 root、权限设为 `600`。用 `openssl rand -hex 32` 分别生成数据库管理员、业务角色、检查点角色的口令和积分报价密钥；数据库连接串要求角色口令使用十六进制。已有数据卷的数据库口令不能仅靠改环境文件来更新。
- 填好模型名和密钥，再将 `PROJECT_PARSE_ENABLED` 设为 `1`，用于真实 AI 诊断验收。
- 两个域名分别使用自己的正式证书。已有根域名证书，后台证书尚需用 DNS-01 签发：

```sh
/root/.acme.sh/acme.sh --issue --server letsencrypt --dns dns_tencent -d admin.codeprode.cn
```

用 acme.sh 的安装命令把证书发布到专用目录，不把 ACME 账号目录挂进容器。首次没有运行中的网关时只落盘；后续续期会先检查 Nginx 配置，再重载。

```sh
umask 077
install -d -m 700 /etc/codeprobe/tls/site /etc/codeprobe/tls/admin
reloadGateway='gateway=$(docker ps -q --filter label=com.docker.compose.project=codeprobeprod --filter label=com.docker.compose.service=gateway) && { [ -z "$gateway" ] || { docker exec "$gateway" nginx -t && docker exec "$gateway" nginx -s reload; }; }'
/root/.acme.sh/acme.sh --install-cert -d codeprode.cn --ecc \
  --fullchain-file /etc/codeprobe/tls/site/fullchain.pem \
  --key-file /etc/codeprobe/tls/site/privkey.pem --reloadcmd "$reloadGateway"
/root/.acme.sh/acme.sh --install-cert -d admin.codeprode.cn --ecc \
  --fullchain-file /etc/codeprobe/tls/admin/fullchain.pem \
  --key-file /etc/codeprobe/tls/admin/privkey.pem --reloadcmd "$reloadGateway"
```

## 2. 在 Mac 上一键公网发布

准备好服务器环境文件（确认 `WEB_BIND_ADDRESS=0.0.0.0`）和两张证书，在本机复制 `deploy/envDeploy.example` 为 `deploy/.envDeploy` 并填入私钥路径、服务器 IP 与 SSH 主机指纹，启动 Mac 上的 Docker Desktop 后，在项目根目录执行：

```sh
bash deploy/deployToServer.sh
```

脚本在 Mac 上构建四个 `linux/amd64` 镜像，再通过校验主机指纹的 SSH 上传镜像归档和发布配置；上传成功后会自动清理本机本次构建的临时发布镜像（保留构建缓存）。服务器校验归档、加载本次版本，并核对镜像标识和平台，再执行迁移和 HTTPS 检查。服务器不会重新构建或拉取镜像。

脚本用于公网生产发布：要求 `WEB_BIND_ADDRESS=0.0.0.0` 且仅 `gateway` 映射 `80`/`443` 端口，不修改 DNS、防火墙和管理员密码。已有数据库会在镜像校验并加载成功后暂停后端写入并备份；备份或迁移失败不启动新版，旧后端可能已暂停，需要人工检查后恢复。脚本不自动回退数据库。HTTPS 检查通过后服务器删除镜像归档，保留已加载的版本镜像、版本配置和备份；失败时保留归档供排查。

首次部署后，进入脚本打印的版本目录，执行下列命令初始化管理员，示例用户名可替换：

```sh
docker compose --env-file /opt/codeprobe/.envProd -f composeProd.yaml -f releaseImages.yaml \
  exec backend .venv/bin/python createAdmin.py siteAdmin
```

### 备用：手动构建、迁移和启动

以下命令仅适用于源码已完整上传到服务器 `/opt/codeprobe` 的情况，不适用于一键脚本上传的镜像发布目录。

```sh
cd /opt/codeprobe
docker compose --env-file /opt/codeprobe/.envProd -f composeProd.yaml config --quiet
docker compose --env-file /opt/codeprobe/.envProd -f composeProd.yaml build
docker compose --env-file /opt/codeprobe/.envProd -f composeProd.yaml up -d --wait postgres
docker compose --env-file /opt/codeprobe/.envProd -f composeProd.yaml run --rm --no-deps backend \
  sh -ec '.venv/bin/python migrateBusiness.py && .venv/bin/python migrateCheckpoint.py'
docker compose --env-file /opt/codeprobe/.envProd -f composeProd.yaml up -d --wait
docker compose --env-file /opt/codeprobe/.envProd -f composeProd.yaml exec backend \
  .venv/bin/python createAdmin.py siteAdmin
```

将示例用户名 `siteAdmin` 换成实际用户名。在提示中输入两次强密码，不要把密码写在命令里。用户名已存在时，脚本会重置其密码并启用账号，不应将此命令写入普通发布流程。

## 3. 验收与公网切流

- 默认只监听服务器回环地址。先通过 SSH 转发验收，或在服务器本机通过 `curl --resolve codeprode.cn:443:127.0.0.1 https://codeprode.cn/login` 和对应的后台域名验证证书、站点及页面刷新。
- 验证用户端登录、后台独立登录、用户端管理 API 返回 404、后台域名不转发普通用户 API、管理员登录限流，以及用户端支付路径被网关拦截。页面若仍有充值入口，不代表真实付款已开放。
- 验证诊断、报告和重启后会话续接，再检查证书续期及网关重载。证书签发通过不代表网关已使用最新证书。
- 备案及公网条件确认后，再配置两个域名的解析，将 `WEB_BIND_ADDRESS` 改为 `0.0.0.0`，更新网关并开放安全组的 TCP 80/443（80 端口仅做 301 跳转至 HTTPS）。数据库、API 和后台静态容器不单独映射端口。

## 4. 后续更新

更新前保留旧配置和镜像标识、备份 PostgreSQL 的业务及检查点数据，并在独立实例验证恢复。备份含用户数据和数据库角色信息，按服务器密钥同等保护。运行迁移成功后再更新应用容器；如果新表结构不兼容旧版本，不直接回退应用或覆盖线上数据。不要对生产 Compose 执行带 `-v` 的停止清理命令。
