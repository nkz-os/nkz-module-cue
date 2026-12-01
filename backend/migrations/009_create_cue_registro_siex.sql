-- Migration 009: SIEX record ledger (AgriFertilize / AgriPhytosanitary).
-- The broker holds only current records; versions, withdrawals and the
-- applicator live here. Infrastructure data, NOT NGSI-LD entities.
-- Idempotent. Owned by nkz_module_cue when that role exists.

CREATE TABLE IF NOT EXISTS cue_registro_siex (
    urn             VARCHAR(512) PRIMARY KEY,
    tenant_id       VARCHAR(255) NOT NULL,
    entity_type     VARCHAR(40)  NOT NULL,
    operation_urn   VARCHAR(512) NOT NULL,
    aplicador_id    INTEGER REFERENCES cue_aplicador_ropo (id),
    estado          VARCHAR(20)  NOT NULL DEFAULT 'vigente',
    version         INTEGER      NOT NULL DEFAULT 1,
    snapshot        JSONB        NOT NULL,
    created_at      TIMESTAMP    NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMP    NOT NULL DEFAULT NOW(),

    CONSTRAINT chk_cue_registro_tipo CHECK (entity_type IN ('AgriFertilize', 'AgriPhytosanitary')),
    CONSTRAINT chk_cue_registro_estado CHECK (estado IN ('vigente', 'anulado')),
    CONSTRAINT uq_cue_registro_operacion UNIQUE (tenant_id, operation_urn, entity_type)
);

CREATE INDEX IF NOT EXISTS idx_cue_registro_tenant ON cue_registro_siex (tenant_id, estado);

DROP TRIGGER IF EXISTS trg_cue_registro_updated_at ON cue_registro_siex;
CREATE TRIGGER trg_cue_registro_updated_at
    BEFORE UPDATE ON cue_registro_siex
    FOR EACH ROW EXECUTE FUNCTION update_cue_recinto_updated_at();

-- Previous versions (one row per replaced or withdrawn version).
CREATE TABLE IF NOT EXISTS cue_registro_siex_version (
    id              SERIAL PRIMARY KEY,
    urn             VARCHAR(512) NOT NULL REFERENCES cue_registro_siex (urn),
    version         INTEGER      NOT NULL,
    estado          VARCHAR(20)  NOT NULL,
    aplicador_id    INTEGER,
    snapshot        JSONB        NOT NULL,
    motivo          VARCHAR(20)  NOT NULL,
    created_at      TIMESTAMP    NOT NULL DEFAULT NOW(),

    CONSTRAINT chk_cue_registro_version_motivo CHECK (motivo IN ('reemplazo', 'baja', 'restauracion'))
);

CREATE INDEX IF NOT EXISTS idx_cue_registro_version_urn ON cue_registro_siex_version (urn);

-- Records included in each submission (a submission is per farm).
CREATE TABLE IF NOT EXISTS cue_registro_envio (
    urn             VARCHAR(512) NOT NULL REFERENCES cue_registro_siex (urn),
    envio_id        INTEGER      NOT NULL REFERENCES cue_estado_envio (id),
    version         INTEGER      NOT NULL,
    PRIMARY KEY (urn, envio_id)
);

CREATE INDEX IF NOT EXISTS idx_cue_registro_envio_envio ON cue_registro_envio (envio_id);

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'nkz_module_cue') THEN
        ALTER TABLE cue_registro_siex OWNER TO nkz_module_cue;
        ALTER TABLE cue_registro_siex_version OWNER TO nkz_module_cue;
        ALTER TABLE cue_registro_envio OWNER TO nkz_module_cue;
    ELSE
        RAISE NOTICE 'role nkz_module_cue missing: tables of migration 009 keep their current owner';
    END IF;
END
$$;
