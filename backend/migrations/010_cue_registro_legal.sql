-- Migration 010: legal copy and validation verdict of each SIEX record.
-- A treatment is recorded whatever its legal verdict (Reg. (UE) 2023/564, art. 3):
-- the verdict and the legal copy (local day and hour, crop, BBCH...) live here,
-- the broker keeps only the official record.
-- Additive and idempotent. Every new column is nullable: code without them keeps working.

ALTER TABLE cue_registro_siex
    ADD COLUMN IF NOT EXISTS validacion_estado  VARCHAR(20),
    ADD COLUMN IF NOT EXISTS validacion_detalle JSONB,
    ADD COLUMN IF NOT EXISTS validado_en        TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS campos_legales     JSONB;

ALTER TABLE cue_registro_siex_version
    ADD COLUMN IF NOT EXISTS validacion_estado  VARCHAR(20),
    ADD COLUMN IF NOT EXISTS validacion_detalle JSONB,
    ADD COLUMN IF NOT EXISTS validado_en        TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS campos_legales     JSONB;

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'chk_cue_registro_validacion') THEN
        ALTER TABLE cue_registro_siex ADD CONSTRAINT chk_cue_registro_validacion
            CHECK (validacion_estado IN ('valido', 'no_valido', 'no_validado'));
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'chk_cue_registro_version_validacion') THEN
        ALTER TABLE cue_registro_siex_version ADD CONSTRAINT chk_cue_registro_version_validacion
            CHECK (validacion_estado IN ('valido', 'no_valido', 'no_validado'));
    END IF;
    -- 'complecion': a legal field completed in cue (land situation without a crop).
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'chk_cue_registro_version_motivo'
          AND pg_get_constraintdef(oid) LIKE '%complecion%'
    ) THEN
        ALTER TABLE cue_registro_siex_version DROP CONSTRAINT IF EXISTS chk_cue_registro_version_motivo;
        ALTER TABLE cue_registro_siex_version ADD CONSTRAINT chk_cue_registro_version_motivo
            CHECK (motivo IN ('reemplazo', 'baja', 'restauracion', 'complecion'));
    END IF;
END
$$;
