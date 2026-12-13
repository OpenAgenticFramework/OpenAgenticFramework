# Plantillas

Una plantilla es un agente o un flujo de trabajo listo, con espacios por llenar. Completas un formulario corto y
recibes tu propia copia para revisar, probar y cambiar. No se construye nada desde cero.

Elige **Plantillas** en la navegación principal.

## Qué puedes hacer aquí

- **Elegir una plantilla** con **Usar**. Debes poder editar agentes y flujos de trabajo.
- **Completar el formulario.** Si un valor no sirve, se explica debajo de su campo.
- **Revisar lo que creó.** Recibes un flujo de trabajo, a menudo con un agente que usa, como
  borradores. Nada se ejecuta hasta que los publiques.
- **Publicar el agente ahí mismo.** Un flujo de trabajo funciona solo cuando su agente está publicado.
  Elige **Publicar el agente y abrir el flujo de trabajo** y luego pruébalo.

Si ya tienes el mismo agente, creado con la misma plantilla y los mismos valores, se usa de nuevo en vez
de crear otro. La página lo dice, y también si está publicado. Un agente creado para otras direcciones
web no es el mismo, porque un agente solo puede abrir los sitios para los que se creó.

Todas las plantillas necesitan un modelo predeterminado en **Configuración**.

## Boletín

Una vez al día lee tus fuentes RSS, deja las noticias nuevas, las agrupa por tema y envía un boletín por
correo. El primer boletín trae tus cinco noticias más recientes, aunque sean antiguas. Después, cada
boletín trae solo lo nuevo desde el último que se envió.

Antes de empezar necesitas una cuenta de correo en **Conexiones**: Gmail, una cuenta con IMAP y SMTP,
o un servicio que solo envía, como SendGrid. Mira [Conexiones](connections.md#correo).

1. Elige **Usar** y completa las fuentes, los temas, la hora del día, quién lo recibe y la cuenta de
   correo. Luego elige **Crear**.
2. Elige **Publicar el agente y abrir el flujo de trabajo**.
3. Elige **Ejecución de prueba**. Lee las fuentes y escribe un boletín.
4. En **Ejecuciones**, **Acciones pendientes**, abre la pregunta. Muestra el boletín completo. Elige
   **Aprobar** y se envía.
5. Vuelve al flujo de trabajo y publícalo. Desde entonces se ejecuta solo todos los días.

Cada boletín espera tu aprobación. El que nadie responde en 23 horas no se envía. Activa **Enviar sin
preguntarme** si prefieres que salga solo, y ten en cuenta que el texto viene de sitios externos.

Un boletín que rechazas, o que no se pudo enviar, no se pierde: sus noticias vuelven en el siguiente.
Cuando no hay nada nuevo, los pasos después de leer se omiten y no se envía correo. Para probar otra vez
con las mismas noticias, abre el flujo de trabajo y elige **Borrar todo** en **Lo que recuerda**.

## Sitio web a CSV

Lee las páginas que indiques y guarda lo que muestran en una tabla.

1. Completa las páginas y las columnas que quieres, como producto, precio y disponible.
2. Elige **Publicar el agente y abrir el flujo de trabajo**.
3. Elige **Ejecución de prueba**. Abre la ejecución y, en **Archivos**,
   elige **Descargar**.
4. Publica el flujo de trabajo. Desde entonces **Ejecutar ahora** lee las páginas otra vez y crea un
   archivo nuevo.

Lee solo las páginas que indiques, no las que ellas enlazan. Una fila repetida se guarda una vez. La
última columna dice de qué página viene cada fila, y una página que no se pudo leer recibe una fila que
lo dice.

## Investigación de mercado

Busca en Google el mercado que indiques y envía un informe corto: quién vende, qué ofrece, precios y qué
está cambiando. Cada dato va con su enlace.

Necesitas una cuenta de correo en **Conexiones**, como para el boletín, y tu propia clave de SerpApi:

1. Elige **Usar**. Junto a la clave, elige **Obtén una clave de SerpApi**, crea allí una cuenta y copia
   la clave.
2. De vuelta en el formulario, pega la clave y elige **Guardar clave**. La próxima vez solo la eliges.
3. Completa el mercado, como "comida para perros a domicilio", y el país o la ciudad. Di quién recibe
   el correo y elige **Crear**.
4. Abre el flujo de trabajo y elige **Ejecución de prueba**. Tarda uno o dos minutos.
5. Publica el flujo de trabajo. Desde entonces **Ejecutar ahora** hace un informe nuevo.

Cada informe espera tu aprobación, salvo que actives **Enviar sin preguntarme**. Un informe usa hasta 8
de tus búsquedas de SerpApi.

Los datos salen de lo que Google muestra de cada página, no de la página entera. Un dato sin fuente, o
con un número que su fuente no muestra, se deja fuera. Abre el enlace antes de decidir con uno.

## Investigación de clientes

Lee el sitio de cada empresa, puntúa si encaja con lo que vendes y redacta un primer correo. Recibes una
tabla con las que mejor encajan primero. No envía nada.

Completa los sitios de las empresas, qué vendes en una frase y qué hace a un buen cliente. Luego sigue
los mismos pasos que en Sitio web a CSV. El puntaje sale de lo que dice el sitio y puede cambiar unos
puntos de una ejecución a otra: úsalo para decidir sobre quién leer primero. Revisa cada correo antes de
enviarlo.

## Buscador de clientes

Encuentra negocios de un tipo en hasta cinco ciudades y los guarda en una tabla, con teléfono, correo y
sitio web cuando se conocen. Los negocios vienen de OpenStreetMap, por un servicio llamado Geoapify.

Necesitas tu propia clave de Geoapify. Obtenerla es gratis:

1. Elige **Usar**. Junto a la clave, elige **Obtén una clave de Geoapify**.
2. Crea allí una cuenta gratis, crea un proyecto y copia su clave de API.
3. De vuelta en el formulario, pega la clave y elige **Guardar clave**. Se guarda cifrada y es tuya: la
   próxima vez solo la eliges.

Luego completa el tipo de negocio, como dentistas, y las ciudades. Escribe cada ciudad con su país:
"Valparaíso, Chile". Abre el flujo de trabajo y elige **Ejecución de prueba**. La tabla está en la
ejecución, en **Archivos**.

Encuentra como máximo 250 negocios por ejecución, repartidos entre las ciudades. Algunos lugares tienen
pocos teléfonos o sitios web en OpenStreetMap, sobre todo fuera de Estados Unidos y Europa. Geoapify
fija cuánto puede buscar al día una clave gratis. Conserva la columna **Fuente** cuando compartas la
tabla: OpenStreetMap pide que se le nombre.

## Vigilar competidores

Lee una vez al día las páginas web que elijas y te escribe solo cuando algo cambió en ellas: un precio,
un plan o producto, una oferta, una noticia, o un local que abrió o cerró.

Necesitas una cuenta de correo en **Conexiones**, como para el boletín.

1. Completa las páginas, la hora del día, quién recibe el correo y la cuenta de correo. Usa la página
   exacta, como la de sus precios: no sigue enlaces.
2. Elige **Publicar el agente y abrir el flujo de trabajo**.
3. Elige **Ejecución de prueba**. La primera vez no hay con qué comparar, así
   que el correo solo dice qué páginas vigila.
4. Publica el flujo de trabajo. Desde entonces se ejecuta solo todos los días.

Cada correo espera tu aprobación, salvo que actives **Enviar sin preguntarme**. Un correo que rechazas,
o que no se pudo enviar, no se pierde: los mismos cambios vuelven en el siguiente.

Te avisa una vez cuando una página no se puede leer, y otra cuando vuelve. Cuando no se puede leer
ninguna, te avisa una vez por correo y después sus ejecuciones pueden aparecer como fallidas.

Un modelo de IA compara las páginas, así que puede pasar por alto un cambio pequeño. Mira la página
antes de actuar.

### Lo que recuerda

Un flujo de trabajo puede guardar texto de una ejecución a la siguiente. Este guarda los datos de cada
página para compararlos al día siguiente. En la página del flujo de trabajo, **Lo que recuerda** muestra
lo guardado. **Borrar** quita las notas de una página y **Borrar todo** lo quita todo: la próxima
ejecución empieza como si fuera la primera.

## Revisión SEO

Lee hasta cinco de tus páginas y escribe un informe: qué perjudica a cada una en los buscadores y el
texto que conviene usar.

1. Completa las páginas y elige **Crear**. Luego elige **Publicar el agente**.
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
  Vigilar competidores acepta hasta 10.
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
