# El paso de código

Un paso de **Código** ejecuta un poco de Python que escribes tú, sobre los elementos que le llegan.
Úsalo para las formas que una expresión no puede construir: recorrer una estructura anidada, leer
una hoja de cálculo o crear muchos elementos a partir de uno.

Es Python 3.12. Abre el paso y tu código va en **Origen**; la otra configuración del panel es
**Límite de tiempo, en segundos**.

## Las dos formas

Tu código debe definir una función llamada `run`. Cuál de las dos depende de **Se ejecuta**.

**Una vez por elemento**: se llama una vez por cada elemento y puede devolver un elemento, varios o
ninguno:

```python
def run(item: dict) -> dict | list[dict] | None:
    return {"id": item["id"], "total": item["price"] * item["qty"]}
```

Devolver `None` descarta ese elemento. Devolver una lista convierte un elemento en varios:

```python
def run(item: dict) -> list[dict]:
    return [{"id": item["id"], "line": line} for line in item["lines"]]
```

**Una vez para todos los elementos**: se llama una sola vez, con la lista completa, y devuelve la
lista completa:

```python
def run(items: list[dict]) -> list[dict]:
    total = sum(i["amount"] for i in items)
    return [{**i, "share": i["amount"] / total} for i in items]
```

Cualquier otra cosa es un error de ese paso: *run(item) must return a dict, a list of dicts or
None*, o *run(items) must return a list of dicts*. También lo es un archivo sin `run` dentro, y
devolver algo que no es JSON: un `set`, un `datetime`, un `Decimal`. Conviértelo tú primero.

## No puede llegar a otros servicios

**En un paso de código no hay red.** Ni internet, ni tus propias máquinas, ni la API de la
plataforma. Una petición a cualquiera de ellas falla.

Esto no es una configuración. El código se ejecuta en su propio contenedor de la caja del flujo de
trabajo, con la red desactivada, como un usuario que no posee nada, sobre un sistema de archivos de
solo lectura, sin capacidades y sin ningún token. Es el único paso de un flujo de trabajo que
ejecuta código que no escribió la plataforma, y está sellado justamente por eso.

Para llegar a algo de fuera, usa el paso hecho para eso: **Llamar a una herramienta**, **Enviar un
webhook** o **Enviar un mensaje**. Esos se ejecutan en el otro contenedor de la caja, a través de una
lista de permitidos, con la conexión que elijas.

## Archivos: el ayudante `oaf`

Los elementos llevan los archivos por referencia, nunca por contenido. `import oaf` te da las dos
llamadas que convierten una referencia en bytes y los bytes en una referencia. **Ese es todo el
ayudante**: dos funciones, y el ejecutor del paso rechaza cualquier otra cosa.

```python
import oaf


def run(item: dict) -> dict:
    data = oaf.read_file(item["invoice"])          # bytes
    ref = oaf.write_file("summary.txt", b"ok\n", "text/plain")
    return {"summary": ref}
```

| Llamada | Qué hace |
|---|---|
| `oaf.read_file(ref)` | los bytes de un archivo de esta ejecución, a partir del valor `{"$file": ...}` de un elemento. Como máximo 100 MiB. |
| `oaf.write_file(name, data, content_type="application/octet-stream")` | guarda `data` (bytes, como máximo 100 MiB) como un archivo de esta ejecución y devuelve su referencia, `{"$file", "name", "content_type", "size"}`, para ponerla en un elemento que devuelvas. |

Pon la referencia que devuelve la segunda en un elemento de salida: así es como el paso siguiente ve
el archivo.

## Los paquetes que tienes

Toda la biblioteca estándar de Python y cuatro paquetes instalados en la imagen:

| Paquete | Para |
|---|---|
| `python-dateutil` | fechas que escribió una persona |
| `PyYAML` | leer y escribir YAML |
| `openpyxl` | hojas de cálculo `.xlsx` |
| `pydantic` | comprobar una forma antes de confiar en ella |

**Nada se instala mientras se ejecuta un flujo de trabajo.** Aquí no hay `pip` ni red con la que
llegar a un índice. La lista la fija la versión de la imagen del flujo de trabajo, y un flujo
publicado registra con qué versión se ejecutó, así que los paquetes que tiene debajo no cambian por
su cuenta. Necesitar un quinto paquete es pedir una imagen nueva, no algo que un flujo pueda hacer
por sí mismo.

## Límites

| Límite | Valor |
|---|---|
| tiempo por llamada | **Límite de tiempo, en segundos**: 30 por defecto, 300 como máximo |
| memoria por llamada | 512 MiB |
| el archivo más grande que puede escribir | 100 MiB |
| procesos e hilos, en todo el contenedor de código | 128 |
| lo que puede producir un paso | 10 MB, como en toda la ejecución |
| el código en sí | 65.536 caracteres |
| salida de `print` que se conserva por llamada | 64 KiB |
| traza de error que se conserva | 32 KiB |

**Cada llamada es un proceso nuevo.** Nada de lo que definas en una llamada llega a la siguiente: ni
una caché a nivel de módulo, ni un contador, ni un grupo de conexiones. Cada llamada empieza limpia,
así que nada que hayas dejado atrás puede cambiar la respuesta siguiente. El resto depende de tu
código: si lees un reloj, un número aleatorio o un archivo, un reintento todavía puede salir
distinto.

El límite de tiempo es de reloj y se aplica desde fuera, así que un bucle sin fin se corta en el
límite en vez de seguir corriendo.

## Qué muestra el registro

`print` va al registro del paso, hasta 64 KiB; a partir de ahí el resto se descarta y el registro
dice `[log cut]`. Un fallo muestra también su traza ahí, con tu código como `<code node>`, y cuando
es larga se conserva el final: el final es donde está el error.

**Nunca imprimas un secreto.** El registro se guarda con la ejecución y lo ve cualquiera que pueda
verla.

## Cómo se informa de un fallo

| Qué pasó | El error del paso |
|---|---|
| tu código lanzó una excepción | `code_error`, con la traza |
| se pasó del límite de tiempo | `timeout` |
| no pudo crear otro proceso o hilo | `process_limit` |
| lo que devolvió pasa de 10 MB | `output_too_large` |

Después decide la configuración **Si falla** del paso: **Detener la ejecución**, **Seguir con el
paso siguiente** o **Seguir su conexión de error**.

## Cuándo no usarlo

Un paso de código es lo más lento del lienzo y lo más difícil de leer seis meses después. Para
elegir campos, cambiarles el nombre, filtrar, ordenar y construir texto,
[una expresión](expressions.md) en una conexión o en un paso **Filtrar**, **Ordenar** o **Asignar
campos** hace el mismo trabajo, te muestra una vista previa mientras escribes y se comprueba antes de
publicar el flujo.

## Consulta también

- [Expresiones](expressions.md): la otra forma de dar forma a los datos.
- [Tipos de paso](node-kinds.md): todos los pasos y cuáles se ejecutan en la caja.
- [ADR 0004](../../architecture/adr/0004-code-node-language.md): cómo está construido el entorno
  aislado.
