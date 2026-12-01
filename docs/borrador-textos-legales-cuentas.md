# Borrador: textos legales para las cuentas personales

**Estado: pendiente de revisión.** Las cuentas personales cambian lo que la plataforma trata y cómo lo guarda, así que
los Términos, la Política de Privacidad y la Política de Cookies deben decirlo. Este borrador propone cada cambio.
Cuando lo apruebes, se aplica a las plantillas, se suben las versiones a la fecha de publicación y se copian las
huellas nuevas (`pytest tests/test_cumplimiento.py` las imprime). Todas las cuentas tendrán que aceptar de nuevo.

**Mientras no se aplique, no publiques esta versión:** los textos vigentes describen las claves compartidas y la
Política de Cookies dice que la cookie de sesión «contiene la clave de acceso que escribiste», lo que ya no es
cierto: ahora lleva un código aleatorio.

Las frases nuevas son una propuesta técnica: describen lo que hace el código. La revisión jurídica sigue pendiente
(`plataforma cumplimiento` la lista como «manual»).

## Términos y Condiciones (versión 2026-11-26 → nueva)

**§1, última frase.**
- Hoy: «"Tú" o "el Usuario" es la persona que accede a la Plataforma con una clave de acceso.»
- Propuesta: «"Tú" o "el Usuario" es la persona que accede a la Plataforma con su cuenta personal.»

**§2, primera viñeta.**
- Hoy: «Los aceptas marcando la casilla correspondiente al ingresar o, en la API, al usarla con una clave que se te
  entregó para ese fin.»
- Propuesta: «Los aceptas marcando la casilla correspondiente al solicitar tu cuenta, o cuando la Plataforma te
  muestre una versión nueva. En la API, usarla con tu clave personal implica que los conoces y aceptas.»

**§3, título y viñetas.** Título: «Acceso, cuentas y roles». Viñetas propuestas:
- Se entra con una **cuenta personal** (correo y contraseña). Se solicita en la Plataforma y queda pendiente hasta
  que un administrador, o tu docente si eres estudiante, la aprueba. Tu cuenta y tu contraseña son personales e
  intransferibles: no las compartas. Respondes por lo que se haga con ellas.
- Hay tres roles. Como **usuario final** puedes consultar, filtrar y descargar los datasets publicados. Como
  **administrador**, además, cargar, editar, actualizar y eliminar fuentes, escribir notas en la bitácora y gestionar
  cuentas. El **superadministrador** también gestiona a otros administradores. Un usuario final puede tener el
  permiso de **docente**, que le deja aprobar a estudiantes y darles el permiso de usar la API.
- Para la API creas **claves personales** en «Mi cuenta». Tienen los permisos de tu cuenta, vencen y puedes
  revocarlas. No las publiques en cuadernos ni repositorios.
- Si crees que tu contraseña o una clave se expuso, cámbiala o revócala de inmediato y avisa por los canales de
  contacto.
- Por seguridad, tras varios intentos fallidos se bloquean los intentos por unos minutos, desde tu dirección y
  sobre tu cuenta.

**§9, primera viñeta.**
- Hoy: «Cuidar tu clave y responder por lo que se haga con ella.»
- Propuesta: «Cuidar tu contraseña y tus claves de la API, y responder por lo que se haga con ellas.»

**§13, primera frase.**
- Hoy: «puede suspender o cancelar una clave»
- Propuesta: «puede desactivar una cuenta o revocar sus claves»

**§15.**
- Hoy: «…asociado a una huella de tu clave de acceso, no a la clave misma. No guardamos tu dirección IP ni tu navegador
  en ese registro.»
- Propuesta: «…asociado al número de tu cuenta, no a tu correo ni a tu contraseña. No guardamos tu dirección IP ni tu
  navegador en ese registro.»

`cambios`: «Cuentas personales con roles y permiso de docente, y claves personales para la API, en lugar de claves
compartidas.»

## Política de Tratamiento de Datos Personales (versión 2026-11-26 → nueva)

**§3, fichas.** Reemplazar «Clave de acceso» y «Huella de tu clave…» por:

| Dato | Para qué | Dónde queda | Cuánto tiempo |
| --- | --- | --- | --- |
| **Cuenta:** nombre, correo, vínculo (estudiante, docente u otro), curso o grupo, rol y permisos. Necesario | Identificarte, aprobar tu cuenta y darte los permisos de tu rol | Base de datos, esquema `acceso`. Lo ven quienes administran cuentas y, si eres estudiante, los docentes | Mientras la cuenta exista; si la solicitud se rechaza, 30 días |
| **Contraseña.** Necesario | Autenticarte | Solo una huella calculada con scrypt; nadie puede leer tu contraseña | Mientras la cuenta exista |
| **Sesiones:** fecha, último uso, vencimiento y dirección IP. Necesario | Mantener tu sesión y mostrarte en «Mi cuenta» dónde está abierta | Base de datos; el código de la sesión solo como huella | Hasta {{ horas }} horas; se borra al vencer o al salir |
| **Claves de la API:** nombre, prefijo, vencimiento y último uso. Opcional | Usar la API desde R o Python | Base de datos; la clave solo como huella | Hasta que vence o la revocas |
| **Auditoría de la cuenta:** qué se hizo (ingreso, aprobación, cambio de rol o de permisos, enlaces, claves), quién, cuándo y desde qué IP. Necesario | Seguridad y trazabilidad | Base de datos; la ven quienes administran | **Plazo por definir** (hoy no se borra sola) |
| **Número de cuenta, versión aceptada y fecha.** Necesario | Probar que aceptaste y autorizaste (Ley 1581, art. 9) | Registro al que solo se agrega. Sin tu correo, tu IP ni tu navegador | {{ años }} años desde tu última aceptación o revocación |

La ficha «Nombre o alias de quien escribe una nota» pasa a: «**Autor de las notas:** el nombre de tu cuenta.»

La ficha «Dirección IP» agrega: «también en las sesiones y en la auditoría de tu cuenta (ver arriba).»

**§5, segunda viñeta.** «junto con la huella de tu clave» → «junto con el número de tu cuenta». Pantallas: «solicitud
de cuenta, nueva versión, nota de la bitácora o publicación de un dataset».

**§6, medidas.** Reemplazar la primera y la tercera viñeta por:
- Acceso solo con cuenta personal aprobada, con roles; el servicio queda cerrado sin cuenta.
- Contraseñas con scrypt; códigos de sesión, enlaces y claves de la API guardados solo como huella.
- Límite de intentos fallidos por dirección IP y por cuenta, y rechazo de escrituras desde otro sitio (CSRF).

**§7, plazos.**
- «Cookies de sesión: hasta {{ L.sesion_dias }} días» → «Sesión: hasta {{ horas }} horas, y se cierra antes tras
  {{ minutos }} minutos sin uso».
- Agregar: «**Cuenta:** mientras exista; las solicitudes rechazadas, 30 días.»
- Agregar: «**Auditoría de la cuenta:** [plazo por definir]».
- «Memoria de intentos de clave» → «Bloqueo por intentos fallidos: hasta 15 minutos».

**§11, consultar y suprimir.**
- Consultar: «…y, si nos das tu clave de acceso…» → «…tu cuenta y el registro de tus aceptaciones».
- Suprimir: agregar «Si lo pides, borramos tu cuenta con sus sesiones y claves; el registro de aceptaciones se
  conserva con el número de la cuenta, sin tu correo.»

**§12.**
- «sin tratar tu clave y tu aceptación» → «sin tu cuenta y tu aceptación».
- «Ingresa con tu clave para ver aquí el botón…» → «Ingresa con tu cuenta para ver aquí el botón…».

`cambios`: «Cuentas personales: nuevos datos (nombre, correo, vínculo, curso, sesiones con IP y auditoría), sesiones
de {{ horas }} horas y claves personales para la API.»

## Política de Cookies (versión 2026-11-26 → nueva; solo informa, no pide aceptar)

**§2, párrafo final.**
- Hoy: «La cookie pd_sesion contiene la clave de acceso que escribiste; por eso es importante que cierres sesión en
  equipos compartidos.»
- Propuesta: «La cookie pd_sesion lleva un código aleatorio que identifica tu sesión; no contiene tu correo ni tu
  contraseña, y la Plataforma guarda solo una huella del código. Aun así, cierra sesión en equipos compartidos:
  quien tenga la cookie mientras la sesión esté abierta puede usarla.»

**§3.** «ingresar con tu clave y mantener la sesión» → «ingresar con tu cuenta y mantener la sesión».

`cambios`: «La cookie de sesión ahora lleva un código aleatorio en lugar de la clave, y dura hasta {{ horas }} horas.»

## Decisiones que necesito antes de aplicarlo

1. **Plazo de conservación de la auditoría.** Propongo 1 año, borrado automático en el arranque como las sesiones.
2. **Quién ve los datos de la cuenta.** El borrador dice que los docentes ven nombre, correo y curso de los
   estudiantes (es lo que hace el código). Confirma que es aceptable.
3. **Fecha de publicación** de las tres versiones.
