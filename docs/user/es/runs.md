# Ejecuciones

Una ejecución es una corrida de un agente o de un flujo de trabajo: qué se le pidió, qué hizo paso a
paso y qué devolvió. Aquí se listan todas las ejecuciones de este espacio de trabajo, de la más
reciente a la más antigua, sin importar quién o qué las inició: una persona, una prueba, una
programación, una clave de API u otra ejecución.

Elige **Ejecuciones** en la navegación principal.

## Qué puedes hacer aquí

- **Filtrar la lista** por **Estado** o por cuándo se **Inició** una ejecución (la última hora, las
  últimas 24 horas, los últimos 7 días o los últimos 30 días).
- **Abrir una ejecución** para leer su estado, **Qué pasó** paso a paso y su **Respuesta**.
- **Descargar lo que produjo una ejecución**, en **Archivos**.
- **Detener una ejecución** que no ha terminado, con **Cancelar ejecución**.
- **Responder lo que espera a alguien**, en **Acciones pendientes**.
- **Elegir cuánto tiempo se guardan las ejecuciones terminadas**: **Configuración → Configuración de
  ejecuciones**.

## Estados

- **En cola**, **Iniciando**: ya se aceptó y espera su entorno aislado.
- **En curso**: está trabajando ahora.
- **En espera**: se detuvo por algo que necesita —una aprobación, un temporizador o un evento— y
  sigue sola cuando eso llega.
- **Completada**: terminó y su respuesta está en la ejecución.
- **Fallida**: se detuvo por un error, y la ejecución dice cuál.
- **Cancelada**: alguien o algo la detuvo.
- **Tiempo agotado**: alcanzó un límite, y la ejecución dice cuál.

## Abrir una ejecución

La página de la ejecución muestra, de arriba abajo:

- el **Estado** y el agente que se ejecutó, como enlace a ese agente;
- **Qué pasó**: una línea por cada cosa que hizo la ejecución —el modelo respondió, se usó una
  herramienta, terminó un paso, se pidió una aprobación—. Mientras la ejecución está en curso, las
  líneas nuevas aparecen solas.
- la **Respuesta** que produjo, o "Esta ejecución terminó sin respuesta.";
- **Sobre esta ejecución**: **Qué se ejecutó** (y con qué versión), **Iniciada por**, **Intento**,
  **Hora de inicio**, **Fin**, **Duración** y **Ejecución de prueba** cuando fue la prueba de un
  borrador;
- **Archivos**: todo lo que guardó la ejecución, cada uno con **Descargar**.

Una ejecución que no ha terminado ofrece **Cancelar ejecución**. Te pregunta antes: la ejecución se
detiene, se elimina su entorno aislado y una ejecución cancelada no se puede reanudar.

## Acciones pendientes

**Acciones pendientes** lista lo que las ejecuciones y las personas esperan que alguien apruebe o
rechace. Usa **Mostrar** para ver solo las **Abiertas** o **Todas**.

Abre una para leer **Qué se pide** y **El cambio** que haría, y luego elige **Aprobar** o
**Rechazar**. Puedes agregar un **Comentario (opcional)**. Al aprobar, la ejecución que esperaba
sigue adelante; al rechazar, se detiene. Una respuesta no se puede cambiar.

Una acción con **Plazo** dice qué pasa cuando el plazo vence: se rechaza, se aprueba o la ejecución
falla.

## Límites

- La lista se filtra por estado y por hora de inicio. Los filtros por flujo de trabajo y por
  disparador llegan con las fases que los agregan.
- La lista nombra el agente que se ejecutó. Una ejecución de otro tipo muestra ahí solo su tipo,
  y la página de la ejecución dice exactamente qué se ejecutó. Si el agente no se puede leer
  —se eliminó o no es tuyo para verlo— la fila muestra su identificador en lugar del nombre.
- Las ejecuciones terminadas se guardan **30 días** por defecto, de **1 a 365**. Después se eliminan
  la ejecución y sus archivos, salvo los archivos fijados; consulta [Tu espacio de
  trabajo](workspace.md#límites).
- Una ejecución configurada para guardar solo un resumen no muestra su entrada, su salida ni los
  detalles de sus errores, y lo dice.
- No puedes responder una acción pendiente que creaste: tiene que hacerlo otra persona de este
  espacio de trabajo.
- Una acción pendiente que es un **Formulario** se responde en su propia pantalla, que todavía no
  está disponible.
- El lienzo de pasos para las ejecuciones de flujos de trabajo llega con los flujos de trabajo.

## Relacionado

- [Agentes](agents.md): de donde vienen las ejecuciones de agentes.
- [Pruebas](tests.md): cada ejecución de prueba es una ejecución real y aparece aquí.
- [Tu espacio de trabajo](workspace.md): cuánto tiempo se guardan las ejecuciones y el gasto.
