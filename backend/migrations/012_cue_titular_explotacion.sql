-- 012: the holder of each farm (PND-773): block 1 of the campaign notebook and the SIEX header.
-- Personal data: only CUE's own role reaches it. Idempotent; it only adds.

CREATE TABLE IF NOT EXISTS cue_titular_explotacion (
    tenant_id              VARCHAR(255) NOT NULL,
    farm_id                VARCHAR(512) NOT NULL,
    tipo_persona           VARCHAR(16)  NOT NULL DEFAULT 'fisica',
    nif                    VARCHAR(16)  NOT NULL,
    nombre_o_razon_social  VARCHAR(255) NOT NULL,
    apellidos              VARCHAR(255),
    domicilio              VARCHAR(255),
    cp                     VARCHAR(255),
    municipio              VARCHAR(255),
    provincia              VARCHAR(255),
    telefono               VARCHAR(255),
    email                  VARCHAR(255),
    representante_nif      VARCHAR(16),
    representante_nombre   VARCHAR(255),
    creado_en              TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    actualizado_en         TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    CONSTRAINT pk_cue_titular_explotacion PRIMARY KEY (tenant_id, farm_id),
    CONSTRAINT chk_cue_titular_tipo_persona CHECK (tipo_persona IN ('fisica', 'juridica'))
);

-- Owned by CUE's role, like the other masters (008). Production gives every new table to nekazari and
-- nkz_core by default privileges: this one is personal data, so they lose it. CUE deletes its rows with its
-- own role when a tenant is erased (module participant of the erasure design).
DO $$
DECLARE
    r text;
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'nkz_module_cue') THEN
        ALTER TABLE public.cue_titular_explotacion OWNER TO nkz_module_cue;
    ELSE
        RAISE NOTICE 'role nkz_module_cue not found; ownership unchanged';
    END IF;
    FOREACH r IN ARRAY ARRAY['nekazari', 'nkz_core'] LOOP
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = r) THEN
            EXECUTE format('REVOKE ALL ON public.cue_titular_explotacion FROM %I', r);
        END IF;
    END LOOP;
    REVOKE ALL ON public.cue_titular_explotacion FROM PUBLIC;
END $$;
