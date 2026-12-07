# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""Every expression example in the builder documentation, evaluated by the real library.

Usage, from the repository root:

    uv run --project <oaf-kernel checkout> python scripts/check_doc_expressions.py docs/builders

The documentation under `docs/builders/` teaches the expression language of ADR 0003. An example
that no longer evaluates as printed is worse than no example: a builder copies it, it fails, and
nothing in this repository said so. So every example is a machine-readable block, and this check
evaluates each one through `oaf_kernel.expressions` -- the same library M09 calls in the
orchestrator and the API previews through. There is no second evaluator here and no reimplementation
of the semantics: a disagreement between this check and the library is always the documentation's
fault.

**The kernel is not pinned here** (the dependency notes): this repository builds nothing and
holds no dependency on `oaf-kernel`. The library is supplied from a checkout at run time, which is
why the command above names one. With no importable library the check prints `NOT RUN` and **fails**
(exit 2): the one thing it must never do is report success because it could not look.

## The blocks

A fenced block tagged `oaf-expression` is one example. Its body is `<key>: <JSON value>` lines, one
per line, `#` comments and blank lines ignored:

    ```oaf-expression
    item: {"id": 42, "customer": {"name": "Ada"}}
    expr: "Order {{ item.id }} for {{ item.customer.name }}"
    text: "Order 42 for Ada"
    ```

`expr` is the text a builder types. Exactly one expectation key says what it produces:

  text   the rendered text of a holed expression (the `expr` must contain `{{`)
  value  the value of one whole CEL expression (the `expr` must NOT contain `{{`, because a hole
         always renders to text, so `value` there could only ever be a string)
  error  the `Problem.code` of the `ExpressionError` it must raise, e.g. `expression.field_missing`

Scope keys are `item`, `items`, `node`, `vars` and `run` (`{"id", "workflow_version",
"started_at"}`); `item_index` names the item in a missing-field message; `bounds` overrides fields of
`Bounds`. Anything else is a failure, so a mistyped key cannot quietly leave an example unchecked.

A fenced block tagged `oaf-scope` holds the same scope keys and sets the default scope for the rest
of that file, so a page's examples read as a series over one sample item. An expression block's own
scope keys override it.

## What else is checked

  twins  every `<name>.md` has `es/<name>.md` carrying the SAME examples, in the same order. The
         prose is translated; the expressions are not, so drift between the two is a defect and this
         is what makes it impossible to introduce silently.
  liquid a page holding `{{` sits inside `{% raw %}` ... `{% endraw %}`. These pages are published
         through Jekyll from `main:/docs`, where `{{ ... }}` is Liquid's own syntax: without the
         guard every example on the published page renders empty, while the file in the repository
         looks perfect. `docs/architecture/adr/0003-expression-language.md` carries the same wrapper.

A run that found no examples at all fails: an empty answer sheet is not a pass, and a renamed
documentation folder would otherwise exit 0 with nothing read.
"""

import json
import re
import sys
from pathlib import Path

# A fenced block, as CommonMark allows one to be written: up to three spaces of indentation, three
# or more backticks or tildes, and a closing fence of the same marker. The first version of this
# matched exactly "```oaf-expression" at the start of a line, which SILENTLY IGNORED an indented
# block, a four-backtick block and a tilde block -- an example nobody checked, in a page that still
# exited 0. ``FENCE_LINE`` below is the guard that makes any such miss loud instead.
EXPR_FENCE = re.compile(
    r"^(?P<indent>[ ]{0,3})(?P<marker>`{3,}|~{3,})oaf-(?P<tag>expression|scope)[ \t]*$"
    r"(?P<body>.*?)"
    r"^[ ]{0,3}(?P=marker)`*~*[ \t]*$",
    re.M | re.S,
)
#: Any line that opens a block of ours, however it is written. Every one must be the start of an
#: ``EXPR_FENCE`` match; one that is not is a block this check would have skipped. A prose mention of
#: ``oaf-expression`` is not a fence line, so it does not trip this.
FENCE_LINE = re.compile(r"^[ \t]*(?:`{3,}|~{3,})[ \t]*oaf-(?:expression|scope)\b.*$", re.M)
RAW_OPEN = re.compile(r"\{%-?\s*raw\s*-?%\}")
RAW_CLOSE = re.compile(r"\{%-?\s*endraw\s*-?%\}")
HOLE = re.compile(r"\{\{")

SCOPE_KEYS = ("item", "items", "node", "vars", "run")
EXPECTATIONS = ("text", "value", "error")
EXPRESSION_KEYS = (*SCOPE_KEYS, *EXPECTATIONS, "expr", "item_index", "bounds")
RUN_KEYS = ("id", "workflow_version", "started_at")

#: The run a block inherits when it names none. Fixed, because expression time is `run.started_at`
#: and there is no `now()` (ADR 0003 point 3): a default that moved would make every example that
#: reads `run` undocumentable.
DEFAULT_RUN = {
    "id": "run_example",
    "workflow_version": 1,
    "started_at": "2026-03-04T09:30:00Z",
}


class BlockError(Exception):
    """A block this check cannot read. Never evaluated, always a failure."""


class Example:
    """One `oaf-expression` block: where it is, what it says, what it must produce."""

    def __init__(self, path: Path, line: int, keys: dict[str, object]) -> None:
        self.path = path
        self.line = line
        self.keys = keys

    @property
    def where(self) -> str:
        return f"{self.path}:{self.line}"

    @property
    def expr(self) -> str:
        return str(self.keys["expr"])

    @property
    def expectation(self) -> tuple[str, object]:
        for name in EXPECTATIONS:
            if name in self.keys:
                return name, self.keys[name]
        raise AssertionError("checked when the block was read")

    def fingerprint(self) -> str:
        """What the Spanish twin must match: the expression, its scope and its expectation, and
        nothing of the prose around it."""
        return json.dumps(self.keys, sort_keys=True, ensure_ascii=False)


# ------------------------------------------------------------------ reading the documentation


def parse_block(body: str) -> dict[str, object]:
    """The `<key>: <JSON value>` lines of one block."""
    keys: dict[str, object] = {}
    for raw in body.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        name, sep, text = line.partition(":")
        name = name.strip()
        if not sep or not name:
            raise BlockError(f"line {line!r} is not '<key>: <JSON value>'")
        if name in keys:
            raise BlockError(f"key {name!r} is given twice")
        try:
            keys[name] = json.loads(text.strip())
        except ValueError as err:
            raise BlockError(f"the value of {name!r} is not JSON: {err}") from None
    return keys


def check_scope_keys(keys: dict[str, object]) -> None:
    if "run" in keys:
        run = keys["run"]
        if not isinstance(run, dict):
            raise BlockError("'run' must be an object")
        for name in run:
            if name not in RUN_KEYS:
                raise BlockError(f"'run.{name}' is not one of {', '.join(RUN_KEYS)}")
    for name in ("item", "node", "vars"):
        if name in keys and not isinstance(keys[name], dict):
            raise BlockError(f"{name!r} must be an object")
    if "items" in keys and not isinstance(keys["items"], list):
        raise BlockError("'items' must be a list")


def check_expression_keys(keys: dict[str, object]) -> None:
    for name in keys:
        if name not in EXPRESSION_KEYS:
            raise BlockError(f"{name!r} is not a key of an expression block")
    if not isinstance(keys.get("expr"), str):
        raise BlockError("'expr' is missing, or is not a JSON string")
    given = [name for name in EXPECTATIONS if name in keys]
    if len(given) != 1:
        raise BlockError(
            f"a block says what it produces with exactly one of {', '.join(EXPECTATIONS)}; "
            f"this one has {len(given)}"
        )
    holed = bool(HOLE.search(str(keys["expr"])))
    if given == ["text"] and not holed:
        raise BlockError("'text' is for an expression with a '{{' hole; use 'value'")
    if given == ["value"] and holed:
        raise BlockError("an expression with a '{{' hole always renders to text; use 'text'")
    if "bounds" in keys and not isinstance(keys["bounds"], dict):
        raise BlockError("'bounds' must be an object")
    if "item_index" in keys and not isinstance(keys["item_index"], int):
        raise BlockError("'item_index' must be a whole number")
    check_scope_keys(keys)


def read_page(path: Path, text: str) -> tuple[list[Example], list[str]]:
    """The examples of one page, and what is wrong with it."""
    examples: list[Example] = []
    problems: list[str] = []
    default: dict[str, object] = {}
    spans = [(m.start(), m.end()) for m in EXPR_FENCE.finditer(text)]
    for opener in FENCE_LINE.finditer(text):
        if not any(start <= opener.start() < end for start, end in spans):
            line = text.count("\n", 0, opener.start()) + 1
            problems.append(
                f"FAIL [fence] {path}:{line} this opens a block of ours that the check could not "
                f"read to its end, so its example would never have been evaluated: "
                f"{opener.group(0).strip()!r}"
            )
    for match in EXPR_FENCE.finditer(text):
        tag, body = match.group("tag"), match.group("body")
        line = text.count("\n", 0, match.start()) + 1
        try:
            keys = parse_block(body)
            if tag == "scope":
                for name in keys:
                    if name not in SCOPE_KEYS:
                        raise BlockError(f"{name!r} is not a key of a scope block")
                check_scope_keys(keys)
                default = keys
                continue
            merged = {**default, **keys}
            check_expression_keys(merged)
            examples.append(Example(path, line, merged))
        except BlockError as err:
            problems.append(f"FAIL [block] {path}:{line} {err}")
    return examples, problems


def liquid_problems(path: Path, text: str) -> list[str]:
    """`{{` outside a `{% raw %}` region: every example blank on the published page."""
    guards = sorted(
        [(m.start(), "open") for m in RAW_OPEN.finditer(text)]
        + [(m.start(), "close") for m in RAW_CLOSE.finditer(text)]
    )
    problems = []
    for hole in HOLE.finditer(text):
        before = [kind for pos, kind in guards if pos < hole.start()]
        if not before or before[-1] != "open":
            line = text.count("\n", 0, hole.start()) + 1
            problems.append(
                f"FAIL [liquid] {path}:{line} '{{{{' is outside a '{{% raw %}}' region, so Jekyll "
                f"renders it as Liquid and the published page shows nothing here"
            )
            break  # one per page is enough to send somebody to the file
    if RAW_OPEN.search(text) and not RAW_CLOSE.search(text):
        problems.append(f"FAIL [liquid] {path} opens '{{% raw %}}' and never closes it")
    return problems


def twin_problems(pages: dict[Path, list[Example]], root: Path) -> list[str]:
    """Every English page has its Spanish twin, carrying the same examples in the same order."""
    problems = []
    english = sorted(p for p in pages if p.parent == root)
    for path in english:
        twin = root / "es" / path.name
        if twin not in pages:
            problems.append(f"FAIL [twins] {twin} is missing (the Spanish twin of {path.name})")
            continue
        here = [e.fingerprint() for e in pages[path]]
        there = [e.fingerprint() for e in pages[twin]]
        if here == there:
            continue
        problems.append(
            f"FAIL [twins] {twin} does not carry the same examples as {path}: "
            f"{len(here)} here, {len(there)} there"
        )
        for i, (a, b) in enumerate(zip(here, there)):
            if a != b:
                problems.append(f"       first difference at example {i + 1}:")
                problems.append(f"         {path.name}: {a}")
                problems.append(f"         es/{twin.name}: {b}")
                break
    spanish = sorted(p for p in pages if p.parent == root / "es")
    for path in spanish:
        if not (root / path.name).exists():
            problems.append(f"FAIL [twins] {path} has no English page at {root / path.name}")
    return problems


# ------------------------------------------------------------------ evaluating the examples


def build_scope(library_module, keys: dict[str, object]):
    run = {**DEFAULT_RUN, **keys.get("run", {})}  # type: ignore[dict-item]
    scope: dict[str, object] = {"run": library_module.RunScope(**run)}
    for name in ("item", "items", "node", "vars"):
        if name in keys:
            scope[name] = keys[name]
    return library_module.Scope(**scope)


def evaluate(library, library_module, example: Example) -> str | None:
    """What is wrong with this example, or `None`."""
    kind, expected = example.expectation
    bounds = library_module.DEFAULT_BOUNDS
    if "bounds" in example.keys:
        bounds = library_module.Bounds(
            **{**library_module.DEFAULT_BOUNDS.model_dump(), **example.keys["bounds"]}
        )
    try:
        scope = build_scope(library_module, example.keys)
    except Exception as err:  # a scope the models refuse is the block's fault
        return f"its scope is not one the library accepts: {type(err).__name__}: {err}"
    index = int(example.keys.get("item_index", 0))  # type: ignore[arg-type]
    try:
        parsed = library.parse(example.expr, bounds)
        got = library.evaluate(parsed, scope, bounds, item_index=index)
    except library_module.ExpressionError as err:
        if kind == "error":
            if err.code == expected:
                return None
            return f"raised {err.code} ({err}), not {expected}"
        return f"raised {err.code}: {err}"
    if kind == "error":
        return f"produced {got!r} instead of raising {expected}"
    if not same_json(got, expected):
        return f"produced {got!r} ({type(got).__name__}), not {expected!r}"
    return None


def same_json(got: object, want: object) -> bool:
    """Equal **and** the same JSON type, at every depth.

    Plain ``==`` is too weak for a documented value: Python makes ``True == 1`` and ``1 == 1.0``,
    and both differences matter here, because a number from an item is a double and a hole renders
    ``true`` and ``1`` differently. Comparing only the top-level type left exactly that hole one
    level down, where a page could claim ``{"x": 1}`` for an actual ``{"x": true}`` and pass.
    """
    if type(got) is not type(want):
        return False
    if isinstance(want, dict):
        return got.keys() == want.keys() and all(  # type: ignore[union-attr]
            same_json(got[k], want[k]) for k in want  # type: ignore[index]
        )
    if isinstance(want, list):
        return len(got) == len(want) and all(  # type: ignore[arg-type]
            same_json(g, w) for g, w in zip(got, want)  # type: ignore[call-overload]
        )
    return bool(got == want)


def load_library():
    """The real library, or `None` and why not."""
    try:
        import oaf_kernel.expressions as module
    except ImportError as err:
        return None, str(err)
    return module, ""


# ------------------------------------------------------------------ the check


def pages_under(paths: list[Path]) -> list[Path]:
    found: list[Path] = []
    for path in paths:
        if path.is_dir():
            found += sorted(path.rglob("*.md"))
        elif path.suffix == ".md":
            found.append(path)
        else:
            raise SystemExit(f"NOT RUN {path} is neither a markdown file nor a directory")
    return found


def main(argv: list[str]) -> int:
    if not argv:
        print(
            "NOT RUN usage: uv run --project <oaf-kernel checkout> python "
            "scripts/check_doc_expressions.py docs/builders"
        )
        return 2
    roots = [Path(a) for a in argv]
    for root in roots:
        if not root.exists():
            print(f"NOT RUN {root} does not exist")
            return 2
    paths = pages_under(roots)
    if not paths:
        print(f"NOT RUN no markdown pages under {', '.join(str(r) for r in roots)}")
        return 2

    pages: dict[Path, list[Example]] = {}
    problems: list[str] = []
    for path in paths:
        text = path.read_text(encoding="utf-8")
        examples, page_problems = read_page(path, text)
        pages[path] = examples
        problems += page_problems
        problems += liquid_problems(path, text)

    for root in roots:
        if root.is_dir():
            problems += twin_problems(pages, root)

    total = sum(len(v) for v in pages.values())
    if total == 0:
        for line in problems:
            print(line)
        print(f"NOT RUN no oaf-expression blocks in {len(paths)} page(s): nothing was checked")
        return 2

    module, why = load_library()
    if module is None:
        # The problems found without the library are still worth printing: a mistyped key or a
        # missing Liquid wrapper is a defect whether or not a kernel checkout was supplied.
        for line in problems:
            print(line)
        print(f"NOT RUN oaf_kernel.expressions cannot be imported: {why}")
        print(
            "         supply a kernel checkout: "
            "uv run --project <oaf-kernel checkout> python scripts/check_doc_expressions.py "
            + " ".join(str(r) for r in roots)
        )
        return 2

    library = module.CelExpressionLibrary()
    passed = 0
    for path in paths:
        for example in pages[path]:
            wrong = evaluate(library, module, example)
            if wrong is None:
                passed += 1
            else:
                problems.append(f"FAIL [example] {example.where} {example.expr!r} {wrong}")

    for line in problems:
        print(line)
    failed = total - passed
    print(
        f"expression examples in {len(paths)} page(s), language {module.LANGUAGE_VERSION} "
        f"— {passed} passed / {failed} failed"
    )
    if problems:
        print(f"FAILED with {len(problems)} problem(s)")
        return 1
    print("PASS every expression example evaluates as written")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
