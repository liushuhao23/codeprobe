-- 仅供本地 M0 的独立容器使用，不使用这些凭证部署。
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
CREATE ROLE business LOGIN PASSWORD 'businessLocal';
CREATE ROLE checkpoint LOGIN PASSWORD 'checkpointLocal';
CREATE SCHEMA business AUTHORIZATION business;
CREATE SCHEMA checkpoint AUTHORIZATION checkpoint;
ALTER ROLE business SET search_path TO business;
ALTER ROLE checkpoint SET search_path TO checkpoint;
