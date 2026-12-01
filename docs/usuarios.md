# Cuentas, roles y permisos

Guía para quien administra la plataforma y para los docentes que aprueban a sus estudiantes. Rige cuando
`PLATAFORMA_ACCESO=usuarios`, que es el valor por defecto fuera del `docker-compose` local.

## Roles

Hay tres roles y un permiso especial.

| | Usuario final | Usuario final con permiso de docente | Administrador | Superadministrador |
| --- | --- | --- | --- | --- |
| Consultar, filtrar y descargar datasets; leer la bitácora y la gobernanza | sí | sí | sí | sí |
| Cambiar su contraseña, ver y cerrar sus sesiones | sí | sí | sí | sí |
| Crear claves personales para la API (R, Python) | solo con el permiso «API» | sí | sí | sí |
| Aprobar o rechazar solicitudes de **estudiantes** | no | sí | sí | sí |
| Dar o quitar el permiso «API» a estudiantes | no | sí | sí | sí |
| Desactivar, reactivar o generar un enlace de contraseña para un estudiante | no | solo de los que aprobó | sí | sí |
| Cargar, editar y eliminar datos; ver perfiles de columnas; escribir en la bitácora | no | no | sí | sí |
| Aprobar cualquier solicitud; dar o quitar el permiso de docente; cambiar entre usuario y administrador; desactivar cuentas | no | no | sí, salvo sobre superadministradores | sí |
| Crear superadministradores o cambiar el rol de uno | no | no | no | sí |
| Ver la auditoría de cuentas | no | no | sí | sí |

Reglas que protegen el acceso:

- Nadie puede desactivarse ni cambiarse el rol a sí mismo.
- Siempre queda al menos un superadministrador activo: la plataforma rechaza desactivar o bajar de rol al último.
- Un administrador no crea superadministradores ni actúa sobre ellos.
- Registrarse como docente no da el permiso de docente: lo da un administrador después de comprobarlo.
- Al subir a alguien de rol se cierran sus sesiones, para que vuelva a ingresar con el rol nuevo.

Las reglas están en una sola función, `puede` en `src/plataforma/usuarios.py`, y la usan la web, la API y la
terminal. `tests/test_usuarios.py` falla si una ruta nueva no declara quién puede usarla.

## Primer superadministrador

En el servidor (o con Docker en tu equipo):

```bash
plataforma crear-superadmin --correo tu@usantotomas.edu.co --nombre "Tu nombre"
docker compose run --rm cli crear-superadmin --correo tu@usantotomas.edu.co --nombre "Tu nombre"
```

Pide la contraseña sin mostrarla (mínimo 12 caracteres; una frase de varias palabras sirve). Al ingresar por
primera vez, la plataforma pide aceptar los Términos y la Política de Privacidad.

Mientras no haya un superadministrador activo, la página de ingreso lo advierte y el log del servicio también.

## Aprobar solicitudes

1. La persona llena **Solicitar una cuenta** (`/registro`): nombre, correo, vínculo (estudiante, docente u otro),
   curso o grupo (opcional), contraseña y las dos casillas de aceptación. La respuesta es la misma aunque el
   correo ya exista, para no revelar quién tiene cuenta.
2. Su cuenta queda **pendiente** y no puede ingresar.
3. En **Cuentas** (`/usuarios`), pestaña *Pendientes*, se eligen las solicitudes y se aprueban o rechazan. Se
   puede filtrar por curso y marcar «Dar también el permiso de API» al aprobar.
   - Un docente ve solo estudiantes y los aprueba como usuarios finales.
   - Un administrador puede aprobar a alguien directamente como administrador.
4. Las solicitudes rechazadas se borran solas a los 30 días.

Con `PLATAFORMA_DOMINIOS_REGISTRO=usantotomas.edu.co,usta.edu.co` solo se aceptan solicitudes con esos correos.

## Contraseña olvidada

La plataforma no envía correos. En **Cuentas**, el botón «Enlace para nueva contraseña» genera un enlace de un
solo uso que vence en 24 horas. Se muestra una vez: entrégaselo a la persona por un medio privado. Al usarlo se
cierran sus sesiones abiertas.

Para un superadministrador lo genera otro superadministrador, o la terminal:

```bash
plataforma restablecer --correo tu@usantotomas.edu.co --url https://la-plataforma.example
```

## Claves de la API

Cada persona crea las suyas en **Mi cuenta** (`/cuenta`) y las usa en la cabecera `X-API-Key`:

- Se muestran una sola vez; la base guarda solo su huella y un prefijo para reconocerlas.
- Vencen: 120 días por defecto, como máximo un año. Hasta 5 activas por cuenta.
- Tienen los permisos que la cuenta tenga en cada momento: si la cuenta se desactiva, pierde el permiso «API» o
  baja de rol, la clave deja de servir o pierde esos permisos.
- Se revocan desde **Mi cuenta**. Quitar el permiso «API» revoca todas las de esa cuenta.

En R, con la clave guardada en `.Renviron` como `PLATAFORMA_API_KEY`:

```r
library(httr2)
request("https://la-plataforma.example/datasets/estandarizado/mi_dataset") |>
  req_headers(`X-API-Key` = Sys.getenv("PLATAFORMA_API_KEY")) |>
  req_perform() |>
  resp_body_json()
```

## Sesiones

- La cookie `pd_sesion` lleva un código aleatorio de 32 bytes; la base guarda su huella SHA-256.
- La sesión se cierra tras 2 horas sin uso y a las 12 horas en todo caso
  (`PLATAFORMA_SESION_INACTIVIDAD_MIN`, `PLATAFORMA_SESION_HORAS`).
- «Salir», cambiar la contraseña, desactivar la cuenta o cambiarle el rol la cierran en la base, no solo en el
  navegador. En **Mi cuenta** se ven las sesiones abiertas y se pueden cerrar las demás.
- Tras 10 intentos fallidos desde una misma IP, la web y la API bloquean esa IP 15 minutos. Además, una cuenta
  se bloquea 15 minutos tras 10 contraseñas incorrectas. El mensaje de error es siempre el mismo, para no revelar
  si el correo existe o si la cuenta está pendiente.

## Auditoría

**Cuentas → Auditoría** muestra los últimos 300 eventos: ingresos e intentos fallidos, solicitudes,
aprobaciones, rechazos, cambios de rol y de permisos, desactivaciones, enlaces y claves creadas o revocadas, con
quién lo hizo, sobre quién y desde qué IP. No guarda contraseñas, códigos ni claves.

## Comandos

| Comando | Qué hace |
| --- | --- |
| `plataforma crear-superadmin --correo … --nombre …` | Crea un superadministrador activo |
| `plataforma restablecer --correo … [--url …]` | Imprime un enlace de un solo uso para una contraseña nueva |
| `plataforma usuarios [--estado pendiente]` | Lista las cuentas |
| `plataforma desactivar --correo …` | Desactiva una cuenta, salvo el último superadministrador |
| `plataforma titular buscar <texto>` / `suprimir <correo> --si` | Atiende a un titular; la cuenta solo se borra con su correo exacto |

## Dónde se guarda

Esquema `acceso` de PostgreSQL, sin permisos para `PUBLIC`, para los usuarios de `crear-lector` ni para el
servidor MCP:

| Tabla | Qué guarda |
| --- | --- |
| `acceso.usuarios` | Correo, nombre, vínculo, curso, rol, permisos, estado, huella scrypt de la contraseña, intentos y fechas |
| `acceso.sesiones` | Huella del código, cuenta, creación, último uso, vencimiento e IP |
| `acceso.enlaces` | Huella del enlace, cuenta, vencimiento, uso y quién lo creó |
| `acceso.claves_api` | Nombre, prefijo, huella, vencimiento, último uso y revocación |
| `acceso.auditoria` | Quién hizo qué, sobre quién, cuándo y desde qué IP |

La aceptación de los textos legales sigue en `meta.aceptaciones`, con el número de la cuenta («u12») como sujeto.

## Fuera de esta versión

- Ingreso con la cuenta institucional de Microsoft. Se agregará sobre las mismas cuentas cuando TI registre la
  aplicación.
- Permisos por clasificación del dataset (por ejemplo, que un estudiante no vea lo «reservado»).
- Envío de correos para avisar de una aprobación o para restablecer la contraseña.
- Una clave temporal por curso para sesiones de clase.
