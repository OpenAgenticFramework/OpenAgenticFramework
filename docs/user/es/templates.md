# Plantillas

Una plantilla empaqueta agentes y flujos de trabajo para instalar el mismo trabajo de nuevo, en este
espacio de trabajo o en un espacio de trabajo en el que publicas. Al instalar una se crea una
**instalación**: copias de sus agentes y flujos de trabajo, ligadas a la versión de la plantilla, más
los valores que completas y las conexiones que eliges.

Elige **Plantillas** en la navegación principal.

## Qué puedes hacer aquí

Todavía nada: **Plantillas** está vacío para todo el mundo hasta que llegue el área, y hoy dice "Aún
no hay plantillas". Lo que tendrá:

- **Ver el catálogo** de plantillas que puedes instalar.
- **Instalar una plantilla**, después de una pantalla que lista lo que la aplicación podrá hacer
  —qué leerá, qué enviará, a qué servidores llegará— y de un formulario corto con los valores que
  necesita, como el nombre de tu empresa o qué bandeja de entrada vigilar.
- **Ver qué versión** ejecuta cada instalación y si hay una más nueva esperando.
- **Aplicar una actualización**, que reemplaza las partes propias de la plantilla y conserva tus
  valores y tus conexiones.
- **Volver una instalación** a la versión que ejecutaba antes, en una sola acción.

## Qué lleva una plantilla

- sus agentes y flujos de trabajo, como definiciones con versión;
- los tipos de conexión que necesita, para que las asocies a tus propias cuentas;
- un formulario de valores, cada uno marcado como tuyo o del editor;
- los webhooks y las entradas que ofrece, para que el sitio web de una aplicación los llame;
- un README y un registro de cambios.

## Límites

- El área todavía no está disponible y nada en este espacio de trabajo la usa.
- Tus valores y tus conexiones nunca forman parte de una plantilla, y una actualización nunca los
  sobrescribe.
- Una actualización es todo o nada para una instalación. Si choca con un cambio que hiciste, o
  necesita un valor o una conexión que la instalación no tiene, queda **pendiente** con la lista de
  lo que la bloquea, y la instalación sigue con la versión que tiene.
- Al volver atrás se restauran la versión anterior y los valores como estaban antes de la
  actualización. Los cambios hechos después de la actualización se pierden, y la pantalla lo dice
  antes de que confirmes.
- El catálogo público lista solo a los editores que el operador de la instalación aprobó. Una firma
  dice quién hizo una plantilla, no que sea segura.

## Relacionado

- [Agentes](agents.md) y [Conexiones](connections.md): de qué está hecha una instalación.
- [Ejecuciones](runs.md): qué hace un agente o un flujo de trabajo instalado cuando se ejecuta.
