-- Migration 013: records made in cue without a field operation (Reg. (UE) 2023/564, annex rows 2 and 3:
-- treatment of closed spaces and of seed). Expand only: nothing is dropped or rewritten.
--
-- - `origen` says where a record comes from: 'operacion' (every existing row, derived from a field
--   operation) or 'directo' (made in cue; its own URN is its key).
-- - `operation_urn` becomes optional, and only a 'directo' row may leave it empty.
-- Idempotent: every step checks before it changes.

ALTER TABLE cue_registro_siex
    ADD COLUMN IF NOT EXISTS origen VARCHAR(20) NOT NULL DEFAULT 'operacion';

ALTER TABLE cue_registro_siex
    ALTER COLUMN operation_urn DROP NOT NULL;

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'chk_cue_registro_origen') THEN
        ALTER TABLE cue_registro_siex ADD CONSTRAINT chk_cue_registro_origen
            CHECK (origen IN ('operacion', 'directo'));
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'chk_cue_registro_origen_operacion') THEN
        ALTER TABLE cue_registro_siex ADD CONSTRAINT chk_cue_registro_origen_operacion
            CHECK ((origen = 'operacion') = (operation_urn IS NOT NULL));
    END IF;
END
$$;
