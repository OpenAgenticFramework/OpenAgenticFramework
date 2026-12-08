# El asistente

El asistente es una ayuda que está en **Inicio** y prepara las cosas contigo. Dile lo que quieres con
palabras simples, y crea agentes y te explica lo que hacen. Nunca publica, ejecuta una prueba ni
conecta una cuenta sin tu aprobación, y puedes cambiar a mano cualquier cosa que haya hecho.

## Qué puedes hacer aquí

- **Empezar** con unas preguntas rápidas sobre cómo trabajas.
- **Crear un agente** describiéndolo, y mirar cómo se construye.
- **Aprobar o rechazar** lo que el asistente pide hacer.
- **Deshacer** un cambio que hizo el asistente.
- **Explicar** un agente, o por qué falló una ejecución.

## Antes de empezar

El asistente habla a través de un proveedor de IA que tú eliges. La primera vez, Inicio te pide **Dale
un proveedor de IA al asistente**: elige uno y pega su clave, o apunta a un Ollama local. Después,
elige el modelo que debe usar. Solo aparecen modelos que pueden usar herramientas, porque un modelo
que no puede usarlas no puede construir por ti.

Cómo elegir: para el asistente, elige un modelo marcado como **Recomendado para construir**, como
`anthropic/claude-sonnet-5.5`. Construir flujos necesita un modelo más grande, e Inicio te avisa si
eliges uno que parece demasiado pequeño. Los agentes que construye pueden usar cualquier modelo,
incluso uno más barato: define **El modelo para agentes nuevos** en **Configuración**; mientras no lo
hagas, los agentes nuevos usan el modelo del asistente.

Si no administras el espacio de trabajo, pide a un administrador que agregue el proveedor y elija el
modelo.

## Empezar

**Empecemos** te hace unas preguntas rápidas para que el asistente prepare todo a tu manera. Después,
**¿Qué quieres construir?** te ofrece **Construir un agente** o **Construir un flujo de trabajo**.
**Omitir por ahora** omite las preguntas y abre Agentes; puedes hablar con el asistente más tarde.

## Crear un agente con el asistente

1. Abre **Agentes** y elige **Crear con el asistente**.
2. Si quieres, elige una **Especialización** como punto de partida.
3. En **¿Qué debe hacer el agente?**, describe el trabajo y elige **Empezar a crear**.

El creador de agentes muestra tres paneles, uno al lado del otro:

- **Conversación con el asistente**: sigue hablándole, incluso después de crearlo ("hazlo más
  formal").
- **Lo que hizo el asistente**: una línea por cada paso que dio, con **Cambios que puedes deshacer**
  debajo.
- **El agente**: el propio perfil del agente, que se va completando mientras el asistente trabaja.
  Puedes editar cualquier campo.

Cuando termina, **Siguientes pasos** te ofrece **Probar**, **Ejecutar** y **Publicar**.

### Cuando necesita una conexión

Si el agente necesita un servicio que no has conectado, aparece **La creación está en pausa: necesita
una conexión** y el panel derecho muestra cómo configurar la conexión. Conecta el servicio ahí
(consulta [Conexiones](connections.md#conectar-un-servicio)), o elige **Ya tengo esta conexión**.
Después aprueba la solicitud para seguir.

## Aprobar o rechazar

Cuando el asistente quiere ejecutar una prueba, publicar o usar una conexión nueva, primero te
pregunta: el paso muestra **Esperando a que lo apruebes o lo rechaces**, con **El cambio** que va a
hacer. Elige **Aprobar** o **Rechazar**.

Si el agente cambió después de que el asistente preguntó, la solicitud no se puede aprobar tal como
está. Elige **Pedir de nuevo** para la versión que ves ahora.

## Deshacer

En **Cambios que puedes deshacer**, elige **Deshacer** junto a un cambio para revertirlo.

Si alguien editó lo mismo después del asistente, aparece **Cambió desde entonces: no se puede
deshacer** y no se escribe nada, así que su edición se mantiene. Elige **Pedir al asistente que lo
cambie**: se pone un mensaje en el cuadro para que lo leas y lo envíes. Nunca se envía por ti.

## Explicar

- En la página de un agente, elige **Explicar** para preguntar qué hace el agente y cómo está
  configurado.
- En una ejecución que falló, elige **Explicar** para preguntar por qué falló y qué puedes hacer.

El asistente lee y explica; desde ahí no cambia nada.

## Límites

- El asistente necesita un proveedor con un modelo que pueda usar herramientas.
- Al empezar, te hace como máximo cinco preguntas.
- Nunca responde una aprobación por ti, y una solicitud que nadie responde nunca se toma como un sí.
- Algunos cambios no se pueden deshacer, y uno que otra persona editó después solo se puede volver a
  cambiar, no deshacer.
- Para crear agentes necesitas un rol que lo permita. Si el tuyo no puede, pídeselo a un
  administrador.
- Puedes leer la conversación de otra persona con el asistente, pero solo esa persona puede escribir
  en ella.

## Relacionado

- [Agentes](agents.md), [Pruebas](tests.md), [Conexiones](connections.md).
