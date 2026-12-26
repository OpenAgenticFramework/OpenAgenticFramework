# Tipos de paso

Todos los tipos de paso que puedes poner en el lienzo de un flujo de trabajo, qué producen y dónde
se ejecutan. Treinta tipos, todos en la versión 1.

Abre un flujo de trabajo, elige **Agregar un paso** y la paleta los lista por grupo. Abre un paso y
su panel se titula **{name} ({kind})**.

## Dónde se ejecuta un paso

**En la plataforma.** Los disparadores, los agentes, la lógica, los dos pasos de personas y
**Responder al webhook** se ejecutan dentro de la plataforma. Nunca tocan tus datos con nada más que
la biblioteca de expresiones.

**En la caja.** Los pasos de datos, **Llamar a una herramienta**, **Código** y las demás salidas se
ejecutan en un contenedor sellado que se crea para esa ejecución y se destruye cuando termina. Nada
de lo que hay dentro se conserva, no tiene acceso al anfitrión y su salida al exterior es una lista
de permitidos. Un paso de **Código** va más allá: se ejecuta en un segundo contenedor de la misma
caja, sin red alguna (consulta [El paso de código](code-node.md)).

Esa separación es la razón por la que un paso de **Código** no puede llamar a un servicio web y
**Enviar un webhook** sí: el primero no tiene red y el segundo es la salida propia de la caja, con
su lista de permitidos.

## Cómo se ejecuta

El panel de cada paso tiene **Cómo se ejecuta**:

- **Se ejecuta**: **Una vez por elemento** o **Una vez para todos los elementos**. Algunos tipos
  ofrecen las dos y otros solo una; la tabla de abajo dice cuál. Un paso que se ejecuta una vez por
  elemento recibe `item`; uno que se ejecuta una vez para todos recibe `items`.
- **Si falla**: **Detener la ejecución**, **Seguir con el paso siguiente** o **Seguir su conexión de
  error**. La última opción le da al paso un puerto de salida más, `error`.
- **Reintentos**, **Primera espera, en segundos**, **Espera entre reintentos** (**Igual cada vez** o
  **Más larga cada vez**) y **Espera más larga, en segundos**.
- **Ejecutar siempre, aunque un paso anterior haya fallado**.

**Un paso sin elementos se omite**, y también todo lo que viene después, salvo que **Ejecutar
siempre** esté activado. Un paso omitido se ve atenuado en la vista de la ejecución.

## Puertos

Un puerto es donde empieza o termina una conexión. Casi todos los tipos tienen una entrada, `main`,
y una salida, `main`. Los tipos que ramifican tienen más, y dos tipos sacan sus puertos de su
configuración:

- **Según el caso** tiene una salida por caso —`case_1`, `case_2`, …— más `default`.
- **Unir** tiene una entrada por rama entrante —`in_1` … `in_n`—, según **Cantidad de entradas** (de
  2 a 10). Espera hasta que cada rama entrante haya entregado o se haya omitido.
- **Recorrer elementos** acepta `main` y `loop_back`, y produce `body` y `done`. Su sección interior
  se ejecuta una vez por elemento y los resultados vuelven en el orden en que entraron.

Cualquier paso configurado con **Seguir su conexión de error** tiene además una salida `error`.

## Qué circula entre los pasos

Una lista de objetos JSON. Los archivos viajan como referencias, nunca como contenido dentro de un
elemento, y la salida de un paso de más de 10 MB —el ajuste del espacio de trabajo, 10 por defecto y
100 como máximo— se guarda aparte y también se pasa como referencia, así que nada en una ejecución
mantiene en memoria una lista sin límite.

Una conexión puede llevar un mapeo que transforme cada elemento al pasar: de eso trata
[Expresiones](expressions.md). Sin mapeo, los elementos pasan al siguiente paso sin cambios.

## Los tipos

Una configuración marcada con \* es obligatoria. **Configuración** nombra los campos tal como los
etiqueta el panel; los que aceptan una expresión se listan otra vez en
[Expresiones](expressions.md).

### Disparadores (trigger)

| Paso | Tipo | Se ejecuta en | Modo | Puertos de salida | Configuración |
|---|---|---|---|---|---|
| **Inicio manual** | `trigger.manual` | plataforma | todos | `main` | **Formato de entrada** |
| **Webhook** | `trigger.webhook` | plataforma | todos | `main` | **Cómo se identifica quien llama**, **Cuándo responder**, **Límite de tiempo, en segundos** |
| **Programación** | `trigger.schedule` | plataforma | todos | `main` | **Zona horaria**\*, **Si se perdió una ejecución**, **Programación cron**, **Cada tantos minutos**, **Todos los días a las** |
| **Vigilante** | `trigger.watcher` | plataforma | todos | `main` | **Origen**\*, **Dirección (URL)**, **Conexión**, **Revisar cada, en segundos** |
| **Correo entrante** | `trigger.email` | plataforma | todos | `main` | **Remitentes permitidos** |
| **Llamada a la API** | `trigger.api` | plataforma | todos | `main` | **Formato de entrada** |
| **Llamado por un flujo** | `trigger.workflow` | plataforma | todos | `main` | **Formato de entrada** |

### Agentes (agent)

| Paso | Tipo | Se ejecuta en | Modo | Puertos de salida | Configuración |
|---|---|---|---|---|---|
| **Agente** | `agent.published` | plataforma | por elemento o todos (predeterminado: por elemento) | `main` | **Agente**\*, **Clave de la conversación**, **Conservar el elemento original** |
| **Agente rápido** | `agent.quick` | plataforma | por elemento o todos (predeterminado: por elemento) | `main` | **Agente rápido**\*, **Conservar el elemento original** |

### Lógica (logic)

| Paso | Tipo | Se ejecuta en | Modo | Puertos de salida | Configuración |
|---|---|---|---|---|---|
| **Si** | `logic.if` | plataforma | por elemento | `true`, `false` | **Condición**\* |
| **Según el caso** | `logic.switch` | plataforma | por elemento | `case_<n>`, `default` | **Casos**\* |
| **Recorrer elementos** | `logic.loop` | plataforma | todos | `body`, `done` | ninguna |
| **Unir** | `logic.merge` | plataforma | todos | `main` | **Cantidad de entradas**\* |
| **Esperar** | `logic.wait` | plataforma | todos | `main` | **Esperar hasta**, **Espera, en segundos**, **Clave del evento** |
| **Ejecutar un flujo** | `logic.subworkflow` | plataforma | todos | `main` | **Flujo de trabajo**\*, **Esperar a que termine** |
| **Detener con un error** | `logic.stop_error` | plataforma | todos | ninguno | **Mensaje**\* |

### Datos (data)

| Paso | Tipo | Se ejecuta en | Modo | Puertos de salida | Configuración |
|---|---|---|---|---|---|
| **Asignar campos** | `data.set` | la caja | por elemento | `main` | **Campos**\* |
| **Transformar campos** | `data.map` | la caja | por elemento | `main` | **Campos**\* |
| **Filtrar** | `data.filter` | la caja | por elemento | `main` | **Conservar los elementos donde**\* |
| **Ordenar** | `data.sort` | la caja | todos | `main` | **Ordenar por**\*, **Orden** |
| **Agrupar** | `data.aggregate` | la caja | todos | `main` | **Operación**\*, **Valor**, **Agrupar por** |
| **Código** | `data.code` | la caja | por elemento o todos (predeterminado: por elemento) | `main` | **Origen**\*, **Límite de tiempo, en segundos** |

### Herramientas (tool)

| Paso | Tipo | Se ejecuta en | Modo | Puertos de salida | Configuración |
|---|---|---|---|---|---|
| **Llamar a una herramienta** | `tool.call` | la caja | por elemento o todos (predeterminado: por elemento) | `main` | **Herramienta**\*, **Conexión**, **Argumentos**\*, **Ejecutar sin pedir aprobación**, **Seguro después de una entrada no confiable** |

### Personas (human)

| Paso | Tipo | Se ejecuta en | Modo | Puertos de salida | Configuración |
|---|---|---|---|---|---|
| **Aprobación** | `human.approval` | plataforma | por elemento o todos (predeterminado: todos) | `approved`, `rejected` | **Asunto**\*, **Descripción**, **Quién aprueba**, **Plazo, en segundos**, **Plazo**, **Cuando vence el plazo** |
| **Formulario** | `human.form` | plataforma | por elemento o todos (predeterminado: todos) | `submitted`, `rejected` | **Asunto**\*, **Descripción**, **Quién aprueba**, **Plazo, en segundos**, **Plazo**, **Cuando vence el plazo**, **Campos del formulario**\* |

### Salidas (output)

| Paso | Tipo | Se ejecuta en | Modo | Puertos de salida | Configuración |
|---|---|---|---|---|---|
| **Responder al webhook** | `output.respond_webhook` | plataforma | todos | `main` | **Código de estado**, **Encabezados**, **Cuerpo** |
| **Enviar un webhook** | `output.webhook` | la caja | por elemento o todos (predeterminado: por elemento) | `main` | **Conexión**\*, **Ruta en la dirección de la conexión**\*, **Cuerpo**, **Ejecutar sin pedir aprobación**, **Seguro después de una entrada no confiable** |
| **Escribir un archivo** | `output.write_file` | la caja | por elemento o todos (predeterminado: por elemento) | `main` | **Nombre**\*, **Tipo de contenido**\*, **Contenido**\* |
| **Guardar un artefacto** | `output.artifact` | la caja | por elemento o todos (predeterminado: por elemento) | `main` | **Nombre**\*, **Tipo de contenido**\*, **Contenido**\* |
| **Enviar un mensaje** | `output.message` | la caja | por elemento o todos (predeterminado: por elemento) | `main` | **Herramienta**\*, **Conexión**, **Para**\*, **Asunto**\*, **Cuerpo**\* |

**Un guardado reintentado deja un solo archivo.** Si un paso **Escribir un archivo** o **Guardar un
artefacto** se intenta de nuevo —porque se detuvo la máquina que lo ejecutaba, o porque activaste los
reintentos— la ejecución guarda **un solo archivo** para ese elemento, no uno por intento. Dos elementos que escriben el mismo nombre siguen siendo dos
archivos.

## La salida de un paso de agente

Un paso de **Agente** o **Agente rápido** produce exactamente un elemento por respuesta:
`{answer, data, files, run}`. `run` dice qué definición respondió; para un agente rápido, este flujo
de trabajo y su versión, y el nombre del propio paso.

La respuesta no dice de qué elemento salió. Para conservarlo, activa **Conservar el elemento original**:
cada respuesta lleva además `source`, el elemento tal como llegó al paso, antes del mapeo de la conexión.
Un elemento que falló no lleva `source`. Está desactivado mientras no lo actives.

Úsalo cuando una ejecución tiene muchos elementos: por ejemplo, un paso que produce un elemento por cada
entrada de un feed, luego un **Agente** que clasifica cada una y luego un paso que arma un solo resumen. Si
el formato de salida del agente tiene un campo `topic`, el último paso lee el tema como `item.data.topic` y
el enlace como `item.source.link`. Un **Agente rápido** no tiene formato de salida: su respuesta es
`item.answer`.

Un **Vigilante** de feeds inicia una ejecución por cada entrada, así que no sirve para un solo resumen de
muchas entradas. En esa ejecución, el enlace de la entrada es `item.source.item.link`.

## Qué rechaza la publicación

**Mientras editas, un problema no te detiene.** El borrador se guarda igual y el editor muestra qué
está mal, así que puedes dejar un grafo a medias y volver a él. **Lo que rechaza es la
publicación.**

Estos son los problemas del grafo, con el mensaje que muestra el editor. Casi todos nombran el paso
del que hablan, así que puedes abrirlo desde el esquema; «necesita un disparador» habla de todo el
flujo y no nombra ningún paso.

| Qué está mal | Qué dice |
|---|---|
| no hay disparador | El flujo de trabajo necesita un disparador que lo inicie. |
| dos pasos con el mismo nombre | Dos pasos tienen el mismo nombre. |
| un tipo que no está instalado aquí | El tipo de este paso no está instalado. |
| configuración incompleta o incorrecta | La configuración de este paso no está completa o no es válida. |
| una expresión que no pasa la comprobación | Una expresión de este paso tiene un problema. |
| una conexión que entra en un disparador | Un disparador no puede recibir una conexión. |
| una conexión a un paso o puerto que no existe | Esta conexión apunta a un paso o puerto que no existe. |
| un ciclo de pasos fuera de un bucle | Los pasos solo pueden repetirse dentro de un bucle. |
| dos pasos **Responder al webhook** en el mismo camino | Hay dos pasos "responder al webhook" en el mismo camino. |
| un plazo puesto en aprobar | Al vencer el plazo, una solicitud solo puede rechazarse o hacer fallar la ejecución. |

Dos de ellos merecen una palabra más.

**Un plazo que vence nunca es un sí.** Un paso de **Aprobación** o **Formulario** puede poner
**Cuando vence el plazo** en **Rechazar** o **Hacer fallar la ejecución**, y en nada más. Una
solicitud que nadie respondió no es una aprobación.

**Un ciclo de pasos solo se permite dentro de un bucle.** En cualquier otro sitio sería una ejecución
sin fin. El editor lo marca mientras lo dibujas y la publicación lo rechaza, antes de que pueda
fallar a las tres de la mañana.

Después la publicación comprueba lo que un grafo por sí solo no puede decir, y rechaza:

| Qué está mal | Qué responde |
|---|---|
| el tipo o la versión de un paso no está instalado | Tipo o versión de nodo desconocidos. |
| un agente, subflujo o flujo de error que no está publicado | `workflow.reference_not_published` |
| un **Agente rápido** cuyo modelo o motor no puede hacer lo que pide su configuración | `workflow.quick_agent_invalid` |
| una versión de herramienta que ya no existe | `tool.version_not_found` |
| una conexión que no tienes permiso para usar | No tienes permiso para usar esta conexión. |
| una conexión que entraría en la caja en un runner remoto | `connection.enters_box_on_remote_runner` |
| un host permitido que sea privado, de bucle local, de enlace local, una dirección de metadatos, de NAT de operador o interno de la plataforma | `workflow.allowed_host_invalid` |
| las pruebas del flujo no pasaron | Las pruebas del flujo no pasaron, así que no se publicó. |

Un rechazo no escribe nada: ni versión, ni cambio de disparadores. Así que arreglar el problema y
volver a publicar funciona, con la misma aprobación si hacía falta alguna. Los códigos de arriba son
los que todavía no tienen un mensaje propio; el editor muestra el código.

## Versiones

Un tipo tiene una versión, y un flujo de trabajo publicado registra la versión de cada tipo que usa,
junto con las versiones de los agentes, las herramientas fijadas, la versión del lenguaje de
expresiones y la imagen del flujo de trabajo. Una actualización que trae una versión 2 de un tipo
deja la versión 1 en su lugar, así que un flujo publicado sigue funcionando exactamente igual. Se te
ofrece la versión más nueva; nada se cambia a tus espaldas.

## Consulta también

- [Expresiones](expressions.md): el lenguaje que aceptan las configuraciones de arriba.
- [El paso de código](code-node.md): el paso de **Código** en detalle.
- [M08 workflows](../../architecture/contracts/M08-workflows.md): el contrato que describe esta
  página.
