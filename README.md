[README.md](https://github.com/user-attachments/files/35662328/README.md)
# plataforma-datos

Plataforma abierta para **extraer, validar, versionar y servir datos públicos y propios**, con calidad
medida, gobernanza de datos personales y trazabilidad de cada cifra. Desde la web se sube un archivo o se
conecta una API, se revisan las columnas y se publica: el dataset queda en el catálogo, listo para explorar,
descargar y usar desde R, Python o un asistente de IA.

Se desarrolla para la **Facultad de Estadística de la Universidad Santo Tomás** y está pensada para
replicarse en otras facultades y entidades. Es el **componente de datos estructurados** del proyecto
«De la posverdad al dato», que verifica afirmaciones de proyectos de proyección social contra evidencia.

> **Estado.** La *fase 1* (datos estructurados) está construida y probada. La *fase 2* (documentos, RAG y
> agentes) es una **propuesta de trabajo futuro: no está implementada**. Este documento las separa con
> claridad: las secciones 1 a 6 describen lo que existe; las secciones 7 y 8, lo que se propone.

## Contenido

1. [Contexto y problema](#1-contexto-y-problema)
2. [Objetivos y alcance](#2-objetivos-y-alcance)
3. [Qué existe y qué falta](#3-qué-existe-y-qué-falta)
4. [Arquitectura](#4-arquitectura)
5. [Cómo funciona](#5-cómo-funciona)
6. [Gobernanza, seguridad y cumplimiento](#6-gobernanza-seguridad-y-cumplimiento)
7. [Diseño RAG propuesto (fase 2)](#7-diseño-rag-propuesto-fase-2)
8. [Fase 2: cómo será, etapa por etapa](#8-fase-2-cómo-será-etapa-por-etapa)
9. [Inicio rápido](#9-inicio-rápido)
10. [Configuración](#10-configuración)
11. [Uso](#11-uso)
12. [Estructura del repositorio](#12-estructura-del-repositorio)
13. [Documentación y referencias](#13-documentación-y-referencias)

---

## 1. Contexto y problema

Los proyectos de proyección social suelen reportar cifras de impacto, sin que se pueda comprobar de dónde salen. Verificarlas exige dos cosas:

1. **Datos confiables:** que la tabla que respalda la cifra se haya recibido, validado y versionado, y que se
   sepa qué se le hizo antes de usarla.
2. **Contraste con la evidencia:** que alguien, o algo, compare lo que dice el texto con lo que dicen los datos
   y las fuentes citadas.

`plataforma-datos` resuelve la primera, y propone cómo extender la plataforma a la segunda.

| | Fase 1 (esta entrega) | Fase 2 (trabajo futuro) |
| --- | --- | --- |
| Proyectos | Los que respaldan sus cifras con registros en tablas | Los que su evidencia es un documento, una foto o un audio |
| Afirmaciones | Cuantitativas | También cualitativas y las apoyadas en citas |
| Evidencia | CSV, Excel, JSON, Parquet y APIs (por ejemplo, datos.gov.co) | Texto y PDF; después imágenes y audio |
| Herramienta | La plataforma tal como existe | La misma, con recuperación de evidencia (RAG) |

**Un veredicto de «no verificable con los datos disponibles» no es «falso».** Si no hay una tabla que respalde
la cifra, la plataforma lo dice así.

## 2. Objetivos y alcance

**Objetivo general.** Estimar qué proporción de las afirmaciones cuantitativas de impacto de los proyectos de
proyección social del piloto puede sustentarse con datos estructurados, y establecer si un asistente de IA
apoya esa verificación con un acuerdo aceptable frente a evaluadores humanos.

| | Objetivo específico | Evidencia |
| --- | --- | --- |
| **OE1** | Caracterizar los indicadores de los tres proyectos nodo y preparar sus datos tabulares con el protocolo de limpieza | Ficha técnica por indicador; proporción que cumple cada requisito (definición, fórmula, línea base, meta, fuente); proporción de conjuntos de datos que pasa el contrato de calidad |
| **OE2** | Construir un patrón de referencia humano: al menos 150 afirmaciones cuantitativas de impacto, clasificadas por dos evaluadores independientes como *sustentada*, *parcialmente sustentada*, *no sustentada* o *no verificable con los datos disponibles* | Protocolo, base de afirmaciones con veredicto de consenso y kappa de Cohen ≥ 0,61 |
| **OE3** | Estimar la proporción de afirmaciones cuantitativas sustentadas por proyecto y por tipo de afirmación | Proporciones con intervalos de Wilson del 95 % |
| **OE4** | Medir el acuerdo entre el veredicto de un asistente de IA y el veredicto humano de OE2 | Kappa de Cohen con intervalo bootstrap del 95 %, matriz de confusión y proporción de sugerencias que citan una fuente inexistente o que no respalda lo dicho |

**Dentro del alcance:** los tres proyectos nodo del piloto (periodo 2027-1) como fuentes de datos; la base con
trazabilidad; la preparación de datos tabulares; las afirmaciones cuantitativas.

**Fuera del alcance** (queda en el proyecto sombrilla o en la fase 2): la red completa y multicampus, el
tablero institucional con alertas, los talleres y las mediciones PRE y POST, y las afirmaciones cuya
evidencia es texto, foto o audio.

Los resultados describen solo a los proyectos que cumplen la primera columna de la tabla anterior. No se
generalizan a todos los proyectos de proyección social de la universidad.

## 3. Qué existe y qué falta

| Pieza | Estado | Detalle |
| --- | --- | --- |
| Carga de archivos y APIs desde la web | **Existe** | CSV, Excel, JSON, Parquet y APIs REST con cuatro tipos de paginación |
| Capas con trazabilidad y versionado | **Existe** | `origen` (solo se agrega), `estandarizado`, `analitico`; historial de cargas y de esquemas |
| Contratos y cuarentena | **Existe** | Seis reglas de calidad; una regla obligatoria que falla deja la carga fuera de `estandarizado` |
| Calidad según MinTIC, antes y después | **Existe** | Guía de calidad e interoperabilidad de datos abiertos de MinTIC |
| Datos personales | **Existe, por columna** | Detección, seudonimización y enmascaramiento; revisión humana |
| Cuentas, roles y claves de API | **Existe** | Con sesiones revocables y auditoría de cuentas |
| Servicio: web, API, R y servidor MCP | **Existe** | Los asistentes de IA consultan en solo lectura |
| Capa legal | **Existe** | Términos, privacidad y cookies versionados; aceptación registrada |
| Módulo estadístico | **A medias** | Perfiles por columna e indicadores sugeridos; faltan comparaciones entre nodos |
| Red de nodos, indicadores con meta, afirmaciones con veredicto, tablero | **Fase 2** | Ver [la sección 8](#8-fase-2-cómo-será-etapa-por-etapa) |
| Documentos, RAG y agentes de verificación | **Fase 2** | Ver [la sección 7](#7-diseño-rag-propuesto-fase-2) |

**Lo que la limpieza de datos no hace hoy.** No imputa valores faltantes, no corrige valores atípicos y no
edita celdas sueltas: los vacíos y los datos raros se **reportan**, no se arreglan, y la decisión es del
responsable del nodo. Recortar espacios, unificar rellenos como «N/A» y reconocer la coma decimal en las
respuestas de APIs están pendientes. Tampoco procesa documentos, PDF escaneados, fotos ni audio.

## 4. Arquitectura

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
| Origen | `origen` | El dato tal como llega, sin tocar. Solo se agrega; nunca se borra | Motor de ingesta |
| Estandarizado | `estandarizado` | Dato depurado: tipos correctos, sin duplicados y sin cargas en cuarentena | Publicación automática tras cada carga, o un modelo dbt curado |
| Analítico | `analitico` | Tablas agregadas y modeladas para reportes y tableros | dbt |
| Catálogo | `meta` | Fuentes, versiones de esquema, ejecuciones, perfiles, calidad, bitácora, aceptaciones | La plataforma |
| Acceso | `acceso` | Cuentas, sesiones (solo su huella), claves de API y auditoría | La plataforma |

Estas capas equivalen a *bronze*, *silver* y *gold* (arquitectura medallion).

**Componentes** (`src/plataforma/`):

| Componente | Función |
| --- | --- |
| `registry/`, `ingestion/` | Registro declarativo de fuentes (un YAML por fuente) y motor genérico de ingesta REST y de archivos |
| `quality/` y `quality/mintic/` | Inferencia de tipos, perfilado, contratos y motor de calidad MinTIC |
| `publicacion.py`, `edicion.py` | Limpieza y publicación a `estandarizado`; edición de columnas y registros |
| `api/`, `web/`, `mcp_server.py` | Tres puertas de consulta sobre las mismas funciones (`consultas.py`) |
| `gobernanza.py`, `privacidad.py`, `cumplimiento.py`, `titulares.py` | Contrato ODCS, datos personales, capa legal y derechos del titular |
| `usuarios.py`, `seguridad.py` | Cuentas y roles; bloqueo de APIs internas e intentos fallidos |
| `almacen.py` | Almacenamiento de los archivos subidos, en disco o en S3 |
| `transform/` | Proyecto dbt para las capas estandarizada y analítica |

**Pila:** FastAPI, Jinja2 y HTMX (sin paso de compilación), SQLAlchemy y psycopg, **PostgreSQL 16**, dbt,
Docker, pytest y ruff. Los archivos subidos viven en disco o en S3; un emulador de AWS permite probar ese almacenamiento de manera local.

## 5. Cómo funciona

### De la carga a la publicación

1. **Registra** la fuente en `meta.sources` (con el hash de su YAML).
2. **Lee el cursor** de `meta.state` y extrae solo lo nuevo.
3. **Infiere tipos** (las APIs abiertas devuelven números y fechas como texto) y versiona el esquema si cambia.
4. **Evalúa el contrato**, **perfila** cada columna (solo conteos en columnas con datos personales) y hace el
   diagnóstico de calidad MinTIC de los registros tal como llegaron.
5. **Agrega** los registros crudos a `origen.<fuente>` y avanza el cursor.
6. **Publica** `estandarizado.<fuente>`: tipos corregidos, nombres de columna limpios, sin duplicados por
   llave y solo con cargas aprobadas.
7. **Repite** la evaluación MinTIC sobre la tabla publicada, calcula el comparativo antes y después, y anota
   el cargue en la bitácora.

Los pasos 3 a 5 van en una sola transacción.

| Estado | Significado | ¿Llega a estandarizado? |
| --- | --- | --- |
| `success` | Todo bien | sí |
| `success_with_warnings` | Falló alguna regla `warn` | sí |
| `failed_quality` | Falló una regla `error`: los datos quedan en origen como evidencia | **no** (cuarentena) |
| `failed` | Error de extracción, columnas obligatorias ausentes o cambio de esquema prohibido | no se cargó nada |

### Protocolo de limpieza por tipo de dato

| Tipo | Qué se hace | Estado |
| --- | --- | --- |
| Archivo plano (CSV, TSV, TXT) | Detecta separador, codificación y coma decimal; limpia nombres de columna y guarda el original como descripción; detecta tipos; aplica el contrato | Cubierto |
| Hoja de Excel | Igual; MinTIC avisa si hay totales mezclados con el detalle | Cubierto |
| JSON y Parquet | Igual, una vez leídos como tabla | Cubierto |
| API REST | Pagina, reintenta y trae solo lo nuevo; luego el mismo contrato | Cubierto |
| Datos personales dentro de una tabla | Se detectan las columnas; se seudonimizan o enmascaran antes de publicar | Cubierto, con revisión humana |
| Texto, PDF, fotos, audio y video | Requieren extraer, transcribir o hacer OCR, y revisar | **Fase 2** |

### Calidad según MinTIC

Cada carga se evalúa **dos veces**: tal como llegó (*antes*) y ya publicada (*después*). El reporte dice cuánto
cambió cada criterio y qué hallazgos resolvió la limpieza. La base es el Anexo 1 de la *Guía de calidad e
interoperabilidad de datos abiertos* de MinTIC (códigos ERR001 a ERR022), los criterios ISO/IEC 25012 de esa guía
y, para datos personales, las leyes 1581 de 2012 y 1712 de 2014.

El resultado es un `score_global` de 0 a 100, un nivel de cumplimiento y criterios de 0 a 10. **Límite
declarado:** la guía no define un puntaje de 0 a 100 ni niveles; los de la plataforma (Excelente ≥ 95,
Avanzado ≥ 80, Básico ≥ 60) son un criterio propio. Siete códigos exigen revisión manual.

### Cómo se consulta

| Puerta | Para quién | Acceso |
| --- | --- | --- |
| **Web** (`/`) | Quien no programa: catálogo, ficha del dataset, explorador, descargas | Cuenta con rol |
| **API** (`/docs`) | Programas y notebooks | Cabecera `X-API-Key` con clave personal |
| **R y Python** | Estudiantes e investigación | Usuario de solo lectura (`plataforma crear-lector`) |
| **Servidor MCP** | Asistentes de IA | Seis herramientas de solo lectura; una sola consulta `SELECT` con límite de 30 s y 500 filas |

El servidor MCP es la base de los agentes de la fase 2: ya existe una vía de solo lectura por la que un
agente consulta las tablas sin poder modificarlas.

## 6. Gobernanza, seguridad y cumplimiento

**Gobernanza de datos.** Cada fuente declara responsable, custodio, finalidad, base legal, clasificación
(Ley 1712) y cómo se publica cada columna con datos personales (Ley 1581): tal cual, **seudonimizada** o
**enmascarada**. Ninguna de las dos es anonimización: otra copia del mismo dato permite revertirlas. El
contrato de cada dataset se exporta en el estándar ODCS v3.2.0. Detalle y evaluación de alternativas
(OpenMetadata, DataHub, CKAN y otras): [`docs/gobernanza.md`](docs/gobernanza.md).

**Seguridad.** Contenedor sin privilegios; PostgreSQL y web solo en el equipo local por defecto; APIs internas
bloqueadas (SSRF); protección contra CSRF; contraseñas con scrypt y sesiones, enlaces y claves guardados solo
como huella; límite de intentos. Los perfiles de columnas con datos personales guardan únicamente conteos.
`tests/test_fugas.py` busca valores personales sintéticos en todas las respuestas de la web, la API, el
servidor MCP y todo lo que puede leer un usuario de solo lectura.

**Cumplimiento legal.** Términos, Política de Privacidad y Política de Cookies versionados, con aceptación
registrada en `meta.aceptaciones`, y atención a los derechos del titular (`plataforma titular`). El análisis, los
límites conocidos y los pendientes que decide la Universidad (revisión jurídica, RNBD, transmisión
internacional) están en [`docs/cumplimiento-legal.md`](docs/cumplimiento-legal.md).

**Pendientes conocidos:** la supresión de los datos de una persona en todas las capas y la regla de retención
aún no están implementadas.

---

## 7. Diseño RAG propuesto (fase 2)

> **Esto es una propuesta.** No hay código de RAG en el repositorio.

### 7.1 Recomendación

Implementar **varios sistemas RAG especializados** (documental, catálogo, normativo y memoria de
verificaciones) sobre el **mismo PostgreSQL** de la fase 1, con pgvector y búsqueda de texto completo en
español. Un **enrutador** decide qué sistema consulta cada pregunta, y todos pasan por una **capa única de
gobernanza** construida sobre la fase 1: permisos, datos personales, licencia y finalidad, calidad, versión y
registro de consultas. Las referencias bibliográficas se gestionan con **Zotero**.

### 7.2 Qué problema resuelve

La fase 1 resuelve lo estructurado. Sin embargo, verificar las afirmaciones de un proyecto exige contrastar lo
que dice el texto con lo que dicen sus fuentes, y esas fuentes suelen ser **documentos**: artículos, informes y
textos institucionales. **RAG** (*Retrieval-Augmented Generation*) agrega esa capacidad: antes de responder, el
modelo recupera los fragmentos de documentos que sirven de evidencia y cita cuál usó. La propuesta incorpora
esa búsqueda sin perder la trazabilidad y la gobernanza que ya existen.

### 7.3 Dónde se aplica: flujo de verificación

```mermaid
flowchart TD
    A["Proyecto de proyección social<br/>texto, informe o artículo"] --> B["1. Extraer afirmación y cita asociada<br/>(agente extractor)"]
    B --> C["2. RAG documental: recuperar evidencia del documento citado<br/>referencias en Zotero · búsqueda híbrida + filtros de gobernanza"]
    C --> D{"¿La evidencia es un dato tabular?"}
    D -- Sí --> E["Servicio de la fase 1<br/>SQL o módulo estadístico recalcula la cifra"]
    D -- No --> F["Comparar afirmación y pasaje recuperado<br/>(agente verificador)"]
    E --> G["Veredicto + fuente + versión → bitácora"]
    F --> G
```

El veredicto usa las mismas cuatro categorías de OE2: *sustentada*, *parcialmente sustentada*, *no sustentada*
y *no verificable con los datos disponibles*.

**Límite explícito: el RAG nunca calcula cifras ni reconstruye datos estructurados.** Cuando la evidencia es
un dato tabular, el agente consulta el servicio de la fase 1 por la puerta de solo lectura del servidor MCP, y
el número lo calcula SQL o el módulo estadístico. Esto preserva la trazabilidad y evita que el modelo invente
o redondee valores.

### 7.4 Sistemas RAG de la plataforma

Cada tipo de información necesita su propio corpus, su propia forma de fragmentarse y sus propias reglas de
acceso. Por eso se proponen cuatro sistemas especializados:

| Sistema | Corpus | Para qué sirve | Herramientas propuestas | Etapa |
| --- | --- | --- | --- | --- |
| **1. Documental (evidencia)** | Artículos, informes y fuentes citadas en los proyectos, gestionados en Zotero | Contrastar afirmaciones con sus fuentes. Es el sistema principal | **Zotero + pyzotero:** referencias y PDF de cada proyecto por API<br>**Docling:** PDF a texto estructurado (secciones, tablas, referencias), en local<br>**Presidio:** detectar y seudonimizar datos personales en el texto antes de indexar<br>**BGE-M3:** embeddings multilingües (español)<br>**pgvector + texto completo de PostgreSQL:** búsqueda híbrida<br>**BGE-reranker-v2-m3:** reordenamiento de candidatos | 1 |
| **2. Catálogo** | Fichas de gobernanza: descripción, variables, responsable, custodio, finalidad, licencia | Encontrar bases en lenguaje natural (por ejemplo, «¿qué datos hay de vivienda en Bogotá en 2024?») sin programar en SQL, Python o R | **Fichas de la fase 1** (ya en el esquema `meta`): no requieren extracción de documentos<br>**BGE-M3 + pgvector:** búsqueda semántica sobre la descripción y las variables<br>**Texto completo de PostgreSQL:** nombres exactos de variables, años y lugares<br>**Row-level security:** cada usuario solo ve fichas de bases a las que tiene acceso<br>**FastAPI:** endpoint de búsqueda en el servicio actual | 2 |
| **3. Normativo** | Leyes 1581 de 2012 y 1712 de 2014, lineamientos de MinTIC, política de tratamiento de datos de la USTA, términos del servicio | Respaldar decisiones de cumplimiento con la norma o el artículo correspondiente | **Docling:** extraer el texto de las normas en PDF<br>**Fragmentación por artículo y numeral** (expresiones regulares en Python), con metadatos de norma, artículo y vigencia<br>**BGE-M3 + pgvector + texto completo:** búsqueda híbrida (los términos jurídicos exigen coincidencia exacta)<br>**Integración con `privacidad.py`:** cada sugerencia de seudonimización cita el artículo aplicable | 3 |
| **4. Memoria de verificaciones** | Veredictos emitidos, con su evidencia y la versión de la fuente | Que los agentes reutilicen verificaciones previas y no repitan trabajo | **Tabla de veredictos en PostgreSQL**, enlazada a la bitácora<br>**BGE-M3 + pgvector:** encontrar afirmaciones similares ya verificadas<br>**Triggers de PostgreSQL:** invalidar veredictos cuando cambia la versión de la fuente<br>**LangGraph + checkpointer de PostgreSQL:** estado persistente de los agentes | 3 |

Los cuatro sistemas no requieren bases de datos distintas: son **tablas separadas dentro del mismo
PostgreSQL**, con pgvector y un **esquema de metadatos común** (proyecto, fuente, versión, responsable,
licencia, finalidad, nivel de acceso y puntaje de calidad).

### 7.5 Componentes comunes a los cuatro sistemas

| Componente | Herramienta | Justificación |
| --- | --- | --- |
| Orquestación y enrutador | LangGraph (ecosistema LangChain) | Modela el flujo de agentes como un grafo de estados con pasos registrables |
| Modelo de lenguaje | Groq o Gemini para textos públicos (sus claves ya están reservadas en `.env`); **Ollama** con un modelo abierto alojado en la universidad para información sensible | Evita enviar datos personales o confidenciales a proveedores externos |
| Embeddings y reranking | BGE-M3 y BGE-reranker-v2-m3 (sentence-transformers) | Modelos abiertos y multilingües que funcionan en español y se ejecutan en local |
| Almacenamiento e índices | PostgreSQL 16 + pgvector | Reutiliza la base de la fase 1: un solo motor para datos, vectores, texto completo y permisos |
| Acceso de los agentes a la fase 1 | Servidor MCP de solo lectura (`plataforma-mcp`) | Ya existe: el agente consulta las tablas sin poder modificarlas |
| Gobernanza | Row-level security de PostgreSQL, Presidio y la bitácora de la fase 1 | Aplica los controles de la sección 7.7 en un único punto |
| API y despliegue | FastAPI + Docker | Mismo stack del servicio actual |

### 7.6 Enrutador y arquitectura

Un enrutador (componente agéntico) decide a qué sistema enviar cada pregunta. Las consultas sobre la bitácora
(¿quién modificó la base X y cuándo?) se resuelven con SQL y no con RAG, porque son datos estructurados.

```mermaid
flowchart TD
    P["Pregunta del usuario o del agente"] --> R["Enrutador<br/>clasifica la consulta y elige el sistema"]
    R --> D1["RAG documental"]
    R --> D2["RAG de catálogo"]
    R --> D3["RAG normativo"]
    R --> D4["SQL sobre la bitácora<br/>(auditoría)"]
    D1 & D2 & D3 & D4 --> G["Capa única de gobernanza<br/>permisos (RLS) · datos personales · licencia y finalidad · calidad · versión · registro de consultas"]
```

| Capa | Qué hace |
| --- | --- |
| Ingesta documental | Partición por estructura del documento (secciones, párrafos, tablas y lista de referencias por separado). Cada fragmento hereda los metadatos de la ficha de gobernanza. Los datos personales se seudonimizan antes de generar embeddings |
| Indexación | pgvector para los vectores y búsqueda de texto completo de PostgreSQL con diccionario en español, en una tabla por sistema RAG |
| Recuperación | Búsqueda híbrida con fusión de rankings, filtrado por metadatos, reranking de candidatos y reescritura de consultas |
| Verificación | Agente extractor de afirmaciones y agente verificador con veredicto estructurado y referencia al fragmento usado. Llamadas al servicio de la fase 1 cuando la evidencia es tabular |
| Gobernanza | Punto único de control por el que pasan todos los sistemas (7.7) |
| Trazabilidad | La bitácora de la fase 1 se extiende para registrar consultas, fragmentos recuperados, versiones de las fuentes y veredictos emitidos |

### 7.7 Relación entre los sistemas RAG y la gobernanza de datos

La relación funciona en dos direcciones.

**A. RAG sobre la gobernanza: la gobernanza como corpus**

- **RAG de catálogo:** las fichas de gobernanza que ya genera la fase 1 se vuelven consultables en lenguaje
  natural. La gobernanza deja de ser solo un registro y se convierte en una herramienta para descubrir datos.
- **RAG normativo:** hoy la plataforma detecta columnas con datos personales y propone seudonimizarlas o
  enmascararlas. Con este sistema, la propuesta viene **justificada con la norma**. Por ejemplo: «La columna
  `cedula` es un dato personal según la Ley 1581 de 2012; se recomienda seudonimizarla». También permite revisar
  si la finalidad declarada en la ficha es compatible con la licencia de uso.
- **Auditoría:** las preguntas sobre la bitácora se responden con una consulta SQL generada por el agente, no
  con RAG.

**B. Gobernanza sobre el RAG: reglas que controlan qué se recupera**

| Control | Qué hace | Se apoya en (fase 1) | Etapa |
| --- | --- | --- | --- |
| 1. Permisos en la recuperación | Cada fragmento hereda el control de acceso de su documento o base, con *row-level security* de PostgreSQL: un usuario solo recupera fragmentos a los que su rol tiene acceso, aunque el agente lo intente. Requiere que cada consulta lleve la identidad del usuario a PostgreSQL (hoy la plataforma usa una sola conexión) y `FORCE ROW LEVEL SECURITY` en las tablas | Cuentas y roles (`usuarios.py`) | 1 |
| 2. Datos personales antes de indexar | La detección y seudonimización se aplica al texto antes de generar embeddings. Un dato personal que entra al índice queda expuesto en cualquier respuesta | Detección y seudonimización (`privacidad.py`), hoy por columna; Presidio la extiende a texto libre | 1 |
| 3. Licencia y finalidad como filtro de entrada | Un documento sin licencia de uso, o con finalidad incompatible, no entra al índice o queda marcado | Ficha de gobernanza (`gobernanza.py`) | 2 |
| 4. Calidad como señal de ranking | El `score_global` MinTIC de cada fuente se guarda como metadato y sirve para penalizar o señalar evidencia de bases con hallazgos graves. Un veredicto apoyado en una fuente de baja calidad lo advierte | Motor de calidad MinTIC (`quality/mintic/`) | 2 |
| 5. Versionamiento y supresión | Si una fuente se actualiza o se elimina (por ejemplo, porque un titular ejerce su derecho de supresión), sus fragmentos se reindexan o se borran, y los veredictos que dependían de ella se invalidan | Historial de cargas y derechos del titular (`titulares.py`); la supresión en todas las capas está pendiente en la fase 1 | 2 |
| 6. Registro de consultas | Se registra quién preguntó qué, qué fragmentos se recuperaron y qué veredicto salió | Bitácora (esquema `meta`) | 1 |

> **Idea central.** La gobernanza se aplica **en un solo lugar** y todos los sistemas RAG pasan por ella, en vez
> de repetir las reglas en cada uno. Así, la fase 1 se convierte en la capa de control de toda la plataforma.

### 7.8 Principios de diseño del pipeline de recuperación

1. **Ingesta consciente del documento.** No volcar documentos completos en embeddings: fragmentar por estructura
   y alrededor de las afirmaciones (afirmación + cita), con metadatos en cada fragmento.
2. **Recuperación híbrida.** Las afirmaciones contienen cifras exactas y nombres propios, que los embeddings
   distinguen mal. Se combinan búsqueda semántica y por palabras clave, filtrado por metadatos, reranking y
   reescritura de consultas (cada afirmación se convierte en varias búsquedas: la cifra, el concepto y la fuente
   citada).
3. **Caché ligada a la versión.** La llave del caché incluye afirmación, fuente y versión de la fuente; si una
   fuente se actualiza, el resultado guardado se invalida para no perder trazabilidad.

### 7.9 Riesgos y limitaciones

- **Acceso a las fuentes:** muchos documentos citados pueden estar tras suscripciones o no estar disponibles en
  texto completo.
- **Datos personales en texto libre:** la detección de la fase 1 está diseñada para columnas; extenderla a texto
  libre es un desarrollo adicional.
- **Dependencia de proveedores externos:** usar modelos alojados por terceros (Groq, Gemini) choca con la
  gobernanza cuando hay información sensible; enviar texto a un proveedor fuera de Colombia debe revisarlo quien
  conozca la Ley 1581 (transmisión internacional).
- **Mantenimiento:** cada sistema RAG adicional implica su propio corpus, su ingesta y sus pruebas; por eso se
  incorporan por etapas.
- **Alcance:** la propuesta cubre documentos de texto; imágenes, audio y video requieren protocolos propios de
  ingesta y validación.

## 8. Fase 2: cómo será, etapa por etapa

La fase 2 agrega, sobre la misma base y el mismo servicio, lo propio del proyecto sombrilla, en un esquema
propio. Nada reemplaza a la fase 1: cada pieza se apoya en lo que ya existe.

| Pieza nueva | Se apoya en |
| --- | --- |
| Red de nodos (proyecto, sede, facultad, responsable, meta de beneficiarios) | La carga de datos, que cada nodo usa para subir los suyos |
| Indicadores con fórmula, meta, periodo y alertas | Datos ya publicados y validados, nunca los que están en cuarentena |
| Afirmaciones con evidencia y veredicto | El RAG documental y la bitácora |
| Tablero y agentes | La misma puerta de solo lectura que ya usa el servidor MCP |

**Plan del RAG.** Tres etapas; las dos primeras de aproximadamente medio semestre cada una.

### Etapa 1 · RAG documental (~½ semestre)

| | |
| --- | --- |
| **Qué se hace** | Corpus piloto de unos 20 documentos con sus referencias en Zotero. Ingesta por estructura con metadatos. Búsqueda híbrida en PostgreSQL |
| **Controles** | 1 (permisos), 2 (datos personales) y 6 (registro de consultas) |

### Etapa 2 · Verificación y catálogo (~½ semestre)

| | |
| --- | --- |
| **Qué se hace** | Reranking y reescritura de consultas. Agente extractor de afirmaciones y agente verificador. Integración con el servicio de la fase 1 para que SQL calcule las cifras. RAG de catálogo y enrutador |
| **Controles que se agregan** | 3 (licencia y finalidad), 4 (calidad) y 5 (versionamiento y supresión) |

### Etapa 3 · Normativo y memoria

| | |
| --- | --- |
| **Qué se hace** | RAG normativo, RAG de memoria de verificaciones y caché ligada a la versión de la fuente |

## 9. Inicio rápido

Requisitos: [Docker Desktop](https://www.docker.com/products/docker-desktop/), o Python 3.11+ y PostgreSQL 16.

```bash
git clone https://github.com/aviladaniel19/consultoria_project.git
cd consultoria_project
cp .env.example .env            # en Windows: copy .env.example .env
```

**Windows:** doble clic en `iniciar.bat`. Abre Docker Desktop si hace falta, levanta PostgreSQL y la
plataforma, y espera a que respondan. Un emulador de AWS opcional (`iniciar.bat aws`) permite probar el
almacenamiento en S3 de manera local.

**macOS / Linux:**

```bash
docker compose up -d --build db api          # PostgreSQL + plataforma web en http://localhost:8000
```

**Primera carga:** abre <http://localhost:8000/cargar>, sube un archivo o conecta una API, revisa las columnas
y pulsa **Publicar dataset**. Hay datos de prueba en [`ejemplos/`](ejemplos/README.md). Para detener:
`docker compose down` (los datos se conservan; `docker compose down -v` los borra).

Sin Docker: `pip install -e ".[dev,transform]"` y usa el comando `plataforma`.

## 10. Configuración

Toda la configuración va en `.env` (no se sube al repositorio; plantilla en [`.env.example`](.env.example)).
Los secretos nunca van en los YAML ni en el código: los YAML los referencian como `${VARIABLE}`.

| Variable | Para qué sirve |
| --- | --- |
| `POSTGRES_PASSWORD`, `PLATAFORMA_DATABASE_URL` | Conexión a PostgreSQL |
| `PLATAFORMA_ACCESO` | `usuarios` (cuentas, roles y claves de API) o `abierto_local` (sin ingreso, solo localhost). **Nunca `abierto_local` en un servidor** |
| `PLATAFORMA_DOMINIOS_REGISTRO` | Dominios de correo que pueden solicitar cuenta |
| `PLATAFORMA_LANDING_BUCKET` | Bucket de S3 para los archivos; vacío = disco local |
| `PLATAFORMA_MCP_DATABASE_URL` | Usuario de `crear-lector` para el servidor MCP; sin él no responde |
| `PLATAFORMA_SAL_SEUDONIMOS` | Clave para seudonimizar datos personales; sin ella no se publica ninguna columna marcada |
| `PLATAFORMA_LEGAL_*` | Responsable del tratamiento de datos personales; sin ellos los textos legales dicen «[por definir]» y `plataforma cumplimiento` falla |
| `GROQ_API_KEY`, `ANTHROPIC_API_KEY`, `GOOGLE_API_KEY` | Reservadas para asistentes futuros; **aún no se usan** |

## 11. Uso

**Web:** catálogo con búsqueda (`Ctrl+K`), ficha del dataset con vista previa, columnas, calidad, indicadores,
bitácora y «cómo usarlo»; explorador con filtros y descarga en CSV; salud de las fuentes; carga y edición
(solo administración).

**Cuentas y roles:** usuario final, usuario final con permiso de docente, administrador y superadministrador
(detalle en [`docs/usuarios.md`](docs/usuarios.md)). Nadie cambia su propio rol, y siempre queda al menos un
superadministrador.

**Línea de comandos** (comandos principales):

| Comando | Qué hace |
| --- | --- |
| `plataforma ingest <fuente>` o `--all` | Ejecuta la carga |
| `plataforma validate` · `list` · `inspect <fuente>` | Valida los YAML, lista y muestra una muestra de una fuente |
| `plataforma init-db` | Crea los esquemas y el catálogo |
| `plataforma crear-lector <usuario>` | Usuario de PostgreSQL de solo lectura (R, Python, MCP) |
| `plataforma crear-superadmin --correo … --nombre …` | Primera cuenta de administración |
| `plataforma gobernanza` · `cumplimiento` | Revisan gobernanza y capa legal; salen con código 1 si hay errores |
| `plataforma titular buscar` · `suprimir` | Derechos del titular |

**API** (documentación en `/docs`): `GET /sources`, `/sources/{n}/runs`, `/sources/{n}/calidad-mintic`,
`/datasets`, `/datasets/{capa}/{nombre}` con filtros (`?filtro=columna:operador:valor`) y su descarga en CSV.
Todo pide `X-API-Key`.

**Servidor MCP** (`plataforma-mcp`): `listar_fuentes`, `describir_fuente`, `listar_datasets`,
`describir_dataset`, `consultar_dataset` y `consulta_sql`, todas de solo lectura. Solo funciona con un usuario
creado con `crear-lector`.

**Fuentes de datos:** un YAML por fuente en `sources/` (plantilla comentada en
[`sources/_plantilla.yml`](sources/_plantilla.yml)); también se crean desde **Cargar datos**.

## 12. Estructura del repositorio

```text
.
├── docs/                       # gobernanza, cumplimiento legal y guía de cuentas
├── sources/                    # registro de fuentes: un YAML por fuente
├── src/plataforma/             # registry, ingestion, quality (y mintic), storage, api, web,
│                               # publicacion, edicion, gobernanza, cumplimiento, usuarios,
│                               # almacen, mcp_server, cli
├── transform/                  # proyecto dbt (estandarizado y analitico)
├── docker/                     # arranque del contenedor sin privilegios
├── tests/                      # unitarias e integración contra PostgreSQL
├── ejemplos/                   # datos pequeños para probar
├── analisis/                   # cifras del anteproyecto
├── iniciar.bat                 # arranque en Windows
└── docker-compose.yml · Dockerfile · Makefile · pyproject.toml
```

## 13. Documentación y referencias

| Documento | Contenido |
| --- | --- |
| [`docs/gobernanza.md`](docs/gobernanza.md) | Modelo de gobernanza, marco normativo y alternativas evaluadas |
| [`docs/cumplimiento-legal.md`](docs/cumplimiento-legal.md) | Términos, privacidad, cookies, aceptación y verificación |
| [`docs/usuarios.md`](docs/usuarios.md) | Guía de cuentas para administradores y docentes |
| [`ejemplos/README.md`](ejemplos/README.md) | Datos de prueba |

**Referencias**:

- Khajavi, K., Sadeghi, S., Adhikari, R., & Tessier, A. (2026). *CiteCheck: Retrieval-grounded detection of LLM
  citation hallucinations in scientific text*. arXiv:2605.27700. <https://arxiv.org/abs/2605.27700>
- Sadeghi, S., Khajavi, K., Adhikari, R., & Tessier, A. (2026). *DeepSciVerify: Verifying scientific
  claim–citation alignment via LLM-driven evidence escalation*. arXiv:2605.27710. <https://arxiv.org/abs/2605.27710>
- Shi, K., Sun, W., Zhang, Z., Sun, L., Chawla, N. V., & Ye, Y. (2026). *CiteAudit: You cited it, but did you
  read it? A benchmark for verifying scientific references in the LLM era*. arXiv:2602.23452.
  <https://arxiv.org/abs/2602.23452>
- Docling Project. (s. f.). *Docling*. LF AI & Data Foundation. <https://docling-project.github.io/docling/>
- pgvector. (s. f.). *pgvector: Open-source vector similarity search for Postgres*. <https://github.com/pgvector/pgvector>
- PostgreSQL Global Development Group. (s. f.). *Full text search*. En *PostgreSQL documentation*.
  <https://www.postgresql.org/docs/current/textsearch.html>
- PostgreSQL Global Development Group. (s. f.). *Row security policies*. En *PostgreSQL documentation*.
  <https://www.postgresql.org/docs/current/ddl-rowsecurity.html>
- Zotero. (s. f.). *Zotero*. <https://www.zotero.org>
- pyzotero. (s. f.). *Pyzotero: A Python client for the Zotero API*. <https://github.com/urschrei/pyzotero>
- Microsoft. (s. f.). *Presidio: Data protection and de-identification SDK*. <https://github.com/microsoft/presidio>
- BAAI. (s. f.). *BGE-M3*. Hugging Face. <https://huggingface.co/BAAI/bge-m3>
- BAAI. (s. f.). *BGE-reranker-v2-m3*. Hugging Face. <https://huggingface.co/BAAI/bge-reranker-v2-m3>
- LangChain. (s. f.). *LangGraph*. <https://github.com/langchain-ai/langgraph>
- Ollama. (s. f.). *Ollama*. <https://ollama.com>
- Congreso de Colombia. (2012). *Ley Estatutaria 1581 de 2012, por la cual se dictan disposiciones generales
  para la protección de datos personales*.
- Wilson, E. B. (1927). Probable inference, the law of succession, and statistical inference. *Journal of the
  American Statistical Association, 22*(158), 209–212. <https://doi.org/10.1080/01621459.1927.10502953>
