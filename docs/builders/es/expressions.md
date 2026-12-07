# Expresiones

<!-- {% raw %} -->

Una expresión calcula un valor a partir de los datos que recorren tu flujo de trabajo: un campo, un
campo de un campo, un número, una comparación o una línea de texto con campos dentro. Las escribes
en el panel de la conexión entre dos pasos y en la configuración de pasos como **Si**, **Filtrar** y
**Ordenar**.

La mayoría de las veces no escribes ninguna: en **Campos mapeados** eliges **Elige un campo** y el
panel escribe la expresión por ti. Esta página es para cuando quieres algo más que un campo.

> El lenguaje es CEL. No necesitas su nombre para usarlo, pero si buscas ayuda sobre una función que
> esta página no menciona, esa es la palabra que debes buscar.

## Las dos formas

**Una expresión completa** conserva el tipo de su respuesta. `item.amount` es un número,
`item.amount > 100` es un sí o no, `item.tags` es una lista.

**Un texto con huecos** es texto normal con `{{ ... }}` dentro. Todo lo que va dentro de un hueco es
una expresión; todo lo que va fuera se escribe tal cual. La respuesta siempre es texto.

Todos los ejemplos de esta página se ejecutan sobre este elemento:

```oaf-scope
item: {"id": 42, "customer": {"name": "Ada", "city": "Lima"}, "amount": 250, "qty": 3, "price": 12.5, "total": 7, "first": "Ada", "last": "Lovelace", "name": "  ada lovelace  ", "tags": ["new", "vip"], "emails": ["ada@example.com", "grace@example.com"], "note": null, "paid": true, "csv": "a,b,c", "when": "2026-03-04", "order_no": 9007199254740993}
vars: {"region": "eu"}
node: {"fetch": [{"ok": true}]}
```

Un campo, tal como lo escribe el selector:

```oaf-expression
expr: "{{ item.customer.name }}"
text: "Ada"
```

Dos campos y algunas palabras alrededor:

```oaf-expression
expr: "Order {{ item.id }} for {{ item.customer.name }}"
text: "Order 42 for Ada"
```

Lo mismo como expresión completa, que se lee peor y necesita los signos `+`:

```oaf-expression
expr: "item.first + \" \" + item.last"
value: "Ada Lovelace"
```

## Qué tienes a mano

| Nombre | Qué contiene |
|---|---|
| `item` | el elemento que se está procesando, en un paso que se ejecuta **Una vez por elemento** |
| `items` | la lista completa, en un paso que se ejecuta **Una vez para todos los elementos** |
| `node.<nombre del paso>` | lo que produjo un paso anterior de esta ejecución |
| `run` | `run.id`, `run.workflow_version`, `run.started_at`, `run.trigger` |
| `vars` | la configuración propia del flujo de trabajo |

```oaf-expression
expr: "node.fetch[0].ok"
value: true
```

```oaf-expression
expr: "vars.region"
value: "eu"
```

**No existe `now()`.** La hora de una ejecución es `run.started_at` y no se mueve mientras la
ejecución avanza. Eso es lo que permite reintentar un paso que falló y obtener exactamente la misma
respuesta.

```oaf-expression
expr: "run.started_at"
value: "2026-03-04T09:30:00Z"
```

`run.started_at` es texto, con la forma de arriba. Para obtener una fecha, léelo primero con
`date_parse` (consulta [Fechas](#fechas)).

En un paso configurado como **Una vez para todos los elementos** no hay `item`, solo `items`, y al
contrario:

```oaf-expression
items: [{"amount": 10}, {"amount": 20}, {"amount": 30}]
expr: "items.map(i, i.amount)"
value: [10.0, 20.0, 30.0]
```

```oaf-expression
items: [{"amount": 10}, {"amount": 20}]
expr: "{{ items.size() }} orders"
text: "2 orders"
```

## Números

Los números de tus datos son números decimales, incluso cuando parecen enteros. Así, la aritmética
entre tus datos y un número que escribes funciona como esperas, y dividir nunca descarta el resto:

```oaf-expression
expr: "item.qty * 2"
value: 6.0
```

```oaf-expression
expr: "item.total / 2"
value: 3.5
```

```oaf-expression
expr: "item.price * item.qty"
value: 37.5
```

```oaf-expression
expr: "item.amount > 100"
value: true
```

En un hueco, un número entero se escribe sin el `.0` final:

```oaf-expression
expr: "{{ item.total }}"
text: "7"
```

```oaf-expression
expr: "{{ item.price }}"
text: "12.5"
```

**Dos números que escribes tú son enteros, y al dividirlos se descarta el resto.** Es el único lugar
donde la regla de arriba no llega, porque ninguno de los dos lados vino de tus datos:

```oaf-expression
expr: "2 / 4"
value: 0
```

Escribe `2.0 / 4` si querías un medio. Un número de un elemento nunca se ve afectado.

Un número entero muy grande —más de 9.007.199.254.740.992, que en la práctica significa un
identificador— se conserva exactamente como es:

```oaf-expression
expr: "{{ item.order_no }}"
text: "9007199254740993"
```

## Qué hace un hueco con cada tipo de valor

| El valor | En un hueco |
|---|---|
| texto | tal cual |
| un número entero | `7`, nunca `7.0` |
| un número decimal | `12.5` |
| sí o no | `true` o `false` |
| vacío | nada en absoluto |
| una lista o un grupo | JSON compacto |

```oaf-expression
expr: "{{ item.paid }}"
text: "true"
```

```oaf-expression
expr: "[{{ item.note }}]"
text: "[]"
```

```oaf-expression
expr: "{{ item.tags }}"
text: "[\"new\",\"vip\"]"
```

```oaf-expression
expr: "{{ item.customer }}"
text: "{\"city\":\"Lima\",\"name\":\"Ada\"}"
```

Sumar un número a un texto **no** funciona: para eso están los huecos.

```oaf-expression
expr: "\"Order \" + item.id"
error: "expression.type_mismatch"
```

El panel lo muestra como *La expresión combina valores de tipos que no encajan.*

## Un campo que no está

Leer un campo que el elemento no tiene es un error para ese elemento. Nunca queda vacío en silencio,
porque quedarse vacío en silencio es como un flujo de trabajo envía mil mensajes a nadie.

```oaf-expression
expr: "item.vip"
error: "expression.field_missing"
```

El panel muestra *Falta en el elemento un campo que la expresión lee.* y el paso hace lo que diga su
configuración **Si falla**.

Cuando un campo *debe* faltar a veces, dilo. En **Campos mapeados**, activa **Usar un valor por
defecto si falta** y escribe el **Valor por defecto si falta**; el panel escribe esto por ti:

```oaf-expression
expr: "item.?vip.orValue(\"standard\")"
value: "standard"
```

O pregunta si está:

```oaf-expression
expr: "has(item.vip) ? \"VIP\" : \"standard\""
value: "standard"
```

```oaf-expression
expr: "has(item.tags) && item.amount > 100"
value: true
```

Un solo campo que falta arruina todo el texto en el que está, no solo su propio hueco:

```oaf-expression
expr: "{{ item.id }} / {{ item.vip }}"
error: "expression.field_missing"
```

## La biblioteca de funciones

Estas se añaden a lo que ofrece el lenguaje. **La forma de la tabla es la que funciona**: solo las
tres primeras aceptan las dos, como `trim(item.name)` o `item.name.trim()`. Las otras cuatro se
escriben de una sola manera.

| Función | También se escribe | Qué hace |
|---|---|---|
| `lower(texto)` | `texto.lower()` | minúsculas |
| `upper(texto)` | `texto.upper()` | mayúsculas |
| `trim(texto)` | `texto.trim()` | quita los espacios de los dos extremos |
| `texto.split(separador)` | — | corta el texto en una lista; el separador no puede estar vacío |
| `lista.join(separador)` | `lista.join()` | une una lista de textos; el separador se puede omitir |
| `date_parse(texto, formato)` | — | lee el texto como fecha y hora |
| `date_format(fecha, formato)` | — | escribe una fecha y hora como texto |

```oaf-expression
expr: "{{ item.name.trim().upper() }}"
text: "ADA LOVELACE"
```

```oaf-expression
expr: "{{ upper(trim(item.name)) }}"
text: "ADA LOVELACE"
```

```oaf-expression
expr: "item.emails.join(\", \")"
value: "ada@example.com, grace@example.com"
```

```oaf-expression
expr: "item.csv.split(\",\")"
value: ["a", "b", "c"]
```

El lenguaje también te da, entre otras cosas, `size()`, `startsWith`, `endsWith`, `contains`,
`matches` (una expresión regular), `in`, `?:` y, sobre una **lista**: `map`, `filter`, `exists`,
`all` y `exists_one`.

```oaf-expression
expr: "item.csv.split(\",\").size()"
value: 3
```

```oaf-expression
expr: "item.tags.exists(t, t == \"vip\")"
value: true
```

```oaf-expression
expr: "item.emails.filter(e, e.endsWith(\"@example.com\")).size()"
value: 2
```

```oaf-expression
expr: "item.customer.city.matches(\"^Li\")"
value: true
```

`map`, `filter`, `exists`, `all` y `exists_one` funcionan **solo sobre listas**. Sobre un grupo de
campos con nombre se rechazan, para que un reintento nunca salga en otro orden:

```oaf-expression
item: {"counts": {"a": 1, "b": 2}}
expr: "item.counts.map(k, k)"
error: "expression.invalid"
```

Preguntar si un nombre está en un grupo sí se puede:

```oaf-expression
item: {"counts": {"a": 1, "b": 2}}
expr: "\"a\" in item.counts && item.counts.size() == 2"
value: true
```

### Fechas

Las dos funciones de fecha trabajan en UTC y aceptan las mismas letras de formato: `%Y` año, `%m`
mes, `%d` día, `%H` hora, `%M` minuto, `%S` segundo, `%f` microsegundo, `%z` desfase, `%j` día del
año, `%y` año de dos dígitos y `%%` para un signo `%`. Nada más está permitido, así que una fecha se
lee igual en cualquier máquina.

```oaf-expression
expr: "date_format(date_parse(item.when, \"%Y-%m-%d\"), \"%d/%m/%Y\")"
value: "04/03/2026"
```

```oaf-expression
expr: "date_format(date_parse(run.started_at, \"%Y-%m-%dT%H:%M:%SZ\"), \"%Y-%m-%d\")"
value: "2026-03-04"
```

Un texto que no coincide con el formato es un error para ese elemento:

```oaf-expression
expr: "date_parse(item.first, \"%Y-%m-%d\")"
error: "expression.type_mismatch"
```

## Dónde las escribes

| Paso | Configuración | Qué acepta |
|---|---|---|
| **Asignar campos**, **Transformar campos** | **Campos** | una expresión por campo |
| **Filtrar** | **Conservar los elementos donde** | un sí o no |
| **Si** | **Condición** | un sí o no |
| **Según el caso** | **Casos** | un sí o no por cada caso, en orden |
| **Ordenar** | **Ordenar por** | el valor por el que ordenar |
| **Agrupar** | **Valor**, **Agrupar por** | el valor que sumar y por qué agrupar |
| **Esperar** | **Esperar hasta**, **Clave del evento** | una fecha y hora en formato RFC 3339, no un sí o no; un texto |
| **Enviar un mensaje** | **Para**, **Asunto**, **Cuerpo** | texto, normalmente con huecos |
| **Enviar un webhook** | **Dirección (URL)**, **Cuerpo** | texto; una expresión por campo |
| **Agente** | **Clave de la conversación** | texto |
| **Detener con un error** | **Mensaje** | texto |
| **Llamar a una herramienta** | **Argumentos** | una expresión por argumento |
| **Aprobación**, **Formulario** | **Descripción**, **Plazo** | texto con huecos; una fecha y hora |
| **Responder al webhook** | **Cuerpo** | una expresión por campo, o una expresión completa |
| **Escribir un archivo**, **Guardar un artefacto** | **Nombre**, **Contenido** | texto con huecos; el contenido |

El panel de una conexión se titula **Conexión {from} ({from_port}) → {to} ({to_port})**. Sin campos
mapeados dice **Sin mapeo: los elementos pasan al siguiente paso sin cambios.**

## La vista previa

El panel calcula el valor por ti mientras escribes: **Vista previa de {name} para el elemento
{item}**. Lo calcula la plataforma, con la misma biblioteca que usa una ejecución, sobre los **Datos
de origen**: la última ejecución o una muestra que hayas fijado. Nada se calcula en tu navegador, así
que lo que muestra la vista previa es lo que hará la ejecución.

Hasta que haya datos contra los que calcular, el panel dice **Ejecuta el flujo una vez, o fija una
muestra de {step}, para elegir entre campos reales.** Las vistas previas están limitadas a 60 por
minuto para ti y 600 por minuto para todo el espacio de trabajo; a partir de ahí verás **Demasiadas
vistas previas. Espera un momento.**

## Límites

| Límite | Valor |
|---|---|
| longitud de una expresión | 4.096 caracteres |
| profundidad de anidamiento | 32 |
| trabajo por evaluación | 100.000 unidades |
| tiempo por evaluación | 100 ms |
| cualquier texto que construya | 1 MiB |
| cualquier lista que construya | 10.000 elementos |
| lo que devuelve una vista previa | 64 KiB |

Pasarse de uno de estos es un error normal del paso: *La expresión es demasiado grande o tardó
demasiado.*

```oaf-expression
expr: "{{ item.name }}"
bounds: {"max_length": 8}
error: "expression.limit_exceeded"
```

## Los errores que verás

| Código | Lo que dice el panel |
|---|---|
| `expression.syntax` | La expresión tiene un error en la posición marcada. |
| `expression.field_missing` | Falta en el elemento un campo que la expresión lee. |
| `expression.type_mismatch` | La expresión combina valores de tipos que no encajan. |
| `expression.limit_exceeded` | La expresión es demasiado grande o tardó demasiado. |
| `expression.invalid` | La expresión usa algo que los flujos de trabajo no permiten aquí, como un recorrido sobre un mapa. |

Un nombre que no es uno de los cinco que tienes a mano es un error de sintaxis, y el mensaje dice
qué nombres existen:

```oaf-expression
expr: "customer.name"
error: "expression.syntax"
```

## La versión

El lenguaje tiene una versión, y cada versión publicada de un flujo de trabajo registra la que se
usó al publicarla. Por eso un flujo antiguo sigue funcionando igual cuando más adelante se añade una
función. Se te ofrece la versión más nueva; nunca se aplica a tus espaldas.

## Consulta también

- [Tipos de paso](node-kinds.md): todos los tipos de paso y qué configuraciones aceptan una
  expresión.
- [El paso de código](code-node.md): para los trabajos que una expresión no debe hacer.
- [ADR 0003](../../architecture/adr/0003-expression-language.md): por qué este lenguaje y las reglas
  de arriba tal como las define la arquitectura.

<!-- {% endraw %} -->
