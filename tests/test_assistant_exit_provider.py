# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""How the assistant exit test picks its live provider and model (#76).

Three phase 3 passes on 24 Nov printed `PUT /v1/model-defaults: 404 model.not_found` for all three
agents. The passes set the key and `OAF_LIVE_MODEL` but not `OAF_LIVE_PROVIDER`, and this script,
alone among the live gates, defaulted that to `anthropic`: an OpenRouter key was tested as
an Anthropic key, refused, and left an empty catalogue that no model name could be found in.

These drive `provider()` against a fake API, so nothing here needs a stack or a key.
"""

from __future__ import annotations

import importlib.util
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("assistant_exit_for_provider",
                                               ROOT / "tests/exit/assistant/run_assistant_exit.py")
exitmod = importlib.util.module_from_spec(_spec)
sys.modules["assistant_exit_for_provider"] = exitmod
_spec.loader.exec_module(exitmod)


def model_info(name: str) -> dict:
    """One catalogue item in the shape oaf-api answers it: `ModelInfo`, built by `_model_info` in
    oaf-api src/oaf_api/m04_providers/service.py, where the name is `model_name`. This fake used to
    say `name` -- the harness's own assumption -- so it agreed with the bug it should have caught,
    and the harness reported "lists no model" against a provider holding hundreds."""
    return {"provider_id": "prv_1", "model_name": name,
            "capabilities": {"chat": True, "tools": True, "vision": False, "embedding": False},
            "context_window": 200000, "embedding_dimensions": None,
            "price_per_input_token": None, "price_per_output_token": None, "price_per_cached_token": None}


class FakeApi:
    """The provider routes as oaf-api answers them: a refused key is `200 {ok: false}`."""

    def __init__(self, kind_of_key: str, models: list[str], page: int = 100) -> None:
        self.kind_of_key, self.models, self.page = kind_of_key, models, page
        self.calls: list[tuple[str, str, object]] = []
        self.kind = ""

    def ok(self, method: str, path: str, body: object | None = None, expect: tuple[int, ...] = (200,)) -> dict:
        self.calls.append((method, path, body))
        if method == "POST" and path == "/v1/providers":
            self.kind = body["kind"]
            return {"id": "prv_1", "models": [model_info(n) for n in self._stored()]}
        if method == "POST" and path.endswith("/test"):
            good = self.kind == self.kind_of_key
            return {"ok": good, "error_code": None if good else "provider.key_rejected",
                    "models_found": len(self._stored())}
        if method == "GET" and "/models?" in path:
            start = int(path.split("cursor=")[1]) if "cursor=" in path else 0
            items = self._stored()[start:start + self.page]
            more = start + self.page < len(self._stored())
            return {"items": [model_info(n) for n in items],
                    "next_cursor": str(start + self.page) if more else None}
        if method == "PUT" and path == "/v1/model-defaults":
            if body["assistant_model"]["model_name"] not in self._stored():
                raise RuntimeError("PUT /v1/model-defaults: 404 model.not_found")
            return {}
        raise AssertionError(f"unexpected call {method} {path}")

    def _stored(self) -> list[str]:
        return self.models if self.kind == self.kind_of_key else []


CATALOGUE = [f"vendor/model-{i}" for i in range(250)] + ["acme/large-2.5", "acme/large-2.5:batch"]


def run(api: FakeApi, **env: str) -> dict:
    clean = {k: v for k, v in os.environ.items() if not k.startswith("OAF_LIVE_")}
    with mock.patch.dict(os.environ, {**clean, **env}, clear=True), mock.patch.object(exitmod, "admit"):
        return exitmod.provider(api, api, "key-not-printed")


class LiveProvider(unittest.TestCase):
    def test_the_default_kind_is_the_fleets_key_kind_like_the_other_live_gates(self) -> None:
        self.assertEqual(exitmod.DEFAULT_LIVE_PROVIDER, "openrouter")
        api = FakeApi("openrouter", CATALOGUE)
        ref = run(api, OAF_LIVE_MODEL="acme/large-2.5")
        self.assertEqual(api.kind, "openrouter")
        self.assertEqual(ref, {"provider_id": "prv_1", "model_name": "acme/large-2.5"})

    def test_an_empty_provider_variable_also_takes_the_default(self) -> None:
        api = FakeApi("openrouter", CATALOGUE)
        run(api, OAF_LIVE_PROVIDER="", OAF_LIVE_MODEL="acme/large-2.5")
        self.assertEqual(api.kind, "openrouter")

    def test_a_refused_key_is_named_before_any_model_is_looked_for(self) -> None:
        # The 24 Nov shape: the key's kind and the provider's kind differ.
        api = FakeApi("openrouter", CATALOGUE)
        with self.assertRaises(RuntimeError) as caught:
            run(api, OAF_LIVE_PROVIDER="anthropic", OAF_LIVE_MODEL="acme/large-2.5")
        self.assertIn("key test failed (provider.key_rejected)", str(caught.exception))
        self.assertNotIn("model.not_found", str(caught.exception))
        self.assertFalse([c for c in api.calls if c[0] == "PUT"], "the defaults were set on a refused key")

    def test_the_model_is_found_past_the_first_page_of_the_catalogue(self) -> None:
        api = FakeApi("openrouter", CATALOGUE)
        self.assertEqual(run(api, OAF_LIVE_MODEL="acme/large-2.5")["model_name"], "acme/large-2.5")
        self.assertGreaterEqual(len([c for c in api.calls if c[0] == "GET"]), 3)

    def test_a_model_the_provider_does_not_list_is_refused_with_its_close_spellings(self) -> None:
        api = FakeApi("openrouter", CATALOGUE)
        with self.assertRaises(RuntimeError) as caught:
            run(api, OAF_LIVE_MODEL="large-2.5")
        message = str(caught.exception)
        self.assertIn("not in the openrouter provider's catalogue of 252 model(s)", message)
        self.assertIn("acme/large-2.5", message)
        self.assertFalse([c for c in api.calls if c[0] == "PUT"])

    def test_without_a_model_the_first_listed_is_used(self) -> None:
        api = FakeApi("openrouter", CATALOGUE)
        self.assertEqual(run(api)["model_name"], "vendor/model-0")

    def test_a_catalogue_with_no_model_is_refused(self) -> None:
        api = FakeApi("openrouter", [])
        with self.assertRaises(RuntimeError) as caught:
            run(api, OAF_LIVE_MODEL="acme/large-2.5")
        self.assertIn("lists no model", str(caught.exception))

    def test_items_without_model_name_are_refused_not_read_as_an_empty_catalogue(self) -> None:
        # The 24 Nov shape: the items were there, and the field the harness read was not.
        api = FakeApi("openrouter", CATALOGUE)
        real = api.ok

        def renamed(method, path, body=None, expect=(200,)):
            out = real(method, path, body, expect)
            if method == "GET" and "/models?" in path:
                out["items"] = [{"name": m["model_name"]} for m in out["items"]]
            return out

        api.ok = renamed
        with self.assertRaises(RuntimeError) as caught:
            run(api, OAF_LIVE_MODEL="acme/large-2.5")
        self.assertIn("no model_name", str(caught.exception))
        self.assertIn("['name']", str(caught.exception))
        self.assertNotIn("lists no model", str(caught.exception))
        self.assertFalse([c for c in api.calls if c[0] == "PUT"])

    def test_the_catalogue_read_is_bounded(self) -> None:
        api = FakeApi("openrouter", [f"m/{i}" for i in range(50)], page=1)
        with mock.patch.object(exitmod, "CATALOGUE_PAGES", 3), self.assertRaises(RuntimeError) as caught:
            run(api, OAF_LIVE_MODEL="m/49")
        self.assertIn("more than 3 pages", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
