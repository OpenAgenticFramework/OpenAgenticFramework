# Tu espacio de trabajo

Un espacio de trabajo reúne todo lo que construye tu equipo: agentes, conexiones, ejecuciones y
configuración. Lo que haces en un espacio de trabajo no se ve desde otro. Úsalo para mantener juntos
el trabajo, las claves y los costos de un equipo, y separados de los de los demás.

## Qué puedes hacer aquí

- **Cambiar de espacio de trabajo.** Si perteneces a más de uno, elígelo en **Espacio de trabajo**,
  en la barra superior.
- **Ver qué es este espacio de trabajo.** **Configuración** abre **Configuración del espacio de
  trabajo**, con **Nombre**, **ID del espacio de trabajo**, **Estado** y **Tipo**.
- **Elegir cuánto tiempo se guardan las ejecuciones.** **Configuración → Configuración de
  ejecuciones → Guardar ejecuciones terminadas durante (días)**.
- **Recibir avisos de gasto.** **Configuración → Uso** muestra el uso por proveedor, agente y día, y
  permite a un administrador fijar **Límites de gasto suaves** por día o por mes.
- **Configurar alertas y notificaciones.** **Configuración → Alertas** y **Configuración →
  Notificaciones**, para administradores.
- **Cambiar el idioma y el tema.** **Idioma** (English o Español) y **Tema** están en la barra
  superior. Lo que elijas se aplica solo a ti.
- **Eliminar el espacio de trabajo.** Una persona propietaria puede elegir **Eliminar el espacio de
  trabajo** en **Eliminar este espacio de trabajo** y escribir su nombre para confirmar.

## Crear un espacio de trabajo

Abre **Espacio de trabajo** en la barra superior y elige **Crear espacio de trabajo…**. Ponle un
nombre. Quedas como propietario y pasas a él. Tus otros espacios de trabajo no cambian. Un espacio
nuevo puede mostrar **(en preparación)** por un momento.

Si no ves **Crear espacio de trabajo…**, quien administra el servidor se reservó esa opción
(**Servidor → Registro → Quién puede crear espacios de trabajo**: **Cualquier persona con sesión
iniciada** o **Solo el operador del servidor**).

## Invitar personas

Los administradores y propietarios comparten un espacio de trabajo invitando personas:
**Administración → Personas** y su formulario de invitación, o **Invitar personas** en
**Configuración del espacio de trabajo**. Escribe su correo y elige un rol. Si el servidor envía correo, reciben un enlace. Si no,
ves el enlace y un código de un solo uso: pásaselos tú.

## Unirte a un espacio de trabajo al que te invitaron

- **Eres nuevo.** Abre el enlace de la invitación y crea tu cuenta ahí. Te unes al espacio de
  trabajo que te invitó. No se crea otro espacio vacío para ti.
- **Ya tienes cuenta.** Inicia sesión, abre el enlace de la invitación y elige **Unirme al espacio
  de trabajo**. Se agrega a **Espacio de trabajo** en la barra superior, junto a los que ya tienes.

## Tu contraseña

- **Cámbiala.** En el menú de cuenta, arriba a la derecha, elige **Tu cuenta** y luego
  **Cambiar contraseña**.
  Escribe tu contraseña actual y la nueva dos veces (al menos 12 caracteres). Si usas verificación en
  dos pasos, agrega el código de tu app. Sigues con la sesión abierta aquí; en los demás dispositivos
  se cierra.
- **¿La olvidaste?** Usa **¿Olvidaste tu contraseña?** en la pantalla de inicio de sesión. Si este
  servidor no puede enviar correos, pide a un administrador de tu espacio de trabajo que la
  restablezca.

## Restablecer la contraseña de un miembro

Los administradores y propietarios pueden restablecer la contraseña de un miembro con un rol menor:
**Personas → Miembros → Restablecer contraseña**. Si el servidor envía correos, el miembro recibe un
enlace. Si no puede, ves el enlace una sola vez: pásaselo tú. Funciona una vez, durante 24 horas, y
abre una pantalla donde elige una contraseña nueva. Su contraseña anterior sigue funcionando hasta
entonces.

El restablecimiento se rechaza para un miembro que usa verificación en dos pasos, que también
pertenece a otro espacio de trabajo o que administra el servidor. Conserva su verificación en dos
pasos en cualquier caso.

## Estados que puedes ver

- **(en preparación)** junto al nombre: el espacio de trabajo aún se está preparando. Puedes mirar;
  los cambios se habilitan cuando esté listo.
- **Suspendido**: todavía puedes iniciar sesión, leer y exportar. No se puede cambiar ni ejecutar
  nada hasta que vuelva a estar activo.
- **Eliminado**: todo se detuvo. Una persona propietaria puede deshacer la eliminación hasta la fecha
  que se muestra.

## Límites

- Todavía no puedes cambiar el nombre de un espacio de trabajo desde la pantalla.
- Una invitación sirve una vez, para el correo al que se envió. Pide otra si venció.
- Las ejecuciones terminadas se guardan de **1 a 365 días** (30 por defecto). Después, se eliminan la
  ejecución y sus archivos, salvo los archivos fijados. Si acortas el plazo, se eliminan las
  ejecuciones más antiguas y no se pueden recuperar.
- Un límite de gasto suave solo **avisa**. Nunca detiene una ejecución. Los montos son estimados, en
  dólares estadounidenses, por día o mes UTC. Para que un agente no gaste de más, fíjale sus propios
  límites (consulta [Agentes](agents.md#límites)).
- Al eliminar un espacio de trabajo, las claves de las conexiones y los archivos guardados se
  destruyen **de inmediato**, aunque después se deshaga la eliminación.

## Relacionado

- [Conexiones](connections.md): los proveedores de IA y los servicios que puede usar este espacio de
  trabajo.
- [El asistente](assistant.md): dónde está y qué necesita.
