# plataforma-datos

Plataforma abierta para extraer, validar, versionar y servir datos públicos y
propios. Desde la web se sube un archivo o se conecta una API, se revisan las
columnas y se publica: en segundos el dataset queda en el catálogo, listo para
explorar, descargar y usar desde R o Python. Con cada carga la plataforma acumula
contexto sobre sus datos: esquemas versionados, perfiles estadísticos por
columna, resultados de calidad e historial de ejecuciones. Cada carga se evalúa
además con los lineamientos de calidad de MinTIC para datos abiertos, antes y
después de la limpieza.

Se desarrolla inicialmente para la **Facultad de Estadística de la Universidad
Santo Tomás**. Está pensada para replicarse después en otras facultades y
entidades.

## Para qué sirve

| Quién | Qué obtiene |
| --- | --- |
| Estudiantes | Datos reales ya depurados para cursos y trabajos de grado, y práctica con el ciclo completo del dato |
| Docentes | Conjuntos de datos comunes, estables y documentados para clases y evaluaciones |
| Investigación | Series históricas versionadas y trazables, para análisis reproducibles |
| Institución | Base para un observatorio de datos públicos, con software libre y sin costos de licencia |

## Cómo funciona

```text
web o sources/*.yml ──► motor de ingesta ──► origen.<fuente>   (jsonb, solo se agrega)
                              │                     │  publicación automática o dbt
                              ▼                     ▼
                        meta.* (catálogo)    estandarizado.* ──► analitico.* (dbt)
                              │                                      │
                              └──────── web · API · servidor MCP ◄───┘
```

| Capa | Esquema | Qué contiene | Quién la escribe |
| --- | --- | --- | --- |
| Origen | `origen` | El dato tal como llega de la fuente, sin tocar. Solo se agrega; nunca se borra. | Motor de ingesta |
| Estandarizado | `estandarizado` | Dato depurado: tipos correctos, sin duplicados y sin cargas en cuarentena. | Publicación automática tras cada carga, o un modelo dbt curado |
| Analítico | `analitico` | Tablas agregadas y modeladas para reportes y tableros. | dbt |

Estas capas equivalen a las que la industria llama *bronze*, *silver* y *gold*
(arquitectura medallion). Una base creada con los nombres antiguos se migra sola
la próxima vez que se ejecuta `plataforma init-db` o `ingest`, o cuando arranca la API.

## Requisitos

- [Docker Desktop](https://www.docker.com/products/docker-desktop/) (Windows, macOS o Linux), o
- Python 3.11 o superior y PostgreSQL 16, para ejecutar sin Docker.

## Inicio rápido

```bash
git clone https://github.com/aviladaniel19/consultoria_project.git
cd consultoria_project
cp .env.example .env            # en Windows: copy .env.example .env
```

**Windows:** doble clic en `iniciar.bat`. Abre Docker Desktop si hace falta,
actualiza la imagen si el código cambió, levanta PostgreSQL y la plataforma web,
y espera a que respondan. Al final indica el modo: `MODO LOCAL` (los archivos que subes se guardan en
`data\landing`). Con `iniciar.bat aws` los guarda en un S3 simulado
([ver más abajo](#archivos-en-s3-y-pruebas-con-un-emulador-de-aws-opcional)).

**macOS / Linux:**

```bash
docker compose up -d --build db api          # PostgreSQL + plataforma web en http://localhost:8000
```

**Primera carga:** abre <http://localhost:8000/cargar>, sube un archivo o conecta
una API, revisa las columnas y pulsa **Publicar dataset**. Para probar hay datos
pequeños en [`ejemplos/`](ejemplos/README.md): el conjunto Iris en CSV, en CSV de
Excel colombiano y en Excel, y la API de municipios DIVIPOLA del DANE.

Para detener: `docker compose down`. Los datos se conservan en el volumen
`pgdata`; `docker compose down -v` los borra y deja la plataforma como nueva.

Sin Docker: `pip install -e ".[dev,transform]"` y usa el comando `plataforma`
directamente. El `Makefile` resume los comandos, pero usa sintaxis POSIX: en
Windows funciona desde Git Bash.

## Despliegue en Render (u otra plataforma con Docker)

El `Dockerfile` ya sirve para desplegar: respeta la variable `PORT` que define la
plataforma y acepta la URL de base de datos en el formato que entrega Render
(`postgres://…` o `postgresql://…`). Pasos:

1. Crea una base **PostgreSQL** en Render, en la misma región que el servicio, y copia su
   *Internal Database URL*.
2. En el servicio web (tipo Docker), sección *Environment*, define:

   | Variable | Valor |
   | --- | --- |
   | `PLATAFORMA_DATABASE_URL` | La *Internal Database URL* de la base. **Sin ella, el servicio intenta conectarse a `localhost` y no arranca** |
   | `PLATAFORMA_API_KEYS` y `PLATAFORMA_ADMIN_KEYS` | Claves generadas (ver `.env.example`). **Imprescindibles**: sin claves el servicio queda cerrado. No definas `PLATAFORMA_ACCESO=abierto_local` aquí |
   | `FORWARDED_ALLOW_IPS` | `*`. Así el límite de intentos de clave ve la IP real de cada persona y no la del proxy de Render |

3. Despliega de nuevo. `/health` debe responder `{"status":"ok"}`.

Limitaciones del disco de Render: sin un *Disk* persistente, los archivos subidos desde la
web y los `sources/*.yml` que ella escribe se pierden en cada despliegue o reinicio,
aunque los datos ya publicados siguen en PostgreSQL. Con un *Disk* montado en `/app/data`
(plan de pago), define además `PLATAFORMA_SOURCES_DIR=data/sources` para que ambos
queden en el disco.

## Archivos en S3 y pruebas con un emulador de AWS (opcional)

Por defecto los archivos que se suben desde la web viven en `data/landing/`. Si defines
`PLATAFORMA_LANDING_BUCKET`, al **publicar** una fuente su archivo se sube a ese bucket de S3 y la fuente
queda apuntando a `s3://bucket/landing/nombre.csv`. Así los archivos sobreviven a un contenedor que se
reinicia o se reemplaza, y los pueden compartir varias instancias. Lo mismo vale para **reemplazar** el
archivo (sube el nuevo; si no cabe en `PLATAFORMA_MAX_SUBIDA_MB`, el anterior queda intacto) y para
**eliminar** la fuente (borra su objeto). Solo se tocan los objetos del bucket y el prefijo de la plataforma:
una fuente escrita a mano que apunte a otro bucket se puede leer, pero la web nunca la reemplaza ni la borra.

La conexión usa las variables estándar de AWS (`AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`,
`AWS_DEFAULT_REGION`, o un rol de IAM). El bucket lo crea quien administra la cuenta: la aplicación no lo
crea. Hace falta `boto3` (`pip install 'plataforma-datos[aws]'`); la imagen de Docker ya lo trae.

### Probarlo sin una cuenta de AWS, con LocalStack

El `docker-compose.yml` incluye [LocalStack](https://docs.localstack.cloud) en el perfil `aws`; no arranca
con el resto.

1. Crea una cuenta en <https://app.localstack.cloud> y copia tu token personal.
2. Guárdalo en un archivo `.env.localstack` (git lo ignora; solo lo lee ese servicio, no la API):

   ```text
   LOCALSTACK_AUTH_TOKEN=ls-xxxx-xxxx
   ```

3. Levanta todo con el archivo `docker-compose.aws.yml`, que apunta la API y la CLI al emulador. Al arrancar,
   LocalStack crea el bucket `plataforma-landing` (`docker/localstack-init.sh`). En Windows basta con:

   ```bat
   iniciar.bat aws
   ```

   (comprueba que exista el token, levanta los tres servicios y al final imprime `MODO AWS`). En cualquier
   sistema, el comando equivalente es:

   ```bash
   docker compose -f docker-compose.yml -f docker-compose.aws.yml --profile aws up -d --build db api localstack
   ```

4. Sube un archivo desde <http://localhost:8000/cargar>: tras publicar, el objeto aparece en el bucket.
   Para verlo desde tu equipo, apunta el AWS CLI o boto3 al emulador con credenciales ficticias:

   ```bash
   export AWS_ENDPOINT_URL=http://localhost:4566 AWS_DEFAULT_REGION=us-east-1
   export AWS_ACCESS_KEY_ID=test AWS_SECRET_ACCESS_KEY=test
   aws s3 ls s3://plataforma-landing/landing/
   ```

Para volver al disco local, ejecuta `iniciar.bat` (apaga el emulador y recrea la API sin las variables de AWS)
o levanta los servicios sin ese archivo (`docker compose --profile aws stop localstack && docker compose up -d db api`).
Para detener todo en modo aws: `docker compose --profile aws down`. Las fuentes cuyo archivo quedó en
`s3://` solo se pueden actualizar con el emulador encendido; `iniciar.bat` en modo local avisa si hay alguna.

Notas sobre LocalStack: el plan gratuito (Hobby) es para uso no comercial, incluye S3, Secrets Manager y SSM
y **no** incluye RDS ni ECS (la base de datos sigue siendo el PostgreSQL del compose); el emulador no guarda
nada al reiniciarse, y el contenedor no monta el socket de Docker (solo hace falta para servicios como
Lambda). Las pruebas automáticas **no** necesitan LocalStack ni token: usan un S3 simulado en memoria (`moto`).

Qué sigue siendo local: la configuración de cada fuente (`sources/*.yml`) y el estado del asistente de carga
(`data/landing/.pendientes`). Hasta que eso también se mueva, un contenedor sin disco persistente pierde las
fuentes creadas desde la web aunque sus archivos y sus datos ya publicados sigan a salvo.

### Informe del costo de la prueba

El emulador no factura nada, pero sí se puede medir lo que hizo la prueba y estimar cuánto costaría en AWS
real. Con el emulador encendido (`iniciar.bat aws`) y después de subir archivos desde la web:

```bash
python analisis/informe_costo_aws.py --abrir
```

Genera `analisis/informes/costo_s3.html`, un dashboard de un solo archivo (sin conexión; Git lo ignora).
Mide los objetos del bucket, las solicitudes que quedaron en el log de LocalStack (por operación y en el
tiempo) y la memoria de los contenedores, y las valora con las tarifas públicas de S3 de Virginia y São Paulo.
Incluye una proyección mensual con campos editables (fuentes, MB por archivo, actualizaciones al mes y si la
API corre fuera de AWS, como en Render, caso en el que se cobra transferencia de salida). Las tarifas están
en el script (`TARIFAS`, descargadas el 2026-11-17); no incluye la base de datos ni el servidor, que pesan
mucho más que S3. Opciones: `--desde 2026-11-17T03:00` (solo las solicitudes desde esa hora local),
`--logs archivo` (leerlas de un log guardado) y `--fuentes`, `--mb`, `--actualizaciones`, `--en-aws`
(otro escenario). El log del emulador se pierde si el contenedor se recrea.

## Configuración

Toda la configuración va en `.env`, que no se sube al repositorio. La plantilla
es [`.env.example`](.env.example).

| Variable | Para qué sirve |
| --- | --- |
| `POSTGRES_PASSWORD` | Contraseña de PostgreSQL en Docker |
| `PLATAFORMA_DATABASE_URL` | Conexión a la base cuando se ejecuta fuera de Docker |
| `PLATAFORMA_API_KEYS` | Claves de lectura (API y web), separadas por coma. Sin claves el servicio queda cerrado, salvo en `abierto_local` |
| `PLATAFORMA_ACCESO` | `claves` (por defecto) o `abierto_local` (sin ingreso, solo atiende a localhost; lo fija el `docker-compose` local). Si hay claves, se exigen en los dos modos |
| `PLATAFORMA_ADMIN_KEYS` | Claves que además permiten cargar, actualizar y eliminar datos desde la web |
| `PLATAFORMA_MAX_SUBIDA_MB` | Tamaño máximo de un archivo subido (200 MB por defecto) |
| `PLATAFORMA_LANDING_BUCKET` | Bucket de S3 donde se guardan los archivos de las fuentes. Vacío = disco local (`data/landing`) |
| `PLATAFORMA_LANDING_PREFIX` | Carpeta dentro del bucket (`landing` por defecto) |
| `PLATAFORMA_CALIDAD_MAX_FILAS` | Filas que lee la evaluación de calidad MinTIC; por encima usa una muestra aleatoria (200.000 por defecto) |
| `PLATAFORMA_PERMITIR_REDES_PRIVADAS` | `true` permite conectar desde la web APIs en redes privadas (p. ej. internas de la universidad). Por defecto solo APIs públicas |
| `PLATAFORMA_CORS_ORIGINS` | Sitios web autorizados a llamar la API desde el navegador |
| `PLATAFORMA_MCP_DATABASE_URL` | Usuario de `crear-lector` para el servidor MCP. Obligatorio: sin él no responde |
| `PLATAFORMA_SAL_SEUDONIMOS` | Clave secreta para seudonimizar datos personales (ver [gobernanza](docs/gobernanza.md)). Sin ella no se publica ninguna columna marcada para seudonimizar |
| `SOCRATA_APP_TOKEN` | Token opcional de datos.gov.co; sube el límite de peticiones |
| `GROQ_API_KEY` | Reservada para el asistente «Pregúntale a los datos» (próxima versión; aún no se usa) |
| `ANTHROPIC_API_KEY`, `GOOGLE_API_KEY` | Reservadas como alternativas de modelo para el asistente (aún no se usan) |

Los secretos nunca van en los YAML ni en el código: los YAML los referencian
como `${VARIABLE}` y en el catálogo se guardan enmascarados (`***`).

## Uso

### Plataforma web

En <http://localhost:8000> hay una interfaz para quienes no programan:

| Sección | Para qué sirve |
| --- | --- |
| **Catálogo** | Buscar datasets por tema, columna o fuente (sin importar tildes), con su tamaño, fecha de actualización y estado de calidad |
| **Ficha del dataset** | Seis pestañas: **Vista previa** (las columnas elegidas al cargar, con filtros), **Columnas** (perfil estadístico e histograma de cada una), **Calidad** (evaluación según MinTIC antes y después de la limpieza, historial de cargas y reglas del contrato), **Indicadores** (KPI sugeridos con su SQL), **Bitácora** (notas sobre los datos y su tratamiento) y **Cómo usarlo** (código para R, Python y SQL) |
| **Editar dataset** | Quitar o volver a incluir columnas, renombrarlas y describirlas; agregar registros (otro archivo, más registros de una API o filas escritas a mano) y agregar columnas desde otro archivo. Solo administradores: botón en la ficha y en Salud |
| **Explorar** | Filtrar, ordenar y paginar cualquier tabla, y descargar exactamente esas filas en CSV (o CSV para Excel, con `;` y decimales con coma) |
| **Salud** | Estado de cada fuente: última carga, historial reciente, reglas incumplidas y, para administración, la salud de sus datos agrupada por tipo (numéricos, texto, fechas, sí/no), con botones para **actualizar**, **reemplazar el archivo** o **eliminar** la fuente |
| **Cargar datos** | Subir un archivo (CSV, Excel, JSON o Parquet) o conectar una API, revisar la vista previa y los tipos detectados, elegir la llave, las columnas obligatorias y las que se muestran en la vista previa, describir las columnas, llenar los metadatos de datos abiertos (opcional) y publicar |

El buscador superior (atajo `Ctrl+K`) salta a cualquier dataset, columna o
fuente. Tiene tema claro y oscuro con los colores institucionales, y en el
celular las secciones pasan a una barra inferior.

**Al publicar desde la web**, la plataforma escribe la configuración en
`sources/<nombre>.yml` (versionable en git, editable a mano), guarda el archivo
en `data/landing/`, ejecuta la carga en segundo plano y publica
`estandarizado.<nombre>`. En los CSV detecta sola el separador, la codificación y
la coma decimal, y los nombres de columna se limpian (`Largo del sépalo (cm)` →
`largo_del_sepalo_cm`) guardando el original como descripción.

**Editar un dataset ya cargado** (botón *Editar dataset*, solo administradores). Nada de lo que se
edita borra el dato original, que sigue guardado en `origen`:

- **Columnas.** Se desmarca una para quitarla del dataset y se vuelve a marcar para recuperarla, en su
  posición original. La llave no se puede quitar. También se puede cambiar el nombre con que se publica cada
  columna y su descripción (quien ya use el dataset en R, Python o SQL deberá actualizar los nombres que
  cambie). Si la evaluación de MinTIC detectó datos personales, esas columnas salen marcadas para quitarlas.
  Al guardar, el dataset se publica de nuevo sin recargar nada.
- **Agregar registros desde otro archivo** (CSV, Excel, JSON o Parquet con los mismos encabezados). Con
  llave, las filas nuevas se agregan y las que ya existen se actualizan; sin llave, todas se agregan (subir
  dos veces el mismo archivo las repite). El archivo puede traer columnas en otro orden, de menos o de más.
- **Escribir filas a mano**, con un formulario que valida cada columna según su tipo (números con coma
  decimal, fechas, Sí/No).
- **Traer más registros de una API:** sube el máximo por carga (`max_records`) y vuelve a cargar.
- **Agregar columnas desde otro archivo.** Solo en datasets con llave: el archivo trae la llave y columnas
  nuevas, y cada dato se une a la fila con la misma llave. No puede traer columnas que ya existen (para no
  pisar datos) y se ignoran las filas sin coincidencia; si ninguna coincide, no se agrega nada.

*Actualizar ahora* vuelve a leer la fuente: lo agregado sin llave se conserva, y las filas con llave que
comparten la fuente y lo agregado vuelven al valor de la fuente. *Reemplazar archivo* cambia solo el archivo
base. El historial de cargas indica qué trajo cada una (la fuente, registros agregados o columnas agregadas)
y la bitácora anota cada cambio. Las columnas de un dataset que construye un modelo de dbt se editan allí.
Editar columnas reescribe `sources/<nombre>.yml` (se conserva el encabezado, pero se pierden los comentarios
del cuerpo del archivo).

**Vista previa, indicadores y bitácora.** La vista previa de la ficha muestra solo las
columnas que se marcaron al cargar (si no se marcó ninguna, la llave y las obligatorias)
y permite filtrarlas; el explorador y las descargas siempre ofrecen todas. **Indicadores**
propone KPI según los tipos y nombres de las columnas y el tema del dataset (crédito,
contratación, salud, educación), cada uno con su consulta SQL; no agrupa por columnas
con datos personales. La **Bitácora** guarda notas sobre los datos, el tratamiento, las
decisiones de limpieza y los cargues; en cada cargue la plataforma anota el suyo.

**Acceso:** sin claves el servicio queda cerrado. La excepción es el `docker-compose` local
(`PLATAFORMA_ACCESO=abierto_local`): no pide ingreso, publica el puerto solo en este equipo y solo
atiende a `localhost`. Para usar `uvicorn` sin Docker y sin claves, define esa variable. Las escrituras
que un navegador envía desde otro sitio se rechazan siempre. Con claves, la
interfaz pide una al entrar y la recuerda en el navegador; solo las de
`PLATAFORMA_ADMIN_KEYS` ven **Cargar datos** y los botones de administración, y son las
únicas que pueden escribir y editar notas en la bitácora (leerla, puede cualquiera con acceso).
Tras 10 claves incorrectas desde una misma IP, la web y la API la bloquean 15 minutos.

**Seguridad de la instalación:**

- La aplicación corre en Docker con un usuario sin privilegios (uid 1000). El contenedor
  arranca como root solo un instante, para corregir el dueño de las carpetas montadas
  (`data/`, `sources/`, `transform/`), y enseguida cede el control: ver `docker/entrypoint.sh`.
- PostgreSQL solo acepta conexiones desde el mismo equipo (`127.0.0.1` y `::1`). Para abrirlo
  a la red, edita `ports` en `docker-compose.yml` y usa una contraseña fuerte y usuarios de
  solo lectura.
- Desde la web solo se conectan APIs públicas: una dirección que apunte a la red interna
  (localhost, rangos privados, metadatos de la nube) se rechaza. Ver
  `PLATAFORMA_PERMITIR_REDES_PRIVADAS`.
- Los archivos subidos respetan `PLATAFORMA_MAX_SUBIDA_MB` y se guardan primero en un
  temporal: si la subida falla o se pasa del límite, el archivo anterior queda intacto.
- La web también se publica solo en este equipo (`127.0.0.1:8000`). En el modo sin ingreso
  (`abierto_local`) solo atiende a `localhost`, así un dominio ajeno que apunte a este equipo no entra.
- Las escrituras que un navegador envía desde otro sitio se rechazan (protección contra CSRF).
- Los perfiles de columnas con datos personales, de la llave y de las columnas quitadas guardan y
  muestran solo conteos: un mínimo o un máximo de cédulas es una cédula. Los perfiles son solo
  para administración.
- Los errores de base de datos que se guardan en el catálogo o en el log no incluyen los parámetros
  de la sentencia, y la clave de seudonimización viaja como parámetro, nunca dentro del texto SQL.
- `tests/test_fugas.py` busca valores personales sintéticos en todas las respuestas de la web, la
  API y el servidor MCP, y en todo lo que puede leer un usuario de solo lectura.

Las páginas se generan en el servidor con plantillas Jinja y HTMX
(`src/plataforma/web/`): no hay paso de compilación ni dependencias de
JavaScript que instalar, y funciona sin internet.

### Línea de comandos

| Comando | Qué hace |
| --- | --- |
| `plataforma validate` | Valida todos los YAML de `sources/` sin tocar la base |
| `plataforma list` | Lista las fuentes y su configuración principal |
| `plataforma inspect <fuente>` | Trae una muestra para ver nombres y tipos reales de los campos |
| `plataforma ingest <fuente>` o `--all` | Ejecuta la carga; `--full-refresh` ignora el cursor guardado |
| `plataforma dbt-sources` | Genera las fuentes de dbt a partir del registro |
| `plataforma init-db` | Crea los esquemas y el catálogo |
| `plataforma crear-lector <usuario>` | Crea un usuario de PostgreSQL de solo lectura; si ya existe, le reduce los permisos a los actuales |
| `plataforma gobernanza` | Revisa responsables, licencias, finalidad, datos personales sin tratar y actualización; sale con código 1 si hay datos personales expuestos |

### API

Documentación interactiva en <http://localhost:8000/docs>.

| Endpoint | Devuelve |
| --- | --- |
| `GET /health` | Estado del servicio (público) |
| `GET /sources?tag=` | Fuentes con último estado, cursor y versión de esquema |
| `GET /sources/{name}` | YAML (sin secretos) y esquema vigente; el último perfil, solo con clave de administración |
| `GET /sources/{name}/schema-history` | Evolución del esquema |
| `GET /sources/{name}/runs` | Historial de ejecuciones |
| `GET /sources/{name}/profile-history/{column}` | Serie del perfil de una columna (para detectar derivas). Solo administración; sin valores en columnas protegidas |
| `GET /runs/{run_id}/quality` | Resultado de cada regla en una carga |
| `GET /sources/{name}/calidad-mintic` | Evaluación de calidad según MinTIC de la última carga: reporte antes y después de la limpieza y comparativo |
| `GET /datasets?layer=` | Tablas disponibles en estandarizado y analitico |
| `GET /datasets/{layer}/{name}?limit&offset&order_by=-col&filtro=` | Datos paginados y filtrados |
| `GET /datasets/{layer}/{name}/csv?filtro=&order_by=&sep=` | Descarga en CSV (`sep=;` para Excel) |

`filtro` se repite y tiene el formato `columna:operador:valor`, con operador
`eq`, `ne`, `contiene`, `gt`, `ge`, `lt`, `le`, `vacio` o `no_vacio`. Por
ejemplo: `?filtro=departamento:eq:Antioquia&filtro=precio_base:ge:1000000`.

Todos los endpoints salvo `/health` piden la cabecera `X-API-Key` con una de las
claves de `PLATAFORMA_API_KEYS`:

```bash
curl -H "X-API-Key: <clave>" http://localhost:8000/datasets
```

### Usuarios de solo lectura (R, Python)

```bash
plataforma crear-lector estudiantes      # pide la contraseña sin mostrarla
```

El usuario puede leer las capas `estandarizado` y `analitico` y, del catálogo, solo la vista
`meta.v_catalogo`. No puede escribir ni ver la capa `origen` ni los perfiles. Un usuario creado
con una versión anterior conserva el acceso a todo `meta` hasta que vuelvas a ejecutar el comando. Las tablas que dbt cree después también le quedan legibles. Desde R:

```r
library(DBI)
con <- dbConnect(RPostgres::Postgres(), host = "localhost", dbname = "plataforma",
                 user = "estudiantes", password = Sys.getenv("CLAVE_PLATAFORMA"))
dbGetQuery(con, "SELECT * FROM analitico.contratacion_mensual LIMIT 10")
```

### Servidor MCP (asistentes de IA)

`plataforma-mcp` permite que un asistente como Claude consulte la plataforma en
lenguaje natural. Ofrece seis herramientas de solo lectura: `listar_fuentes`,
`describir_fuente`, `listar_datasets`, `describir_dataset`, `consultar_dataset`
y `consulta_sql`. Esta última acepta una sola consulta SELECT, corre en una
transacción de solo lectura con límite de 30 segundos y devuelve hasta 500 filas.

```bash
pip install -e ".[mcp]"
plataforma crear-lector asistente
```

En Claude Desktop, agrega a `claude_desktop_config.json` (en Windows está en
`%APPDATA%\Claude\`):

```json
{
  "mcpServers": {
    "plataforma-datos": {
      "command": "C:\\ruta\\al\\proyecto\\.venv\\Scripts\\plataforma-mcp.exe",
      "env": {
        "PLATAFORMA_MCP_DATABASE_URL": "postgresql+psycopg://asistente:<clave>@localhost:5432/plataforma"
      }
    }
  }
}
```

En Claude Code:
`claude mcp add plataforma-datos -e PLATAFORMA_MCP_DATABASE_URL=... -- <ruta>/plataforma-mcp`

El servidor solo funciona con un usuario de `crear-lector`: sin él, o con uno que pueda ver la capa
de origen o los perfiles (como el principal), responde con un error.

## Fuentes de datos

### Formato del YAML

La referencia comentada completa está en [`sources/_plantilla.yml`](sources/_plantilla.yml).

| Bloque | Obligatorio | Para qué sirve |
| --- | --- | --- |
| `name`, `description` | sí | Identidad. `name` = nombre del archivo = tabla `origen.<name>` |
| `type` | sí | `rest` o `file` |
| `connection` | sí | REST: `base_url`, `auth`, `params`, `records_path`… · File: `path`, `format`, `options` |
| `pagination` | no | `none`, `offset`, `page` o `cursor` (solo REST) |
| `incremental` | no | Campo cursor, valor inicial y filtro opcional que se envía a la API |
| `primary_key` | no | Llave natural; dbt la usa para quedarse con la versión vigente |
| `contract` | no | Columnas obligatorias, reglas de calidad y política ante cambios de esquema |
| `metadata` | no | Metadatos de datos abiertos (DCAT): `publisher`, `contact_email`, `category`, `update_frequency`, `coverage`, `license` y `column_descriptions` |
| `exclude_columns`, `column_names` | no | Columnas que no se publican (el dato original se conserva) y nombre con que se publica cada una. Los edita la web |
| `preview_columns` | no | Columnas que muestra la vista previa. Vacío: la llave y las obligatorias, o todas |
| `governance` | no | Custodio, finalidad, base legal, clasificación (Ley 1712), retención y tratamiento de cada columna con datos personales. Ver [docs/gobernanza.md](docs/gobernanza.md) |
| `tags`, `owner`, `schedule`, `max_records` | no | Metadatos y límites operativos; `owner` es el responsable del dato |
| `enabled` | no | `false` retira la fuente: no se carga con `ingest --all`, no se publica (ni con «Actualizar datos») y no cuenta en el tablero de gobernanza. El dato original se conserva |

Reglas de contrato disponibles: `not_null`, `unique`, `non_negative`, `range`,
`in_set` y `regex`. Cada una tiene `severity` (`warn` o `error`) y
`max_failure_rate` (tolerancia como fracción de filas).

Tipos de fuente soportados: APIs REST que devuelven JSON (cuatro tipos de
paginación y de autenticación) y archivos CSV, Excel, Parquet o JSON, locales o
por URL. La lectura directa desde otras bases de datos aún no está disponible.

`secop_procesos.yml` queda como ejemplo de fuente grande e incremental, pero
deshabilitada: SECOP tiene más de 1,5 millones de registros en 2026 y cada carga
tarda minutos. Para usarla, cambia `enabled` a `true` y habilita sus dos modelos
dbt en `transform/dbt_project.yml`.

### Agregar una fuente nueva

Lo más simple es **Cargar datos** en la web. Por terminal:

1. Copia `sources/_plantilla.yml` como `sources/<nombre>.yml` y ajústalo.
2. `plataforma validate` y `plataforma inspect <nombre>` para ver los campos reales.
3. `plataforma ingest <nombre>`: carga y publica `estandarizado.<nombre>`.

Para una versión curada (columnas renombradas, reglas de negocio), crea un modelo
dbt en `transform/models/estandarizado/` con la macro
`origen_vigente('<nombre>', ['<llave>'])`, ejecuta `plataforma dbt-sources` y
`dbt build`. Desde ese momento dbt se encarga de la tabla y la publicación
automática no la toca.

### Qué hace cada ejecución

1. Registra o actualiza la fuente en `meta.sources` (con hash del YAML).
2. Lee el cursor de `meta.state` y extrae solo lo nuevo. Si `max_records` corta
   la carga a mitad de un grupo de valores, el cursor no avanza sobre ese grupo
   y se vuelve a pedir completo en la siguiente ejecución.
3. Infiere tipos (las APIs abiertas devuelven números y fechas como texto) y,
   si aparecen columnas o cambian tipos, crea una versión en `meta.schema_versions`.
4. Evalúa el contrato (`meta.quality_results`), perfila cada columna
   (`meta.column_profiles`: nulos, distintos, mínimo, máximo, media, desviación, mediana; solo conteos
   en columnas con datos personales, la llave y las quitadas)
   y hace el diagnóstico base de calidad MinTIC sobre los registros tal como llegaron.
5. Agrega los registros crudos a `origen.<fuente>` y avanza el cursor.
6. Publica `estandarizado.<fuente>`: tipos corregidos, nombres de columna limpios,
   sin duplicados por llave y solo con cargas aprobadas. Sin llave ni campo
   incremental, cada carga es una foto completa y se publica solo la última.
   Una carga tiene un tipo (`meta.runs.kind`): `carga` (la fuente), `agregado` (más registros) o
   `complemento` (columnas nuevas unidas por la llave). En `estandarizado`, lo agregado se suma y los
   complementos se unen a cada fila por la llave.
7. Repite la evaluación de calidad MinTIC sobre la tabla publicada (`meta.calidad_mintic`),
   calcula el comparativo antes/después y anota el cargue en la bitácora (`meta.bitacora`).
   Si el paso 6 o el 7 fallan, la carga ya quedó guardada y el error se registra.

Los pasos 3 a 5 van en una sola transacción. Estados posibles de una ejecución:

| Estado | Significado | ¿Llega a estandarizado? |
| --- | --- | --- |
| `success` | Todo bien | sí |
| `success_with_warnings` | Falló alguna regla `warn` | sí |
| `failed_quality` | Falló una regla `error`: los datos quedan en origen como evidencia | **no** (cuarentena) |
| `failed` | Error de extracción, columnas obligatorias ausentes o cambio de esquema prohibido | no se cargó nada |

### Calidad según los lineamientos de MinTIC

Cada carga pasa por `MinTicQualityEngine` (`src/plataforma/quality/mintic/`) dos veces: sobre
los registros tal como llegaron (**antes**) y sobre la tabla publicada (**después**). El reporte
comparativo dice cuánto cambió cada criterio y qué hallazgos resolvió la limpieza.

- **Base:** Anexo 1 de la *Guía de calidad e interoperabilidad de datos abiertos* (MinTIC, v. 8,
  2025; errores ERR001 a ERR022), los criterios ISO/IEC 25012 de esa guía y, para datos
  personales, la Ley 1581 de 2012 y la Ley 1712 de 2014.
- **Qué revisa:** título y descripción, metadatos, filas y columnas mínimas, columnas sin nombre
  o sin descripción, vacíos y rellenos («N/A», «-»), tipos y formatos, datos ficticios,
  duplicados, totales mezclados con el detalle, direcciones sin coordenadas, coordenadas fuera
  de Colombia y datos personales (cédulas, correos, teléfonos, direcciones).
- **Resultado:** `score_global` (0-100), `nivel_cumplimiento`, `criterios_evaluados` (0-10 cada
  uno) y `hallazgos_errores` (código, severidad, ubicación y recomendación de MinTIC). Se ve en
  la pestaña Calidad y en `GET /sources/{fuente}/calidad-mintic`.
- **Límites declarados:** la guía no define un puntaje de 0 a 100 ni niveles; los de la
  plataforma (Excelente ≥ 95, Avanzado ≥ 80, Básico ≥ 60) son un criterio propio. Los códigos
  `PD-…` son comprobaciones propias. ERR006, ERR010, ERR012, ERR013, ERR015, ERR021 y ERR022
  requieren revisión manual. Los datos personales generan un hallazgo de severidad error, pero
  no bloquean la carga, y el reporte nunca guarda los valores.

Para agregar una regla, escribe una función `(df, metadatos) -> list[Hallazgo]` en
`quality/mintic/reglas/` y súmala a la lista `REGLAS` de su módulo.

### Gobernanza de datos

Cada fuente declara su responsable, custodio, finalidad, base legal, clasificación (Ley 1712 de 2014) y
cómo se publica cada columna con datos personales (Ley 1581 de 2012): tal cual, **seudonimizada** (código
estable que permite cruzar tablas) o **enmascarada** (solo los últimos 3 caracteres). Ninguna de las dos es
anonimización: otra copia del mismo dato permite revertirlas. El dato original queda en la capa de origen. Se edita en **Editar dataset → Gobernanza**, que
sugiere seudonimizar lo que el motor de calidad detectó como dato personal.

- **Página Gobernanza** (`/gobernanza`): indicadores de cumplimiento y pendientes de cada fuente.
- **Pestaña Gobernanza** de cada dataset: roles, clasificación, política por columna y linaje (origen →
  estandarizado → modelos de dbt).
- **Contrato** del dataset en el estándar ODCS v3.2.0: `GET /sources/{nombre}/contrato.odcs.yaml`.

El modelo completo, el marco normativo y la evaluación de alternativas (OpenMetadata, DataHub, CKAN,
PostgreSQL Anonymizer y otras) están en [docs/gobernanza.md](docs/gobernanza.md).

## Estructura del repositorio

```text
.
├── docs/gobernanza.md          # modelo de gobernanza y evaluación de alternativas
├── sources/                    # REGISTRO DE FUENTES: un YAML por fuente
│   ├── _plantilla.yml          # referencia completa del formato (no se carga)
│   ├── secop_procesos.yml      # ejemplo de API grande e incremental (deshabilitada)
│   └── ejemplo_archivo.yml     # ejemplo de fuente tipo archivo (deshabilitada)
├── src/plataforma/
│   ├── registry/               # modelo pydantic del YAML + cargador con ${VARIABLES}
│   ├── ingestion/              # extractores REST y archivo, motor genérico, lectura de archivos subidos
│   ├── quality/                # inferencia de tipos, perfilado y contratos
│   │   └── mintic/             # motor de calidad MinTIC: reglas, puntaje y comparativo
│   ├── storage/                # DDL del catálogo, escritura en meta.* y origen.*
│   ├── api/                    # FastAPI genérica: catálogo + datasets, con clave de acceso
│   ├── web/                    # plataforma web: páginas, carga de datos (carga.py), cargas en
│   │                           # segundo plano (tareas.py), plantillas, estilos, HTMX y fuentes
│   ├── publicacion.py          # publicación automática de estandarizado.<fuente> (la limpieza)
│   ├── edicion.py              # reglas de edición de un dataset: columnas, registros y filas a mano
│   ├── indicadores.py          # sugerencias de KPI según el esquema y el tema
│   ├── consultas.py            # lectura, filtros y CSV compartidos por API, web y MCP
│   ├── almacen.py              # archivos de las fuentes en disco local o en S3
│   ├── gobernanza.py           # contrato ODCS, revisión de pendientes y linaje
│   ├── privacidad.py           # qué columnas no pueden dejar valores en los perfiles
│   ├── seguridad.py            # bloqueo de APIs internas (SSRF) y límite de intentos de clave
│   ├── mcp_server.py           # servidor MCP de solo lectura para asistentes de IA
│   └── cli.py                  # comando `plataforma`
├── transform/                  # proyecto dbt (estandarizado y analitico)
│   ├── macros/plataforma.sql   # origen_vigente(), a_numero(), a_fecha()
│   └── models/{estandarizado,analitico}/
├── docker/                     # entrypoint.sh: arranque del contenedor sin privilegios
├── tests/                      # unitarias + integración contra PostgreSQL
├── ejemplos/                   # datos pequeños para probar (Iris, API DIVIPOLA)
├── analisis/                   # cifras del anteproyecto: copia fechada de la evaluación de MinTIC
├── data/landing/               # archivos subidos desde la web (no se versionan)
├── iniciar.bat                 # arranque en Windows
└── docker-compose.yml · Dockerfile · Makefile · pyproject.toml
```

## Desarrollo y pruebas

```bash
python -m venv .venv
.venv/Scripts/activate                            # macOS / Linux: source .venv/bin/activate
pip install -e ".[dev]"
pytest -q                                         # pruebas unitarias
ruff check src tests                              # estilo
```

Las pruebas de integración necesitan un PostgreSQL vacío. Se borran y recrean
sus esquemas, así que nunca apuntes esta variable a la base real. Con Docker, crea
una base aparte y bórrala al terminar:

```bash
docker compose up -d db
docker compose exec db createdb -U plataforma plataforma_test
export PLATAFORMA_TEST_DATABASE_URL=postgresql+psycopg://plataforma:plataforma@localhost:5432/plataforma_test
PLATAFORMA_DATABASE_URL=$PLATAFORMA_TEST_DATABASE_URL pytest -q
docker compose exec db dropdb -U plataforma plataforma_test
```

`PLATAFORMA_DATABASE_URL` también apunta a la base de prueba: así ninguna prueba toca la base real,
aunque alguna use la conexión principal. Las pruebas corren en modo `abierto_local` (lo fija
`tests/conftest.py`); las de acceso cambian el modo o definen claves.

Las pruebas unitarias cubren la edición de datasets (`tests/test_edicion.py`: validaciones de columnas,
archivos y filas escritas a mano), el motor de calidad MinTIC (`tests/test_mintic.py`: un caso
por error frecuente, puntaje, nivel y comparativo), las sugerencias de indicadores
(`tests/test_indicadores.py`), la seguridad (`tests/test_seguridad.py`: APIs internas
bloqueadas y límite de intentos), la gobernanza (`tests/test_gobernanza.py`: modelo, contrato ODCS
validado contra el esquema oficial, revisión de pendientes y linaje), la selección de columnas y los
formatos de la web.

`tests/test_fugas.py` comprueba que ningún dato personal salga de la plataforma. Con cédulas,
celulares y nombres sintéticos recorre todas las rutas de la web y la API (las toma de la propia
aplicación, así una ruta nueva también se revisa), las herramientas MCP y todo lo que puede leer un
usuario de `crear-lector`. También verifica que los perfiles de columnas protegidas solo guarden
conteos, que la clave de seudonimización no vaya en el texto SQL ni aparezca en un error, que el
servicio quede cerrado sin claves, que se rechacen las escrituras desde otros sitios y que una fuente
deshabilitada no se vuelva a publicar.

La prueba de integración simula una API y hace tres cargas incrementales, que
incluyen un cambio de esquema y una regla en cuarentena. También verifica que el
catálogo no guarde secretos, recorre todos los endpoints, comprueba la clave de
la API y los permisos del usuario de solo lectura, prueba las herramientas MCP
y recorre la plataforma web: catálogo, fichas, filtros, descargas e ingreso con clave.
También sube un archivo desde la web, lo publica, lo reemplaza y lo elimina, y
comprueba que la publicación automática excluya las cargas en cuarentena y
respete las tablas que construye dbt. Sobre ese mismo dataset verifica la vista
previa filtrada y con solo las columnas elegidas, la salud por tipo de dato, los
reportes de calidad MinTIC con su comparativo, los indicadores sugeridos y la
bitácora (agregar, editar, permisos y la nota automática de cada cargue). Otra prueba edita un
dataset de punta a punta: quita, renombra y vuelve a incluir columnas, agrega registros por archivo y a mano,
agrega columnas unidas por la llave y comprueba que releer la fuente conserve lo agregado.

## Hoja de ruta

- Asistente «Pregúntale a los datos» en la web, con Groq como modelo de pruebas.
- Reconocer números con coma decimal en las respuestas de APIs (p. ej. coordenadas de DIVIPOLA);
  hoy el motor de calidad los reporta (ERR019) pero la publicación no los convierte.
- Limpieza más completa en la publicación (recortar espacios, estandarizar rellenos como
  «N/A» y valores vacíos), para que el comparativo antes/después de MinTIC mida más mejoras.
- Editar el valor de una celda o borrar filas de un dataset (hoy una fila existente se corrige subiendo
  su llave con el dato nuevo), deshacer un lote de registros agregados y agregar columnas calculadas.
- Detección de datos personales por contenido y no solo por patrones y nombres de columna,
  y anonimización guiada con las directrices del DANE. Hoy se detecta y se seudonimiza o enmascara por columna.
- Gobernanza: glosario de negocio, aplicación automática de la retención y enmascaramiento por rol
  (ver [docs/gobernanza.md](docs/gobernanza.md)).
- Protección de datos que exige el acuerdo de datos con los nodos: no publicar conteos menores que 5,
  suprimir los datos de una persona en todas las capas cuando lo pida y borrar el dato original al
  vencer su plazo de retención.
- Botón para retirar una fuente sin eliminarla (hoy se hace con `enabled: false` en su YAML).
- Cuentas personales con roles e ingreso con la cuenta institucional de Microsoft, en lugar de claves
  compartidas.
- Red de proyectos para el proyecto *De la posverdad al dato*: nodos, indicadores con meta y medición
  trazable, afirmaciones con evidencia y veredicto humano, y tablero institucional.
- Autores de la bitácora ligados a cuentas de usuario, en lugar de un nombre escrito a mano.
- Cargas automáticas con un orquestador (Dagster o Airflow) que lea `schedule` de cada YAML.
- Límites de uso por clave en la API.
- Detección de derivas sobre `meta.column_profiles`: PSI y pruebas de
  Kolmogorov-Smirnov entre cargas, gráficos de control para tasas de nulos.
- Conector para leer otras bases de datos, con anonimización de datos personales.
- Migración del almacenamiento a Parquet/Iceberg sin tocar el registro, la ingesta ni la API.

## Licencia

Pendiente de definir con la Universidad Santo Tomás. Hasta entonces, el código
no tiene una licencia de uso abierta.
