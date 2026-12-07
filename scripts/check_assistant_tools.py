# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""The assistant's tools, the box that carries them and the kernels that read them agree. Usage:

    python3 -I scripts/check_assistant_tools.py release.yaml <oaf-kernel checkout> --box <oaf-box checkout>
    python3 -I scripts/check_assistant_tools.py release.yaml <oaf-kernel checkout> --box-manifest <file>

**What went wrong (3 Dec 2026).** glue#751 pinned box 9165e7e, whose ``oaf/assistant`` 0.6.0 adds the
tool ``recipes.find``, while the orchestrator still pinned kernel c9a5643, which does not list it.
The api (kernel 51cd737) served every assistant definition with ``recipes.find`` in
``platform_tools``; the orchestrator parsed it with its own kernel's ``AssistantDefinition``, whose
validator refuses a tool missing from ``ASSISTANT_TOOLS`` ("not a platform-provided tool of
section 3"), and every assistant run ended ``engine_spec_invalid``. Every gate was green, because
none starts an assistant turn. Fixed by oaf-orchestrator#204 and glue#752.

**What the api serves.** oaf-api ``m15_assistant/definition.py`` (5dbed31): ``platform_tools`` is
every entry of the api kernel's ``ASSISTANT_TOOLS`` whose owning package tool (the
``ASSISTANT_PACKAGE_TOOLS`` entry it equals or is a ``<tool>.`` step of) the run pins, plus every
entry no package tool owns; the pins are the stored ``oaf/assistant`` copy's tools. That copy is the
one oaf-box builds at ``release.yaml``'s ``box`` commit, so its manifest
(``src/oaf_box/assistant_tools/oaf-extension.json``) decides the pins.

**Who reads it** (``READERS``): the pieces that validate an ``AssistantDefinition`` with their own
kernel. Found by reading each repository at its pinned commit on 3 Dec 2026: oaf-api (builds and
validates it, ``m15_assistant/definition.py``, ``service.py``) and oaf-orchestrator (parses the
api's answer, ``clients.py``, ``engine/boxspec.py``). oaf-engines imports only the turn budgets from
``m15_assistant`` and receives an ``EngineRunSpec``; oaf-box imports no ``m15_assistant`` name;
oaf-runner and oaf-triggers import none. **This list is a reading, not a derivation**: this check
cannot see a new reader, because it has no checkout of the pieces' repositories. A repository that
starts parsing ``AssistantDefinition`` belongs here.

Five rules, each printed as ``PASS rule N ...`` or ``FAIL rule N ...``. Rules 1, 2, 4 and 5 are
about every reader other than the api: the api validates with the kernel it serves from, so it agrees
with itself by construction and a line saying so could never fail.

* **rule 1** -- every ``platform_tools`` entry the api serves with this box is in the reader
  kernel's ``ASSISTANT_TOOLS``, wrapping the same operation (the validator's own test). The
  3 Dec pair fails here.
* **rule 2** -- the reader kernel's ``ASSISTANT_PACKAGE_TOOLS`` picks out of those entries exactly
  the tools the api pins (``tool_pins pins exactly the package tools of platform_tools``).
* **rule 3** -- (the api) every package tool the api requires (``ASSISTANT_PACKAGE_TOOLS`` less
  ``OPTIONAL_PACKAGE_TOOLS``) is in the box's manifest; otherwise every conversation is
  ``platform.unavailable``.
* **rule 4** -- every approval setting the api serves (its ``ASSISTANT_DRAFT_TOOLS`` among the pins,
  ``draft_tool_settings``) names a tool in the reader kernel's ``ASSISTANT_DRAFT_TOOLS``
  (``_settings_name_pinned_tools``).
* **rule 5** -- the reader kernel's ``AssistantDefinition`` declares every field the api kernel's
  does: the model is ``extra="forbid"``. Fields of the nested types (``ToolUseSetting``,
  ``AgentLimits``, ``ModelRef`` ...) are not compared.

**How the kernel is read.** ``git show <rev>:src/oaf_kernel/contracts/m15_assistant.py`` at each
reader's ``kernel:`` commit (a bare ``X.Y.Z`` reads the tag ``vX.Y.Z``), and the module-level
assignments evaluated from its syntax tree: literals, names, ``frozenset``/``set``/``dict`` of one,
``.values()``/``.keys()``, ``| - &`` and ``NAME.update(...)``. Anything else that assigns or mutates
a name this check needs makes that name unreadable, and the check says ``NOT RUN`` rather than
guessing: an import binding it, a change in place anywhere in the file (function and method bodies
included, since this check does not follow calls), handing it on by reference (an alias, an
argument to anything but a pure built-in, a container, a ``return``), whatever its type, and any
call of ``globals``, ``vars``, ``setattr``, ``exec`` and the like. The ``kernel:`` values are the ones ``release.yaml`` records (the dependents job verifies
they are real kernel commits); whether an image was really built at that kernel only the image knows.

**Where the box manifest comes from.** ``--box`` reads it from an oaf-box checkout at the ``box``
commit. ``--box-manifest`` reads a JSON file ``{"commit": <40 hex>, "manifest": {...}}``, which CI
extracts from the pinned engines-minimal image (it installs oaf-box at the ``box`` commit; the
commit is the installed distribution's ``direct_url.json``); the commit must be the ``box`` piece's.

**Exit status.** 0 every rule passed; 1 a rule failed; 2 the check could not look (``NOT RUN``).
``NOT RUN`` fails like ``FAIL``. Standard library and the ``git`` binary only.
"""

import argparse
import ast
import json
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from gen_compose import ManifestError, kernel_rev, kernel_tag, parse_manifest  # noqa: E402

#: The pieces whose kernel validates an AssistantDefinition (module docstring, "Who reads it").
#: The api is the server; every other reader must accept what it serves.
SERVER = "api"
READERS = ("api", "orchestrator")
BOX = "box"
M15 = "src/oaf_kernel/contracts/m15_assistant.py"
BOX_MANIFEST = "src/oaf_box/assistant_tools/oaf-extension.json"
#: Needed from every reader's kernel; OPTIONAL_PACKAGE_TOOLS only from the api's, and a kernel that
#: predates it (before OpenAgenticFramework#743) has no optional tools.
NEEDED = ("ASSISTANT_TOOLS", "ASSISTANT_PACKAGE_TOOLS", "ASSISTANT_DRAFT_TOOLS")
DEFINITION = "AssistantDefinition"
OPTIONAL = "OPTIONAL_PACKAGE_TOOLS"
SHA = re.compile(r"[0-9a-f]{40}")


class NotRun(Exception):
    """The check could not look; the message says what it could not read."""


# ------------------------------------------------------------------ the kernel, from its syntax


#: Methods that read a dict or a set and change nothing. A call of any other method on a name, at
#: import time, may change it.
_READS = frozenset({"get", "keys", "values", "items", "copy", "union", "intersection", "difference",
                    "issubset", "issuperset", "isdisjoint", "symmetric_difference", "compile", "count",
                    "index", "fullmatch", "match"})


def _walk_import_time(node: ast.AST):
    """Every node that runs when the module is imported: function and lambda bodies are skipped
    (their decorators and default values are not)."""
    stack = [node]
    while stack:
        n = stack.pop()
        yield n
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
            stack.extend(n.decorator_list)
            stack.extend(d for d in (*n.args.defaults, *n.args.kw_defaults) if d is not None)
            continue
        if isinstance(n, ast.Lambda):
            continue
        stack.extend(ast.iter_child_nodes(n))


#: Calls through which a module can change any of its names without naming them.
_REFLECTIVE = frozenset({"globals", "vars", "locals", "setattr", "delattr", "exec", "eval", "__import__"})

#: Calls that read their arguments and keep no reference to them.
_PURE_CALLS = frozenset({"frozenset", "set", "dict", "tuple", "list", "sorted", "len", "isinstance"})


def _anywhere(tree: ast.Module) -> tuple[dict[str, int], dict[str, int]]:
    """Over the WHOLE file, method and function bodies included (a function may be called at
    import, and this check does not follow calls): the names something changes in place, and the
    names handed on by reference -- bound to another name, passed to a call other than a pure one,
    returned or put in a container -- through which something else could change them, whatever
    their type. Each maps to
    the first line it happens on. The module-level ``NAME.update(<dict>)`` this check evaluates is
    neither, for NAME or for its argument."""
    parent: dict[ast.AST, ast.AST] = {}
    for n in ast.walk(tree):
        for c in ast.iter_child_nodes(n):
            parent[c] = n
    evaluated = {
        id(node.value) for node in tree.body
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Call)
        and isinstance(node.value.func, ast.Attribute) and node.value.func.attr == "update"
        and isinstance(node.value.func.value, ast.Name)
    }
    changed: dict[str, int] = {}
    escaped: dict[str, int] = {}
    for n in ast.walk(tree):
        line = getattr(n, "lineno", 0)
        if isinstance(n, ast.Global):
            for name in n.names:
                changed.setdefault(name, line)
        elif (isinstance(n, (ast.Subscript, ast.Attribute)) and isinstance(n.ctx, (ast.Store, ast.Del))
              and isinstance(n.value, ast.Name)):
            changed.setdefault(n.value.id, line)
        elif (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and isinstance(n.func.value, ast.Name)
              and n.func.attr not in _READS and id(n) not in evaluated):
            changed.setdefault(n.func.value.id, line)
        elif isinstance(n, ast.AugAssign) and isinstance(n.target, ast.Name):
            changed.setdefault(n.target.id, line)
        elif isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load):
            up = parent.get(n)
            if isinstance(up, ast.Attribute):
                continue  # NAME.attr: a read, or a method call judged above
            if isinstance(up, ast.Call) and n in up.args:
                if id(up) in evaluated:
                    continue
                if isinstance(up.func, ast.Name) and up.func.id in _PURE_CALLS:
                    continue
                escaped.setdefault(n.id, line)
            elif isinstance(up, ast.keyword) or isinstance(up, (ast.Return, ast.Yield, ast.YieldFrom,
                                                                  ast.List, ast.Tuple, ast.Set, ast.Starred,
                                                                  ast.NamedExpr, ast.arguments)):
                escaped.setdefault(n.id, line)
            elif isinstance(up, (ast.Assign, ast.AnnAssign)) and up.value is n:
                escaped.setdefault(n.id, line)
            elif isinstance(up, ast.Dict) and any(v is n and k is not None for k, v in zip(up.keys, up.values)):
                escaped.setdefault(n.id, line)
    return changed, escaped


class _Unreadable:
    def __init__(self, why: str) -> None:
        self.why = why


class _Eval:
    """Module-level values of one source file, from its syntax tree only (never executed)."""

    def __init__(self, source: str) -> None:
        self.env: dict[str, object] = {}
        tree = ast.parse(source)
        self.changed, self.escaped = _anywhere(tree)
        self.reflective = next(
            ((n.func.id, n.lineno) for n in ast.walk(tree)
             if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in _REFLECTIVE),
            None,
        )
        for node in tree.body:
            self._statement(node)

    def get(self, name: str) -> object:
        value = self.env.get(name, _Unreadable(f"{name} is not assigned at module level"))
        if isinstance(value, _Unreadable):
            raise NotRun(value.why)
        if name in self.changed:
            raise NotRun(f"{name} is changed on line {self.changed[name]}, which this check does not "
                         "evaluate (in a function, or through a statement it does not read)")
        # Every value, not only a dict: the source may build a mutable set with set(...), which this
        # reader models as a frozenset, and change it through the other reference.
        if name in self.escaped:
            raise NotRun(f"{name} is handed on by reference on line {self.escaped[name]}, so something "
                         "this check does not evaluate may change it")
        if self.reflective:
            raise NotRun(f"the module calls {self.reflective[0]}() on line {self.reflective[1]}, through "
                         "which any name may change")
        return value

    def _statement(self, node: ast.stmt) -> None:
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            # An import binds names: whatever they held before is not what they hold now.
            for alias in node.names:
                if alias.name == "*":
                    for name in list(self.env):
                        self.env[name] = _Unreadable(f"{name} may be rebound by the * import on line {node.lineno}")
                else:
                    bound = alias.asname or alias.name.split(".")[0]
                    self.env[bound] = _Unreadable(f"{bound} is bound by an import on line {node.lineno}")
            return
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Pass)):
            return
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant):
            return  # a docstring
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            self._assign(node.targets[0].id, node.value, node.lineno)
            return
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.value is not None:
            self._assign(node.target.id, node.value, node.lineno)
            return
        call = node.value if isinstance(node, ast.Expr) else None
        if (isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute)
                and isinstance(call.func.value, ast.Name) and call.func.attr == "update"
                and len(call.args) == 1 and not call.keywords):
            name = call.func.value.id
            target = self.env.get(name)
            try:
                extra = self._expr(call.args[0])
                if not isinstance(target, dict) or not isinstance(extra, dict):
                    raise NotRun(f"{name}.update(...) on line {node.lineno} is not a dict update")
                target.update(extra)
            except NotRun as exc:
                self.env[name] = _Unreadable(f"{name}.update(...) on line {node.lineno}: {exc}")
            return
        # Anything else: every name it stores to, deletes, assigns an item or attribute of, or
        # calls a method on that is not a read becomes unreadable. A class body runs at import and
        # is walked; the bodies of its methods do not run at import and are not.
        for sub in _walk_import_time(node):
            touched = None
            if isinstance(sub, ast.Name) and isinstance(sub.ctx, (ast.Store, ast.Del)):
                touched = sub.id
            elif (isinstance(sub, (ast.Subscript, ast.Attribute)) and isinstance(sub.ctx, (ast.Store, ast.Del))
                  and isinstance(sub.value, ast.Name)):
                touched = sub.value.id
            elif (isinstance(sub, ast.Call) and isinstance(sub.func, ast.Attribute)
                  and isinstance(sub.func.value, ast.Name) and sub.func.attr not in _READS):
                touched = sub.func.value.id
            elif isinstance(sub, ast.ClassDef):
                touched = sub.name
            if touched is not None:
                self.env[touched] = _Unreadable(
                    f"{touched} is changed on line {node.lineno} in a way this check does not read"
                )

    def _assign(self, name: str, value: ast.expr, line: int) -> None:
        try:
            self.env[name] = self._expr(value)
        except NotRun as exc:
            self.env[name] = _Unreadable(f"{name} (line {line}): {exc}")

    def _expr(self, node: ast.expr) -> object:
        if isinstance(node, ast.Constant) and isinstance(node.value, (str, int)):
            return node.value
        if isinstance(node, ast.Name):
            return self.get(node.id)
        if isinstance(node, (ast.Set, ast.List, ast.Tuple)):
            items = [self._expr(e) for e in node.elts]
            return frozenset(items) if isinstance(node, ast.Set) else tuple(items)
        if isinstance(node, ast.Dict):
            out: dict = {}
            for k, v in zip(node.keys, node.values):
                if k is None:
                    inner = self._expr(v)
                    if not isinstance(inner, dict):
                        raise NotRun("** of something that is not a dict")
                    out.update(inner)
                else:
                    out[self._expr(k)] = self._expr(v)
            return out
        if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.BitOr, ast.Sub, ast.BitAnd)):
            a, b = self._expr(node.left), self._expr(node.right)
            if isinstance(a, dict) and isinstance(b, dict) and isinstance(node.op, ast.BitOr):
                return {**a, **b}
            if not isinstance(a, frozenset) or not isinstance(b, frozenset):
                raise NotRun(f"a set operation on line {node.lineno} on something that is not a set")
            return {ast.BitOr: a | b, ast.Sub: a - b, ast.BitAnd: a & b}[type(node.op)]
        if isinstance(node, ast.Call) and not node.keywords:
            f = node.func
            if isinstance(f, ast.Attribute) and f.attr in ("values", "keys") and not node.args:
                d = self._expr(f.value)
                if not isinstance(d, dict):
                    raise NotRun(f".{f.attr}() of something that is not a dict")
                return tuple(d.values() if f.attr == "values" else d.keys())
            if isinstance(f, ast.Name) and f.id in ("frozenset", "set", "dict", "tuple") and len(node.args) <= 1:
                arg = self._expr(node.args[0]) if node.args else ()
                if f.id == "dict":
                    if not isinstance(arg, dict):
                        raise NotRun("dict(...) of something that is not a dict")
                    return dict(arg)
                if isinstance(arg, (dict, frozenset, tuple)):
                    return frozenset(arg) if f.id in ("frozenset", "set") else tuple(arg)
        raise NotRun(f"line {getattr(node, 'lineno', '?')}: an expression this check does not read "
                     f"({type(node).__name__})")


def definition_fields(source: str) -> frozenset:
    """The field names of ``class AssistantDefinition``: its annotated class-level names. The model
    is ``extra="forbid"``, so a reader refuses a field it does not declare."""
    classes = [n for n in ast.parse(source).body if isinstance(n, ast.ClassDef) and n.name == DEFINITION]
    if len(classes) != 1:
        raise NotRun(f"m15_assistant.py defines class {DEFINITION} {len(classes)} times, not once")
    fields = frozenset(n.target.id for n in classes[0].body
                       if isinstance(n, ast.AnnAssign) and isinstance(n.target, ast.Name))
    if not fields:
        raise NotRun(f"{DEFINITION} declares no field this check can read")
    return fields


def kernel_sets(source: str, optional: bool) -> dict:
    """``ASSISTANT_TOOLS`` (tool -> operation), ``ASSISTANT_PACKAGE_TOOLS`` and, when asked,
    ``OPTIONAL_PACKAGE_TOOLS`` of one m15_assistant.py source."""
    try:
        e = _Eval(source)
    except SyntaxError as exc:
        raise NotRun(f"m15_assistant.py does not parse: {exc}") from None
    out = {name: e.get(name) for name in NEEDED}
    if not isinstance(out["ASSISTANT_TOOLS"], dict) or not all(
        isinstance(k, str) and isinstance(v, str) for k, v in out["ASSISTANT_TOOLS"].items()
    ):
        raise NotRun("ASSISTANT_TOOLS is not a map of tool name to operation id")
    for name in ("ASSISTANT_PACKAGE_TOOLS", "ASSISTANT_DRAFT_TOOLS"):
        if not isinstance(out[name], frozenset):
            raise NotRun(f"{name} is not a set")
    out["fields"] = definition_fields(source)
    if optional:
        out[OPTIONAL] = e.get(OPTIONAL) if OPTIONAL in e.env else frozenset()
        if not isinstance(out[OPTIONAL], frozenset):
            raise NotRun(f"{OPTIONAL} is not a set")
    return out


# ------------------------------------------------------------------------------- the rules


def served(api: dict, box_tools: frozenset) -> dict[str, str]:
    """``platform_tools`` as the api serves it with a box carrying ``box_tools``."""
    package = api["ASSISTANT_PACKAGE_TOOLS"]
    out = {}
    for name, op in api["ASSISTANT_TOOLS"].items():
        owner = next((t for t in sorted(package) if name == t or name.startswith(t + ".")), None)
        if owner is None or owner in box_tools:
            out[name] = op
    return out


def check(kernels: dict[str, dict], short: dict[str, str], box_tools: frozenset, box_label: str
          ) -> list[str]:
    """Result lines (``PASS ...`` / ``FAIL ...``) for the readers' kernel sets."""
    api = kernels[SERVER]
    platform = served(api, box_tools)
    pins = frozenset(platform) & api["ASSISTANT_PACKAGE_TOOLS"]
    settings = api["ASSISTANT_DRAFT_TOOLS"] & pins
    lines = []
    # The api reads with the kernel it serves from, so it agrees with itself by construction: the
    # rules below are about every OTHER reader.
    for reader in (r for r in READERS if r != SERVER):
        k, at = kernels[reader], f"{reader} (kernel {short[reader]})"
        unknown = sorted(t for t, op in platform.items() if k["ASSISTANT_TOOLS"].get(t) != op)
        if unknown:
            lines.append(
                f"FAIL rule 1 {at}: does not know {', '.join(repr(t) for t in unknown)}, which the "
                f"api (kernel {short[SERVER]}) serves with {box_label}; every assistant run would "
                f"end engine_spec_invalid"
            )
        else:
            lines.append(f"PASS rule 1 {at}: knows all {len(platform)} tools the api serves with {box_label}")
        picked = frozenset(platform) & k["ASSISTANT_PACKAGE_TOOLS"]
        if picked != pins:
            diff = sorted(picked ^ pins)
            lines.append(
                f"FAIL rule 2 {at}: its package tools pick {len(picked)} of the served tools, the api "
                f"pins {len(pins)} (differing: {', '.join(diff)}); every assistant run would end "
                f"engine_spec_invalid"
            )
        else:
            lines.append(f"PASS rule 2 {at}: picks exactly the {len(pins)} tools the api pins")
        refused = sorted(settings - k["ASSISTANT_DRAFT_TOOLS"])
        if refused:
            lines.append(
                f"FAIL rule 4 {at}: refuses the approval setting the api (kernel {short[SERVER]}) "
                f"serves for {', '.join(refused)}, not a draft tool there; every assistant run would "
                f"end engine_spec_invalid"
            )
        else:
            lines.append(f"PASS rule 4 {at}: accepts the {len(settings)} approval settings the api serves")
        extra = sorted(api["fields"] - k["fields"])
        if extra:
            lines.append(
                f"FAIL rule 5 {at}: {DEFINITION} has no field {', '.join(extra)}, which the api "
                f"(kernel {short[SERVER]}) may send, and refuses extra fields; every assistant run "
                f"would end engine_spec_invalid"
            )
        else:
            lines.append(f"PASS rule 5 {at}: declares every {DEFINITION} field the api's does")
    missing = sorted(api["ASSISTANT_PACKAGE_TOOLS"] - api[OPTIONAL] - box_tools)
    if missing:
        lines.append(
            f"FAIL rule 3 api (kernel {short[SERVER]}): {box_label} lacks {', '.join(missing)}, "
            f"which the api requires; every conversation would be platform.unavailable"
        )
    else:
        lines.append(f"PASS rule 3 api (kernel {short[SERVER]}): {box_label} carries every tool the api requires")
    return lines


# --------------------------------------------------------------------------------- reading


def _git(checkout: Path, *args: str) -> str:
    try:
        r = subprocess.run(["git", "-C", str(checkout), *args], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise NotRun(f"git {' '.join(args)}: {exc}") from None
    if r.returncode != 0:
        raise NotRun(f"git -C {checkout} {' '.join(args)}: {r.stderr.strip() or 'failed'}")
    return r.stdout


def _toplevel(checkout: Path) -> None:
    # git searches parent directories: a missing checkout inside another repository would answer
    # from that repository. It must be its own top level.
    top = _git(checkout, "rev-parse", "--show-toplevel").strip()
    if Path(top).resolve() != checkout.resolve():
        raise NotRun(f"{checkout} is not the top level of a git repository")


def box_tools_from_manifest(manifest: object, where: str) -> frozenset:
    if not isinstance(manifest, dict) or manifest.get("name") != "oaf/assistant":
        raise NotRun(f"{where} is not oaf/assistant's manifest")
    tools = manifest.get("tools")
    # A tool with no integer schema_version is not one the api can pin, so it is not counted.
    if not isinstance(tools, list) or not tools or not all(
        isinstance(t, dict) and isinstance(t.get("name"), str) and type(t.get("schema_version")) is int
        for t in tools
    ):
        raise NotRun(f"{where} has no list of named tools each with an integer schema_version")
    return frozenset(t["name"] for t in tools)


def read_box(args: argparse.Namespace, commit: str) -> tuple[frozenset, str]:
    if args.box:
        _toplevel(args.box)
        manifest = json.loads(_git(args.box, "show", f"{commit}:{BOX_MANIFEST}"))
        version = manifest.get("version") if isinstance(manifest, dict) else None
        return box_tools_from_manifest(manifest, f"oaf-box {commit[:7]}"), f"oaf/assistant {version} from box {commit[:7]}"
    try:
        data = json.loads(args.box_manifest.read_text())
    except (OSError, ValueError) as exc:
        raise NotRun(f"--box-manifest {args.box_manifest}: {exc}") from None
    if not isinstance(data, dict) or not SHA.fullmatch(str(data.get("commit", ""))):
        raise NotRun(f"--box-manifest {args.box_manifest} names no 40-hex commit")
    if data["commit"] != commit:
        raise NotRun(f"--box-manifest was read from oaf-box {data['commit'][:7]}, release.yaml's box is {commit[:7]}")
    manifest = data.get("manifest")
    version = manifest.get("version") if isinstance(manifest, dict) else None
    return box_tools_from_manifest(manifest, str(args.box_manifest)), f"oaf/assistant {version} from box {commit[:7]}"


def run(args: argparse.Namespace) -> list[str]:
    try:
        manifest = parse_manifest(args.release.read_text())
    except (ManifestError, OSError) as exc:
        raise NotRun(f"{args.release}: {exc}") from None
    pieces = manifest["pieces"]
    for name in (*READERS, BOX):
        if name not in pieces or pieces[name].get("kernel", "none") == "none":
            raise NotRun(f"release.yaml has no piece {name!r} with a kernel")
    commit = str(pieces[BOX].get("commit", ""))
    if not SHA.fullmatch(commit):
        raise NotRun("release.yaml's box piece names no 40-hex commit")
    box_tools, box_label = read_box(args, commit)
    _toplevel(args.kernel)
    kernels, short = {}, {}
    for reader in READERS:
        value = pieces[reader]["kernel"]
        rev = kernel_rev(value) or f"v{kernel_tag(value)}"
        short[reader] = rev[:7] if SHA.fullmatch(rev) else rev
        try:
            kernels[reader] = kernel_sets(_git(args.kernel, "show", f"{rev}:{M15}"), optional=reader == SERVER)
        except NotRun as exc:
            raise NotRun(f"{reader}'s kernel {short[reader]}: {exc}") from None
    return check(kernels, short, box_tools, box_label)


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("release", type=Path)
    p.add_argument("kernel", type=Path, help="an oaf-kernel checkout holding every pinned kernel commit")
    src = p.add_mutually_exclusive_group(required=True)
    src.add_argument("--box", type=Path, help="an oaf-box checkout holding the box commit")
    src.add_argument("--box-manifest", type=Path, help='{"commit": ..., "manifest": {...}} read from the box image')
    args = p.parse_args(argv)
    try:
        lines = run(args)
    except NotRun as exc:
        print(f"NOT RUN the assistant tools check: {exc}")
        return 2
    for line in lines:
        print(line)
    return 1 if any(line.startswith("FAIL") for line in lines) else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
