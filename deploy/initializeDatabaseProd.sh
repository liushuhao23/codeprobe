#!/usr/bin/env bash
# 此脚本只在新数据卷上执行；角色口令取自容器环境。
(
    set -euo pipefail
    psql --no-psqlrc --single-transaction --set ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<'SQL'
\getenv businessPassword BUSINESS_DB_PASSWORD
\getenv checkpointPassword CHECKPOINT_DB_PASSWORD
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
CREATE ROLE business LOGIN PASSWORD :'businessPassword';
CREATE ROLE checkpoint LOGIN PASSWORD :'checkpointPassword';
CREATE SCHEMA business AUTHORIZATION business;
CREATE SCHEMA checkpoint AUTHORIZATION checkpoint;
ALTER ROLE business SET search_path TO business;
ALTER ROLE checkpoint SET search_path TO checkpoint;
SQL
)
