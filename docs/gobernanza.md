# Gobernanza de datos

Este documento describe el modelo de gobernanza de plataforma-datos: qué se gobierna, con qué roles y
reglas, cómo se ve en la plataforma y por qué se eligió esta solución frente a otras herramientas. Trata los
datos personales que traen los datasets; los de las personas que usan la plataforma (términos, privacidad,
cookies y prueba de la aceptación) están en [cumplimiento-legal.md](cumplimiento-legal.md).

## Qué cubre

| Pilar | Cómo lo resuelve la plataforma |
| --- | --- |
| Roles | Cada fuente tiene un **responsable del dato** (`owner`) y un **custodio técnico** (`governance.steward`) |
| Finalidad y base legal | `governance.purpose` y `governance.legal_basis` (principio de finalidad, Ley 1581 de 2012) |
| Clasificación | Pública, pública clasificada o pública reservada (`governance.classification`, Ley 1712 de 2014) |
| Datos personales | Detección automática (regla ERR018 del motor de calidad MinTIC) y **tratamiento al publicar** por columna |
| Retención | Meses que se conserva el dato original (`governance.retention_months`, declarativo) |
| Calidad | Contratos con reglas obligatorias y de advertencia, cuarentena y evaluación MinTIC antes y después de limpiar |
| Trazabilidad | Historial de cargas, versiones de esquema, capa de origen que solo agrega, bitácora y **linaje** |
| Acceso | Claves de API de lectura y de administración; el servicio queda cerrado sin ellas, salvo en modo local. Los usuarios de solo lectura no leen origen ni perfiles (los creados antes del 22 de noviembre de 2026 deben actualizarse con `crear-lector`) |
| Interoperabilidad | Contrato de cada dataset en **ODCS v3.2.0** (Open Data Contract Standard, Linux Foundation) |
| Seguimiento | Página **Gobernanza** con indicadores de cumplimiento y comando `plataforma gobernanza` |

## Tratamiento de los datos personales

Cada columna puede declararse como *dato no personal*, *dato personal* o *dato sensible*, y publicarse de
una de tres formas:

| Tratamiento | Qué se publica | Para qué sirve |
| --- | --- | --- |
| Publicar tal cual | El valor original | Datos no personales, o personales con finalidad y base legal declaradas |
| Seudonimizar | Un código de 16 caracteres, siempre el mismo para el mismo valor | Contar personas distintas o cruzar tablas sin conocer la identidad |
| Enmascarar | `***` y los últimos 3 caracteres | Reconocer un registro sin exponer el dato completo |

- El dato original queda en la capa de origen y en el archivo cargado. Cambiar el tratamiento vuelve a
  publicar el dataset sin perder nada.
- Los perfiles de las columnas protegidas (con política, detectadas, llave o quitadas) guardan y muestran
  solo conteos: un mínimo o un máximo de cédulas es una cédula.
- La seudonimización usa SHA-256 con una clave secreta (`PLATAFORMA_SAL_SEUDONIMOS` en `.env`). Sin la clave
  no se puede recalcular el código a partir de una cédula. Si la clave falta, la plataforma **no publica**
  la columna en claro: rechaza el cambio y lo explica. Si la clave cambia, cambian todos los códigos
  (ver «Operación»).
- Una columna marcada como personal que se publica tal cual exige declarar la finalidad y la base legal.
- La edición sugiere seudonimizar las columnas en las que el motor de calidad detectó datos personales.

## Qué no garantiza

- **Seudonimizar no es anonimizar.** Si otro dataset publica el mismo dato en claro junto a una columna
  común (un número de caso, por ejemplo), un cruce revierte todos los códigos. Trata o retira todas las copias.
- Quien pueda cargar filas en un dataset tratado puede escribir una cédula y ver qué código le corresponde.
  La carga debe quedar en personal de confianza.
- Las demás columnas pueden identificar a una persona al combinarse (fechas, ciudad, proyecto, funcionario).
- **La detección es automática y no es completa.** «Sin hallazgos automáticos» no certifica que no haya
  datos personales: alguien debe revisar las columnas antes de compartir.
- En las tablas que construye dbt el tratamiento declarado no se aplica: hay que hacerlo en el modelo.
- Corregir la plataforma no borra lo ya guardado o descargado: los perfiles antiguos conservan valores en
  la base hasta que se limpien, y los CSV descargados antes del tratamiento siguen en claro.

## Operación

- **Retirar una fuente sin borrarla.** Pon `enabled: false` en su YAML y quita la tabla publicada. Desde
  entonces no se publica, ni con «Actualizar datos», y no cuenta en el tablero de gobernanza. El dato
  original se conserva en la capa de origen. Úsalo, por ejemplo, con una copia que permita revertir
  seudónimos. Todavía no hay un botón para hacerlo desde la web.
- **Rotar la clave de seudonimización.** Cambia `PLATAFORMA_SAL_SEUDONIMOS` en `.env`, vuelve a publicar
  los datasets con columnas seudonimizadas y reinicia la API para que lea la clave nueva. Todos los
  códigos cambian: los de descargas anteriores dejan de servir para cruzar con los datos nuevos. Sale
  barato mientras ningún análisis dependa todavía de los códigos.
- **Generar una clave:** `python -c "import secrets; print(secrets.token_urlsafe(32))"`. Va solo en `.env`
  o en los secretos del servidor, nunca en el código ni en un YAML.

## Corrección de noviembre de 2026

La primera versión de este modelo se presentó como si protegiera las cédulas, y no lo hacía. Al revisar
qué veía cada tipo de usuario se encontró:

| Problema | Corrección |
| --- | --- |
| Los perfiles guardaban el mínimo y el máximo de las columnas de cédulas, que son cédulas reales, legibles por la API, por los usuarios de solo lectura y por el servidor MCP | Los perfiles de columnas protegidas solo guardan conteos; los antiguos se limpiaron; los usuarios de solo lectura ya no leen los perfiles y MCP exige un usuario de solo lectura |
| Una copia del dataset publicaba las cédulas en claro junto al número de caso: con un cruce se revertía el 100 % de los seudónimos | La copia se retiró de la publicación y la clave se rotó |
| Columnas con nombres de funcionarios en claro, que la detección automática no reconocía | La detección reconoce nombres de cargos; las columnas se quitaron del dataset |
| En tablas construidas por dbt, el tratamiento declarado no se aplicaba pero contaba como aplicado | Se rechaza y no cuenta como aplicado |
| Sin claves, el servicio quedaba abierto a la red y aceptaba escrituras desde otros sitios | Sin claves queda cerrado, salvo el modo local, que solo atiende a `localhost`; se rechazan las escrituras desde otros sitios |
| La clave de seudonimización viajaba dentro de la sentencia SQL | Viaja como parámetro y no queda en el log |

Lo que se verificó, sin mostrar ningún valor: cero cédulas en el catálogo y en la tabla publicada, cero
coincidencias entre los códigos nuevos y los anteriores, y cero apariciones de la clave en el historial
de Git y en los logs. La prueba `tests/test_fugas.py` falló con el código anterior y pasa
con el actual, así que un cambio futuro que vuelva a abrir una de estas fugas la hará fallar.

## Dónde se ve y se edita

- **Editar dataset → Gobernanza**: roles, finalidad, base legal, clasificación, retención y tratamiento de cada columna.
- **Ficha del dataset → pestaña Gobernanza**: el estado actual, los pendientes, el linaje y el contrato ODCS.
- **Página Gobernanza** (`/gobernanza`): fuentes sin hallazgos automáticos, porcentaje con responsable, con licencia y con
  finalidad, columnas personales sin tratar, fuentes desactualizadas según su frecuencia y calidad MinTIC promedio.
- **API**: `GET /sources/{nombre}/contrato.odcs.yaml`.
- **Terminal**: `plataforma gobernanza` (sale con código 1 si hay datos personales publicados sin tratar; sirve en CI).
- **YAML de la fuente**: bloque `governance` (ver `sources/_plantilla.yml`).

El **linaje** une la capa de origen con la estandarizada y, si el proyecto dbt está compilado
(`docker compose run --rm dbt build` deja `transform/target/manifest.json`), los modelos analíticos que
dependen de cada tabla.

## Marco normativo

- **Ley 1581 de 2012**: protección de datos personales (principios de finalidad, acceso restringido y seguridad).
- **Ley 1712 de 2014**: transparencia y acceso a la información pública; clasificación de la información.
- **Decreto 1389 de 2022**: lineamientos de gobernanza de la infraestructura de datos del Estado
  ([normograma MinTIC](https://normograma.mintic.gov.co/mintic/compilacion/docs/decreto_1389_2022.htm)).
- **Guía de calidad e interoperabilidad de datos abiertos de MinTIC**: base del motor de calidad (ver README).

## Por qué esta solución: evaluación de alternativas

Se compararon siete opciones con cinco criterios y pesos: encaje con el stack PostgreSQL + FastAPI + dbt (25 %),
costo de operación en un equipo con Docker y en un despliegue pequeño (20 %), brechas que cierra (25 %),
alineación con la normativa colombiana (15 %) y facilidad de mantenimiento por estudiantes (15 %). Puntajes de 1 a 5.

| # | Opción | Encaje | Costo | Brechas | Norma | Mant. | Total | Veredicto |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | **Módulo nativo + contratos ODCS** (esta implementación) | 5 | 5 | 5 | 5 | 4 | **4,85** | Elegida: reutiliza el catálogo, la calidad y la bitácora existentes, sin servicios nuevos |
| 2 | PostgreSQL Anonymizer | 4 | 3 | 2 | 4 | 3 | 3,15 | Buen complemento para enmascarar por rol; exige una imagen de PostgreSQL propia y no está en los PostgreSQL gestionados más comunes |
| 3 | OpenMetadata | 4 | 2 | 4 | 2 | 2 | 3,00 | El catálogo abierto más completo, pero pide al menos 6 GiB de RAM y 4 vCPU solo para la instalación local |
| 4 | CKAN + ckanext-dcat | 2 | 3 | 2 | 4 | 3 | 2,65 | Portal de publicación DCAT; no resuelve roles ni datos personales y duplica la web actual |
| 5 | DataHub | 3 | 2 | 4 | 2 | 1 | 2,60 | Usa Kafka por defecto; la versión 1.8.0 documenta pgQueue, que lo reemplaza con PostgreSQL en instalaciones pequeñas, pero sigue siendo un despliegue de varios servicios |
| 6 | OpenLineage + Marquez | 3 | 4 | 1 | 1 | 3 | 2,40 | Activo y liviano, pero solo resuelve el linaje |
| 7 | Apache Atlas / Amundsen | 1 | 1 | 3 | 1 | 1 | 1,50 | Atlas está pensado para ecosistemas Hadoop; Amundsen fue archivado por sus mantenedores el 10 de septiembre de 2026 |

Fuentes: requisitos de OpenMetadata ([mínimos](https://docs.open-metadata.org/latest/deployment/minimum-requirements),
[instalación local](https://docs.open-metadata.org/quick-start/local-docker-deployment)); comparativas OpenMetadata
y DataHub ([decube](https://www.decube.io/post/open-source-data-catalog-comparison),
[datapace](https://datapace.ai/blog/openmetadata-vs-datahub), [fastero](https://fastero.com/blog/datahub-vs-openmetadata-open-source-data-catalogs));
[ODCS](https://github.com/bitol-io/open-data-contract-standard) y [Bitol](https://bitol.io/bitol-announces-odcs-v3-1-0-stronger-smarter-and-stricter/);
[PostgreSQL Anonymizer](https://postgresql-anonymizer.readthedocs.io/en/stable/declare_masking_rules/) y
[Bytebase sobre enmascaramiento en PostgreSQL](https://www.bytebase.com/blog/postgres-dynamic-data-masking/);
[CKAN 2.11](https://ckan.org/blog/the-new-ckan-211-release-is-now-available) y [ckanext-dcat](https://docs.ckan.org/projects/ckanext-dcat);
[OpenLineage con dbt](https://openlineage.io/docs/guides/dbt); DataHub y Kafka ([configuración](https://docs.datahub.com/docs/how/kafka-config), [pgQueue](https://docs.datahub.com/docs/pgqueue-design)). El estado de Amundsen y la actividad de Marquez
se verificaron en sus repositorios de GitHub el 18 de noviembre de 2026.

## Siguientes pasos

- Las tres funciones que exige el acuerdo de datos con cada nodo: no publicar conteos menores que 5,
  suprimir los datos de una persona cuando lo pida y borrar el dato original al vencer su retención.
- Botón para retirar una fuente desde la web.

- Glosario de negocio con términos enlazados a las columnas.
- Aplicar la retención: borrar de la capa de origen lo que supere el plazo declarado.
- Enmascaramiento por rol con PostgreSQL Anonymizer, para que algunos usuarios vean el dato completo.
- Conectar OpenMetadata si la Facultad lo adopta: su conector de PostgreSQL y dbt leería este mismo modelo.
