-- Esquemas por capa. Idempotente: se puede ejecutar en cada arranque.

-- Migración v0.1: las capas se llamaban bronze/silver/gold. Si una base antigua
-- aún tiene esos esquemas (y no los nuevos), se renombran conservando los datos.
DO $$
DECLARE par text[];
BEGIN
    FOREACH par SLICE 1 IN ARRAY ARRAY[['bronze','origen'], ['silver','estandarizado'], ['gold','analitico']] LOOP
        IF EXISTS (SELECT 1 FROM pg_namespace WHERE nspname = par[1])
           AND NOT EXISTS (SELECT 1 FROM pg_namespace WHERE nspname = par[2]) THEN
            -- quote_ident en vez de format(): el driver trata el signo de porcentaje como marcador de parámetro
            -- (por eso este archivo no debe contener ese signo, ni siquiera en comentarios)
            EXECUTE 'ALTER SCHEMA ' || quote_ident(par[1]) || ' RENAME TO ' || quote_ident(par[2]);
        END IF;
    END LOOP;
END $$;

CREATE SCHEMA IF NOT EXISTS origen;         -- dato tal como llega de la fuente, solo se agrega, una tabla por fuente
CREATE SCHEMA IF NOT EXISTS estandarizado;  -- depurado, tipado y sin duplicados (dbt)
CREATE SCHEMA IF NOT EXISTS analitico;      -- agregado y modelado para reportes (dbt)
CREATE SCHEMA IF NOT EXISTS meta;           -- catálogo: el "contexto" que la plataforma acumula

-- Fuentes registradas: espejo del YAML en la base, con historial por hash
CREATE TABLE IF NOT EXISTS meta.sources (
    name          text PRIMARY KEY,
    description   text NOT NULL,
    owner         text,
    tags          text[] NOT NULL DEFAULT '{}',
    type          text NOT NULL,
    enabled       boolean NOT NULL DEFAULT true,
    spec          jsonb NOT NULL,
    spec_hash     text NOT NULL,
    registered_at timestamptz NOT NULL DEFAULT now(),
    updated_at    timestamptz NOT NULL DEFAULT now()
);

-- Cada ejecución de ingesta
CREATE TABLE IF NOT EXISTS meta.runs (
    run_id             uuid PRIMARY KEY,
    source_name        text NOT NULL REFERENCES meta.sources(name),
    started_at         timestamptz NOT NULL DEFAULT now(),
    finished_at        timestamptz,
    status             text NOT NULL CHECK (status IN
                         ('running','success','success_with_warnings','failed_quality','failed')),
    records_extracted  integer NOT NULL DEFAULT 0,
    records_loaded     integer NOT NULL DEFAULT 0,
    cursor_before      text,
    cursor_after       text,
    schema_version     integer,
    error              text
);
CREATE INDEX IF NOT EXISTS runs_source_idx ON meta.runs (source_name, started_at DESC);
-- Qué trajo la ejecución: 'carga' = la fuente (API o archivo base); 'agregado' = registros nuevos que
-- se suman (archivo adicional o filas escritas a mano); 'complemento' = columnas nuevas para filas
-- que ya existen, unidas por la llave.
ALTER TABLE meta.runs ADD COLUMN IF NOT EXISTS kind text NOT NULL DEFAULT 'carga'
    CHECK (kind IN ('carga', 'agregado', 'complemento'));

-- Une varios objetos jsonb en uno: el último valor de cada clave gana. Sirve para que las columnas
-- que llegan de un complemento se sumen al registro sin perder las que ya tenía.
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
                   WHERE n.nspname = 'meta' AND p.proname = 'jsonb_merge') THEN
        CREATE AGGREGATE meta.jsonb_merge(jsonb) (SFUNC = jsonb_concat, STYPE = jsonb, INITCOND = '{}');
    END IF;
END
$$;

-- Último cursor incremental confirmado por fuente
CREATE TABLE IF NOT EXISTS meta.state (
    source_name  text PRIMARY KEY REFERENCES meta.sources(name),
    cursor_value text NOT NULL,
    updated_at   timestamptz NOT NULL DEFAULT now()
);

-- Versiones del esquema observado. Es acumulativo: se crea una versión nueva
-- cuando aparecen columnas o cambia un tipo. Que una columna falte en un lote
-- no cuenta como eliminación (muchas APIs omiten las llaves con valor nulo).
CREATE TABLE IF NOT EXISTS meta.schema_versions (
    source_name text NOT NULL REFERENCES meta.sources(name),
    version     integer NOT NULL,
    columns     jsonb NOT NULL,          -- {"columna": "tipo_inferido", ...}
    added       text[] NOT NULL DEFAULT '{}',
    retyped     text[] NOT NULL DEFAULT '{}',
    run_id      uuid NOT NULL,
    detected_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (source_name, version)
);

-- Perfil estadístico de cada columna en cada carga (línea base para detectar derivas)
CREATE TABLE IF NOT EXISTS meta.column_profiles (
    run_id        uuid NOT NULL REFERENCES meta.runs(run_id),
    source_name   text NOT NULL,
    column_name   text NOT NULL,
    inferred_type text NOT NULL,
    n             integer NOT NULL,
    null_rate     double precision NOT NULL,
    n_distinct    integer NOT NULL,
    min_value     text,
    max_value     text,
    mean          double precision,
    std           double precision,
    p50           double precision,
    PRIMARY KEY (run_id, column_name)
);

-- Resultado de cada regla del contrato en cada carga
CREATE TABLE IF NOT EXISTS meta.quality_results (
    run_id       uuid NOT NULL REFERENCES meta.runs(run_id),
    source_name  text NOT NULL,
    column_name  text NOT NULL,
    rule         text NOT NULL,
    severity     text NOT NULL,
    total        integer NOT NULL,
    failed       integer NOT NULL,
    failure_rate double precision NOT NULL,
    threshold    double precision NOT NULL,
    passed       boolean NOT NULL,
    detail       text
);
CREATE INDEX IF NOT EXISTS quality_run_idx ON meta.quality_results (run_id);

-- Última vez que dbt reconstruyó cada tabla de estandarizado y analitico.
-- La escribe un post-hook de dbt (dbt_project.yml); el frontend la muestra como "actualizado".
CREATE TABLE IF NOT EXISTS meta.construcciones (
    tabla         text PRIMARY KEY,                 -- esquema.tabla
    construida_en timestamptz NOT NULL DEFAULT now()
);
-- 'dbt' = modelo curado; 'plataforma' = publicación automática tras cada carga.
-- La publicación automática nunca sobrescribe una tabla que construye dbt.
ALTER TABLE meta.construcciones ADD COLUMN IF NOT EXISTS construida_por text NOT NULL DEFAULT 'dbt';
-- Filas al construirse: el catálogo las muestra sin contar cada tabla en cada visita.
-- NULL en tablas construidas antes de existir la columna (el catálogo las cuenta una vez).
ALTER TABLE meta.construcciones ADD COLUMN IF NOT EXISTS filas bigint;
-- Nombre de cada columna en la fuente -> nombre con que se publicó (solo publicación automática).
ALTER TABLE meta.construcciones ADD COLUMN IF NOT EXISTS columnas jsonb;
-- Orden de TODAS las columnas de la fuente, también las quitadas del dataset: jsonb no conserva el orden
-- de las claves, y sin esto una columna que se vuelve a incluir reaparecería al final.
ALTER TABLE meta.construcciones ADD COLUMN IF NOT EXISTS orden text[];

-- Evaluación de calidad según MinTIC: una fila por carga y etapa (antes y después de la limpieza).
CREATE TABLE IF NOT EXISTS meta.calidad_mintic (
    run_id      uuid NOT NULL REFERENCES meta.runs(run_id),
    source_name text NOT NULL,
    etapa       text NOT NULL CHECK (etapa IN ('antes', 'despues')),
    score       numeric(5, 1) NOT NULL,
    nivel       text NOT NULL,
    reporte     jsonb NOT NULL,          -- ReporteCalidad
    comparativo jsonb,                   -- ReporteComparativo, en la fila 'despues'
    creada_en   timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (run_id, etapa)
);
CREATE INDEX IF NOT EXISTS calidad_mintic_fuente_idx ON meta.calidad_mintic (source_name, creada_en DESC);

-- Bitácora de cada dataset: notas sobre los datos, su tratamiento, la limpieza y los cargues.
CREATE TABLE IF NOT EXISTS meta.bitacora (
    id         bigserial PRIMARY KEY,
    tabla      text NOT NULL,            -- esquema.tabla
    categoria  text NOT NULL CHECK (categoria IN ('datos', 'tratamiento', 'limpieza', 'cargue')),
    texto      text NOT NULL,
    autor      text NOT NULL,
    automatica boolean NOT NULL DEFAULT false,   -- la escribió la plataforma al cargar
    creada_en  timestamptz NOT NULL DEFAULT now(),
    editada_en timestamptz
);
CREATE INDEX IF NOT EXISTS bitacora_tabla_idx ON meta.bitacora (tabla, creada_en DESC);

-- Textos legales: una fila por versión, con una copia del texto. Es lo que se aceptó, aunque el código cambie.
CREATE TABLE IF NOT EXISTS meta.documentos_legales (
    documento     text NOT NULL,            -- terminos | privacidad
    version       text NOT NULL,
    sha256        text NOT NULL,            -- huella del texto de esa versión
    texto         text NOT NULL,
    registrado_en timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (documento, version)
);

-- Prueba de la autorización de los titulares (Ley 1581 de 2012; Decreto 1074 de 2015, cap. 25): quién aceptó o
-- revocó qué versión, cuándo y desde dónde. Solo se agrega. El sujeto es una huella de la clave de acceso, nunca la
-- clave, ni la IP, ni el navegador: lo mínimo para probar la aceptación.
CREATE TABLE IF NOT EXISTS meta.aceptaciones (
    id            bigserial PRIMARY KEY,
    sujeto        text NOT NULL,            -- huella de la clave; «local» sin ingreso
    documento     text NOT NULL,
    version       text NOT NULL,
    accion        text NOT NULL CHECK (accion IN ('aceptar', 'revocar')),
    contexto      text NOT NULL,            -- ingreso, actualizacion, bitacora.nota, revocacion...
    registrada_en timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (documento, version) REFERENCES meta.documentos_legales (documento, version)
);
CREATE INDEX IF NOT EXISTS aceptaciones_sujeto_idx ON meta.aceptaciones (sujeto, registrada_en DESC);

CREATE OR REPLACE FUNCTION meta.proteger_prueba_legal() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'meta.aceptaciones solo admite inserciones: es la prueba de la autorización';
END $$;
DROP TRIGGER IF EXISTS aceptaciones_solo_insertar ON meta.aceptaciones;
CREATE TRIGGER aceptaciones_solo_insertar BEFORE UPDATE OR DELETE ON meta.aceptaciones
    FOR EACH ROW EXECUTE FUNCTION meta.proteger_prueba_legal();
DROP TRIGGER IF EXISTS aceptaciones_sin_vaciar ON meta.aceptaciones;
CREATE TRIGGER aceptaciones_sin_vaciar BEFORE TRUNCATE ON meta.aceptaciones
    FOR EACH STATEMENT EXECUTE FUNCTION meta.proteger_prueba_legal();

-- Recibo de AWS (ver almacen.py y costos_aws.py): con un emulador de S3 (LocalStack), cada solicitud que la
-- plataforma envía queda anotada por sesión del emulador. La conciliación guarda lo que vio el emulador en su log.
CREATE TABLE IF NOT EXISTS meta.sesiones_emulador (
    id       text PRIMARY KEY,               -- session_id de /_localstack/info; cambia en cada arranque
    inicio   timestamptz NOT NULL,
    visto_en timestamptz NOT NULL DEFAULT now(),
    version  text,
    endpoint text,
    bucket   text
);

CREATE TABLE IF NOT EXISTS meta.uso_s3 (
    id           bigserial PRIMARY KEY,
    momento      timestamptz NOT NULL DEFAULT now(),
    sesion       text NOT NULL REFERENCES meta.sesiones_emulador (id) ON DELETE CASCADE,
    operacion    text NOT NULL,              -- PutObject, GetObject, HeadObject, ListObjectsV2...
    bucket       text,
    clave        text,
    fuente       text,
    bytes_subida bigint,
    bytes_bajada bigint,
    estado       integer,                    -- código HTTP de la respuesta
    cuenta_id    bigint,                     -- quién la originó; sin cuenta: tarea del sistema o modo local
    origen       text NOT NULL               -- web, api, tarea, cli, recibo, sistema
);
CREATE INDEX IF NOT EXISTS uso_s3_sesion_idx ON meta.uso_s3 (sesion, momento);

CREATE TABLE IF NOT EXISTS meta.conciliacion_s3 (
    sesion    text NOT NULL REFERENCES meta.sesiones_emulador (id) ON DELETE CASCADE,
    operacion text NOT NULL,
    servicio  text NOT NULL DEFAULT 's3',
    n         integer NOT NULL,              -- solicitudes que registró el log del emulador en la sesión
    errores   integer NOT NULL DEFAULT 0,
    leido_en  timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (sesion, servicio, operacion)
);

-- Cuentas, sesiones y claves personales de la API (ver usuarios.py). Esquema aparte de meta y sin permisos para
-- PUBLIC: ni los usuarios de crear-lector ni el servidor MCP lo leen. Contraseñas con scrypt; códigos de sesión, de
-- enlaces y claves de API solo como huella SHA-256.
CREATE SCHEMA IF NOT EXISTS acceso;
REVOKE ALL ON SCHEMA acceso FROM PUBLIC;

CREATE TABLE IF NOT EXISTS acceso.usuarios (
    id                 bigserial PRIMARY KEY,
    correo             text NOT NULL,
    nombre             text NOT NULL,
    vinculo            text NOT NULL CHECK (vinculo IN ('estudiante', 'docente', 'otro')),
    curso              text,
    rol                text NOT NULL DEFAULT 'usuario' CHECK (rol IN ('usuario', 'admin', 'superadmin')),
    permisos           text[] NOT NULL DEFAULT '{}',          -- docente, api
    estado             text NOT NULL DEFAULT 'pendiente'
                       CHECK (estado IN ('pendiente', 'activa', 'desactivada', 'rechazada')),
    clave_huella       text NOT NULL,
    intentos           integer NOT NULL DEFAULT 0,
    bloqueada_hasta    timestamptz,
    creada_en          timestamptz NOT NULL DEFAULT now(),
    aprobada_en        timestamptz,
    aprobada_por       bigint REFERENCES acceso.usuarios (id) ON DELETE SET NULL,
    estado_cambiado_en timestamptz NOT NULL DEFAULT now(),
    ultimo_ingreso     timestamptz
);
CREATE UNIQUE INDEX IF NOT EXISTS usuarios_correo_uq ON acceso.usuarios (lower(correo));

CREATE TABLE IF NOT EXISTS acceso.sesiones (
    huella     bytea PRIMARY KEY,
    usuario_id bigint NOT NULL REFERENCES acceso.usuarios (id) ON DELETE CASCADE,
    creada_en  timestamptz NOT NULL DEFAULT now(),
    ultimo_uso timestamptz NOT NULL DEFAULT now(),
    vence      timestamptz NOT NULL,
    ip         text
);
CREATE INDEX IF NOT EXISTS sesiones_usuario_idx ON acceso.sesiones (usuario_id);

CREATE TABLE IF NOT EXISTS acceso.enlaces (
    huella     bytea PRIMARY KEY,
    usuario_id bigint NOT NULL REFERENCES acceso.usuarios (id) ON DELETE CASCADE,
    tipo       text NOT NULL CHECK (tipo IN ('restablecer')),
    creado_en  timestamptz NOT NULL DEFAULT now(),
    vence      timestamptz NOT NULL,
    usado_en   timestamptz,
    creado_por bigint REFERENCES acceso.usuarios (id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS acceso.claves_api (
    id          bigserial PRIMARY KEY,
    usuario_id  bigint NOT NULL REFERENCES acceso.usuarios (id) ON DELETE CASCADE,
    nombre      text NOT NULL,
    prefijo     text NOT NULL,
    huella      bytea NOT NULL UNIQUE,
    creada_en   timestamptz NOT NULL DEFAULT now(),
    vence       timestamptz NOT NULL,
    ultimo_uso  timestamptz,
    revocada_en timestamptz
);
CREATE INDEX IF NOT EXISTS claves_api_usuario_idx ON acceso.claves_api (usuario_id);

-- Quién hizo qué con las cuentas. Sin secretos; los ids quedan aunque la cuenta se borre.
CREATE TABLE IF NOT EXISTS acceso.auditoria (
    id          bigserial PRIMARY KEY,
    cuando      timestamptz NOT NULL DEFAULT now(),
    actor_id    bigint,
    accion      text NOT NULL,
    objetivo_id bigint,
    detalle     text,
    ip          text
);
CREATE INDEX IF NOT EXISTS auditoria_cuando_idx ON acceso.auditoria (cuando DESC);

-- Conversiones tolerantes para la publicación automática: un valor que no cumple el
-- formato queda NULL en vez de abortar la construcción de toda la tabla.
CREATE OR REPLACE FUNCTION meta.a_numero(v text) RETURNS numeric
LANGUAGE plpgsql IMMUTABLE AS $$
BEGIN
    RETURN trim(v)::numeric;
EXCEPTION WHEN others THEN
    RETURN NULL;
END $$;

CREATE OR REPLACE FUNCTION meta.a_fecha(v text) RETURNS timestamp
LANGUAGE plpgsql IMMUTABLE AS $$
BEGIN
    RETURN trim(v)::timestamp;
EXCEPTION WHEN others THEN
    RETURN NULL;
END $$;

CREATE OR REPLACE FUNCTION meta.a_booleano(v text) RETURNS boolean
LANGUAGE plpgsql IMMUTABLE AS $$
BEGIN
    RETURN trim(v)::boolean;
EXCEPTION WHEN others THEN
    RETURN NULL;
END $$;

-- Lo único de meta que lee un usuario de crear-lector: los datasets que ya puede consultar, sin perfiles,
-- errores de carga ni configuración. Los privilegios se evalúan con el usuario que consulta la vista.
CREATE OR REPLACE VIEW meta.v_catalogo AS
SELECT s.name, s.description, s.tags, s.type, s.enabled,
       r.status AS last_status, r.finished_at AS last_run, r.records_loaded,
       v.version AS schema_version, c.columnas AS published_columns
FROM meta.sources s
LEFT JOIN meta.construcciones c ON c.tabla = 'estandarizado.' || s.name
LEFT JOIN LATERAL (
    SELECT status, finished_at, records_loaded FROM meta.runs
    WHERE source_name = s.name ORDER BY started_at DESC LIMIT 1
) r ON true
LEFT JOIN LATERAL (
    SELECT max(version) AS version FROM meta.schema_versions WHERE source_name = s.name
) v ON true
WHERE has_table_privilege(to_regclass('estandarizado.' || quote_ident(s.name)), 'SELECT');
