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

**Título de la consultoría:** *Verificación de afirmaciones cuantitativas con datos estructurados: componente
de datos del proyecto «De la posverdad al dato».*

**Objetivo general.** Estimar qué proporción de las afirmaciones cuantitativas de impacto de los proyectos de
proyección social del piloto puede sustentarse con datos estructurados, y establecer si un asistente de IA
apoya esa verificación con un acuerdo aceptable frente a evaluadores humanos.

| | Objetivo específico | Evidencia |
| --- | --- | --- |
| **1** | Caracterizar los indicadores de los tres proyectos nodo y preparar sus datos tabulares con el protocolo de limpieza | Ficha técnica por indicador; proporción que cumple cada requisito (definición, fórmula, línea base, meta, fuente); proporción de conjuntos de datos que pasa el contrato de calidad |
| **2** | Construir un patrón de referencia humano: al menos 150 afirmaciones cuantitativas de impacto, clasificadas por dos evaluadores independientes como *sustentada*, *parcialmente sustentada*, *no sustentada* o *no verificable con los datos disponibles* | Protocolo, base de afirmaciones con veredicto de consenso y kappa de Cohen ≥ 0,61 |
| **3** | Estimar la proporción de afirmaciones cuantitativas sustentadas por proyecto y por tipo de afirmación | Proporciones con intervalos de Wilson del 95 % |
| **4** | Medir el acuerdo entre el veredicto de un asistente de IA y el veredicto humano de OE2 | Kappa de Cohen con intervalo bootstrap del 95 %, matriz de confusión y proporción de sugerencias que citan una fuente inexistente o que no respalda lo dicho |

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

> **Esto es una propuesta.** No hay código de RAG en el repositorio. Las decisiones de esta sección son una
> recomendación razonada, no una prueba: la fase 2 debe confirmarlas con la evaluación de la sección 7.7.

### 7.1 Qué problema resuelve

Una base SQL es el lugar adecuado para lo estructurado: veredictos, mediciones, quién decidió, auditoría. Lo
que no puede hacer es encontrar, por su significado, el párrafo o la página de un informe que respalda
«capacitamos a 200 personas en 2025». **RAG** (*Retrieval-Augmented Generation*) añade esa búsqueda: el modelo
no responde de memoria, sino que busca primero los fragmentos de documentos que sirven de evidencia y
responde citando cuál usó.

### 7.2 Flujo de verificación

```mermaid
flowchart TD
    A["Texto del proyecto, informe o artículo"] --> B["1. Extraer afirmación y cita asociada<br/>(agente extractor)"]
    B --> C["2. ¿La referencia existe y sus datos son correctos?<br/>(comprobación de la cita)"]
    C --> D["3. RAG documental: recuperar evidencia<br/>búsqueda híbrida + filtros de gobernanza<br/>escalamiento: poca evidencia primero"]
    D --> E{"¿La evidencia es un dato tabular?"}
    E -- Sí --> F["Servicio de la fase 1<br/>SQL o módulo estadístico recalcula la cifra"]
    E -- No --> G["Comparar afirmación y pasaje recuperado<br/>(agente verificador propone un borrador)"]
    F --> H["4. Revisión humana<br/>acepta, corrige o rechaza"]
    G --> H
    H --> I["Veredicto + fuente + versión → bitácora"]
```

**Límite explícito: el RAG nunca calcula cifras ni reconstruye datos estructurados.** Cuando la evidencia
es un dato tabular, el agente consulta el servicio de la fase 1 y el número lo calcula SQL o el módulo
estadístico. **El veredicto final siempre es de una persona**; el agente solo propone un borrador.

### 7.3 Qué se elige, y por qué

| Opción | Decisión | Razón |
| --- | --- | --- |
| Búsqueda híbrida en PostgreSQL (pgvector + texto completo en español) | **Se elige** | La plataforma ya usa PostgreSQL: los fragmentos comparten cuentas, roles, auditoría y copias de seguridad, y no hay un servidor nuevo |
| Docling para leer documentos | **Se elige** | Fragmenta según la estructura del documento y corre en local, de modo que los informes internos no se envían a un tercero |
| Zotero y zotero-mcp | **Se elige** | Es la biblioteca de las fuentes que el equipo aprobó; el índice de recuperación sigue siendo el de PostgreSQL |
| Agente que reescribe la consulta | **Uso limitado** | En el único experimento revisado que incluye verificación de afirmaciones, el agente ayudó a reescribir consultas, pero no a repetir la búsqueda, y fue peor al detectar consultas que no debía responder |
| Verificación por escalamiento | **Se adopta la idea** | Primero poca evidencia y, solo si hay duda, pasajes completos: ahorra costo y limita lo que se envía al modelo |
| Comprobación de citas | **Paso previo** | Antes de saber si una cita respalda una afirmación hay que saber que la cita existe |
| Graphiti y Mem0 (memoria de agentes) | **Después** | Lo que un agente debe recordar cabe en tablas con llaves; Graphiti exigiría otra base de grafos y un control de acceso propio |
| Obsidian | **Se descarta por ahora** | No se verificó ninguna integración con agentes, y Zotero ya cubre la biblioteca |

No se evaluaron GraphRAG ni LightRAG. Las pruebas citadas son de sus autores, casi todas en inglés y con
modelos pequeños: **no se probó nada con documentos de los nodos ni en español.**

### 7.4 Arquitectura del RAG

| Capa | Qué hace |
| --- | --- |
| Ingesta | Docling, en local, parte el documento por su estructura (secciones, párrafos, tablas, referencias). Cada fragmento hereda los metadatos de la ficha de gobernanza y guarda documento, versión y página. El modelo de embeddings es local mientras el documento no sea público |
| Indexación | pgvector para los vectores y búsqueda de texto completo de PostgreSQL con diccionario en español, en una tabla por sistema RAG |
| Recuperación | Búsqueda híbrida con fusión de rankings (Reciprocal Rank Fusion), filtrado por metadatos, reranking y reescritura de consultas |
| Verificación | Agente extractor y agente verificador, con un borrador estructurado que cita el fragmento usado |
| Gobernanza | Un solo punto de control por el que pasa todo (7.6) |
| Trazabilidad | La bitácora de la fase 1 se extiende para registrar consultas, fragmentos, versiones y decisiones |

**Cómo se pasan información los agentes.** No comparten una conversación: se pasan el trabajo por **tablas con
llaves**, y cada uno lee y escribe solo las suyas, con su propio rol de base de datos.

| Tabla | Qué guarda | La escribe |
| --- | --- | --- |
| `afirmaciones` | Texto, fuente donde aparece, cita asociada y estado de la comprobación de la cita | Agente extractor |
| `evidencias` | Fragmentos recuperados por afirmación, con documento, versión y puntaje | Recuperación |
| `borradores` | Veredicto propuesto, razones y fragmentos citados | Agente verificador |
| `decisiones` | Veredicto final, quién lo decidió y por qué | La persona revisora |
| `ejecuciones` | Versión del modelo, instrucciones y fecha de cada llamada | Todos |

Así cada veredicto se puede reconstruir desde su afirmación, su evidencia y su borrador.

### 7.5 Sistemas RAG

Se propone **empezar por uno** y agregar los demás cuando el primero esté medido. Son tablas separadas dentro
del mismo PostgreSQL, con un esquema de metadatos común (proyecto, fuente, versión, responsable, licencia,
finalidad, nivel de acceso y ficha de fiabilidad).

| Sistema | Corpus | Para qué sirve | Cuándo |
| --- | --- | --- | --- |
| **Documental** | Artículos, informes y fuentes citadas, gestionados en Zotero | Contrastar afirmaciones con sus fuentes | **Etapas 1 y 2** |
| Catálogo | Fichas de gobernanza | Encontrar bases en lenguaje natural | Extensión |
| Normativo | Ley 1581, lineamientos de MinTIC, política de datos de la USTA, términos del servicio | Respaldar decisiones de cumplimiento con el artículo correspondiente | Extensión |
| Memoria de verificaciones | Veredictos previos con su evidencia y versión | Mostrar **precedentes** a quien revisa; nunca como evidencia, para no reproducir un error previo | Extensión |

Las consultas sobre la bitácora (¿quién modificó la base X y cuándo?) se resuelven con SQL, no con RAG.

### 7.6 Gobernanza sobre el RAG

La gobernanza se aplica **en un solo lugar** y todo el RAG pasa por ella, en vez de repetirse en cada sistema.

| Control | Qué hace | Estado de la propuesta |
| --- | --- | --- |
| 1. Permisos | Cada fragmento hereda el control de acceso de su documento, con *row-level security* de PostgreSQL | **Falta definir** cómo la política sabe quién consulta: la plataforma usa una sola conexión y sus roles viven en la aplicación. La documentación de PostgreSQL indica que los dueños de tabla y los superusuarios la omiten salvo con `FORCE ROW LEVEL SECURITY`. Se resuelve con diseño y pruebas de fuga |
| 2. Datos personales | Etapa 1: solo documentos públicos o revisados a mano, que declaran no traer datos personales. Etapa 2: detección automática en texto libre | La detección actual es por columna; en texto libre es un desarrollo adicional. Seudonimizar no es anonimizar |
| 3. Licencia y finalidad | Un documento sin licencia o con finalidad incompatible no entra al índice | Campos obligatorios a mano en la etapa 1; validados en la 2 |
| 4. Fiabilidad de la fuente | Para tablas, el puntaje MinTIC. Para documentos no existe: se define una ficha propia (revisión por pares, fecha, versión, preprint) | Etapa 2 |
| 5. Versionamiento y supresión | Si una fuente cambia o se borra, sus fragmentos se reindexan o eliminan y los veredictos que dependían de ella se marcan para revisar | Etapa 2; la supresión por titular está hoy pendiente en la fase 1 |
| 6. Registro de consultas | Quién preguntó qué, qué fragmentos se recuperaron y qué veredicto salió | Etapa 1 |
| 7. Terceros | A un proveedor externo de modelos solo van textos públicos | Regla de diseño; **falta una prueba que la vigile** |

### 7.7 Evaluación

- **Conjunto de referencia:** el de OE2, de al menos **150 afirmaciones** clasificadas por dos evaluadores
  independientes con las cuatro categorías de veredicto, y con el fragmento de evidencia correcto identificado.
  Con 50 afirmaciones, una proporción cercana a 0,5 se estimaría con un intervalo de Wilson de ±0,13; con 150,
  de ±0,08.
- **Recuperación** (se mide por separado): recall@k y MRR.
- **Comprobación de la cita:** proporción de referencias inexistentes o alteradas que se detectan, y falsos positivos.
- **Borradores del verificador:** exactitud, precisión y sensibilidad por clase, y kappa de Cohen frente al
  etiquetado humano, con intervalos; más la proporción de sugerencias que citan una fuente inexistente o que
  no respalda lo dicho.
- **Gobernanza:** cero fugas de permisos, cero fugas de datos personales en el índice y las respuestas, y
  100 % de los veredictos con fuente, fragmento y versión registrados.
- **Diseño experimental:** tipo de búsqueda (vectorial o híbrida) × reranking (sin o con), sobre el mismo
  conjunto. Con pocas afirmaciones es exploratorio: se reportan intervalos y no se declaran diferencias sin ellos.

| Resultado observado | Acción |
| --- | --- |
| Recall@k bajo (falla la recuperación) | Mejorar fragmentación, metadatos, búsqueda híbrida y reranking |
| Recall@k alto, pero exactitud o kappa bajos (falla el razonamiento) | Ajustar el esquema del borrador, las instrucciones del verificador y la reescritura |
| El agente no mejora el recall@k frente a la híbrida sin agente | **Quitar el agente** y conservar la híbrida |
| Cualquier fuga de permisos o de datos personales | Detener el avance de etapa hasta corregir el control |

### 7.8 Riesgos conocidos

- **Inyección de instrucciones:** un documento recuperado puede traer órdenes ocultas que el agente obedezca.
  Se mitiga con agentes de solo lectura y tratando el texto recuperado como dato, nunca como instrucción.
  Debe probarse en la evaluación.
- **Datos personales en texto libre y terceros:** mientras no exista detección en texto libre, solo se admiten
  documentos públicos o revisados; a un proveedor externo de modelos solo van textos públicos. Enviar texto a
  un proveedor fuera de Colombia debe revisarlo quien conozca la Ley 1581 (transmisión internacional).
- **Evidencia sin probar en español:** todo el respaldo viene de textos en inglés.
- **Costo de etiquetado:** construir el conjunto de evaluación requiere tiempo de expertos y es el mayor costo
  del plan.
- **Acceso a las fuentes:** muchos documentos citados pueden estar tras suscripciones.
- **Disponibilidad:** si falla la API del modelo, la verificación se detiene; la plataforma de datos sigue.
- **Mantenimiento:** cada sistema RAG adicional implica su corpus, su ingesta y su evaluación. Por eso se agregan por etapas.
- **Caché:** no es prioridad en un piloto. Si se agrega, su llave incluye afirmación, fuente y versión de la
  fuente, y se invalida al cambiar la versión.

## 8. Fase 2: cómo será, etapa por etapa

La fase 2 agrega, sobre la misma base y el mismo servicio, lo propio del proyecto sombrilla, en un esquema
propio. Nada reemplaza a la fase 1: cada pieza se apoya en lo que ya existe.

| Pieza nueva | Se apoya en |
| --- | --- |
| Red de nodos (proyecto, sede, facultad, responsable, meta de beneficiarios) | La carga de datos, que cada nodo usa para subir los suyos |
| Indicadores con fórmula, meta, periodo y alertas | Datos ya publicados y validados, nunca los que están en cuarentena |
| Afirmaciones con evidencia y veredicto humano | La tabla `decisiones` y el RAG documental |
| Tablero y agentes | La misma puerta de solo lectura que ya usa el servidor MCP |

**Plan del RAG.** El plan fija **orden y criterios para avanzar**, no fechas: las duraciones se definen al
iniciar, con el equipo que haya, porque no hay datos para estimarlas.

### Etapa 1 · RAG documental

| | |
| --- | --- |
| **Qué se hace** | Un corpus piloto de documentos **públicos**, con sus referencias en Zotero (tamaño por definir; un supuesto inicial es del orden de 20 documentos). Ingesta con Docling en local, con metadatos y procedencia. Índice híbrido en PostgreSQL |
| **Controles** | 1 (permisos), 2 y 3 en modo manual, 6 (registro de consultas) y 7 (terceros) |
| **Se mide** | Recall@k y MRR sobre afirmaciones ya clasificadas por humanos (el patrón de OE2) |
| **Para pasar a la etapa 2** | Recall@k reportado con intervalos; cero fugas de permisos y de datos personales; todos los fragmentos con procedencia. El umbral de recall se fija con la primera medición, no se inventa antes |

### Etapa 2 · Verificación

Es la etapa donde entran los agentes. Una persona sigue decidiendo cada veredicto.

| | |
| --- | --- |
| **Qué se hace** | 1) **Reranking y reescritura de consultas.** 2) **Comprobación de la cita:** antes de verificar, saber si la referencia existe. 3) **Agente extractor**, que lee el texto y llena `afirmaciones`. 4) **Agente verificador con escalamiento:** propone un borrador con poca evidencia y recupera pasajes completos solo si hay duda; cuando la evidencia es una tabla, llama al servicio de la fase 1 para que SQL calcule la cifra. 5) **Revisión humana:** una persona acepta, corrige o rechaza cada borrador y queda en `decisiones` |
| **Controles que se agregan** | 2 automático (detección de datos personales en texto libre), 3 validado, 4 (ficha de fiabilidad de la fuente) y 5 (versionamiento y supresión) |
| **Tablas nuevas** | `afirmaciones`, `evidencias`, `borradores`, `decisiones`, `ejecuciones`, cada una con el rol de base de datos de quien la escribe |
| **Se mide** | Detección de citas inexistentes; exactitud, precisión y sensibilidad por clase y kappa del borrador frente al humano, con intervalos; la proporción de sugerencias con fuente inexistente o que no respalda lo dicho; cero fugas |
| **Para pasar a la etapa 3** | Cada veredicto publicado tiene una persona responsable y 100 % de trazabilidad. **El agente se conserva solo si mejora el recall@k frente a la búsqueda híbrida sin agente**; si no, se quita |

La etapa 2 reutiliza el patrón de evaluación de OE2 y OE4 (referencia humana de al menos 150 afirmaciones, kappa
con intervalo), esta vez sobre afirmaciones apoyadas en documentos y no solo en tablas.

### Etapa 3 · Extensiones

Solo si las etapas 1 y 2 quedaron medidas: RAG de catálogo y normativo, precedentes de verificaciones, un
**enrutador** que decide a qué sistema enviar cada pregunta (no hace falta mientras exista uno solo) y la caché
ligada a la versión de la fuente.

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

**Referencias del diseño RAG**:

- Dmonte, A., Oruche, R. R., Zampieri, M., Calyam, P., & Augenstein, I. (2026). Claim verification in the age
  of large language models: A survey. *Proceedings of the 64th Annual Meeting of the ACL (Volume 4: Student
  Research Workshop)*, 15–29. <https://doi.org/10.18653/v1/2026.acl-srw.2>
- Ferrazzi, P., Cvjeticanin, M., Piraccini, A., & Giannuzzi, D. (2026). *Is agentic RAG worth it? An experimental
  comparison of RAG approaches* (v2). arXiv. <https://arxiv.org/abs/2601.07711>
- Khajavi, K., Sadeghi, S., Adhikari, R., & Tessier, A. (2026). *CiteCheck: Retrieval-grounded detection of LLM
  citation hallucinations in scientific text*. arXiv:2605.27700. <https://arxiv.org/abs/2605.27700>
- Sadeghi, S., Khajavi, K., Adhikari, R., & Tessier, A. (2026). *DeepSciVerify: Verifying scientific
  claim–citation alignment via LLM-driven evidence escalation*. arXiv:2605.27710. <https://arxiv.org/abs/2605.27710>
- Shi, K., Sun, W., Zhang, Z., Sun, L., Chawla, N. V., & Ye, Y. (2026). *CiteAudit: You cited it, but did you
  read it? A benchmark for verifying scientific references in the LLM era*. arXiv:2602.23452.
  <https://arxiv.org/abs/2602.23452>
- Docling Project. (s. f.). *Docling*. LF AI & Data Foundation. <https://docling-project.github.io/docling/>
- pgvector. (s. f.). *pgvector: Open-source vector similarity search for Postgres*. <https://github.com/pgvector/pgvector>
- 54yyyu. (s. f.). *zotero-mcp*. <https://github.com/54yyyu/zotero-mcp>
- Zep. (s. f.). *Graphiti*. <https://github.com/getzep/graphiti> · Mem0. (s. f.). *Mem0*. <https://github.com/mem0ai/mem0>
- PostgreSQL Global Development Group. (s. f.). *Row security policies*. En *PostgreSQL documentation*.
  <https://www.postgresql.org/docs/current/ddl-rowsecurity.html>
- Wilson, E. B. (1927). Probable inference, the law of succession, and statistical inference. *Journal of the
  American Statistical Association, 22*(158), 209–212. <https://doi.org/10.1080/01621459.1927.10502953>
