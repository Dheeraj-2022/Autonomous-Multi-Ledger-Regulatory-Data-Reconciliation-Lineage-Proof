-- L01 Phase 1, Task 9: what a capture records, in the order it happens: the run's cut, each
-- batch's key material, every landed chunk, the end of each batch with the source's own totals,
-- every decoded chunk, and each batch's proof. 0001's rules hold for every table here: rows are
-- only inserted, system_from is stamped by the database, row-level security is forced with one
-- tenant policy, and the application may only read and insert.
--
-- 0001's control_total cannot hold the scope of a total or a count without a currency, so the
-- source's totals are kept in batch_end and the verdict's details in batch_proof, as canonical
-- JSON. control_total and completeness_verdict stay empty (ruling R49).
-- A batch's data key is kept only wrapped by the KMS. A native key, which is source data, is
-- kept only sealed under that data key (chunk_capture.last_key_sealed).

CREATE TABLE ingest.run_cut (
    tenant_id    ingest.safe_id NOT NULL,
    legal_entity ingest.entity_id NOT NULL,
    run_id       ingest.safe_id NOT NULL,
    cut_kind     ingest.safe_id NOT NULL,
    cut_value    text NOT NULL CHECK (cut_value ~ '^[!-~]+$' AND length(cut_value) <= 256),
    cut_strength text NOT NULL CHECK (cut_strength IN ('SNAPSHOT', 'QUIESCED', 'HIGH_WATER')),
    valid_from   timestamptz NOT NULL,
    system_from  timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (tenant_id, run_id),
    FOREIGN KEY (tenant_id, legal_entity, run_id)
        REFERENCES ingest.run (tenant_id, legal_entity, run_id)
);

CREATE TABLE ingest.batch_capture (
    tenant_id          ingest.safe_id NOT NULL,
    legal_entity       ingest.entity_id NOT NULL,
    run_id             ingest.safe_id NOT NULL,
    batch_key          ingest.sha256_hex NOT NULL,
    object_name        ingest.safe_id NOT NULL,
    contract_version   integer NOT NULL CHECK (contract_version >= 1),
    schema_fingerprint text NOT NULL CHECK (schema_fingerprint ~ '^sha256:[0-9a-f]{64}$'),
    wrapped_dek        bytea NOT NULL CHECK (octet_length(wrapped_dek) BETWEEN 24 AND 4096),
    kms_key_id         ingest.safe_id NOT NULL,
    kms_key_class      text NOT NULL CHECK (kms_key_class IN ('kms', 'dev-key')),
    totals_offered     boolean NOT NULL,
    valid_from         timestamptz NOT NULL,
    system_from        timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (tenant_id, run_id, batch_key),
    UNIQUE (tenant_id, run_id, object_name),
    UNIQUE (tenant_id, legal_entity, run_id, batch_key),
    FOREIGN KEY (tenant_id, legal_entity, run_id, batch_key)
        REFERENCES ingest.batch (tenant_id, legal_entity, run_id, batch_key)
);

CREATE TABLE ingest.chunk_capture (
    tenant_id         ingest.safe_id NOT NULL,
    legal_entity      ingest.entity_id NOT NULL,
    run_id            ingest.safe_id NOT NULL,
    batch_key         ingest.sha256_hex NOT NULL,
    seq               integer NOT NULL CHECK (seq >= 0),
    chunk_key         ingest.sha256_hex NOT NULL,
    first_pos         bigint NOT NULL CHECK (first_pos >= 0),
    record_count      bigint NOT NULL CHECK (record_count >= 1),
    last_key_sealed   bytea NOT NULL CHECK (octet_length(last_key_sealed) BETWEEN 33 AND 16777216),
    object_key        text NOT NULL CHECK (length(object_key) BETWEEN 1 AND 1024),
    version_id        text NOT NULL CHECK (length(version_id) BETWEEN 1 AND 1024),
    ciphertext_length bigint NOT NULL CHECK (ciphertext_length >= 0),
    valid_from        timestamptz NOT NULL,
    system_from       timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (tenant_id, run_id, batch_key, seq),
    UNIQUE (tenant_id, legal_entity, run_id, batch_key, seq),
    FOREIGN KEY (tenant_id, legal_entity, run_id, batch_key)
        REFERENCES ingest.batch_capture (tenant_id, legal_entity, run_id, batch_key),
    FOREIGN KEY (tenant_id, chunk_key) REFERENCES ingest.chunk (tenant_id, chunk_key)
);

CREATE TABLE ingest.batch_end (
    tenant_id      ingest.safe_id NOT NULL,
    legal_entity   ingest.entity_id NOT NULL,
    run_id         ingest.safe_id NOT NULL,
    batch_key      ingest.sha256_hex NOT NULL,
    chunk_count    integer NOT NULL CHECK (chunk_count >= 0),
    record_count   bigint NOT NULL CHECK (record_count >= 0),
    control_totals bytea NOT NULL,
    valid_from     timestamptz NOT NULL,
    system_from    timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (tenant_id, run_id, batch_key),
    UNIQUE (tenant_id, legal_entity, run_id, batch_key),
    FOREIGN KEY (tenant_id, legal_entity, run_id, batch_key)
        REFERENCES ingest.batch_capture (tenant_id, legal_entity, run_id, batch_key)
);

CREATE TABLE ingest.chunk_decode (
    tenant_id       ingest.safe_id NOT NULL,
    legal_entity    ingest.entity_id NOT NULL,
    run_id          ingest.safe_id NOT NULL,
    batch_key       ingest.sha256_hex NOT NULL,
    seq             integer NOT NULL CHECK (seq >= 0),
    outcome         text NOT NULL CHECK (outcome IN ('DECODED', 'QUARANTINED')),
    reason_code     ingest.safe_id,
    record_count    bigint NOT NULL CHECK (record_count >= 1),
    row_count       bigint NOT NULL CHECK (row_count >= 0),
    reject_count    bigint NOT NULL CHECK (reject_count >= 0),
    rejects         bytea NOT NULL,
    leaf_hashes     bytea NOT NULL CHECK (octet_length(leaf_hashes) = 32 * record_count),
    typed_key       text CHECK (length(typed_key) BETWEEN 1 AND 1024),
    typed_version   text CHECK (length(typed_version) BETWEEN 1 AND 1024),
    captured_totals bytea NOT NULL,
    decoder         text NOT NULL CHECK (decoder ~ '^[A-Za-z0-9][A-Za-z0-9._/-]{0,127}$'),
    valid_from      timestamptz NOT NULL,
    system_from     timestamptz NOT NULL DEFAULT clock_timestamp(),
    CHECK ((outcome = 'QUARANTINED') = (reason_code IS NOT NULL)),
    CHECK ((outcome = 'DECODED') = (typed_key IS NOT NULL AND typed_version IS NOT NULL)),
    CHECK (outcome = 'DECODED' OR (row_count = 0 AND reject_count = 0)),
    CHECK (row_count + reject_count <= record_count),
    UNIQUE (tenant_id, run_id, batch_key, seq),
    FOREIGN KEY (tenant_id, legal_entity, run_id, batch_key, seq)
        REFERENCES ingest.chunk_capture (tenant_id, legal_entity, run_id, batch_key, seq)
);

CREATE TABLE ingest.batch_proof (
    tenant_id    ingest.safe_id NOT NULL,
    legal_entity ingest.entity_id NOT NULL,
    run_id       ingest.safe_id NOT NULL,
    batch_key    ingest.sha256_hex NOT NULL,
    record_count bigint NOT NULL CHECK (record_count >= 0),
    merkle_root  ingest.sha256_hex NOT NULL,
    verdict      text NOT NULL CHECK (verdict IN ('COMPLETE', 'INCOMPLETE', 'UNPROVABLE')),
    reason       ingest.safe_id NOT NULL,
    grade        text CHECK (grade IN ('LEDGER_BALANCE', 'FILE_TRAILER', 'SOURCE_AGGREGATE')),
    rejected     bigint NOT NULL CHECK (rejected >= 0),
    quarantined  integer NOT NULL CHECK (quarantined >= 0),
    verdict_json bytea NOT NULL,
    valid_from   timestamptz NOT NULL,
    system_from  timestamptz NOT NULL DEFAULT clock_timestamp(),
    CHECK ((verdict = 'COMPLETE') OR grade IS NULL),
    UNIQUE (tenant_id, run_id, batch_key),
    FOREIGN KEY (tenant_id, legal_entity, run_id, batch_key)
        REFERENCES ingest.batch_end (tenant_id, legal_entity, run_id, batch_key)
);

-- The same treatment as 0001 gives its tables, for these six only.
DO $$
DECLARE
    v_name text;
BEGIN
    FOREACH v_name IN ARRAY ARRAY['ingest.run_cut', 'ingest.batch_capture', 'ingest.chunk_capture',
                                  'ingest.batch_end', 'ingest.chunk_decode', 'ingest.batch_proof']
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
