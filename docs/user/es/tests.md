# Pruebas

Una prueba es una entrada guardada con las comprobaciones que su salida debe pasar. Las pruebas
detectan cuándo un agente dejó de hacer bien su trabajo después de un cambio, antes de que alguien
dependa de él. Para publicar, todas las pruebas deben pasar, o necesitas un motivo para publicar
igual.

Abre el agente y luego la pestaña **Pruebas**.

## Qué puedes hacer aquí

- **Probar el borrador** con cualquier entrada y mirar cómo trabaja, sin publicar nada.
- **Guardar una prueba** a partir de una ejecución que te gustó, o escribir una con **Nueva prueba**.
- **Ejecutar pruebas** todas a la vez y ver cuáles pasaron.
- **Publicar igual** con un motivo, cuando sabes por qué falla una prueba.

## Probar el borrador

1. En la pestaña **Pruebas**, elige **Probar**.
2. Escribe una **Entrada** o usa **Elige un ejemplo**.
3. Elige **Ejecutar**. La ejecución se abre para que veas cada paso, y la **Salida** aparece cuando
   termina. Nada de esto se publica.
4. Si la salida está bien, elige **Guardar como prueba**.

## Escribir una prueba

1. Elige **Nueva prueba**. Ponle un **Nombre** (opcional) y el **Mensaje** que se envía.
2. Elige **Agregar una comprobación**, una o más:
   - **Campos exactos**: un objeto JSON; cada campo de la salida debe tener exactamente este valor.
   - **Contiene**: el texto que debe contener y **Dónde buscar** en la salida. Activa **Distinguir
     mayúsculas y minúsculas** si importa.
   - **Coincide con un esquema**: la salida debe coincidir con un esquema JSON.
3. Elige **Guardar prueba**.

## Ejecutar pruebas

Elige **Ejecutar pruebas**. Cada prueba muestra **En curso** y después **Pasó** o **Falló**. Una
prueba que falla lista debajo las comprobaciones que no pasaron. Una prueba muestra **Sin ejecutar en
esta revisión** cuando el borrador cambió desde la última vez que se ejecutó.

## Publicar con pruebas que fallan

Si una prueba falla cuando eliges **Publicar**, **¿Publicar con pruebas que fallan?** las lista. Para
seguir, completa **¿Por qué publicar igual?** y elige **Publicar igual**. El motivo se guarda en el
registro de auditoría junto con las pruebas que fallan.

## Límites

- Las pruebas se agregan o cambian en un borrador. Primero edita el agente.
- **Un agente revisor evalúa** aparece, pero aún no está disponible: una comprobación de ese tipo
  falla hasta que lo esté.
- Cada ejecución de prueba es una ejecución real del borrador: usa tu proveedor, cuenta para el gasto
  y respeta los límites del propio agente (consulta [Agentes](agents.md#límites)).
- Una prueba cuya entrada no es un mensaje simple se guarda tal cual; puedes ejecutarla, pero no
  editar la entrada.

## Relacionado

- [Agentes](agents.md), [Conocimiento](knowledge.md).
