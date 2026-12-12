# Plantillas

Una plantilla es un flujo de trabajo listo, con espacios por llenar. Completas un formulario corto y
recibes tu propia copia para revisar, probar y cambiar. No se construye nada desde cero.

Elige **Plantillas** en la navegación principal.

## Qué puedes hacer aquí

- **Elegir una plantilla** con **Usar**. Debes poder editar agentes y flujos de trabajo.
- **Completar el formulario.** Si un valor no sirve, se explica debajo de su campo.
- **Revisar lo que creó.** Recibes un flujo de trabajo y el agente que usa, los dos como borradores.
  Nada se ejecuta hasta que los publiques.

## Boletín

Una vez al día lee tus fuentes RSS, deja las noticias del último día, las agrupa por tema y envía un
boletín por correo.

Antes de empezar necesitas un modelo predeterminado en **Configuración** y una cuenta de correo en
**Conexiones**: Gmail, una cuenta con IMAP y SMTP, o un servicio que solo envía, como SendGrid.
Mira [Conexiones](connections.md#correo).

1. Elige **Usar** y completa las fuentes, los temas, la hora del día, quién lo recibe y la cuenta de
   correo. Luego elige **Crear**.
2. Abre el agente y publícalo.
3. Abre el flujo de trabajo y elige **Ejecución de prueba**. Lee las fuentes y escribe un boletín.
4. En **Ejecuciones**, **Acciones pendientes**, abre la pregunta. Muestra el boletín completo. Elige
   **Aprobar** y se envía.
5. Vuelve al flujo de trabajo y publícalo. Desde entonces se ejecuta solo todos los días.

Cada boletín espera tu aprobación. El que nadie responde en 23 horas no se envía. Activa **Enviar sin
preguntarme** si prefieres que salga solo, y ten en cuenta que el texto viene de sitios externos.

## Límites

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
