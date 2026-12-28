# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""#279 and #390: every heavy job in this repository sits in a named lane, and a new one is hard to miss.

One host answers every `runs-on: [self-hosted, heavy]` job. On 2026-11-13 three of them ran at
once and Docker answered `507: no subnet left to cut`, failing two jobs of a change that had
nothing to do with it (#279). All three were jobs of the **same run**, so no concurrency group was
involved -- they had no ordering between them at all. #289's fix put every heavy job in ci.yml and
chaos.yml into ONE group with `queue: max`.

**#390 is the bill for that.** With one lane the required `Smoke (docker compose)` queued behind
every non-required heavy job and behind runs of already-merged branches: measured on 2026-11-20, a
glue pull request waited about three hours for its required check, and on 2026-11-24 a Chaos run on
main held the lane for about 1h35m with two pull requests behind it. So there are now named lanes:

* `glue-heavy-long` -- both E2E slices, the first run, the release gate, the
  upgrade check, the assistant bench and the release proposal.
* `glue-heavy-chaos-<n>` -- both chaos jobs, and nothing else (2026-12-10). Until then they shared
  the long lane, so a release ran its gate and its chaos one after the other while most runners sat
  idle. Since 2026-12-11 each chaos scenario is a matrix entry naming one of four numbered lanes
  (`glue-heavy-chaos-${{ matrix.lane }}`), so a release's chaos runs four installs wide rather than
  one. The group is an expression, which is refused everywhere else; here its values are read from
  the matrix and must be literal numbers in 1..4, so the set of groups stays finite and repository-
  wide rather than per-ref.
* `glue-heavy-topology` -- the separate-hosts topology gate alone (2026-12-11), so it runs beside
  the release gate rather than after it.

`glue-heavy-smoke` held the required Smoke alone until 2026-11-30, when Smoke moved to a
GitHub-hosted runner and stopped sharing anything; see its comment in ci.yml.

Two lanes meant **at most two compose installs on the heavy host**, where #289 bounded it at one
*for two of the four workflows* and left the release gate, the topology gate and the release
proposal with no shared group at all -- so the real ceiling before this change was five, not one.
Every heavy job in the repository is now in a lane, which is why the rule below can be stated over
all four workflow files with no exemption list.

This lives in the unit suite, which the `Compose drift` job runs, rather than in the workflows,
because a guard that lives inside its subject is removed by the same edit. A workflow cannot notice
that its own group was made per-ref again.

**The heavy jobs are DERIVED rather than listed**, so a rule written against today's nine cannot
pass for ever while a tenth is added beside them -- which is exactly how three ended up running
together. `heavy_jobs()` reads `runs-on`.

**But "a tenth heavy job cannot miss this" would be an overclaim, and a round said so.** The reader
sees one shape: a `runs-on` on its own line, at four spaces, naming `heavy` as a word. A job could
reach the same machine and be invisible to it -- a block list (`runs-on:` then `- heavy` on
following lines), a flow list across lines, `runs-on: ${{ matrix.runner }}` or any expression, a
reusable workflow passing the label through `with:`, a different label that happens to point at the
same host, a different spelling or case, a YAML anchor, or a different indent width.

So there is a second assertion whose whole job is to make that gap LOUD rather than silent:
`jobs_mentioning_heavy()` scans every job's runner declaration for the word however it is written,
and `test_the_reader_sees_every_job_that_mentions_heavy` requires the two sets to agree. A block
list trips it -- the job mentions `heavy`, the reader does not classify it -- and the failure says
to widen the reader. It cannot catch a label that never spells `heavy`, and nothing here can.

What it does NOT cover, stated so it is not over-credited:

- It parses the workflows as indented text, not as YAML: nothing in `tests/` may import PyYAML,
  because CI runs this suite with `python3 -I -m unittest discover -s tests` against the standard
  library alone.
- A job reaching the host under a label that does not contain `heavy` is invisible to both
  assertions.
- It says nothing about whether GitHub honours any of it. `queue: max` shipped 2026-05-07 and
  `actionlint` 1.7.12 does not know the key yet, so a local lint rejects these files for a reason
  that is about the linter. The behaviour is asserted by the controls on the pull request.
- The lanes are scoped to this REPOSITORY, not to the machine. Heavy jobs in the organisation's
  other repositories share the host and are not serialised against these.
- **The lanes are a bound on this repository's demand, not a measurement that the host survives
  that many installs.** Since 2026-12-11 the bound is six (long, topology, four chaos). Eight was
  measured on the heavy host that day and did not fit: load 67 on 16 cores, swap nearly full, three
  installs timed out in setup. Before that it was two: The argument for it is on the pull request: #279's exhaustion needed three, and its
  named cause -- stub bridges with no explicit subnet taking a whole /16 each from Docker's default
  pool -- was closed afterwards by #421, which pins every stub bridge inside a picked /24. The host
  ran two lanes from #390 until 2026-11-30. If two turns out to be one too many, the fix is to put
  the chaos jobs back in `glue-heavy-long`; this file will then fail and say so, which is the point
  of naming the lanes here.
"""

import re
import unittest
from pathlib import Path

WORKFLOWS = Path(__file__).resolve().parent.parent / ".github" / "workflows"
CI = WORKFLOWS / "ci.yml"
# `WORKFLOW` is CI under its old name: tests/test_ci_docs_only.py imports it, along with the
# readers below, rather than keeping a second copy of this parser.
WORKFLOW = CI

LONG_LANE = "glue-heavy-long"
#: The chaos jobs' own lane, so a release's gate and its chaos run side by side rather than one
#: after the other. `glue-heavy-smoke` existed while the required Smoke also ran on the runner host;
#: Smoke is GitHub-hosted now, shares nothing and holds no group -- see its comment in ci.yml.
#: Each chaos job is a matrix whose entries name a lane by number; the group is this exact text.
CHAOS_LANE = "glue-heavy-chaos-${{ matrix.lane }}"
#: How many numbered chaos lanes there are: the most chaos installs this repository puts on the
#: heavy host at once, whatever runs they belong to.
CHAOS_LANE_COUNT = 4
CHAOS_JOBS = {"chaos.yml:chaos", "chaos.yml:workflow-chaos"}
#: The topology gate's own lane, so it runs beside the release gate rather than behind it.
TOPOLOGY_LANE = "glue-heavy-topology"
TOPOLOGY_JOBS = {"release-gate.yml:topology"}
LANES = (LONG_LANE, TOPOLOGY_LANE, CHAOS_LANE)

# The job id of the one required heavy check, and the context name branch protection carries. Named
# because "which lane is the privileged one" is not derivable from the workflow: GitHub does not
# tell a workflow which of its checks is required.
# It is NOT a heavy job any more: it runs on a hosted runner, so `heavy_jobs()` does not contain
# it. Both names are still exported -- tests/test_ci_docs_only.py and the draft-gate guard use them.
REQUIRED_JOB = "smoke"
REQUIRED_CONTEXT = "Smoke (docker compose)"

_JOB = re.compile(r"^  ([A-Za-z0-9_-]+):\s*$")
_KEY4 = re.compile(r"^    ([A-Za-z0-9_-]+):\s*(.*)$")
_KEY6 = re.compile(r"^      ([A-Za-z0-9_-]+):\s*(.*)$")


def workflow_files() -> list[Path]:
    """Every workflow in the repository, so no heavy job hides in a file this test forgot.

    #289's guard read ci.yml alone. The release gate, the topology gate and the release proposal are
    heavy and were in no shared group, and reading one file is why nobody noticed.
    """
    return sorted(p for p in WORKFLOWS.iterdir() if p.suffix in (".yml", ".yaml"))


def job_blocks(text: str) -> dict[str, list[str]]:
    """Each job's lines, keyed by job id, read from under the top-level `jobs:`."""
    lines = text.splitlines()
    try:
        start = lines.index("jobs:")
    except ValueError:  # pragma: no cover - a workflow with no jobs: is not a case to be quiet about
        raise AssertionError("no top-level `jobs:` in the workflow")
    out: dict[str, list[str]] = {}
    current = None
    for line in lines[start + 1:]:
        if line and not line.startswith((" ", "\t", "#")):
            break           # a top-level key after `jobs:`; the jobs mapping has ended
        found = _JOB.match(line)
        if found:
            current = found.group(1)
            out[current] = []
            continue
        if current is not None:
            out[current].append(line)
    return out


def job_concurrency(block: list[str]) -> dict[str, str] | None:
    """A job's `concurrency` mapping, or None when it has none."""
    for i, line in enumerate(block):
        if line.rstrip() == "    concurrency:":
            got: dict[str, str] = {}
            for after in block[i + 1:]:
                key = _KEY6.match(after)
                if not key:
                    break
                got[key.group(1)] = key.group(2).strip()
            return got
    return None


def job_name(block: list[str]) -> str:
    """A job's `name:`, which is the context branch protection names. Empty when it has none."""
    for line in block:
        key = _KEY4.match(line)
        if key and key.group(1) == "name":
            return key.group(2).strip().strip("'\"")
    return ""


# `\bheavy\b` is NOT enough and the first attempt at this used it: `-` is a non-word character, so
# a word boundary sits inside `not-heavy` and the pattern matches a label that is not this one. The
# lookarounds below exclude a word character OR a hyphen on either side, so `not-heavy` and
# `heavy-2` do not match while `- heavy`, `[self-hosted, heavy]` and `heavy]` do.
# Case-insensitive, because a runner label matches without regard to case, so `HEAVY` reaches the
# same machine. That was one of the escapes a round listed and it costs a flag to close.
# Heavy means it runs on the runner host: it drives a browser, or it is long (30 minutes or more). Those
# jobs share one host, which is why they need the lanes below. Everything small and simple runs on a
# GitHub-hosted runner, where a job gets its own virtual machine and a lane would protect nothing --
# `smoke` is the one that moved, and it is why the required check no longer appears here.
HEAVY_LABEL = "heavy"
_HEAVY_LABEL = re.compile(r"(?<![\w-])heavy(?![\w-])", re.IGNORECASE)


def runs_on_labels(value: str) -> set[str]:
    """The labels in a single-line `runs-on`, as a set.

    Exact membership rather than a search, because the question is whether this job asks for the
    `heavy` label and not whether the word appears near it.
    """
    value = re.sub(r"\s+#.*$", "", value).strip()   # a trailing YAML comment is not a label
    if value.startswith("[") and value.endswith("]"):
        value = value[1:-1]
    return {part.strip().strip("'\"").lower() for part in value.split(",") if part.strip()}


def heavy_jobs(text: str) -> dict[str, list[str]]:
    """Every job whose own `runs-on` names the `heavy` label. Derived, never enumerated.

    The label is matched by exact membership in the parsed list, not by searching the line. A
    round pointed out that a substring test matches `not-heavy`; so does `\bheavy\b`, because a
    hyphen is a word boundary. That correction is the reason `runs_on_labels` exists.
    """
    out = {}
    for name, block in job_blocks(text).items():
        for line in block:
            key = _KEY4.match(line)
            if key and key.group(1) == "runs-on" and HEAVY_LABEL in runs_on_labels(key.group(2)):
                out[name] = block
                break
    return out


def runs_on_lines(block: list[str]) -> list[str]:
    """The lines where a job declares its runners: the `runs-on:` line and any list items under it.

    Narrower than "every line of the job", and a round is the reason. Scanning the whole body made
    `run: echo heavy`, an environment value, a job name or a trailing comment into a mismatch, and
    a guard that goes red on a legitimate workflow gets deleted by the next person. This keeps the
    case that matters -- a block list, where the labels are on the lines after `runs-on:` -- and
    drops the rest.
    """
    out: list[str] = []
    inside = False
    for line in block:
        if line.lstrip().startswith("#"):
            continue
        key = _KEY4.match(line)
        if key and key.group(1) == "runs-on":
            out.append(line)
            inside = not key.group(2).strip()      # no value on the line -> a list follows
            continue
        if inside:
            if line.startswith("      "):
                out.append(line)
                continue
            inside = False
    return out


def jobs_mentioning_heavy(text: str) -> set[str]:
    """Every job whose runner declaration names `heavy`, in any shape.

    This is the guard on the guard. `heavy_jobs()` recognises one spelling of `runs-on`; this one
    recognises the word anywhere a job could put it. Where they disagree, the reader is the thing
    that is wrong, and the test that compares them says so -- which turns a silently-unclassified
    job into a red suite.

    Comments are excluded because the explanation beside these jobs uses the word repeatedly; a
    scan that counted prose would match every job carrying a sentence about the queue.
    """
    return {
        name for name, block in job_blocks(text).items()
        if any(_HEAVY_LABEL.search(line) for line in runs_on_lines(block))
    }


def heavy_lanes() -> dict[str, dict[str, str]]:
    """Every heavy job in the repository and the lane it declares, keyed `<file>:<job>`.

    The value is the job's own `concurrency` mapping, or `{}` when it has none, so a job with no
    lane at all is a row here rather than an absence.
    """
    out: dict[str, dict[str, str]] = {}
    for path in workflow_files():
        text = path.read_text(encoding="utf-8")
        for name, block in heavy_jobs(text).items():
            out[f"{path.name}:{name}"] = job_concurrency(block) or {}
    return out


# A matrix entry's `lane:`, at the indent `include:` items take in these files.
_MATRIX_ENTRY = re.compile(r"^          - ")
_MATRIX_LANE = re.compile(r"^ {10}(?:- | {2})lane: *(.*?)\s*(?:#.*)?$")


def matrix_lanes(block: list[str]) -> tuple[int, list[str]]:
    """A job's matrix: how many `include:` entries it has, and the `lane:` value of each that names one."""
    entries = sum(1 for line in block if _MATRIX_ENTRY.match(line))
    lanes = [m.group(1).strip("'\"") for line in block if (m := _MATRIX_LANE.match(line))]
    return entries, lanes


def lane_problems(jobs: dict[str, tuple[dict[str, str], list[str]]]) -> list[str]:
    """Heavy jobs that are not in one of the named lanes, with the reason.

    `jobs` maps `<file>:<job>` to the job's concurrency mapping and its lines.
    """
    bad = []
    wanted = {str(n) for n in range(1, CHAOS_LANE_COUNT + 1)}
    for ref, (conc, block) in sorted(jobs.items()):
        if not conc:
            bad.append(f"{ref}: no concurrency at all")
            continue
        group = conc.get("group", "")
        if group == CHAOS_LANE:
            # The one expression allowed, because its values are read here: a finite set of
            # literal numbers, each a repository-wide group, never a ref or a run.
            entries, lanes = matrix_lanes(block)
            if not entries or len(lanes) != entries:
                bad.append(f"{ref}: {entries} matrix entries but {len(lanes)} name a lane; an entry "
                           "with no `lane:` lands in the group `glue-heavy-chaos-`")
            for value in lanes:
                if value not in wanted:
                    bad.append(f"{ref}: lane {value!r} is not one of 1..{CHAOS_LANE_COUNT}")
        elif "${{" in group:
            bad.append(f"{ref}: group {group!r} is an expression, so it serialises a branch "
                       "against itself only and not against the host's other heavy jobs")
        elif group not in LANES:
            bad.append(f"{ref}: group is {group!r}, not one of {LANES}")
        if conc.get("queue") != "max":
            bad.append(f"{ref}: queue is {conc.get('queue')!r}; without `max` a pending run is "
                       "CANCELLED when a newer one arrives, which is how an E2E never ran")
        if conc.get("cancel-in-progress") == "true":
            bad.append(f"{ref}: cancel-in-progress is true, which GitHub refuses beside queue: max")
    return bad


def heavy_job_blocks() -> dict[str, tuple[dict[str, str], list[str]]]:
    """Every heavy job in the repository with its concurrency mapping and its lines."""
    out = {}
    for path in workflow_files():
        for name, block in heavy_jobs(path.read_text(encoding="utf-8")).items():
            out[f"{path.name}:{name}"] = (job_concurrency(block) or {}, block)
    return out


def heavy_jobs_outside_a_lane() -> list[str]:
    """Heavy jobs that are not in one of the named lanes, with the reason."""
    return lane_problems(heavy_job_blocks())


def jobs_in_lane(lane: str) -> set[str]:
    return {ref for ref, conc in heavy_lanes().items() if conc.get("group") == lane}


def workflow_concurrency(text: str) -> dict[str, str] | None:
    """The top-level `concurrency:` mapping, which is where supersession lives."""
    lines = text.splitlines()
    for i, line in enumerate(lines):
        if line.rstrip() == "concurrency:":
            got: dict[str, str] = {}
            for after in lines[i + 1:]:
                key = re.match(r"^  ([A-Za-z0-9_-]+):\s*(.*)$", after)
                if not key:
                    break
                got[key.group(1)] = key.group(2).strip()
            return got
    return None


class TheParserSeesTheWorkflows(unittest.TestCase):
    """The positive control. Every assertion below is worthless if these files read as empty."""

    def test_it_finds_every_workflow(self):
        names = {p.name for p in workflow_files()}
        self.assertIn("ci.yml", names)
        self.assertIn("chaos.yml", names)
        self.assertIn("release-gate.yml", names)
        self.assertIn("propose-release.yml", names)

    def test_it_finds_the_jobs(self):
        self.assertGreaterEqual(len(job_blocks(CI.read_text(encoding="utf-8"))), 10)

    def test_it_finds_the_heavy_jobs_and_distinguishes_them_from_the_light_ones(self):
        """Named, as a control on the reader -- NOT as the rule.

        The rule is the derived property below. These nine are named here so that a parser which
        has stopped seeing `runs-on` fails loudly, instead of reporting an empty set of heavy jobs
        and passing every other test in this file. `ci.yml:smoke` left this set when it moved to a
        hosted runner; it is the one required check and it is no longer heavy.
        """
        self.assertEqual(set(heavy_lanes()), {
            "ci.yml:first-run", "ci.yml:repo-slice", "ci.yml:factory",
            "chaos.yml:chaos", "chaos.yml:workflow-chaos",
            "release-gate.yml:gate", "release-gate.yml:topology",
            "propose-release.yml:propose", "upgrade.yml:upgrade",
            "assistant-bench.yml:bench",
        })
        light = set(job_blocks(CI.read_text(encoding="utf-8"))) - set(heavy_jobs(CI.read_text(encoding="utf-8")))
        self.assertIn("compose-drift", light)
        self.assertIn("validate", light)

    def test_a_top_level_key_after_jobs_does_not_become_a_job(self):
        """`job_blocks` reads to the end of the file, so a key after `jobs:` has to stop it.

        chaos.yml and ci.yml happen to end with `jobs:`; a future file need not, and a top-level
        `defaults:` underneath would otherwise swallow its keys into the last job's block.
        """
        text = "jobs:\n  a:\n    runs-on: [self-hosted, heavy]\ndefaults:\n  run:\n    shell: bash\n"
        self.assertEqual(set(job_blocks(text)), {"a"})


class TheReaderIsNotNarrowerThanTheWorkflow(unittest.TestCase):
    """The guard on the guard: where the reader and the word disagree, the reader is wrong."""

    def test_the_reader_sees_every_job_that_mentions_heavy(self):
        for path in workflow_files():
            text = path.read_text(encoding="utf-8")
            if "jobs:" not in text.splitlines():
                continue
            with self.subTest(workflow=path.name):
                self.assertEqual(
                    jobs_mentioning_heavy(text), set(heavy_jobs(text)),
                    "a job names `heavy` in a form `heavy_jobs()` does not recognise. Widen the "
                    "reader rather than this assertion: an unclassified heavy job is exactly the "
                    "#279 shape.")

    def test_it_reports_a_block_list_runs_on(self):
        """The control, and the most likely way a future job escapes the reader.

        `runs-on:` with the labels on following lines is ordinary YAML and the reader's four-space
        single-line pattern cannot see it. The cross-check must notice, loudly.
        """
        added = CI.read_text(encoding="utf-8") + (
            "\n  nightly-soak:\n"
            "    name: Nightly soak\n"
            "    runs-on:\n"
            "      - self-hosted\n"
            "      - heavy\n"
            "    steps:\n"
            "    - run: echo hi\n"
        )
        self.assertNotIn("nightly-soak", heavy_jobs(added))        # the reader misses it
        self.assertIn("nightly-soak", jobs_mentioning_heavy(added))  # the cross-check does not
        self.assertNotEqual(jobs_mentioning_heavy(added), set(heavy_jobs(added)))

    def test_a_label_merely_containing_heavy_is_not_matched_as_one(self):
        """The label is whole: `not-ubuntu-24.04` is a different label, not a match.

        A plain `\bubuntu-24\.04\b` would fail this, because a hyphen is a word boundary --
        hence the `(?<![\w-])` / `(?![\w-])` guards. `ubuntu-24.04-arm` must miss for the same
        reason, and the dot is escaped so it cannot stand for any character.
        """
        renamed = CI.read_text(encoding="utf-8").replace(
            "[self-hosted, heavy]", "[self-hosted, not-heavy]")
        self.assertEqual(heavy_jobs(renamed), {})
        self.assertEqual(jobs_mentioning_heavy(renamed), set())

    def test_a_step_that_merely_says_the_word_is_not_a_mismatch(self):
        """The false-RED a round found: the wide scan read a step's text as a runner label.

        A guard that goes red on a legitimate workflow is a guard the next person deletes, so this
        is as important as the misses it is meant to catch.
        """
        noisy = CI.read_text(encoding="utf-8") + (
            "\n  chatty:\n"
            "    name: Chatty\n"
            "    runs-on: [self-hosted, oaf]\n"
            "    env:\n"
            "      NOTE: heavy\n"
            "    steps:\n"
            "    - run: echo heavy    # heavy\n"
        )
        self.assertNotIn("chatty", jobs_mentioning_heavy(noisy))
        self.assertEqual(jobs_mentioning_heavy(noisy), set(heavy_jobs(noisy)))

    def test_a_trailing_yaml_comment_does_not_hide_the_label(self):
        """`ubuntu-24.04  # why` left the last label as `24.04  # why` and classified nothing."""
        commented = CI.read_text(encoding="utf-8").replace(
            "runs-on: [self-hosted, heavy]",
            "runs-on: [self-hosted, heavy]  # the one heavy box", 1)
        self.assertIn("first-run", heavy_jobs(commented))
        self.assertEqual(runs_on_labels("[self-hosted, heavy]  # a note"), {"self-hosted", "heavy"})
        self.assertEqual(runs_on_labels("heavy # a note"), {"heavy"})

    def test_the_label_is_read_without_regard_to_case(self):
        """A runner label matches case-insensitively, so `HEAVY` reaches the same machine."""
        shouted = CI.read_text(encoding="utf-8").replace("[self-hosted, heavy]", "[self-hosted, HEAVY]")
        self.assertEqual(set(heavy_jobs(shouted)), {"first-run", "repo-slice", "factory"})


class EveryHeavyJobIsInTheLane(unittest.TestCase):
    def test_no_heavy_job_is_outside_a_lane(self):
        self.assertEqual(heavy_jobs_outside_a_lane(), [])

    def test_there_are_exactly_these_lanes(self):
        """Every lane is a compose install the heavy host may be running, so adding one is a
        decision to take on a ticket, not something a workflow edit does quietly. #279 measured
        three as too many before #421 pinned the stub bridges; on 2026-12-11 eight was measured as too
        many for the host's CPU and memory, and six is the bound."""
        self.assertEqual({conc.get("group") for conc in heavy_lanes().values()}, set(LANES))

    def test_the_chaos_jobs_use_every_numbered_lane_and_no_other(self):
        """Every numbered lane used: a lane no entry names is capacity nobody gets, and the bound
        written above is only true if no entry names one past CHAOS_LANE_COUNT."""
        used = set()
        for ref in CHAOS_JOBS:
            entries, lanes = matrix_lanes(heavy_job_blocks()[ref][1])
            self.assertGreater(entries, 1, f"{ref} is no longer a matrix the reader can see")
            self.assertEqual(len(lanes), entries, ref)
            used |= set(lanes)
        self.assertEqual(used, {str(n) for n in range(1, CHAOS_LANE_COUNT + 1)})

    def test_the_required_check_is_not_heavy_and_holds_no_lane(self):
        """#390 gave the required check a lane of its own so it never waited behind a long job.
        Being on a hosted runner achieves that outright, and a repository-wide group would now
        make it WORSE -- it would queue each pull request's Smoke behind every other one's.
        So the guarantee is still asserted; only its mechanism changed.
        """
        block = job_blocks(CI.read_text(encoding="utf-8"))[REQUIRED_JOB]
        self.assertNotIn(REQUIRED_JOB, heavy_jobs(CI.read_text(encoding="utf-8")))
        self.assertEqual(job_name(block), REQUIRED_CONTEXT)
        self.assertEqual([line for line in block if line.startswith("    concurrency:")], [],
                         "Smoke is hosted: a group can only make it wait for another pull request")

    def test_every_heavy_job_but_chaos_is_in_the_long_lane(self):
        self.assertEqual(jobs_in_lane(LONG_LANE), set(heavy_lanes()) - CHAOS_JOBS - TOPOLOGY_JOBS)

    def test_the_topology_lane_holds_the_topology_gate_and_nothing_else(self):
        """Any other job joining it would make it a second long lane by another name."""
        self.assertEqual(jobs_in_lane(TOPOLOGY_LANE), TOPOLOGY_JOBS)

    def test_the_topology_gate_does_not_wait_for_the_release_gate(self):
        """The point of its lane: in order, a release waited for the gate and then three more
        minutes for this, for nothing but the host's install count."""
        block = job_blocks((WORKFLOWS / "release-gate.yml").read_text(encoding="utf-8"))["topology"]
        self.assertFalse(any(line.startswith("    needs:") for line in block))

    def test_the_chaos_lane_holds_the_chaos_jobs_and_nothing_else(self):
        """A release waits for its gate and for chaos. In one lane they ran one after the other
        (about 65 minutes for 2026.12.6, with five of six runners idle); in two they overlap. Any
        other job joining this lane would make it a second long lane by another name."""
        self.assertEqual(jobs_in_lane(CHAOS_LANE), CHAOS_JOBS)

    def test_a_release_chaos_run_cancels_the_nightly_first(self):
        """The nightly holds the chaos lane for about 2.5 hours; on 2026-12-10 a release's chaos
        run sat behind one until it was cancelled by hand. Every run that is not the nightly cancels
        it before its own heavy job queues: the chaos job needs that job, the job never runs in the
        weekly run, and it may cancel runs (actions: write). The weekly run is a dispatch like any
        other, so the title that `run-name` gives it is the one the cancel step must look for."""
        text = (WORKFLOWS / "chaos.yml").read_text(encoding="utf-8")
        self.assertIn("\nrun-name: ${{ inputs.weekly && 'Chaos (weekly)' || 'Chaos' }}\n", text)
        blocks = job_blocks(text)
        pre = blocks["preempt-nightly"]
        self.assertIn("    if: ${{ !inputs.weekly }}", pre)
        self.assertIn("      actions: write", pre)
        self.assertTrue(any('.displayTitle == \\"Chaos (weekly)\\" and' in line for line in pre))
        self.assertTrue(any("--event workflow_dispatch" in line for line in pre))
        self.assertTrue(any("--json databaseId,status,displayTitle" in line for line in pre))
        for job in ("chaos", "workflow-chaos"):
            self.assertIn("    needs: preempt-nightly", blocks[job])
            self.assertTrue(any(line.startswith("    if: ${{ !cancelled()") for line in blocks[job]),
                            f"a skipped or failed preempt must not skip the {job} job")

    def test_the_release_machinery_is_in_a_lane_too(self):
        """These three were heavy with no shared group at all, so the "one install at a time"
        claim in #289's comments was never true of the repository -- only of two of its files."""
        for ref in ("release-gate.yml:gate", "propose-release.yml:propose"):
            self.assertEqual(heavy_lanes()[ref].get("group"), LONG_LANE)
        self.assertEqual(heavy_lanes()["release-gate.yml:topology"].get("group"), TOPOLOGY_LANE)

    # ------------------------------------------------------------------ the controls

    def test_it_reports_a_new_heavy_job_added_without_a_lane(self):
        """The control that matters: the tenth heavy job nobody has written yet.

        This is the shape that caused #279 -- jobs on one host with no ordering between them -- and
        a rule listing today's nine would pass straight through it.
        """
        added = CI.read_text(encoding="utf-8") + (
            "\n  nightly-soak:\n"
            "    name: Nightly soak\n"
            "    runs-on: [self-hosted, heavy]\n"
            "    steps:\n"
            "    - run: echo hi\n"
        )
        self.assertIn("nightly-soak", heavy_jobs(added))
        self.assertEqual(_lane_problems(added), ["x.yml:nightly-soak: no concurrency at all"])

    def test_it_reports_a_lane_made_per_ref_again(self):
        """Per-ref is the state #279 was filed against: it does not serialise a run's own jobs."""
        per_ref = CI.read_text(encoding="utf-8").replace(
            f"      group: {LONG_LANE}", "      group: first-run-${{ github.ref }}", 1)
        self.assertTrue(any("is an expression" in line for line in _lane_problems(per_ref)))

    def test_it_reports_an_unknown_lane_name(self):
        """A third lane is the regression this is here to catch; see the two-lane test above."""
        third = CI.read_text(encoding="utf-8").replace(
            f"      group: {LONG_LANE}", "      group: glue-heavy-extra", 1)
        self.assertTrue(any("not one of" in line for line in _lane_problems(third)))

    def test_it_reports_a_chaos_lane_out_of_range(self):
        """One lane too many is one chaos install too many; the matrix value is where it would appear."""
        chaos = (WORKFLOWS / "chaos.yml").read_text(encoding="utf-8")
        self.assertEqual(_lane_problems(chaos), [])
        extra = chaos.replace("            lane: 4\n", "            lane: 5\n", 1)
        self.assertIn("x.yml:chaos: lane '5' is not one of 1..4", _lane_problems(extra))

    def test_it_reports_a_chaos_entry_with_no_lane(self):
        chaos = (WORKFLOWS / "chaos.yml").read_text(encoding="utf-8")
        missing = chaos.replace("            lane: 4\n", "", 1)
        self.assertTrue(any("name a lane" in line for line in _lane_problems(missing)))

    def test_it_reports_the_chaos_group_made_per_ref(self):
        """The matrix expression is allowed in exactly its own text; any other is the #279 shape."""
        chaos = (WORKFLOWS / "chaos.yml").read_text(encoding="utf-8")
        per_ref = chaos.replace(CHAOS_LANE, "glue-heavy-chaos-${{ github.ref }}-${{ matrix.lane }}", 1)
        self.assertTrue(any("is an expression" in line for line in _lane_problems(per_ref)))

    def test_it_reports_queue_max_removed(self):
        """Without `queue: max` a displaced run is cancelled rather than queued -- #278."""
        no_queue = CI.read_text(encoding="utf-8").replace("      queue: max\n", "", 1)
        self.assertTrue(any("queue is" in line for line in _lane_problems(no_queue)))

    def test_it_reports_the_required_job_put_back_on_the_shared_host(self):
        """The #390 regression in the shape it can take now.

        Then it was Smoke merged into the one lane. Now Smoke holds no lane at all, so the way to
        put the required check back behind five and a half hours of chaos is to move it onto
        the runner host and give it the long lane. The reader must see both halves: that Smoke became
        heavy, and that it joined the lane.
        """
        regressed = CI.read_text(encoding="utf-8").replace(
            "    runs-on: ubuntu-latest\n    timeout-minutes: 15\n",
            "    runs-on: [self-hosted, heavy]\n"
            "    timeout-minutes: 15\n"
            "    concurrency:\n"
            f"      group: {LONG_LANE}\n"
            "      queue: max\n"
            "      cancel-in-progress: false\n", 1)
        self.assertIn(REQUIRED_JOB, heavy_jobs(regressed))
        lanes = _lanes_of(regressed)
        self.assertIn(f"x.yml:{REQUIRED_JOB}",
                      {r for r, c in lanes.items() if c.get("group") == LONG_LANE})


def _lanes_of(text: str) -> dict[str, dict[str, str]]:
    """`heavy_lanes()` over one piece of workflow text, so the controls can plant into it.

    The real reader walks the directory; a control must not have to write a file into it.
    """
    return {f"x.yml:{n}": (job_concurrency(b) or {}) for n, b in heavy_jobs(text).items()}


def _lane_problems(text: str) -> list[str]:
    """`heavy_jobs_outside_a_lane()` over one piece of workflow text."""
    return lane_problems({f"x.yml:{n}": (job_concurrency(b) or {}, b) for n, b in heavy_jobs(text).items()})


# The workflow-level block, asserted by exact text rather than by substring. A round showed why:
# `assertIn("refs/heads/main", cancel-in-progress)` passes just as happily on the INVERTED
# expression, which would cancel main runs and nothing else -- the opposite of the intent, through
# a guard that reads as checking it.
WANT_GROUP = ("${{ github.ref == 'refs/heads/main' "
              "&& format('ci-main-run-{0}', github.run_id) "
              "|| format('ci-ref-{0}', github.ref) }}")
WANT_CANCEL = "${{ github.ref != 'refs/heads/main' }}"


class SupersessionDidNotGetLost(unittest.TestCase):
    """`queue: max` forbids `cancel-in-progress: true`, so supersession moved up a level."""

    def setUp(self):
        self.conc = workflow_concurrency(CI.read_text(encoding="utf-8"))

    def test_the_workflow_supersedes_per_ref(self):
        self.assertIsNotNone(self.conc, "no workflow-level concurrency: a superseded commit's "
                                        "heavy jobs would keep their place in the queue")
        self.assertEqual(self.conc["group"], WANT_GROUP)

    def test_every_main_run_keeps_its_own_group(self):
        """Not merely exempt from `cancel-in-progress` -- exempt from cancellation.

        This block keeps the default single pending slot, so one active main run plus one pending
        means a third arrival displaces the pending one; `cancel-in-progress: false` does not stop
        it. A group per COMMIT does not stop it either, which a round had to point out: two runs of
        one commit share that group. Per RUN does.
        """
        self.assertIn("github.run_id", self.conc["group"])
        self.assertIn("refs/heads/main", self.conc["group"])

    def test_main_and_the_other_refs_cannot_land_in_one_group(self):
        """The namespaces are separate, so no branch name can be contrived into main's group.

        With the discriminator appended to the ref -- `ci-<ref>-<sha>` -- a branch named
        `main-<that sha>` would have produced main's group. Two `format()` calls with different
        prefixes cannot collide, whatever the ref is called.
        """
        self.assertIn("format('ci-main-run-{0}', github.run_id)", self.conc["group"])
        self.assertIn("format('ci-ref-{0}', github.ref)", self.conc["group"])

    def test_cancellation_is_disabled_for_main_and_not_for_everything_else(self):
        self.assertEqual(self.conc.get("cancel-in-progress"), WANT_CANCEL)

    def test_it_reports_the_expression_inverted(self):
        """The control the substring version could not give: cancel ONLY main."""
        inverted = CI.read_text(encoding="utf-8").replace(
            "github.ref != 'refs/heads/main' }}", "github.ref == 'refs/heads/main' }}", 1)
        self.assertNotEqual(workflow_concurrency(inverted).get("cancel-in-progress"), WANT_CANCEL)



class JobLevelEnvHasNoRunnerContext(unittest.TestCase):
    """OpenAgenticFramework#760: `runner` is a step-level context. In job-level ``env:`` it makes
    GitHub refuse to parse the whole file, so no job is created by any trigger and the run shows as
    a red tick with zero jobs -- indistinguishable, in the run list, from a test that failed.

    Two files carried this at once, and one of them had never run since the day it merged, so this
    is a shape rather than a slip. A step-level ``env:`` may use the context freely; ci.yml does.

    Like the rest of this file it reads indented text, because nothing in ``tests/`` may import
    PyYAML. That is why the controls below cover a comment inside the block, an inline mapping and
    a mention inside a comment: a hand-read of YAML gets each of those wrong by default, and the
    first version of this guard got all three wrong.
    """

    JOB_ENV_INDENT = 4          # jobs: 0, the job's name 2, the job's own keys 4

    @staticmethod
    def _indent(line: str) -> int:
        return len(line) - len(line.lstrip(" "))

    @classmethod
    def _is_skippable(cls, line: str) -> bool:
        """A blank line or a whole-line comment: neither ends a mapping, neither carries a value."""
        return not line.strip() or line.lstrip().startswith("#")

    @classmethod
    def _job_level_env_values(cls, text: str) -> list[str]:
        """Every value written in a job's own ``env:``, inline form included, comments excluded."""
        values, inside = [], False
        for line in text.splitlines():
            if cls._is_skippable(line):
                continue                        # a comment must not close the block (#760 round)
            if inside and cls._indent(line) <= cls.JOB_ENV_INDENT:
                inside = False                  # fall through: this line may itself be an env:
            stripped = line.strip()
            if cls._indent(line) == cls.JOB_ENV_INDENT and stripped.startswith("env:"):
                inside = True
                rest = stripped[len("env:"):].strip()
                if rest:
                    values.append(rest)         # env: {TMP: ...} on one line
                continue
            if inside:
                values.append(stripped)
        return values

    def test_no_workflow_uses_the_runner_context_in_job_level_env(self):
        offenders = []
        for path in workflow_files():
            for value in self._job_level_env_values(path.read_text()):
                if "runner." in value:
                    offenders.append(f"{path.name}: {value}")
        self.assertEqual(offenders, [], "job-level env may not use the runner context")

    def test_it_reads_the_workflows_that_are_there(self):
        """Without this, a `workflow_files()` returning nothing would make the guard above pass for
        every repository on earth. ci.yml has a job-level env, so the reader must find values."""
        self.assertGreater(len(workflow_files()), 1)
        self.assertTrue(
            any(self._job_level_env_values(p.read_text()) for p in workflow_files()),
            "no job-level env value was read from any workflow",
        )

    def test_it_finds_a_planted_use(self):
        planted = (
            "jobs:\n  bench:\n    runs-on: ubuntu-latest\n    env:\n"
            "      OAF_TMP: ${{ runner.temp }}\n    steps:\n    - run: true\n"
        )
        self.assertTrue(any("runner." in v for v in self._job_level_env_values(planted)))

    def test_a_comment_does_not_end_the_block(self):
        """A whole-line comment leaves the YAML mapping open. The first version of this guard
        treated it as the end of the block and missed the offending line underneath."""
        planted = (
            "jobs:\n  bench:\n    runs-on: ubuntu-latest\n    env:\n"
            "# a comment does not end the mapping\n"
            "      OAF_TMP: ${{ runner.temp }}\n    steps:\n    - run: true\n"
        )
        self.assertTrue(any("runner." in v for v in self._job_level_env_values(planted)))

    def test_an_inline_mapping_is_read(self):
        """``env: {A: b}`` puts the values on the ``env:`` line itself."""
        planted = (
            "jobs:\n  bench:\n    runs-on: ubuntu-latest\n"
            '    env: {OAF_TMP: "${{ runner.temp }}"}\n    steps:\n    - run: true\n'
        )
        self.assertTrue(any("runner." in v for v in self._job_level_env_values(planted)))

    def test_a_step_level_use_is_not_reported(self):
        """The mirror control: a step-level env is legal, and ci.yml relies on it."""
        legal = (
            "jobs:\n  bench:\n    runs-on: ubuntu-latest\n    steps:\n    - run: true\n"
            "      env:\n        TMPDIR: ${{ runner.temp }}\n"
        )
        self.assertEqual([v for v in self._job_level_env_values(legal) if "runner." in v], [])

    def test_a_mention_inside_a_comment_is_not_reported(self):
        """A comment naming the trap -- this file is full of them -- is not a use of it."""
        legal = (
            "jobs:\n  bench:\n    runs-on: ubuntu-latest\n    env:\n"
            "      # runner.temp is illegal here, which is why this reads RUNNER_TEMP\n"
            "      OAF_TMP: set-in-a-step\n    steps:\n    - run: true\n"
        )
        self.assertEqual([v for v in self._job_level_env_values(legal) if "runner." in v], [])

if __name__ == "__main__":
    unittest.main()
