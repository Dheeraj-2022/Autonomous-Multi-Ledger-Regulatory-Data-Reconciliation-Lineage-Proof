-- The simulated source database (one-shot `sim-bank-init`, run as the superuser). Safe to
-- rerun. It never touches the L00 or L01 databases.
\getenv owner_pwd SIM_OWNER_PASSWORD
\getenv reader_pwd LPI_SOURCE_RO_PASSWORD

-- A failing statement must not put a password in the server log.
SET log_statement = 'none';
SET log_min_error_statement = 'panic';
SET statement_timeout = '60s';

SELECT 'CREATE ROLE sim_owner' WHERE NOT EXISTS
    (SELECT FROM pg_roles WHERE rolname = 'sim_owner') \gexec
SELECT 'CREATE ROLE lpi_source_ro' WHERE NOT EXISTS
    (SELECT FROM pg_roles WHERE rolname = 'lpi_source_ro') \gexec

ALTER ROLE sim_owner WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS
    PASSWORD :'owner_pwd';
-- The connector's credential. Its grants keep it from writing; the default is a second guard.
ALTER ROLE lpi_source_ro WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS
    PASSWORD :'reader_pwd';
ALTER ROLE lpi_source_ro SET default_transaction_read_only = on;

SELECT 'CREATE DATABASE sim_bank OWNER sim_owner' WHERE NOT EXISTS
    (SELECT FROM pg_database WHERE datname = 'sim_bank') \gexec

-- No temporary tables and no connection for anyone else.
REVOKE ALL ON DATABASE sim_bank FROM PUBLIC;
GRANT CONNECT ON DATABASE sim_bank TO lpi_source_ro;

\connect sim_bank
SET statement_timeout = '60s';
-- Creating a large object needs no privilege: only the right to run these functions.
REVOKE EXECUTE ON FUNCTION
    pg_catalog.lo_create(oid), pg_catalog.lo_creat(integer),
    pg_catalog.lo_from_bytea(oid, bytea), pg_catalog.lo_import(text),
    pg_catalog.lo_import(text, oid), pg_catalog.lo_put(oid, bigint, bytea),
    pg_catalog.lo_truncate(integer, integer), pg_catalog.lo_truncate64(integer, bigint),
    pg_catalog.lo_unlink(oid), pg_catalog.lowrite(integer, bytea)
    FROM PUBLIC;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO lpi_source_ro;
SET ROLE sim_owner;

-- journal_lines mirrors config/sources/sim_gl.v1.yaml. It has no key and no NOT NULL on
-- purpose: real sources can lack them, so the connector must find bad keys itself.
CREATE TABLE IF NOT EXISTS public.journal_lines (
    entry_id text,
    line_no integer,
    legal_entity text,
    ledger text,
    period text,
    account text,
    currency text,
    side text,
    amount numeric,
    posting_date date,
    description text
);
-- Totals are whole units of the row's scale, as the simulator states them.
CREATE TABLE IF NOT EXISTS public.period_balances (
    legal_entity text NOT NULL,
    ledger text NOT NULL,
    period text NOT NULL,
    account text NOT NULL,
    currency text NOT NULL,
    scale integer NOT NULL,
    debit_total numeric(38, 0) NOT NULL,
    credit_total numeric(38, 0) NOT NULL
);
CREATE TABLE IF NOT EXISTS public.period_status (
    legal_entity text NOT NULL,
    ledger text NOT NULL,
    period text NOT NULL,
    status text NOT NULL,
    close_epoch integer NOT NULL
);

GRANT SELECT ON public.journal_lines, public.period_balances, public.period_status
    TO lpi_source_ro;
