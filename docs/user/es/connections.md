# Conexiones

Las conexiones dejan que los agentes usen los servicios que ya usas, como Gmail o GitHub, sin que
nadie pegue una clave en un agente. Pegas la clave una sola vez, se guarda en la bóveda y nadie
puede volver a leerla, ni siquiera tú.

Abre **Conexiones** en el menú principal. Tiene cinco secciones: **Proveedores de IA**,
**Servicios**, **Servidores MCP**, **Apps OAuth** y **Extensiones**.

## Qué puedes hacer aquí

- **Agregar un proveedor de IA** para que los agentes y el asistente puedan responder.
- **Conectar un servicio** con una clave o iniciando sesión.
- **Probar** una conexión o la clave de un proveedor, y **Reemplazar la clave** cuando cambie.
- **Elegir adónde se puede enviar una clave.**
- **Añadir un servidor MCP** para dar sus herramientas a los agentes.
- **Añadir una app OAuth** para que se pueda iniciar sesión en Google o GitHub en una conexión.
- **Ver qué extensiones** tiene la instalación.

## Agregar un proveedor de IA

Un agente responde a través de un proveedor de IA, así que esto suele ser lo primero.

1. Abre **Conexiones → Proveedores de IA** y elige **Agregar un proveedor**.
2. Elige el **Proveedor**: Anthropic, OpenAI, OpenRouter, Google (Gemini), Ollama, Cualquier servidor
   compatible con OpenAI o AWS Bedrock.
3. Ponle un **Nombre** que tu equipo reconozca. Para Ollama o un servidor compatible con OpenAI,
   completa la **Dirección**.
4. Pega la **Clave de API** y elige **Agregar proveedor**. La clave se prueba al instante y se
   listan los modelos que ofrece.

La columna **Clave** muestra **La clave funciona**, **Clave rechazada**, **Sin probar** o **No
necesita clave**. Desde las acciones de un proveedor puedes **Probar la clave**, **Reemplazar la
clave**, **Editar** o **Eliminar**.

## Conectar un servicio

1. Abre **Conexiones → Servicios** y elige **Añadir una conexión**.
2. Elige el **Servicio**, por ejemplo GitHub (token), API web (clave de API), Gmail, Google Calendar,
   GitHub (inicio de sesión), Correo (IMAP y SMTP), SerpApi (búsqueda en Google) o yt2txt
   (transcripciones de YouTube).
3. Luego, según el servicio:
   - **Con una clave:** pégala (no se vuelve a mostrar) y elige **Guardar y seguir**, y después
     **Probar**. Una prueba hace una llamada pequeña al servicio.
   - **Iniciando sesión:** elige **Iniciar sesión**. Se abre una ventana nueva para iniciar sesión en
     el servicio, y la pantalla se actualiza sola cuando terminas. Si tu navegador bloquea la
     ventana, usa **Abrir la ventana de inicio de sesión**.
4. Cuando funciona, la pantalla dice que está conectada. Elige **Listo**.

El **Estado** de una conexión es **Funciona**, **Necesita atención** o **Sin probar**. Si necesita
atención, ábrela y elige **Volver a conectar** o **Reemplazar la clave**.

### Correo

**Correo (IMAP y SMTP)** necesita los servidores de correo de tu proveedor, un usuario y una
contraseña. El correo se envía por el puerto 465.

Algunos servicios solo envían, como SendGrid. Para esos, activa **Solo enviar correo** y no hace falta
el servidor IMAP. Si el usuario no es una dirección de correo, completa **Enviar desde** con una
dirección que el servicio te deje usar. Para SendGrid es:

- **Servidor SMTP:** `smtp.sendgrid.net`
- **Enviar desde:** el remitente que verificaste en SendGrid
- **Usuario:** `apikey`
- **Contraseña:** tu clave de API de SendGrid

Una cuenta de correo no se puede probar aquí. El primer mensaje que envía muestra si funciona.

### Búsqueda en Google y videos de YouTube

Los dos necesitan solo tu propia clave. El formulario tiene un enlace a la página donde la obtienes.

- **SerpApi (búsqueda en Google)** deja que un agente busque en la web y en las noticias. Dale al
  agente la herramienta `serpapi.search`. Cada búsqueda cuenta en tu plan de SerpApi.
- **yt2txt (transcripciones de YouTube)** deja que un agente lea lo que se dice en un video de YouTube.
  Dale al agente `yt2txt.transcribe`, y `yt2txt.get_transcript` para videos largos. yt2txt cobra a tu
  cuenta por un video nuevo; uno que transcribiste hace poco se usa otra vez.

## Elegir adónde se puede enviar una clave

Abre una conexión. **Adónde se puede enviar su clave** lista las únicas direcciones a las que se
envía esa clave. Añade o quita direcciones y elige **Guardar las direcciones**. Solo quien creó la
conexión o un administrador puede cambiarlas.

**Cómo se usa la clave** dice si la clave **Se añade al salir; nunca entra en la caja** (lo habitual)
o **Se entrega a la caja**.

**Entra en la caja** es para el caso raro en que nada más funciona: la contraseña se pone dentro de
la caja donde corre el agente, así que su código puede leerla hasta que termine la ejecución. Déjalo
apagado salvo que no tengas otra opción.

## Añadir un servidor MCP

1. Abre **Conexiones → Servidores MCP** y elige **Añadir un servidor MCP**.
2. Ponle un **Nombre** y una **Dirección** (https).
3. Si quieres, elige una **Clave de una conexión**. Su clave solo se envía si esta dirección es una
   de las permitidas de la conexión.
4. En **Herramientas que solo leen**, escribe las herramientas (una por línea) que solo leen. Todas
   las demás piden la aprobación de una persona antes de ejecutarse.
5. Elige **Añadir e importar**.

Las herramientas se importan una vez y quedan fijadas. **Actualizar** añade versiones nuevas y nunca
cambia una fijada.

## Añadir una app OAuth

Iniciar sesión en Google o GitHub pasa por la app propia de tu espacio de trabajo. Añade una antes de
conectar una cuenta de Gmail, Google Calendar o GitHub.

1. Primero crea la app en la consola del proveedor.
2. Abre **Conexiones → Apps OAuth**, elige **Añadir una app OAuth**, elige el **Proveedor**, pega el
   **Id de cliente** y el **Secreto de cliente**, y elige **Guardar la app**.

Sin una, nadie en el espacio de trabajo puede iniciar sesión en Google o GitHub para una conexión.

## Extensiones

Las extensiones añaden herramientas a la plataforma. Las instala el operador de la instalación; aquí
ves lo que está instalado, su versión y quién la firmó. Las herramientas integradas siempre están
disponibles.

## Límites

- Una clave es solo de escritura. Para cambiarla, reemplázala; nunca puedes volver a leerla.
- Una conexión que solo envía no puede leer correo. Un paso que lee correo con ella falla.
- El tipo de un proveedor no se puede cambiar. Agrega otro en su lugar.
- Al quitar una conexión o un proveedor se destruye su clave guardada, y los agentes y flujos de
  trabajo que la usan dejan de funcionar.
- Iniciar sesión en Google y GitHub necesita la app OAuth propia de tu espacio de trabajo.
- Una conexión que entra en la caja no puede correr en un ejecutor remoto.
- Instalar extensiones le toca al operador de la instalación, no al espacio de trabajo.

## Relacionado

- [Agentes](agents.md): dale a un agente herramientas que usen estas conexiones.
- [El asistente](assistant.md): puede pedirte que configures una conexión mientras construye.
