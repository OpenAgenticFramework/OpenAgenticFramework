# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""Read every GET of an OpenAPI document as one caller, for the exit run's leak scans (glue#36).

Standard library only, and no browser: `e2e/exit_phase1/test_exit_phase1.py` uses it inside the
Playwright image, and `tests/test_exit_scan.py` drives it with a fake API.

**Coverage is part of the result.** A scan that read nothing reports zero hits, which is what a pass
looks like, so `Scan.problems()` lists every operation the scan did not read and the line fails on
any of them:

  - unread:    the request failed or timed out (a stream that never ends counts here); no body;
  - uncovered: a path parameter the scan could not fill with a real value, and could not show
               belongs to an empty collection; or a GET with real values that did not answer 2xx
               (an error body read is not the operation's data read).

The one exception to the last: a 403 whose code is `auth.*` is the caller being refused, which is
what a tenant's scan of another's operator or session-only routes is meant to meet. It reads
nothing, so it is never counted as read either: such operations are listed as `refused`.

Path parameters are filled, in order, from:

  1. the values the run holds (the ids it created);
  2. the first item of the parameter's collection, read as the same caller: the template's own
     prefix (`/v1/teams` for `/v1/teams/{team_id}`) or any GET path whose last segment is the
     parameter's plural (`/v1/agents/{agent_id}/threads` for `thread_id`), itself filled the same way;
  3. an enum the document gives the parameter (`target_kind`).

A parameter can also be declared empty by the caller, with the reason it observed (the run asked
the API to create one and was refused, and nothing else creates one on a fresh install), and the
status that refusal had: a GET of that kind may answer the same status (an operation the release
does not serve yet answers 503 to both), and nothing else but 4xx.

When every collection a parameter could come from was read and is empty, there is no real value to
read: the operation is still requested, with an id that cannot exist, its body scanned, and it must
answer 4xx. Such operations are listed as `probed_absent`, never hidden.
"""

from __future__ import annotations

import json
import re
from typing import Callable

ABSENT = "0" * 32
Getter = Callable[[str], "tuple[int, str, dict]"]


def get_operations(document: dict) -> list[tuple[str, str, dict]]:
    """(operationId, path template, {path parameter: schema}) of every GET, in document order."""
    out = []
    for path, item in (document.get("paths") or {}).items():
        op = (item or {}).get("get")
        if not isinstance(op, dict):
            continue
        params = {}
        for p in [*(item.get("parameters") or []), *(op.get("parameters") or [])]:
            if isinstance(p, dict) and p.get("in") == "path":
                params[p.get("name")] = p.get("schema") or {}
        out.append((op.get("operationId") or path, path, params))
    return out


def names_in(template: str) -> list[str]:
    return re.findall(r"{([^}]+)}", template)


def fill(template: str, values: dict[str, str]) -> str | None:
    if any(n not in values for n in names_in(template)):
        return None
    return re.sub(r"{([^}]+)}", lambda m: values[m.group(1)], template)


def _code(text: str) -> str:
    try:
        body = json.loads(text)
    except ValueError:
        return ""
    if isinstance(body, dict) and isinstance(body.get("error"), dict):
        return str(body["error"].get("code") or "")
    return ""


def _v1(path: str) -> str:
    return path if path.startswith("/v1/") else "/v1" + path


class Scan:
    def __init__(self) -> None:
        self.read: dict[str, tuple[int, str]] = {}
        self.unread: list[str] = []
        self.uncovered: dict[str, str] = {}
        self.probed_absent: list[str] = []
        self.refused: list[str] = []
        self.anomalies: list[str] = []

    def hits(self, needle: str) -> list[str]:
        return [op for op, (_, text) in self.read.items() if needle and needle in text]

    def problems(self) -> list[str]:
        out = [f"{op}: unread" for op in self.unread]
        out += [f"{op}: not covered ({why})" for op, why in self.uncovered.items()]
        out += self.anomalies
        return out


class Resolver:
    """Fills path parameters as the module docstring says. Collection reads are cached."""

    def __init__(self, operations: list[tuple[str, str, dict]], get: Getter, values: dict[str, str],
                 empty: dict[str, tuple[str, int]] | None = None) -> None:
        self.empty = dict(empty or {})
        self.templates = [t for _, t, _ in operations]
        self.schemas = {name: schema for _, _, ps in operations for name, schema in ps.items()}
        self.get = get
        self.values = dict(values)
        self.cache: dict[str, list[dict] | None] = {}

    def _items(self, path: str) -> list[dict] | None:
        if path not in self.cache:
            status, text, _ = self.get(_v1(path))
            items = None
            if status == 200:
                try:
                    body = json.loads(text)
                except ValueError:
                    body = None
                if isinstance(body, dict) and isinstance(body.get("items"), list):
                    items = [i for i in body["items"] if isinstance(i, dict)]
                elif isinstance(body, list):
                    items = [i for i in body if isinstance(i, dict)]
            self.cache[path] = items
        return self.cache[path]

    def _collections(self, template: str, param: str) -> list[str]:
        out = []
        marker = "/{" + param + "}"
        if marker in template:
            prefix = template[: template.index(marker)]
            if prefix in self.templates:
                out.append(prefix)
        stem = param[:-3] if param.endswith("_id") else param
        for t in self.templates:
            last = t.rstrip("/").rsplit("/", 1)[-1]
            if last in (stem + "s", stem + "es") and t not in out and "{" + param + "}" not in t:
                out.append(t)
        return out

    def resolve(self, template: str, param: str, depth: int = 0) -> tuple[str, str]:
        """('value', v) | ('empty', why) | ('unknown', why)."""
        if param in self.values:
            return "value", self.values[param]
        if param in self.empty:
            return "empty", self.empty[param][0]
        enum = (self.schemas.get(param) or {}).get("enum")
        if enum:
            choice = "provider" if "provider" in enum and "provider_id" in self.values else enum[0]
            self.values[param] = choice
            return "value", choice
        if param == "target_id" and self.values.get("target_kind") == "provider" and "provider_id" in self.values:
            return "value", self.values["provider_id"]
        if depth > 3:
            return "unknown", "too deep"
        candidates = self._collections(template, param)
        if not candidates:
            return "unknown", f"no collection lists {param}"
        all_empty = True
        for cand in candidates:
            sub, empty_parent = {}, False
            for name in names_in(cand):
                kind, v = self.resolve(cand, name, depth + 1)
                if kind == "value":
                    sub[name] = v
                elif kind == "empty":
                    empty_parent = True
                    break
                else:
                    all_empty = False
                    break
            if empty_parent:
                continue
            path = fill(cand, sub)
            if path is None:
                continue
            items = self._items(path)
            if items is None:
                all_empty = False
                continue
            for item in items:
                v = item.get(param) or item.get("id")
                if isinstance(v, str) and v:
                    self.values[param] = v
                    return "value", v
        if all_empty:
            return "empty", f"every collection of {param} is empty: {', '.join(candidates)}"
        return "unknown", f"{param}: a collection of it could not be read"


def run_scan(document: dict, get: Getter, values: dict[str, str],
             empty: dict[str, tuple[str, int]] | None = None) -> Scan:
    ops = get_operations(document)
    resolver = Resolver(ops, get, values, empty)
    scan = Scan()
    for op_id, template, _ in ops:
        filled: dict[str, str] = {}
        absent = False
        also = {(empty or {})[n][1] for n in names_in(template) if n in (empty or {})}
        why = ""
        for name in names_in(template):
            kind, v = resolver.resolve(template, name)
            if kind == "value":
                filled[name] = v
            elif kind == "empty":
                filled[name] = f"{name.split('_')[0][:3]}_{ABSENT}"
                absent = True
            else:
                why = v
                break
        if why:
            scan.uncovered[op_id] = why
            continue
        status, text, headers = get(_v1(fill(template, filled)))
        if status < 0:
            scan.unread.append(op_id)
            continue
        scan.read[op_id] = (status, text + "\n" + json.dumps(headers))
        if not absent and not 200 <= status < 300:
            if status == 403 and _code(text).startswith("auth."):
                scan.refused.append(op_id)
            else:
                scan.uncovered[op_id] = f"answered {status} {_code(text)}"
            del scan.read[op_id]
            continue
        if absent:
            scan.probed_absent.append(op_id)
            if not (400 <= status < 500 or status in also):
                scan.anomalies.append(f"{op_id}: answered {status} for an id that cannot exist")
    return scan
