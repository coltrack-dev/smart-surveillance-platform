-- Least-privilege PostgreSQL exporter role for the Streaming database.
-- Applied automatically on a fresh volume; existing volumes run this once
-- with the PostgreSQL administrator during the monitoring rollout.
\getenv monitor_password STREAMING_POSTGRES_MONITOR_PASSWORD

SELECT format('CREATE ROLE streaming_metrics LOGIN PASSWORD %L', :'monitor_password')
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'streaming_metrics')
\gexec
ALTER ROLE streaming_metrics LOGIN PASSWORD :'monitor_password'
  NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS NOINHERIT;
GRANT CONNECT ON DATABASE streaming TO streaming_metrics;
GRANT pg_monitor TO streaming_metrics;
