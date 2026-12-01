# Cumplimiento legal y protección de datos personales

Describe la capa legal de la plataforma: qué textos rigen el servicio, cómo se acepta y se prueba la
aceptación, qué almacena el navegador, qué datos personales se piden y cómo se verifica que el código
haga lo que los textos dicen. Es el complemento de [gobernanza.md](gobernanza.md), que trata los datos
personales **dentro de los datasets**; aquí se tratan los de **las personas que usan la plataforma**.

> **Estado.** Los textos son una base técnica, no un dictamen jurídico. Antes de publicarlos en
> producción deben pasar por la Oficina Jurídica o el oficial de protección de datos de la Universidad
> (ver «Pendientes»). `plataforma cumplimiento` lo recuerda en cada ejecución.

## Qué se agregó

| Pieza | Dónde |
| --- | --- |
| Términos y Condiciones | `/terminos` · `web/templates/legal_terminos.html` |
| Política de Tratamiento de Datos Personales y Privacidad | `/privacidad` · `legal_privacidad.html` |
| Política de Cookies y Almacenamiento Local | `/cookies` · `legal_cookies.html` (se dibuja desde el inventario del código) |
| Dos casillas independientes (Términos / autorización de datos) | `_legal.html`, en ingreso, nueva aceptación, notas de la bitácora y publicación con correo |
| Compuerta de aceptación y nueva aceptación al cambiar una versión | `rutas.sesion`, `/aceptar` |
| Registro y trazabilidad de las aceptaciones | `meta.aceptaciones` y `meta.documentos_legales` (`storage/ddl.sql`) |
| Revocación | `POST /privacidad/revocar` (botón en la Política, con sesión) |
| Derechos del titular (consultar, corregir, suprimir) | `plataforma titular buscar` y `plataforma titular suprimir` |
| Verificación del cumplimiento | `plataforma cumplimiento` y `tests/test_cumplimiento.py` |

La lógica está en `src/plataforma/cumplimiento.py` (documentos, inventarios, verificación),
`web/consentimiento.py` (casillas y cookies) y `web/legal.py` (páginas, aceptar y revocar).

## Matriz normativa

| Norma | Qué exige | Cómo se cumple | Cómo se verifica |
| --- | --- | --- | --- |
| Ley 1581 de 2012, art. 4 | Principios: finalidad, libertad, transparencia, seguridad, confidencialidad | Política §2–§7; cada dato con su finalidad y plazo; solo se pide lo necesario | Inventario de formularios y campos (`FORMULARIOS`) |
| Ley 1581, art. 9 | Autorización previa, expresa e informada | Casilla propia, nunca marcada, separada de los Términos; el servidor la exige | `test_el_ingreso_exige_las_dos_casillas`, `test_la_bitacora_exige_las_dos_casillas…` |
| Ley 1581, art. 12 | Informar al titular finalidad, derechos y responsable al recolectar | Aviso corto junto a cada casilla (`_legal.html`) y Política completa | `verificar`: el formulario debe llevar la macro de casillas |
| Ley 1581, art. 8 | Derechos del titular | Política §10–§12; botón de revocación; `plataforma titular` | `test_atender_a_un_titular…`, `test_revocar_cierra_la_sesion…` |
| Ley 1581, arts. 14 y 15 | Consultas (10 días hábiles, +5) y reclamos (15 días hábiles, +8) | Política §13 con requisitos y plazos | Texto verificado en `test_la_politica_dice_lo_que_el_codigo_hace` |
| Ley 1581, art. 17 | Deberes del responsable: conservar la prueba de la autorización, informar, proteger | `meta.aceptaciones` solo admite inserciones; medidas en la Política §6 | `test_el_registro_de_aceptaciones_solo_admite_inserciones` |
| Decreto 1074 de 2015, cap. 25 (compila el 1377 de 2013) | Contenido mínimo de la política: responsable y datos de contacto, finalidades, derechos, área y procedimiento de reclamos, vigencia | Política §1, §4, §10–§14; datos del responsable por configuración | `verificar` marca error si faltan los datos del responsable |
| Ley 1581, art. 26 y cap. 25 | Transferencia y transmisión internacional | Política §8 declara los proveedores fuera de Colombia | Punto **manual** `transmision` |
| Ley 1581, art. 25; Decreto 090 de 2018 | Registro Nacional de Bases de Datos si la entidad supera 100.000 UVT de activos | Fuera del alcance del software | Punto **manual** `rnbd` |
| Ley 527 de 1999 | Validez y valor probatorio de los mensajes de datos | Aceptación electrónica con versión, huella del texto y copia del texto | `test_se_guarda_una_copia_del_texto_aceptado` |
| Ley 1273 de 2009 | Delitos informáticos | Términos §4 lo prohíbe expresamente | — |
| Cookies | Colombia no tiene una norma específica; la SIC aplica la Ley 1581: si una cookie recoge datos personales, exige autorización | Inventario, análisis por categoría, sin banner (ver abajo) | `verificar` y `test_las_cookies_que_se_envian_estan_declaradas` |

La Ley 1581 sigue vigente. En el Congreso hay proyectos para reformarla (radicados en 2025 y 2026); si
se aprueba alguno, hay que revisar los textos y subir su versión.

## Decisiones de diseño

### Cookies y almacenamiento local: no hay banner

La plataforma usa dos elementos, ambos propios (ningún tercero):

| Nombre | Categoría | Consentimiento |
| --- | --- | --- |
| `pd_sesion` (cookie) | Estrictamente necesaria: mantiene la sesión con un código aleatorio; la base guarda solo su huella | No |
| `tema` (localStorage) | Preferencia que la persona crea al pulsar el botón; sin datos personales; no sale del navegador | No |

Las cookies `pd_clave` y `pd_acepto` del modo anterior de claves compartidas ya no se crean; «Salir» las borra
si un navegador todavía las tiene.

No hay analítica, publicidad ni seguimiento, ni propios ni de terceros, así que **no se muestra un aviso
de cookies**: pedir un consentimiento que no corresponde es ruido y entrena a aceptar sin leer. Lo que sí
hay es una guarda: `Almacenamiento.requiere_consentimiento` marca como error de `verificar` cualquier
cookie analítica, publicitaria, de seguimiento o con datos personales que no sea necesaria, y la
verificación falla si encuentra `document.cookie`, `sessionStorage`, `indexedDB`, rastreadores conocidos
o un `localStorage.setItem` no declarado, o un `set_cookie` fuera de `web/consentimiento.py`. Quien
agregue una cookie de esas tiene que implementar el banner (aceptar, rechazar y configurar, sin activar
nada antes del consentimiento) antes de que la verificación pase.

### Qué formularios llevan las casillas

Todo formulario con método `POST` está clasificado en `cumplimiento.FORMULARIOS`; uno nuevo sin clasificar
hace fallar la verificación, y un campo con nombre de dato personal (`telefono`, `cedula`, `nombre`,
`correo`…) sin declarar también.

| Formulario | Datos personales | Casillas |
| --- | --- | --- |
| Solicitar una cuenta | Nombre, correo, vínculo, curso y contraseña | Sí, siempre |
| Ingreso | Correo y contraseña | **No**: la autorización se dio al solicitar la cuenta y se pide de nuevo en /aceptar si cambia una versión |
| Contraseña nueva (enlace) y cambio de contraseña | La contraseña | **No**: cuenta que ya aceptó; no recoge datos nuevos |
| Nueva aceptación (cambió una versión) | — | Sí, siempre |
| Nota de la bitácora (nueva y edición) | El autor es el nombre de la cuenta | Sí, siempre |
| Claves de la API, sesiones, gestión de cuentas | No | No |
| Publicar un dataset | Correo de contacto (opcional) | Sí, pero solo obligatorias si se escribe el correo |
| Editar → Gobernanza | Responsable y custodio | **No**, con justificación (ver abajo) |
| Cargar, reemplazar o agregar datos, filas a mano | Los datos pueden traer información de **terceros** | No: aviso sobre datos de terceros |
| Actualizar, eliminar, columnas, traer más de la API, revocar | No | No |

- **Gobernanza.** El responsable y el custodio son cargos o dependencias, no datos de quien escribe, y
  una casilla de quien teclea no autoriza el dato de otra persona. En su lugar el formulario pide
  registrar la dependencia o el cargo, y la Política lo recomienda. Si la Universidad decide que debe
  llevar casillas, basta cambiar `casillas=True` en `FORMULARIOS` y usar la macro en la plantilla.
- **Cargas de datos.** Las personas cuyos datos están en un archivo no usan la plataforma: no pueden
  marcar una casilla. La responsabilidad es de quien carga (Términos §5) y la plataforma ayuda con la
  gobernanza (finalidad, base legal, tratamiento por columna) y con un aviso en cada pantalla de carga.
- **Modo local** (`abierto_local`, sin ingreso): no hay compuerta al entrar, pero las casillas de los
  formularios se exigen igual y la aceptación queda registrada con el sujeto `local`.

### Prueba de la autorización

- **Qué se guarda:** sujeto (el número de la cuenta, «u12»; «local» en modo local), documento, versión,
  acción (`aceptar` o `revocar`), pantalla (`registro`, `actualizacion`, `bitacora.nota`, `bitacora.edicion`,
  `publicar.correo`, `revocacion`) y fecha. **No** se guarda el correo, la contraseña, la IP ni el navegador:
  es lo mínimo que prueba la aceptación. Si la cuenta se borra, el registro queda con su número.
- **Copia del texto:** `meta.documentos_legales` guarda el texto y su huella la primera vez que se acepta
  cada versión; así se puede reconstruir lo que vio quien aceptó aunque el código cambie.
- **Solo se agrega:** un disparador rechaza `UPDATE`, `DELETE` y `TRUNCATE`. Para depurar registros
  vencidos, un administrador de la base debe desactivarlo a propósito (`ALTER TABLE meta.aceptaciones
  DISABLE TRIGGER USER`), borrar y volver a activarlo.
- **Aceptación vigente:** se lee de la base en cada petición con sesión (`cumplimiento.acepto_en_base`).
  Cuando cambia una versión, la cuenta pasa por /aceptar antes de seguir, en cualquier navegador.
- **Versionado:** cada texto lleva `version` y `sha256` en `cumplimiento.DOCUMENTOS`. Si se edita la
  plantilla sin actualizar la huella, `test_el_texto_legal_coincide_con_su_version` falla e imprime la
  huella nueva; así no se publica un cambio sin subir la versión.
- **Plazo de conservación: 5 años** desde la última aceptación o revocación (`PRUEBAS_ANIOS`). Es un
  **supuesto** a confirmar con Jurídica: la Ley 1581 no fija un plazo; el que se eligió cubre la
  caducidad de la facultad sancionatoria (3 años, CPACA art. 52) con margen. Si cambia, cámbialo en
  `PRUEBAS_ANIOS`: los textos lo toman de ahí.

### Roles

- **Datos de quienes usan la plataforma** (cuenta, sesiones, auditoría, aceptaciones, autor de notas,
  contactos): responsable
  la Universidad (configurable con `PLATAFORMA_LEGAL_*`).
- **Datos personales dentro de los datasets:** responsable quien los carga o la entidad que representa;
  la plataforma presta la infraestructura (Términos §5, Política §9).
- **Encargados:** proveedor de alojamiento y base de datos, y Amazon S3 si se configura.

## Límites conocidos

- **Los textos legales todavía describen las claves compartidas.** Los Términos, la Política de Privacidad y
  la de Cookies hablan de «clave de acceso», de 30 días de sesión y de que no se guarda la IP. Con las cuentas
  personales hay que actualizarlos (nuevos datos: nombre, correo, vínculo, curso, IP de las sesiones y
  auditoría) y subir su versión, lo que pedirá aceptar de nuevo. El borrador espera revisión.
- **La API no tiene casillas.** Quien la usa con su clave personal acepta por conducta (Términos §2–§3); la
  clave solo se crea desde una cuenta que ya aceptó los textos.
- **`/docs` (Swagger) carga archivos de `cdn.jsdelivr.net` y `fastapi.tiangolo.com`.** La IP de quien lo abre
  llega a esos proveedores. Está declarado en la Política y en `verificar` como aviso. Para eliminarlo,
  servir Swagger UI desde `/static` (`swagger_js_url` y `swagger_css_url` de FastAPI).
- **La retención no se aplica sola.** El plazo declarado por dataset y los 5 años de las aceptaciones los
  ejecuta una persona (Política §7 lo dice).
- **El texto libre de las notas** puede contener datos personales de terceros; solo se avisa. `plataforma
  titular buscar` los reporta pero no los edita.
- **Los registros de acceso** (IP y direcciones visitadas, incluidos los filtros del explorador) los
  guarda el proveedor de alojamiento y no se controlan desde la plataforma.
- **La IP de cada sesión y de la auditoría** se guarda para seguridad. Hoy no se borra sola: las sesiones
  vencidas se eliminan, la auditoría se conserva.

## Pendientes que decide la Universidad

`plataforma cumplimiento` los lista como «manual»:

1. **Revisión jurídica** de los tres textos y del plazo de conservación de las aceptaciones.
2. **Datos del responsable.** Definir `PLATAFORMA_LEGAL_RESPONSABLE`, `PLATAFORMA_LEGAL_NIT`,
   `PLATAFORMA_LEGAL_DIRECCION`, `PLATAFORMA_LEGAL_CORREO` y `PLATAFORMA_LEGAL_TELEFONO`. Hasta entonces los
   textos dicen «[por definir]» y la verificación falla.
3. **RNBD.** Verificar si debe inscribirse esta base de datos (activos totales superiores a 100.000 UVT).
4. **Transmisión internacional.** Documentar el contrato con el proveedor de alojamiento y con AWS, o
   confirmar que la autorización de la Política (§8) lo cubre.
5. **Licencia del software.** Los Términos remiten a la licencia del repositorio y el README la deja
   pendiente. El pie de página decía «Software libre»; se quitó mientras no haya licencia.
6. **Procedimiento interno** de consultas y reclamos: quién responde, registro de solicitudes y los plazos
   de 10 y 15 días hábiles.

## Operación

**Configurar el responsable** (en `.env` o en las variables del servicio):

```bash
PLATAFORMA_LEGAL_RESPONSABLE="Universidad Santo Tomás"
PLATAFORMA_LEGAL_AREA="Facultad de Estadística"
PLATAFORMA_LEGAL_NIT=...
PLATAFORMA_LEGAL_DIRECCION=...
PLATAFORMA_LEGAL_CORREO=...
PLATAFORMA_LEGAL_TELEFONO=...
```

**Verificar** (sale con código 1 si hay errores; sirve en CI):

```bash
plataforma cumplimiento
```

**Cambiar un texto legal.** Edita la plantilla; sube `version` en `cumplimiento.DOCUMENTOS` (fecha de
publicación) y describe en `cambios` qué cambió; ejecuta `pytest tests/test_cumplimiento.py`, que imprime
la huella nueva para copiarla en `sha256`. Al desplegar, todas las sesiones piden aceptar de nuevo y ven
qué cambió.

**Atender a un titular** (consulta, corrección o supresión):

```bash
plataforma titular buscar "Ana Pérez"                 # dónde figura: cuenta, notas, contactos y aceptaciones
plataforma titular suprimir "Ana Pérez"               # muestra qué cambiaría
plataforma titular suprimir "Ana Pérez" --si          # lo aplica
plataforma titular suprimir ana.perez@usta.edu.co --si   # con el correo exacto, borra también su cuenta
```

Suprimir cambia el autor de las notas a «Autor retirado» y quita de las fuentes el responsable, el
custodio o el correo que coincida (reescribe el YAML y el catálogo). Si el texto es exactamente el correo
de una cuenta, borra la cuenta con sus sesiones y claves (nunca la del último superadministrador). Exige al
menos 4 caracteres para no alcanzar a otras personas. No toca el registro de aceptaciones, que se conserva como prueba. Si el
nombre aparece escrito dentro del texto de una nota, lo avisa y se edita a mano desde la bitácora.

**Consultar la prueba de una aceptación:**

```sql
SELECT sujeto, documento, version, accion, contexto, registrada_en
FROM meta.aceptaciones ORDER BY id DESC LIMIT 20;
```

## Fuentes consultadas

- Ley 1581 de 2012 y Decreto 1074 de 2015 (cap. 25, que compila el Decreto 1377 de 2013).
- Superintendencia de Industria y Comercio sobre cookies como tratamiento de datos personales
  ([Asuntos Legales](https://www.asuntoslegales.com.co/consumidor/conozca-los-aspectos-legales-que-debe-tener-en-cuenta-al-usar-cookies-en-sitios-web-3375211)).
- RNBD: Decreto 090 de 2018 y Circular Única de la SIC
  ([Deloitte, 2025](https://www2.deloitte.com/content/dam/Deloitte/co/Documents/legal/Registro-Nacional-de-Bases-de-Datos-2025.pdf)).
- Reforma en trámite a la Ley 1581 ([MinCIT, 2025](https://www.mincit.gov.co/prensa/noticias/general/actualizar-normas-proteccion-datos-personales)).

La numeración exacta de los artículos del Decreto 1074 de 2015 no se pudo confirmar al redactar y por eso
los textos citan solo su capítulo 25.
