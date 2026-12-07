# Conocimiento, notas y conversaciones

El conocimiento es lo que un agente sabe antes de empezar: el texto que escribes, los archivos que
subes y las páginas web que lee. Las notas son lo que anota para sí mismo mientras trabaja. Con ambos,
un agente responde a partir de tu propio material en lugar de adivinar.

## Qué puedes hacer aquí

- **Agregar conocimiento** a un agente desde texto, un archivo o una página web.
- **Ver cómo lo usa el agente** y si está listo.
- **Leer y borrar las notas** que guarda un agente.
- **Leer tus conversaciones** con un agente y las notas de cada una.

## Agregar conocimiento

1. Abre el agente y luego **Configuración → Conocimiento**. Si está publicado, primero **Detenlo** o
   haz una **Copia**; lo que se cambia es un borrador.
2. Elige **Agregar conocimiento**. En **Agregar desde**, elige **Texto**, **Archivo** o **Página
   web**.
   - **Texto**: escríbelo o pégalo.
   - **Archivo**: un PDF, un documento de Word o una hoja de cálculo.
   - **Página web**: una dirección que empiece con http:// o https://.
3. Elige el **Idioma** en que se buscan sus palabras (**Inglés**, **Español** u **Otro o mixto**). Si
   quieres, ponle un **Nombre**.
4. Elige **Agregar**. Cada fuente muestra **Procesando** y después **Lista** o **Falló**.

El **Estado** del conjunto es **Procesando**, **Listo** o **Falló**. Si falló, **Por qué falló** dice
qué pasó; cambia una fuente para intentarlo de nuevo.

## Cómo lo usa el agente

**Cómo lo usa el agente** muestra una de dos formas:

- **Va en el prompt**: el agente lo lee entero en cada ejecución. Se usa cuando el conocimiento es lo
  bastante pequeño.
- **Se busca cuando hace falta**: el agente consulta las partes que necesita. Se usa cuando es más
  grande.

**Búsqueda** dice si las búsquedas coinciden por significado además de por palabras. Si tu espacio de
trabajo no tiene modelo de embeddings, las búsquedas coinciden solo por palabras.

## Notas

**Memoria → Notas** lista lo que anotó el agente. Las notas se guardan para todo el agente, por
conversación o no se guardan, según el ajuste del agente. Ves las notas guardadas para todo el agente
y las notas de tus propias conversaciones. Si eliges **Borrar** en una nota, las próximas ejecuciones
del agente ya no la verán.

## Conversaciones

**Memoria → Conversaciones** lista tus propias conversaciones con el agente, incluidas las que
iniciaron tus claves de API. Quienes administran ven las de todos. Elige **Notas** en una fila para
ver las notas de esa conversación.

## Límites

- El conocimiento de un agente publicado es fijo. Detenlo o haz una copia para cambiarlo.
- El conocimiento va en el prompt solo hasta 20.000 tokens, o un cuarto de la ventana de contexto más
  pequeña de los modelos del agente, lo que sea menor. Si es más, se busca.
- Una búsqueda devuelve como máximo 8 fragmentos y unos 4.000 tokens por defecto.
- Los archivos tienen que ser un PDF, un documento de Word o una hoja de cálculo.
- Borrar una nota no se puede deshacer.

## Relacionado

- [Agentes](agents.md), [Pruebas](tests.md).
