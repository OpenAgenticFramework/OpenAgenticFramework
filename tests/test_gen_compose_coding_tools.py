"""`gen_compose.py --coding-tools FILE`: an install's added coding tools as engine pieces."""

import copy
import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"


def _load(name: str):
    sys.path.insert(0, str(SCRIPTS))
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


gen = _load("gen_compose")
DIGEST = "ab" * 32
IMAGE = f"localhost:5055/oaf-coding-tool-qwen-code@sha256:{DIGEST}"


def _engine_a() -> str:
    return gen.load(str(ROOT / "release.yaml"))["pieces"]["engines-opencode"]["image"]


def tool(name="qwen-code", version="0.30.0", image=IMAGE, built_on=None, engine_id=None) -> dict:
    digest = image.rsplit("@", 1)[1]
    return {
        "name": name,
        "piece": f"coding-tool-{name}-{version.replace('.', '-')}",
        "image": image,
        "built_on": built_on or _engine_a(),
        "descriptor": {
            "engine_id": engine_id or "engine_a." + name.replace("-", "_"),
            "version": version,
            "image_digest": digest,
            "optional_events": ["run.llm_call.completed"],
            "can_resume": False,
            "supported_settings": [],
            "supported_provider_protocols": ["openai_chat"],
            "needs_workspace": True,
            "needs_git_checkout": False,
        },
    }


class CodingToolsTest(unittest.TestCase):
    def render(self, *tools: dict) -> str:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "coding-tools.json"
            path.write_text(json.dumps({"tools": list(tools)}))
            manifest = gen.load(str(ROOT / "release.yaml"), coding_tools=str(path))
        return gen.render(manifest)

    def refused(self, *tools: dict) -> str:
        with self.assertRaises(gen.ManifestError) as caught:
            self.render(*tools)
        return str(caught.exception)

    def descriptor(self, text: str) -> list[dict]:
        line = next(x for x in text.splitlines() if x.startswith("    content: '{\"engines\""))
        return json.loads(line.split("content: ", 1)[1].strip("'"))["engines"]

    def test_without_the_option_output_is_unchanged(self) -> None:
        rendered = gen.render(gen.load(str(ROOT / "release.yaml")))
        self.assertEqual(rendered, (ROOT / "compose.yaml").read_text())

    def test_a_tool_is_listed_allowed_and_self_tested(self) -> None:
        text = self.render(tool())
        entries = [e for e in self.descriptor(text) if e["engine_id"] == "engine_a.qwen_code"]
        self.assertEqual([(e["version"], e["image_digest"]) for e in entries], [("0.30.0", IMAGE)])
        allowed = next(x for x in text.splitlines() if "OAF_ALLOWED_BOX_IMAGES" in x)
        self.assertIn(IMAGE, json.loads(allowed.split(": ", 1)[1].strip("'")))
        self.assertIn("  pull-coding-tool-qwen-code-0-30-0:\n    image: " + IMAGE, text)
        self.assertIn("pull-coding-tool-qwen-code-0-30-0", text.split("  runner:", 1)[1])

    def test_a_tool_clashing_with_a_built_in_engine_is_refused(self) -> None:
        for clash in ("engine_a.opencode", "minimal"):
            with self.subTest(clash):
                self.assertIn("built-in", self.refused(tool(engine_id=clash)))

    def test_a_tool_built_on_another_engine_a_is_refused(self) -> None:
        other = "ghcr.io/openagenticframework/oaf-engines-opencode@sha256:" + "cd" * 32
        message = self.refused(tool(built_on=other))
        self.assertIn("cd" * 32, message)
        self.assertIn(_engine_a().rsplit("@", 1)[1], message)
        self.assertIn("./oaf coding-tool upgrade", message)

    def test_an_image_outside_the_local_registry_is_refused(self) -> None:
        bad = f"ghcr.io/someone/oaf-coding-tool-qwen-code@sha256:{DIGEST}"
        self.assertIn("local registry", self.refused(tool(image=bad)))

    def test_a_descriptor_digest_that_is_not_the_images_is_refused(self) -> None:
        entry = tool()
        entry["descriptor"]["image_digest"] = "sha256:" + "ef" * 32
        self.assertIn("image_digest", self.refused(entry))

    def test_two_versions_of_one_tool_are_both_listed(self) -> None:
        newer = tool(version="0.31.0", image=IMAGE.replace("ab" * 32, "ac" * 32))
        text = self.render(tool(), newer)
        versions = sorted(
            e["version"] for e in self.descriptor(text) if e["engine_id"] == "engine_a.qwen_code"
        )
        self.assertEqual(versions, ["0.30.0", "0.31.0"])

    def test_the_same_version_twice_is_refused(self) -> None:
        self.assertIn("twice", self.refused(tool(), copy.deepcopy(tool())))

    def test_main_takes_the_option(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "coding-tools.json"
            path.write_text(json.dumps({"tools": [tool()]}))
            out = Path(tmp) / "out"
            import contextlib
            import io

            buffer = io.StringIO()
            with contextlib.redirect_stdout(buffer):
                code = gen.main(["--coding-tools", str(path), str(ROOT / "release.yaml")])
            out.write_text(buffer.getvalue())
        self.assertEqual(code, 0)
        self.assertIn("pull-coding-tool-qwen-code-0-30-0", buffer.getvalue())


if __name__ == "__main__":
    unittest.main()
