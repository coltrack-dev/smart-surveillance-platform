-- Least-privilege Keycloak PostgreSQL exporter role.
-- Applied automatically on a fresh volume; existing volumes run this once
-- with the PostgreSQL administrator during the monitoring rollout.
\getenv monitor_password STREAMING_KEYCLOAK_POSTGRES_MONITOR_PASSWORD

SELECT format('CREATE ROLE keycloak_metrics LOGIN PASSWORD %L', :'monitor_password')
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'keycloak_metrics')
\gexec
ALTER ROLE keycloak_metrics LOGIN PASSWORD :'monitor_password'
  NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOINHERIT;
GRANT CONNECT ON DATABASE keycloak TO keycloak_metrics;
GRANT pg_monitor TO keycloak_metrics;
