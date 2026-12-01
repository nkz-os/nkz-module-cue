-- Migration 008: the module role owns the tables created by 007.
-- 007 created them without an owner statement, so a run by any other role left
-- nkz_module_cue without access. Idempotent and additive; a no-op where the role
-- does not exist (local development) or already owns the objects.

DO $$
DECLARE
    t text;
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'nkz_module_cue') THEN
        RAISE NOTICE 'role nkz_module_cue not found; ownership unchanged';
        RETURN;
    END IF;
    FOREACH t IN ARRAY ARRAY['cue_equipo_aplicacion', 'cue_aplicador_ropo', 'cue_producto_ropo_uso'] LOOP
        IF to_regclass('public.' || t) IS NOT NULL THEN
            EXECUTE format('ALTER TABLE public.%I OWNER TO nkz_module_cue', t);
        END IF;
        IF to_regclass('public.' || t || '_id_seq') IS NOT NULL THEN
            EXECUTE format('ALTER SEQUENCE public.%I OWNER TO nkz_module_cue', t || '_id_seq');
        END IF;
    END LOOP;
END $$;
