-- L01 Phase 1: run metadata (schema ingest) and the audit chain (schema audit).
-- Applied by store/migrate.py as ingest_owner, in one transaction. Never edit an applied file:
-- add the next number instead.
--
-- Rules for every table (the catalog tests check them, so a later migration must follow them):
--   * rows are only inserted: no _to columns, triggers refuse UPDATE, DELETE and TRUNCATE;
--   * system_from is stamped by the database, whatever the caller sends (I-3);
--   * row-level security is enabled and forced, one policy, keyed on ledgerproof.tenant_id;
--   * legal_entity is '*' where a row is tenant-wide, as for sources and their contracts.
-- Exceptions: ingest.legal_transition and ingest.schema_migration are global reference tables
-- (ADR-0010). The rule that every table has tenant_id is about tenant data: these hold the
-- state machine and the migration history, the same for every tenant, so a per-tenant copy
-- could only drift. The application may only read them. audit.audit_hash_chain is one chain per tenant and has no
-- legal_entity or valid time.
--
-- Foreign keys carry tenant_id, because the referential check bypasses row-level security.
-- Two links cannot be keys: source rows are versioned, so source_id is not unique; and a chunk
-- belongs to a batch_key, which two runs pinned to one cut share.

CREATE SCHEMA ingest;
CREATE SCHEMA audit;

-- The pattern of ingestion.errors.is_safe_identifier.
CREATE DOMAIN ingest.safe_id AS text
    CHECK (VALUE ~ '^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$' AND strpos(VALUE, '..') = 0);
CREATE DOMAIN ingest.entity_id AS text
    CHECK (VALUE = '*'
           OR (VALUE ~ '^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$' AND strpos(VALUE, '..') = 0));
CREATE DOMAIN ingest.sha256_hex AS text CHECK (VALUE ~ '^[0-9a-f]{64}$');
-- The unscaled integer of an amount, at most 38 digits. Plain numeric on purpose: numeric(38,0)
-- would round a fraction before any CHECK saw it. Every unscaled-amount column uses this.
CREATE DOMAIN ingest.unscaled_amount AS numeric
    CHECK (VALUE = trunc(VALUE) AND abs(VALUE) < 1e38);

-- ---------------------------------------------------------------- reference tables

CREATE TABLE ingest.schema_migration (
    name       text PRIMARY KEY,
    sha256     ingest.sha256_hex NOT NULL,
    applied_at timestamptz NOT NULL DEFAULT clock_timestamp()
);

CREATE TABLE ingest.legal_transition (
    from_state text NOT NULL,
    to_state   text NOT NULL,
    PRIMARY KEY (from_state, to_state)
);

-- ingestion.states.LEGAL_TRANSITIONS; a test compares the two in both directions.
INSERT INTO ingest.legal_transition (from_state, to_state) VALUES
    ('DETECTED', 'PINNED'),
    ('PINNED', 'EXTRACTING'),
    ('EXTRACTING', 'LANDED'),
    ('LANDED', 'DECODED'),
    ('DECODED', 'PROVED'),
    ('PROVED', 'SEALED'),
    ('PROVED', 'HELD'),
    ('HELD', 'SEALED'),
    ('SEALED', 'PUBLISHED');
INSERT INTO ingest.legal_transition (from_state, to_state)
SELECT s.state, t.state
FROM unnest(ARRAY['DETECTED', 'PINNED', 'EXTRACTING', 'LANDED', 'DECODED', 'PROVED', 'HELD'])
         AS s(state),
     unnest(ARRAY['FAILED', 'ABANDONED']) AS t(state);
INSERT INTO ingest.legal_transition (from_state, to_state)
SELECT 'FAILED', s.state
FROM unnest(ARRAY['DETECTED', 'PINNED', 'EXTRACTING', 'LANDED', 'DECODED', 'PROVED', 'HELD',
                  'ABANDONED']) AS s(state);

-- ---------------------------------------------------------------- run metadata

CREATE TABLE ingest.source (
    tenant_id    ingest.safe_id NOT NULL,
    legal_entity ingest.entity_id NOT NULL,
    source_id    ingest.safe_id NOT NULL,
    kind         ingest.safe_id NOT NULL,
    valid_from   timestamptz NOT NULL,
    system_from  timestamptz NOT NULL DEFAULT clock_timestamp()
);

CREATE TABLE ingest.source_object (
    tenant_id    ingest.safe_id NOT NULL,
    legal_entity ingest.entity_id NOT NULL,
    source_id    ingest.safe_id NOT NULL,
    object_name  ingest.safe_id NOT NULL,
    valid_from   timestamptz NOT NULL,
    system_from  timestamptz NOT NULL DEFAULT clock_timestamp()
);

CREATE TABLE ingest.schema_contract (
    tenant_id        ingest.safe_id NOT NULL,
    legal_entity     ingest.entity_id NOT NULL,
    source_id        ingest.safe_id NOT NULL,
    object_name      ingest.safe_id NOT NULL,
    contract_version integer NOT NULL CHECK (contract_version >= 1),
    fingerprint      ingest.sha256_hex NOT NULL,
    pii_classes      jsonb NOT NULL,
    valid_from       timestamptz NOT NULL,
    system_from      timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (tenant_id, legal_entity, source_id, object_name, contract_version)
);

CREATE TABLE ingest.close_epoch (
    tenant_id    ingest.safe_id NOT NULL,
    legal_entity ingest.entity_id NOT NULL,
    source_id    ingest.safe_id NOT NULL,
    ledger       ingest.safe_id NOT NULL,
    period       ingest.safe_id NOT NULL,
    close_epoch  integer NOT NULL CHECK (close_epoch >= 1),
    valid_from   timestamptz NOT NULL,
    system_from  timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (tenant_id, legal_entity, source_id, ledger, period, close_epoch)
);

CREATE TABLE ingest.run (
    tenant_id    ingest.safe_id NOT NULL,
    legal_entity ingest.entity_id NOT NULL,
    run_id       ingest.safe_id NOT NULL,
    source_id    ingest.safe_id NOT NULL,
    ledger       ingest.safe_id NOT NULL,
    period       ingest.safe_id NOT NULL,
    close_epoch  integer NOT NULL CHECK (close_epoch >= 1),
    valid_from   timestamptz NOT NULL,
    system_from  timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (tenant_id, run_id),
    UNIQUE (tenant_id, legal_entity, run_id),
    UNIQUE (tenant_id, legal_entity, run_id, source_id, ledger, period, close_epoch),
    FOREIGN KEY (tenant_id, legal_entity, source_id, ledger, period, close_epoch)
        REFERENCES ingest.close_epoch
            (tenant_id, legal_entity, source_id, ledger, period, close_epoch)
);

-- The state column needs no CHECK of its own: the trigger admits only DETECTED and legal moves.
CREATE TABLE ingest.run_event (
    tenant_id    ingest.safe_id NOT NULL,
    legal_entity ingest.entity_id NOT NULL,
    run_id       ingest.safe_id NOT NULL,
    seq          integer NOT NULL CHECK (seq >= 1),
    state        text NOT NULL,
    valid_from   timestamptz NOT NULL,
    system_from  timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (tenant_id, run_id, seq),
    FOREIGN KEY (tenant_id, legal_entity, run_id)
        REFERENCES ingest.run (tenant_id, legal_entity, run_id)
);

CREATE TABLE ingest.batch (
    tenant_id    ingest.safe_id NOT NULL,
    legal_entity ingest.entity_id NOT NULL,
    run_id       ingest.safe_id NOT NULL,
    object_name  ingest.safe_id NOT NULL,
    batch_key    ingest.sha256_hex NOT NULL,
    valid_from   timestamptz NOT NULL,
    system_from  timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (tenant_id, run_id, object_name),
    UNIQUE (tenant_id, legal_entity, run_id, batch_key),
    FOREIGN KEY (tenant_id, legal_entity, run_id)
        REFERENCES ingest.run (tenant_id, legal_entity, run_id)
);

CREATE TABLE ingest.chunk (
    tenant_id      ingest.safe_id NOT NULL,
    legal_entity   ingest.entity_id NOT NULL,
    chunk_key      ingest.sha256_hex NOT NULL,
    batch_key      ingest.sha256_hex NOT NULL,
    partition_no   integer NOT NULL CHECK (partition_no >= 0),
    content_sha256 ingest.sha256_hex NOT NULL,
    record_count   bigint NOT NULL CHECK (record_count >= 0),
    byte_count     bigint NOT NULL CHECK (byte_count >= 0),
    valid_from     timestamptz NOT NULL,
    system_from    timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (tenant_id, chunk_key)
);

CREATE TABLE ingest.control_total (
    tenant_id    ingest.safe_id NOT NULL,
    legal_entity ingest.entity_id NOT NULL,
    run_id       ingest.safe_id NOT NULL,
    batch_key    ingest.sha256_hex NOT NULL,
    total_name   ingest.safe_id NOT NULL,
    independence text NOT NULL
        CHECK (independence IN ('LEDGER_BALANCE', 'FILE_TRAILER', 'SOURCE_AGGREGATE')),
    unscaled     ingest.unscaled_amount NOT NULL,
    scale        smallint NOT NULL CHECK (scale BETWEEN 0 AND 38),
    currency     char(3) NOT NULL CHECK (currency ~ '^[A-Z]{3}$'),
    valid_from   timestamptz NOT NULL,
    system_from  timestamptz NOT NULL DEFAULT clock_timestamp(),
    FOREIGN KEY (tenant_id, legal_entity, run_id, batch_key)
        REFERENCES ingest.batch (tenant_id, legal_entity, run_id, batch_key)
);

CREATE TABLE ingest.completeness_verdict (
    tenant_id    ingest.safe_id NOT NULL,
    legal_entity ingest.entity_id NOT NULL,
    run_id       ingest.safe_id NOT NULL,
    batch_key    ingest.sha256_hex NOT NULL,
    verdict      text NOT NULL CHECK (verdict IN ('COMPLETE', 'INCOMPLETE', 'UNPROVABLE')),
    valid_from   timestamptz NOT NULL,
    system_from  timestamptz NOT NULL DEFAULT clock_timestamp(),
    FOREIGN KEY (tenant_id, legal_entity, run_id, batch_key)
        REFERENCES ingest.batch (tenant_id, legal_entity, run_id, batch_key)
);

CREATE TABLE ingest.snapshot (
    tenant_id            ingest.safe_id NOT NULL,
    legal_entity         ingest.entity_id NOT NULL,
    run_id               ingest.safe_id NOT NULL,
    source_id            ingest.safe_id NOT NULL,
    ledger               ingest.safe_id NOT NULL,
    period               ingest.safe_id NOT NULL,
    close_epoch          integer NOT NULL CHECK (close_epoch >= 1),
    snapshot_version     integer NOT NULL CHECK (snapshot_version >= 1),
    supersedes           integer CHECK (supersedes >= 1),
    manifest_sha256      ingest.sha256_hex NOT NULL,
    prev_manifest_sha256 ingest.sha256_hex,
    valid_from           timestamptz NOT NULL,
    system_from          timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (tenant_id, legal_entity, source_id, ledger, period, close_epoch, snapshot_version),
    FOREIGN KEY (tenant_id, legal_entity, run_id, source_id, ledger, period, close_epoch)
        REFERENCES ingest.run
            (tenant_id, legal_entity, run_id, source_id, ledger, period, close_epoch)
);

-- vault_ref points into object storage; it is a path, not an identifier.
CREATE TABLE ingest.quarantine_item (
    tenant_id        ingest.safe_id NOT NULL,
    legal_entity     ingest.entity_id NOT NULL,
    run_id           ingest.safe_id NOT NULL,
    batch_key        ingest.sha256_hex NOT NULL,
    reason_code      ingest.safe_id NOT NULL,
    vault_ref        text NOT NULL CHECK (length(vault_ref) BETWEEN 1 AND 1024),
    contract_version integer NOT NULL CHECK (contract_version >= 1),
    valid_from       timestamptz NOT NULL,
    system_from      timestamptz NOT NULL DEFAULT clock_timestamp(),
    FOREIGN KEY (tenant_id, legal_entity, run_id, batch_key)
        REFERENCES ingest.batch (tenant_id, legal_entity, run_id, batch_key)
);

-- ---------------------------------------------------------------- audit chain (I-5, C-3)

CREATE TABLE audit.audit_hash_chain (
    tenant_id      ingest.safe_id NOT NULL,
    seq            bigint NOT NULL CHECK (seq >= 1),
    kind           ingest.safe_id NOT NULL,
    payload        bytea NOT NULL,
    created_at_iso text NOT NULL,
    prev_hash      char(64) NOT NULL CHECK (prev_hash ~ '^[0-9a-f]{64}$'),
    row_hash       char(64) NOT NULL UNIQUE CHECK (row_hash ~ '^[0-9a-f]{64}$'),
    system_from    timestamptz NOT NULL DEFAULT clock_timestamp(),
    -- The writer's digest of the event: a retried append finds its row (I-4).
    event_key      ingest.sha256_hex NOT NULL,
    UNIQUE (tenant_id, seq),
    UNIQUE (tenant_id, event_key)
);

-- The only way the application writes to the chain. The advisory lock serialises the writers of
-- one tenant until they commit, so no two rows can follow the same predecessor.
-- pg_temp is listed last on purpose: unlisted, it would be searched first.
CREATE FUNCTION audit.append(kind text, payload bytea, event_key text) RETURNS text
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, audit, pg_temp
AS $$
DECLARE
    v_tenant  text := nullif(current_setting('ledgerproof.tenant_id', true), '');
    v_type    text;
    v_seq     bigint;
    v_prev    text;
    v_created text;
    v_hash    text;
    v_known   record;
BEGIN
    IF v_tenant IS NULL THEN
        RAISE EXCEPTION 'audit.append: no tenant is set' USING ERRCODE = 'LP004';
    END IF;
    -- A parse error would quote the payload, so it is replaced.
    BEGIN
        v_type := convert_from(append.payload, 'UTF8')::jsonb ->> 't';
    EXCEPTION WHEN data_exception THEN
        v_type := NULL;
    END;
    IF v_type IS NULL
       OR split_part(v_type, '/', 1) <> 'lp'
       OR split_part(v_type, '/', 2) <> 'audit'
       OR split_part(v_type, '/', 3) <> append.kind
       OR split_part(v_type, '/', 4) !~ '^[1-9][0-9]*$'
       OR split_part(v_type, '/', 5) <> ''
       OR append.kind !~ '^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$'
       OR append.event_key IS NULL
       OR append.event_key !~ '^[0-9a-f]{64}$' THEN
        RAISE EXCEPTION 'audit.append: payload refused' USING ERRCODE = 'LP003';
    END IF;

    PERFORM pg_advisory_xact_lock(hashtextextended('lp-audit:' || v_tenant, 0));
    -- Under the lock, so a retry racing the first attempt sees its row.
    SELECT c.payload, c.row_hash INTO v_known
    FROM audit.audit_hash_chain AS c
    WHERE c.tenant_id = v_tenant AND c.event_key = append.event_key;
    IF FOUND THEN
        -- The payload's t names the kind, so an equal payload is an equal kind.
        IF v_known.payload <> append.payload THEN
            RAISE EXCEPTION 'audit.append: event key already used' USING ERRCODE = 'LP005';
        END IF;
        RETURN v_known.row_hash;
    END IF;

    SELECT c.seq, c.row_hash INTO v_seq, v_prev
    FROM audit.audit_hash_chain AS c
    WHERE c.tenant_id = v_tenant
    ORDER BY c.seq DESC
    LIMIT 1;
    v_seq := coalesce(v_seq, 0) + 1;
    v_prev := coalesce(v_prev, repeat('0', 64));
    v_created := to_char(clock_timestamp() AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US"Z"');
    v_hash := encode(
        sha256(convert_to(v_prev, 'UTF8') || append.payload || convert_to(v_created, 'UTF8')),
        'hex');
    INSERT INTO audit.audit_hash_chain
        (tenant_id, seq, kind, payload, created_at_iso, prev_hash, row_hash, event_key)
    VALUES (v_tenant, v_seq, append.kind, append.payload, v_created, v_prev, v_hash,
            append.event_key);
    RETURN v_hash;
END
$$;

-- ---------------------------------------------------------------- run state

-- One step at a time, only along legal_transition, and a FAILED run resumes only the state it
-- held just before it failed (states.py leaves that rule to the database). Two writers racing
-- for one seq are settled by the unique key.
CREATE FUNCTION ingest.check_run_event() RETURNS trigger
LANGUAGE plpgsql
SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    v_prev   text;
    v_before text;
BEGIN
    IF NEW.seq = 1 THEN
        IF NEW.state = 'DETECTED' THEN
            RETURN NEW;
        END IF;
    ELSE
        SELECT e.state INTO v_prev FROM ingest.run_event AS e
        WHERE e.tenant_id = NEW.tenant_id AND e.run_id = NEW.run_id
          AND e.legal_entity = NEW.legal_entity AND e.seq = NEW.seq - 1;
        IF EXISTS (SELECT FROM ingest.legal_transition AS t
                   WHERE t.from_state = v_prev AND t.to_state = NEW.state) THEN
            IF v_prev <> 'FAILED' OR NEW.state = 'ABANDONED' THEN
                RETURN NEW;
            END IF;
            SELECT e.state INTO v_before FROM ingest.run_event AS e
            WHERE e.tenant_id = NEW.tenant_id AND e.run_id = NEW.run_id AND e.seq = NEW.seq - 2;
            IF v_before = NEW.state THEN
                RETURN NEW;
            END IF;
        END IF;
    END IF;
    RAISE EXCEPTION 'illegal run state transition' USING ERRCODE = 'LP001';
END
$$;

CREATE TRIGGER check_run_event BEFORE INSERT ON ingest.run_event
    FOR EACH ROW EXECUTE FUNCTION ingest.check_run_event();

-- Each run's latest event as of both time axes. system_to is when the next event replaced it,
-- and NULL if that had not happened by as_of_system, so a read of the past does not change.
-- system_from is stamped at insert, not at commit: a read as of an instant inside another
-- transaction's insert-to-commit window will include that row once it has committed.
-- Runs as the caller, so RLS applies.
CREATE FUNCTION ingest.run_current(as_of_valid timestamptz, as_of_system timestamptz)
RETURNS TABLE (
    tenant_id    text,
    legal_entity text,
    run_id       text,
    seq          integer,
    state        text,
    valid_from   timestamptz,
    system_from  timestamptz,
    system_to    timestamptz
)
LANGUAGE sql
STABLE
AS $$
    SELECT DISTINCT ON (v.tenant_id, v.run_id)
        v.tenant_id::text, v.legal_entity::text, v.run_id::text, v.seq, v.state,
        v.valid_from, v.system_from,
        CASE WHEN v.system_to <= as_of_system THEN v.system_to END
    FROM (
        SELECT e.*, lead(e.system_from)
                        OVER (PARTITION BY e.tenant_id, e.run_id ORDER BY e.seq) AS system_to
        FROM ingest.run_event AS e
    ) AS v
    WHERE v.valid_from <= as_of_valid AND v.system_from <= as_of_system
    ORDER BY v.tenant_id, v.run_id, v.seq DESC
$$;

-- The same read for one run. The run is filtered inside, so only its events are scanned.
CREATE FUNCTION ingest.run_version(
    run_id text, as_of_valid timestamptz, as_of_system timestamptz)
RETURNS TABLE (
    legal_entity text,
    seq          integer,
    state        text,
    valid_from   timestamptz,
    system_from  timestamptz,
    system_to    timestamptz
)
LANGUAGE sql
STABLE
AS $$
    SELECT v.legal_entity::text, v.seq, v.state, v.valid_from, v.system_from,
        CASE WHEN v.system_to <= run_version.as_of_system THEN v.system_to END
    FROM (
        SELECT e.*, lead(e.system_from) OVER (ORDER BY e.seq) AS system_to
        FROM ingest.run_event AS e
        WHERE e.run_id = run_version.run_id
    ) AS v
    WHERE v.valid_from <= run_version.as_of_valid
      AND v.system_from <= run_version.as_of_system
    ORDER BY v.seq DESC
    LIMIT 1
$$;

-- ---------------------------------------------------------------- append-only, tenancy, grants

CREATE FUNCTION ingest.refuse_change() RETURNS trigger
LANGUAGE plpgsql
SET search_path = pg_catalog, pg_temp
AS $$
BEGIN
    RAISE EXCEPTION 'rows are only inserted' USING ERRCODE = 'LP002';
END
$$;

CREATE FUNCTION ingest.stamp_system_from() RETURNS trigger
LANGUAGE plpgsql
SET search_path = pg_catalog, pg_temp
AS $$
BEGIN
    NEW.system_from := clock_timestamp();
    RETURN NEW;
END
$$;

REVOKE ALL ON ALL FUNCTIONS IN SCHEMA ingest FROM PUBLIC;
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA audit FROM PUBLIC;
GRANT USAGE ON SCHEMA ingest, audit TO ingest_app;
GRANT EXECUTE ON FUNCTION audit.append(text, bytea, text) TO ingest_app;
GRANT EXECUTE ON FUNCTION ingest.run_current(timestamptz, timestamptz) TO ingest_app;
GRANT EXECUTE ON FUNCTION ingest.run_version(text, timestamptz, timestamptz) TO ingest_app;
GRANT SELECT ON ingest.schema_migration, ingest.legal_transition, audit.audit_hash_chain
    TO ingest_app;

DO $$
DECLARE
    v_table     record;
    v_name      text;
    v_reference boolean;
BEGIN
    FOR v_table IN
        SELECT n.nspname AS schema_name, c.relname AS table_name, c.oid AS table_oid
        FROM pg_class AS c
        JOIN pg_namespace AS n ON n.oid = c.relnamespace
        WHERE n.nspname IN ('ingest', 'audit') AND c.relkind = 'r'
    LOOP
        v_name := format('%I.%I', v_table.schema_name, v_table.table_name);
        v_reference := v_name IN ('ingest.schema_migration', 'ingest.legal_transition');

        EXECUTE format('CREATE TRIGGER refuse_row_change BEFORE UPDATE OR DELETE ON %s '
                       'FOR EACH ROW EXECUTE FUNCTION ingest.refuse_change()', v_name);
        EXECUTE format('CREATE TRIGGER refuse_truncate BEFORE TRUNCATE ON %s '
                       'FOR EACH STATEMENT EXECUTE FUNCTION ingest.refuse_change()', v_name);
        IF EXISTS (SELECT FROM pg_attribute AS a
                   WHERE a.attrelid = v_table.table_oid AND a.attname = 'system_from') THEN
            EXECUTE format('CREATE TRIGGER stamp_system_from BEFORE INSERT ON %s '
                           'FOR EACH ROW EXECUTE FUNCTION ingest.stamp_system_from()', v_name);
        END IF;

        EXECUTE format('ALTER TABLE %s ENABLE ROW LEVEL SECURITY', v_name);
        EXECUTE format('ALTER TABLE %s FORCE ROW LEVEL SECURITY', v_name);
        IF v_reference THEN
            EXECUTE format('CREATE POLICY reference_rows ON %s USING (true)', v_name);
        ELSE
            -- An unset or empty setting matches no row, because no tenant_id is empty.
            EXECUTE format(
                'CREATE POLICY tenant_rows ON %s '
                'USING (tenant_id = current_setting(''ledgerproof.tenant_id'', true)) '
                'WITH CHECK (tenant_id = current_setting(''ledgerproof.tenant_id'', true))',
                v_name);
        END IF;
        IF v_table.schema_name = 'ingest' AND NOT v_reference THEN
            EXECUTE format('GRANT SELECT, INSERT ON %s TO ingest_app', v_name);
        END IF;
    END LOOP;
END
$$;
