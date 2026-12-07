# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""#351: the documentation-only decision that lets a docs pull request skip the heavy compose jobs.

Two halves. The rules in scripts/ci_docs_only.py, including the ways of not knowing, which must all
answer `false`; and the gate in ci.yml, read as text like test_heavy_job_serialisation.py reads it,
because a heavy job that stops reading the answer -- or reads it without `!cancelled()`, so a failed
`changes` job skips the required smoke -- is the shape this guards.
"""

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "ci_docs_only.py"
sys.path.insert(0, str(ROOT / "scripts"))
import ci_docs_only as cdo  # noqa: E402
from test_heavy_job_serialisation import (  # noqa: E402
    REQUIRED_JOB, WORKFLOW, heavy_jobs, job_blocks,
)

GATE = "(github.event_name != 'pull_request' || needs.changes.outputs.docs_only != 'true')"

# The changed paths of two real documentation pull requests.
PR_348 = ["docs/architecture/contracts/M08-workflows.md", "docs/architecture/contracts/M09-orchestrator.md",
          "docs/architecture/contracts/README.md", "docs/architecture/rulings.md"]
PR_350 = ["docs/architecture/README.md", "docs/architecture/adr/0003-expression-language.md"]


class Classify(unittest.TestCase):
    def test_plain_documentation_is_light(self):
        for p in ("docs/architecture/contracts/M01-identity.md", "docs/architecture/contracts/README.md",
                  "docs/architecture/rulings.md", "docs/architecture/README.md", "docs/architecture/x.md", "docs/overview/roadmap.md",
                  "docs/diagram.svg", "docs/img/flow.png", "README.md", "CHANGELOG.md", "probes/README.md", "spikes/a/notes.md"):
            self.assertTrue(cdo.classify(p)[0], p)

    def test_paths_a_check_reads_are_heavy(self):
        for p in ("docs/overview/README.md", "docs/operations/install.md",
                  "docs/operations/dashboards/runs.json"):
            self.assertFalse(cdo.classify(p)[0], p)

    def test_markdown_where_it_may_be_a_fixture_or_template_is_heavy(self):
        for p in (".github/pull_request_template.md", "scripts/contracts/README.md", "tests/fixtures/a.md",
                  "e2e/x/notes.md", "factory/templates/issue.md"):
            self.assertFalse(cdo.classify(p)[0], p)

    def test_everything_else_is_heavy(self):
        for p in (".github/workflows/ci.yml", "compose.yaml", "release.yaml", "engines.json",
                  "scripts/smoke.sh", "README.MD", "docs.md.bak", "docsx/a.md.txt",
                  # by extension: only .md anywhere, and .svg/.png under docs/, are light
                  "docs/a.txt", "docs/a.yaml", "docs/a.json", "docs/a.py", "docs/a.sh", "docs/Makefile",
                  "docs/a.SVG", "docs/a.PNG", "docs/a.jpg", "logo.svg", "assets/a.png",
                  "docs/architecture/contracts/schema.json"):
            self.assertFalse(cdo.classify(p)[0], p)

    def test_a_prefix_is_a_directory_not_a_string_prefix(self):
        # `docs/operations-notes.md` is not under docs/operations/; `docs/overview/README-old.md` is
        # not the walkthrough. Both are plain documentation.
        self.assertTrue(cdo.classify("docs/operations-notes.md")[0])
        self.assertTrue(cdo.classify("docs/overview/README-old.md")[0])


class Decide(unittest.TestCase):
    def test_all_light_is_docs_only(self):
        self.assertTrue(cdo.decide(PR_350)[0])

    def test_one_heavy_path_makes_the_change_heavy(self):
        self.assertFalse(cdo.decide(PR_350 + ["compose.yaml"])[0])

    def test_pr_348_is_docs_only_because_only_light_jobs_read_contracts(self):
        self.assertTrue(cdo.decide(PR_348)[0])

    def test_contracts_with_the_walkthrough_are_heavy(self):
        self.assertFalse(cdo.decide(PR_348 + ["docs/overview/README.md"])[0])

    def test_no_paths_is_not_docs_only(self):
        self.assertFalse(cdo.decide([])[0])


class Script(unittest.TestCase):
    """The script end to end against a throwaway repository."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self.tmp.name)
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        env.update(GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.com", GIT_COMMITTER_NAME="t",
                   GIT_COMMITTER_EMAIL="t@example.com", GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
        env.pop("GITHUB_OUTPUT", None)
        self.env = env
        self.git("init", "-q", "-b", "main")
        self.commit({"compose.yaml": "x\n", "docs/a.md": "a\n"})
        self.base = self.git("rev-parse", "HEAD")

    def tearDown(self):
        self.tmp.cleanup()

    def git(self, *args):
        return subprocess.run(["git", *args], cwd=self.repo, env=self.env, check=True,
                              capture_output=True, text=True).stdout.strip()

    def commit(self, files):
        for name, text in files.items():
            (self.repo / name).parent.mkdir(parents=True, exist_ok=True)
            (self.repo / name).write_text(text)
            self.git("add", name)
        self.git("commit", "-q", "-m", "c")
        return self.git("rev-parse", "HEAD")

    def run_script(self, *args, output=None):
        env = dict(self.env)
        if output:
            env["GITHUB_OUTPUT"] = output
        r = subprocess.run([sys.executable, "-I", str(SCRIPT), *args], cwd=self.repo, env=env,
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout.splitlines()[-1]

    def test_a_docs_only_range_is_true_and_reaches_github_output(self):
        head = self.commit({"docs/a.md": "b\n", "docs/b.md": "c\n"})
        out = Path(self.tmp.name) / "out"
        self.assertEqual(self.run_script(self.base, head, output=str(out)), "docs_only=true")
        self.assertEqual(out.read_text(), "docs_only=true\n")

    def test_a_range_touching_compose_is_false(self):
        head = self.commit({"docs/a.md": "b\n", "compose.yaml": "y\n"})
        self.assertEqual(self.run_script(self.base, head), "docs_only=false")

    def test_a_rename_out_of_a_heavy_path_is_false(self):
        self.git("mv", "compose.yaml", "docs/compose.md")
        self.git("commit", "-q", "-m", "mv")
        self.assertEqual(self.run_script(self.base, self.git("rev-parse", "HEAD")), "docs_only=false")

    def test_the_base_is_the_merge_base_not_the_base_tip(self):
        # main moves on with a heavy change after the branch is cut; the branch itself is docs only.
        self.git("checkout", "-q", "-b", "topic")
        head = self.commit({"docs/c.md": "c\n"})
        self.git("checkout", "-q", "main")
        tip = self.commit({"compose.yaml": "moved\n"})
        self.assertEqual(self.run_script(tip, head), "docs_only=true")

    def test_every_way_of_not_knowing_is_false(self):
        head = self.commit({"docs/a.md": "b\n"})
        out = Path(self.tmp.name) / "out"
        cases = [
            (),                                  # no arguments (a dispatch passes two empty ones)
            ("", ""),                            # dispatch
            ("0" * 40, head),                    # a new branch's push
            ("f" * 40, head),                    # a base git does not have
            (self.base, "not-a-sha"),            # a malformed head
            (head, head),                        # an empty range
        ]
        for args in cases:
            self.assertEqual(self.run_script(*args, output=str(out)), "docs_only=false", args)
        self.assertEqual(out.read_text(), "docs_only=false\n" * len(cases))


def _key(block, name):
    for line in block:
        if line.startswith(f"    {name}:"):
            return line.split(":", 1)[1].strip()
    return None


def gate_problems(text: str) -> list[str]:
    """What is wrong with how the compose-stack jobs read the decision; empty when nothing is.

    The governed set is the heavy jobs PLUS the required check. It used to be the heavy jobs alone,
    which was the same set while `smoke` also ran on the runner host. `smoke` moved to a hosted runner on
    2026-11-30 and stopped being heavy, and the gate still has to govern it: it starts a compose
    stack, so a documentation-only change should not pay for it. Keyed on what a job DOES rather
    than on which machine it asks for -- otherwise moving a job between runners silently drops it
    out of this guard, which is how the required check would have lost its gate coverage here.
    """
    problems = []
    blocks = job_blocks(text)
    heavy = heavy_jobs(text)
    gated = dict(heavy)
    if REQUIRED_JOB in blocks:
        gated[REQUIRED_JOB] = blocks[REQUIRED_JOB]
    if "changes" not in blocks:
        problems.append("no `changes` job")
    elif "changes" in heavy:
        problems.append("`changes` runs on the heavy host")
    for name, block in gated.items():
        needs = (_key(block, "needs") or "").replace("[", " ").replace("]", " ").replace(",", " ").split()
        if "changes" not in needs:
            problems.append(f"{name} does not need `changes`")
        cond = _key(block, "if") or ""
        if not cond.startswith("${{ !cancelled() && "):
            problems.append(f"{name}: `if:` does not start with !cancelled(), so a failed `changes` skips it")
        if GATE not in cond:
            problems.append(f"{name}: `if:` does not carry the documentation-only gate")
    if "changes" in blocks:
        body = "\n".join(line for line in blocks["changes"] if not line.lstrip().startswith("#"))
        if 'git show "$BASE:scripts/ci_docs_only.py" > "$cls"' not in body or 'python3 -I "$cls"' not in body:
            problems.append("`changes` does not run the classifier from the base revision")
        if "scripts/ci_docs_only.py \"$BASE\"" in body or "python3 -I scripts/" in body:
            problems.append("`changes` runs the pull request's own copy of the classifier")
    for name, block in blocks.items():
        if name not in gated and name != "changes" and "needs.changes" in "\n".join(block):
            problems.append(f"light job {name} reads the decision")
    return problems


class Gate(unittest.TestCase):
    """Every heavy job reads the answer, and reads it so that a failed `changes` job still runs it."""

    def setUp(self):
        self.text = WORKFLOW.read_text()

    def plant(self, old, new):
        planted = self.text.replace(old, new, 1)
        self.assertNotEqual(planted, self.text, f"could not plant: {old!r} not found")
        return gate_problems(planted)

    def test_the_workflow_has_no_problem(self):
        # The heavy set no longer holds the required check: `smoke` is GitHub-hosted since
        # 2026-11-30. The gate still governs it, which is what the next line asserts -- a control
        # on the governed set, so moving a job between runners cannot drop it out of this guard.
        self.assertEqual(set(heavy_jobs(self.text)), {"first-run", "repo-slice", "factory"})
        self.assertIn("needs.changes", "\n".join(job_blocks(self.text)[REQUIRED_JOB]))
        self.assertEqual(gate_problems(self.text), [])
        self.assertIn("docs_only: ${{ steps.decide.outputs.docs_only }}", "\n".join(job_blocks(self.text)["changes"]))

    def test_it_reports_a_heavy_job_that_dropped_cancelled(self):
        got = self.plant("    if: ${{ !cancelled() && (github.event_name != 'pull_request' || needs.changes",
                         "    if: ${{ (github.event_name != 'pull_request' || needs.changes")
        self.assertEqual(got, ["smoke: `if:` does not start with !cancelled(), so a failed `changes` skips it"])

    def test_it_reports_a_heavy_job_that_dropped_the_gate(self):
        got = self.plant("    needs: [changes, repo-slice]\n    if: ${{ !cancelled() && " + GATE + " && ",
                         "    needs: [changes, repo-slice]\n    if: ${{ !cancelled() && ")
        self.assertEqual(got, ["factory: `if:` does not carry the documentation-only gate"])

    def test_it_reports_a_heavy_job_that_does_not_need_it(self):
        got = self.plant("    needs: [changes, repo-slice]", "    needs: repo-slice")
        self.assertEqual(got, ["factory does not need `changes`"])

    def test_it_reports_the_classifier_run_from_the_checkout(self):
        got = self.plant('python3 -I "$cls" "$BASE" "$HEAD"', 'python3 -I scripts/ci_docs_only.py "$BASE" "$HEAD"')
        self.assertEqual(got, ["`changes` does not run the classifier from the base revision",
                               "`changes` runs the pull request's own copy of the classifier"])

    def test_it_reports_a_missing_decision_job(self):
        got = self.plant("\n  changes:\n", "\n  decide-later:\n")
        self.assertIn("no `changes` job", got)


if __name__ == "__main__":
    unittest.main()
