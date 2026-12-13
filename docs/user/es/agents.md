# Agentes

Un agente hace un trabajo por ti: lee sus instrucciones, usa las herramientas que le das y responde a
través del proveedor de IA y el modelo que elijas. Lo construyes una vez, lo publicas y lo inicias
desde un chat, un webhook, una programación o tu propio código.

Abre **Agentes** en el menú principal.

## Qué puedes hacer aquí

- **Crear un agente** por tu cuenta, o dejar que el asistente lo construya.
- **Configurarlo**: instrucciones, modelo, herramientas, conocimiento y límites.
- **Probarlo** antes de que alguien dependa de él (consulta [Pruebas](tests.md)).
- **Publicarlo** y después chatear con él, iniciarlo desde un webhook o una programación, o llamarlo
  desde código.
- **Detenerlo**, **Copiarlo** o **Eliminarlo**.
- **Explicar**: pedirle al asistente que te cuente qué hace un agente y cómo está configurado.

## Crear un agente

- **Nuevo agente** solo te pide un nombre y crea un borrador. Todo lo demás lo completas en su
  perfil.
- **Crear con el asistente** abre el creador de agentes: di qué debe hacer el agente y míralo
  construirse (consulta [El asistente](assistant.md#crear-un-agente-con-el-asistente)).
- **Prueba un agente** publica un agente de una sola pregunta en unos pocos clics, para comprobar
  que un proveedor y un modelo responden.

## Configurarlo

La página de un agente tiene estas pestañas: **Configuración**, **IA y herramientas**, **Chat**,
**Ejecuciones**, **Memoria**, **Versiones**, **Disparadores y API** y **Pruebas**.

- **Configuración**: **Instrucciones** (qué hace el agente y cómo; las lee antes de cada ejecución),
  **Pautas** (reglas que siempre sigue) y su **Conocimiento** (consulta [Conocimiento](knowledge.md)).
- **IA y herramientas**: el **Modelo**, un modelo para usar **Si el modelo falla**, las
  **Herramientas** que puede usar, los **Agentes que usa como herramientas**, sus **Límites** y
  **Dónde y cómo se ejecuta**, incluidos los **Sitios a los que puede acceder**.
- **Memoria**: si debe **Recordar los turnos anteriores de una conversación**, las notas que guarda y
  las conversaciones que tuviste con él.

Elige **Guardar cambios** a medida que avanzas.

### Herramientas y aprobación

Cada herramienta que cambia algo tiene **Preguntar antes de ejecutar** activado por defecto: la
ejecución se detiene y espera a que una persona apruebe. Una solicitud que nadie responde nunca se
toma como un sí.

Cuando un agente lee algo de afuera, como un correo o una página web, una herramienta que cambia algo
pregunta antes aunque hayas desactivado la pregunta, salvo que esa herramienta esté marcada como
**Segura después de contenido no confiable**. Ese ajuste queda en el registro de auditoría y lo ve
cualquiera que pueda ver el agente.

### Recordar entre ejecuciones

Dale a un agente las herramientas **memory.read** y **memory.save** y podrá guardar texto de una
ejecución a la siguiente, con un nombre que elige. Di en sus instrucciones qué debe guardar. Solo
accede a su propio texto. Un paso de un flujo de trabajo puede usar las mismas herramientas, y entonces
el texto es del flujo. Caben hasta 200 nombres, con 100.000 caracteres en cada uno. Nunca hagas que
guarde contraseñas ni claves.

## Publicar y ejecutar

Elige **Publicar**. Cada publicación crea una versión nueva y fija, que aparece en **Versiones**. Todo
lo que usa el agente (sus herramientas, su conocimiento, otros agentes) queda fijado a la versión que
tenía en ese momento.

Una vez publicado, puedes iniciarlo desde:

- **Chat**: abre una **Nueva conversación** y pregunta algo. **Abrir la ejecución** muestra cada paso
  que dio.
- **Disparadores y API → Webhooks**: elige **Agregar un webhook**, copia su dirección y su secreto (el
  secreto se muestra solo una vez) y envíale un mensaje con **Probar**.
- **Disparadores y API → Programaciones**: elige **Agregar una programación** para ejecutarlo cada
  cierta cantidad de minutos, todos los días a una hora o según una expresión cron, en la zona
  horaria que elijas.
- **Disparadores y API → Ejecútalo desde código**: copia la solicitud de ejemplo y envíala con una
  clave de API de este espacio de trabajo.

Cada ejecución aparece en la pestaña **Ejecuciones** del agente y en **Ejecuciones** del menú
principal.

## Cambiar un agente publicado

Un agente publicado es de solo lectura.

- **Detener** lo vuelve a convertir en borrador y apaga sus disparadores. Las ejecuciones en curso
  terminan a menos que también las canceles. Los flujos que usan una versión publicada siguen
  funcionando.
- **Copiar** crea un borrador nuevo tuyo. El original queda tal como está.
- **Eliminar** borra el agente y sus versiones. No se puede deshacer, y se rechaza mientras algo que
  puede ejecutarse siga usando una de sus versiones (**Lo usan** las lista).

Cuando otro agente que usa publica una versión más nueva, **Hay versiones más nuevas disponibles** te
avisa. Nada cambia hasta que vuelvas a publicar este agente.

Solo una persona edita un borrador a la vez. Los demás lo ven en solo lectura hasta que esa persona
sale; elige **Editar** cuando nadie lo esté editando.

## Límites

En **IA y herramientas → Límites**:

- **Máximo de pasos por ejecución**: 50 por defecto. Una ejecución que lo alcanza se detiene.
- **Ejecución más larga**: 15 minutos por defecto para una ejecución puntual y 24 horas para una de
  larga duración. Déjalo vacío para usar el límite de la instalación. Una ejecución de larga duración
  que queda inactiva 10 minutos se pausa.
- **Gasto máximo por ejecución**: sin límite propio por defecto.

Además:

- Un agente solo responde a través de un proveedor con una clave que funcione (consulta
  [Conexiones](connections.md#agregar-un-proveedor-de-ia)).
- Tienes que publicar un agente antes de chatear con él o iniciarlo desde un disparador. Sus
  disparadores quedan apagados mientras sea un borrador.
- Puedes leer una conversación que es de otra persona, pero no agregarle nada.
- Un agente solo llega a los sitios que tiene en su lista y a los servicios para los que tiene
  conexiones.

## Relacionado

- [Conocimiento](knowledge.md), [Pruebas](tests.md), [El asistente](assistant.md).
