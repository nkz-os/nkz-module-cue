-- Migration 011: phytosanitary catalogue loaded from the MAPA product registry exports.
-- Additive and idempotent (expand only): new columns, two new tables, grants for the loader.
-- Catalogue version = the `Fecha` of the MAPA export; each product and use set is SCD Type 2 on it.

-- 1. Products: legal dates from MAPA, and whether the uses of the product are loaded.
ALTER TABLE cue_producto_ropo
    ADD COLUMN IF NOT EXISTS fecha_registro          DATE,
    ADD COLUMN IF NOT EXISTS fecha_caducidad         DATE,
    ADD COLUMN IF NOT EXISTS fecha_cancelacion       DATE,
    ADD COLUMN IF NOT EXISTS fecha_limite_venta      DATE,
    ADD COLUMN IF NOT EXISTS fecha_modificacion_mapa DATE,
    ADD COLUMN IF NOT EXISTS id_producto_mapa        INTEGER,
    ADD COLUMN IF NOT EXISTS formulado               TEXT,
    ADD COLUMN IF NOT EXISTS usos_cargados           BOOLEAN NOT NULL DEFAULT false,
    ADD COLUMN IF NOT EXISTS usos_hash               VARCHAR(64),
    ADD COLUMN IF NOT EXISTS version_catalogo        DATE;

-- At most one open version per registry number.
CREATE UNIQUE INDEX IF NOT EXISTS ux_ropo_version_abierta
    ON cue_producto_ropo (numero_registro) WHERE fecha_fin_validez IS NULL;

-- 2. Uses (product x crop or crop group x agent), as published by MAPA.
ALTER TABLE cue_producto_ropo_uso
    ADD COLUMN IF NOT EXISTS codigo_cultivo        VARCHAR(16),
    ADD COLUMN IF NOT EXISTS codigo_agente         VARCHAR(32),
    ADD COLUMN IF NOT EXISTS plazo_seguridad_texto VARCHAR(64),
    ADD COLUMN IF NOT EXISTS aplicaciones_texto    VARCHAR(64),
    ADD COLUMN IF NOT EXISTS intervalo_texto       VARCHAR(128),
    ADD COLUMN IF NOT EXISTS volumen_caldo_texto   TEXT,
    ADD COLUMN IF NOT EXISTS bbch                  TEXT,
    ADD COLUMN IF NOT EXISTS condicionamiento      TEXT,
    ADD COLUMN IF NOT EXISTS tipo_usuario          VARCHAR(64),
    ADD COLUMN IF NOT EXISTS ambito                VARCHAR(64),
    ADD COLUMN IF NOT EXISTS sistema_cultivo       VARCHAR(64),
    ADD COLUMN IF NOT EXISTS metodo_aplicacion     VARCHAR(128),
    ADD COLUMN IF NOT EXISTS version_catalogo      DATE;

-- MAPA dose units are up to 35 characters ("(ver condic. específico)"...): widen only.
DO $$
BEGIN
    IF (SELECT character_maximum_length FROM information_schema.columns
        WHERE table_name = 'cue_producto_ropo_uso' AND column_name = 'unidad_dosis') < 64 THEN
        ALTER TABLE cue_producto_ropo_uso ALTER COLUMN unidad_dosis TYPE VARCHAR(64);
    END IF;
END
$$;

CREATE INDEX IF NOT EXISTS idx_ropo_uso_codigo_cultivo
    ON cue_producto_ropo_uso (numero_registro, codigo_cultivo);

-- 3. MAPA crops: hierarchical 16-digit code (two digits per level) and EPPO codes.
CREATE TABLE IF NOT EXISTS cue_cultivo_mapa (
    codigo_cultivo   VARCHAR(16) PRIMARY KEY,
    nombre           VARCHAR(255) NOT NULL,
    nombre_latin     VARCHAR(255),
    tipo             VARCHAR(32),
    eppo             TEXT[] NOT NULL DEFAULT '{}',
    version_catalogo DATE NOT NULL,
    updated_at       TIMESTAMP NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_cultivo_mapa_eppo ON cue_cultivo_mapa USING GIN (eppo);

-- 4. One row per catalogue load attempt: source date, hashes, counts, outcome.
CREATE TABLE IF NOT EXISTS cue_catalogo_carga (
    id           SERIAL PRIMARY KEY,
    fecha_mapa   DATE,
    iniciada_en  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    terminada_en TIMESTAMPTZ,
    resultado    VARCHAR(16) NOT NULL DEFAULT 'en_curso',
    hashes       JSONB NOT NULL DEFAULT '{}'::jsonb,
    conteos      JSONB NOT NULL DEFAULT '{}'::jsonb,
    error        TEXT,
    CONSTRAINT chk_cue_catalogo_carga_resultado
        CHECK (resultado IN ('en_curso', 'ok', 'fallida'))
);
CREATE INDEX IF NOT EXISTS idx_catalogo_carga_ok ON cue_catalogo_carga (fecha_mapa) WHERE resultado = 'ok';

-- 5. The loader runs as the module role. New tables are the module's own; on the existing
-- product table only additive grants (it stays owned by whoever owns it today).
DO $$
DECLARE
    t text;
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'nkz_module_cue') THEN
        RAISE NOTICE 'role nkz_module_cue missing: grants of migration 011 skipped';
        RETURN;
    END IF;
    GRANT SELECT, INSERT, UPDATE ON public.cue_producto_ropo TO nkz_module_cue;
    GRANT USAGE ON SEQUENCE public.cue_producto_ropo_id_seq TO nkz_module_cue;
    GRANT SELECT, INSERT, UPDATE ON public.cue_producto_ropo_uso TO nkz_module_cue;
    GRANT USAGE ON SEQUENCE public.cue_producto_ropo_uso_id_seq TO nkz_module_cue;
    FOREACH t IN ARRAY ARRAY['cue_cultivo_mapa', 'cue_catalogo_carga'] LOOP
        EXECUTE format('ALTER TABLE public.%I OWNER TO nkz_module_cue', t);
    END LOOP;
    EXECUTE 'ALTER SEQUENCE public.cue_catalogo_carga_id_seq OWNER TO nkz_module_cue';
END
$$;
