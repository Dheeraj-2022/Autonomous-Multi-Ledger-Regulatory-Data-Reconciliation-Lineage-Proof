-- L01 Phase 1, Task 10: sealing. The software a run used, where each sealed manifest and capture
-- log is stored, and the rules that keep each source's manifests one chain. 0001's rules hold for
-- the new tables: rows are only inserted, system_from is stamped by the database, row-level
-- security is forced with one tenant policy, and the application may only read and insert.
--
-- 0001's snapshot table gets three unique indexes, which add rules and change no row:
--   * one snapshot per run;
--   * one snapshot per manifest;
--   * one successor per predecessor, per tenant, entity and source. NULLS NOT DISTINCT makes
--     the first manifest of a source unique too, so two seals can never fork the chain.

CREATE TABLE ingest.run_software (
    tenant_id    ingest.safe_id NOT NULL,
    legal_entity ingest.entity_id NOT NULL,
    run_id       ingest.safe_id NOT NULL,
    connector    text NOT NULL CHECK (connector ~ '^[A-Za-z0-9][A-Za-z0-9._/+-]{0,127}$'),
    record_core  text NOT NULL CHECK (record_core ~ '^[A-Za-z0-9][A-Za-z0-9._/+-]{0,127}$'),
    valid_from   timestamptz NOT NULL,
    system_from  timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (tenant_id, run_id),
    FOREIGN KEY (tenant_id, legal_entity, run_id)
        REFERENCES ingest.run (tenant_id, legal_entity, run_id)
);

CREATE UNIQUE INDEX snapshot_one_per_run ON ingest.snapshot (tenant_id, run_id);
CREATE UNIQUE INDEX snapshot_one_per_manifest ON ingest.snapshot (tenant_id, manifest_sha256);
CREATE UNIQUE INDEX snapshot_one_successor
    ON ingest.snapshot (tenant_id, legal_entity, source_id, prev_manifest_sha256)
    NULLS NOT DISTINCT;

-- Where the signed manifest object is. It is stored before this row, under its own hash.
CREATE TABLE ingest.snapshot_object (
    tenant_id       ingest.safe_id NOT NULL,
    legal_entity    ingest.entity_id NOT NULL,
    run_id          ingest.safe_id NOT NULL,
    manifest_sha256 ingest.sha256_hex NOT NULL,
    object_key      text NOT NULL CHECK (length(object_key) BETWEEN 1 AND 1024),
    version_id      text NOT NULL CHECK (length(version_id) BETWEEN 1 AND 1024),
    valid_from      timestamptz NOT NULL,
    system_from     timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (tenant_id, run_id),
    UNIQUE (tenant_id, manifest_sha256),
    FOREIGN KEY (tenant_id, run_id) REFERENCES ingest.snapshot (tenant_id, run_id)
);

-- Each sealed batch's capture log: every object the batch stored, with its digest and length.
CREATE TABLE ingest.batch_seal (
    tenant_id          ingest.safe_id NOT NULL,
    legal_entity       ingest.entity_id NOT NULL,
    run_id             ingest.safe_id NOT NULL,
    batch_key          ingest.sha256_hex NOT NULL,
    capture_log_sha256 ingest.sha256_hex NOT NULL,
    log_key            text NOT NULL CHECK (length(log_key) BETWEEN 1 AND 1024),
    log_version        text NOT NULL CHECK (length(log_version) BETWEEN 1 AND 1024),
    valid_from         timestamptz NOT NULL,
    system_from        timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (tenant_id, run_id, batch_key),
    FOREIGN KEY (tenant_id, run_id) REFERENCES ingest.snapshot (tenant_id, run_id),
    FOREIGN KEY (tenant_id, run_id, batch_key)
        REFERENCES ingest.batch_proof (tenant_id, run_id, batch_key)
);

DO $$
DECLARE
    v_name text;
BEGIN
    FOREACH v_name IN ARRAY ARRAY['ingest.run_software', 'ingest.snapshot_object',
                                  'ingest.batch_seal']
    LOOP
        EXECUTE format('CREATE TRIGGER refuse_row_change BEFORE UPDATE OR DELETE ON %s '
                       'FOR EACH ROW EXECUTE FUNCTION ingest.refuse_change()', v_name);
        EXECUTE format('CREATE TRIGGER refuse_truncate BEFORE TRUNCATE ON %s '
                       'FOR EACH STATEMENT EXECUTE FUNCTION ingest.refuse_change()', v_name);
        EXECUTE format('CREATE TRIGGER stamp_system_from BEFORE INSERT ON %s '
                       'FOR EACH ROW EXECUTE FUNCTION ingest.stamp_system_from()', v_name);
        EXECUTE format('ALTER TABLE %s ENABLE ROW LEVEL SECURITY', v_name);
        EXECUTE format('ALTER TABLE %s FORCE ROW LEVEL SECURITY', v_name);
        EXECUTE format(
            'CREATE POLICY tenant_rows ON %s '
            'USING (tenant_id = current_setting(''ledgerproof.tenant_id'', true)) '
            'WITH CHECK (tenant_id = current_setting(''ledgerproof.tenant_id'', true))',
            v_name);
        EXECUTE format('GRANT SELECT, INSERT ON %s TO ingest_app', v_name);
    END LOOP;
END
$$;
