# Plantillas

Una plantilla es un agente o un flujo de trabajo listo, con espacios por llenar. Completas un formulario corto y
recibes tu propia copia para revisar, probar y cambiar. No se construye nada desde cero.

Elige **Plantillas** en la navegación principal.

## Qué puedes hacer aquí

- **Elegir una plantilla** con **Usar**. Debes poder editar agentes y flujos de trabajo.
- **Completar el formulario.** Si un valor no sirve, se explica debajo de su campo.
- **Revisar lo que creó.** Recibes un agente, y a menudo un flujo de trabajo que lo usa, como
  borradores. Nada se ejecuta hasta que los publiques. Publica primero el agente.

Todas las plantillas necesitan un modelo predeterminado en **Configuración**.

## Boletín

Una vez al día lee tus fuentes RSS, deja las noticias del último día, las agrupa por tema y envía un
boletín por correo.

Antes de empezar necesitas una cuenta de correo en **Conexiones**: Gmail, una cuenta con IMAP y SMTP,
o un servicio que solo envía, como SendGrid. Mira [Conexiones](connections.md#correo).

1. Elige **Usar** y completa las fuentes, los temas, la hora del día, quién lo recibe y la cuenta de
   correo. Luego elige **Crear**.
2. Abre el agente y publícalo.
3. Abre el flujo de trabajo y elige **Ejecución de prueba**. Lee las fuentes y escribe un boletín.
4. En **Ejecuciones**, **Acciones pendientes**, abre la pregunta. Muestra el boletín completo. Elige
   **Aprobar** y se envía.
5. Vuelve al flujo de trabajo y publícalo. Desde entonces se ejecuta solo todos los días.

Cada boletín espera tu aprobación. El que nadie responde en 23 horas no se envía. Activa **Enviar sin
preguntarme** si prefieres que salga solo, y ten en cuenta que el texto viene de sitios externos.

## Sitio web a CSV

Lee las páginas que indiques y guarda lo que muestran en una tabla.

1. Completa las páginas y las columnas que quieres, como producto, precio y disponible.
2. Abre el agente y publícalo.
3. Abre el flujo de trabajo y elige **Ejecución de prueba**. Abre la ejecución y, en **Archivos**,
   elige **Descargar**.
4. Publica el flujo de trabajo. Desde entonces **Ejecutar ahora** lee las páginas otra vez y crea un
   archivo nuevo.

Lee solo las páginas que indiques, no las que ellas enlazan. Una fila repetida se guarda una vez. La
última columna dice de qué página viene cada fila, y una página que no se pudo leer recibe una fila que
lo dice.

## Investigación de clientes

Lee el sitio de cada empresa, puntúa si encaja con lo que vendes y redacta un primer correo. Recibes una
tabla con las que mejor encajan primero. No envía nada.

Completa los sitios de las empresas, qué vendes en una frase y qué hace a un buen cliente. Luego sigue
los mismos pasos que en Sitio web a CSV. El puntaje sale de lo que dice el sitio y puede cambiar unos
puntos de una ejecución a otra: úsalo para decidir sobre quién leer primero. Revisa cada correo antes de
enviarlo.

## Revisión SEO

Lee hasta cinco de tus páginas y escribe un informe: qué perjudica a cada una en los buscadores y el
texto que conviene usar.

1. Completa las páginas. Luego abre el agente y publícalo.
2. En **Chat**, abre una **Nueva conversación** y escribe "Empieza".
3. Elige **Abrir la ejecución**. El informe está en **Archivos**. También puedes preguntar sobre él en
   el mismo chat.

Lee el código de la página. No ve tu posición en los resultados, cuántas personas buscan una palabra ni
la velocidad de la página.

## Respuestas de mis documentos

Responde preguntas con los archivos que le des y dice cuál usó. Si la respuesta no está ahí, lo dice.

1. Escribe de qué tratan los documentos. Luego abre el agente.
2. Elige **Editar**, agrega tus archivos en **Conocimiento** y espera a que estén listos.
3. Publica el agente. En **Chat**, abre una **Nueva conversación** y pregunta algo.

Mira [Conocimiento](knowledge.md) para saber qué tipos de archivo acepta.

## Límites

- Sitio web a CSV e Investigación de clientes aceptan hasta 20 páginas, y Revisión SEO hasta 5.
- Una página que muestra su texto solo después de ejecutar código en el navegador puede llegar vacía.
  También un sitio que bloquea a los lectores automáticos.

- Un boletín acepta hasta 10 fuentes, 10 temas y 50 direcciones. Todos en la lista pueden ver las
  demás direcciones.
- Un día sin noticias nuevas no envía correo.
- Una fuente que no se puede leer se deja fuera y el boletín lo dice. Si no se puede leer ninguna, la
  ejecución falla.
- Lo que creas con una plantilla es tuyo. Un cambio posterior en la plantilla no lo cambia.
- Todavía no puedes publicar tus propias plantillas ni instalar una en un espacio de trabajo en el
  que publicas.

## Relacionado

- [Agentes](agents.md) y [Conexiones](connections.md): lo que usa el flujo de trabajo de una
  plantilla.
- [Ejecuciones](runs.md): qué pasó cada día y qué espera tu aprobación.
