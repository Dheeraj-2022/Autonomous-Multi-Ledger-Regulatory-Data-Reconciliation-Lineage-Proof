-- L01 roles and databases (one-shot `ingest-roles`, run as the superuser). Safe to rerun.
-- Passwords come from the generated .env through the environment, never from the command line.
\getenv owner_pwd INGEST_OWNER_PASSWORD
\getenv app_pwd INGEST_APP_PASSWORD

-- A failing statement must not put a password in the server log.
SET log_statement = 'none';
SET log_min_error_statement = 'panic';
SET statement_timeout = '60s';

SELECT 'CREATE ROLE ingest_owner' WHERE NOT EXISTS
    (SELECT FROM pg_roles WHERE rolname = 'ingest_owner') \gexec
SELECT 'CREATE ROLE ingest_app' WHERE NOT EXISTS
    (SELECT FROM pg_roles WHERE rolname = 'ingest_app') \gexec

-- Neither role may bypass row-level security.
ALTER ROLE ingest_owner WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS
    PASSWORD :'owner_pwd';
ALTER ROLE ingest_app WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS
    PASSWORD :'app_pwd';

SELECT 'CREATE DATABASE ledgerproof_l01 OWNER ingest_owner' WHERE NOT EXISTS
    (SELECT FROM pg_database WHERE datname = 'ledgerproof_l01') \gexec
SELECT 'CREATE DATABASE ledgerproof_l01_test OWNER ingest_owner' WHERE NOT EXISTS
    (SELECT FROM pg_database WHERE datname = 'ledgerproof_l01_test') \gexec

-- Only the owner and the application may connect; the application gets no temporary tables.
REVOKE ALL ON DATABASE ledgerproof_l01 FROM PUBLIC;
REVOKE ALL ON DATABASE ledgerproof_l01_test FROM PUBLIC;
GRANT CONNECT ON DATABASE ledgerproof_l01 TO ingest_app;
GRANT CONNECT ON DATABASE ledgerproof_l01_test TO ingest_app;
