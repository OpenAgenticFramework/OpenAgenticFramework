# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""*Act without asking* in the browser, on a kept install with a real model
(OpenAgenticFramework#572, done-when 3).

Never in CI, and not reached by ``unittest discover -s tests``. It runs on the host of a stack
brought up by::

    OAF_FIRSTRUN_SUITE=phase3 OAF_FIRSTRUN_PROJECT=<yours> OAF_FIRSTRUN_KEEP=1 scripts/first_run.sh
    OAF_LIVE=1 OAF_LIVE_KEEP_DIR=~/.oaf-firstrun/<yours> OAF_LIVE_KEY=… OAF_LIVE_MODEL=… \\
      python3 -I tests/integration/test_yolo_live.py

The provider is set up the way the agents gate sets it up (``AgentsLive._provider``); everything
the test asserts is done in the browser by ``live_yolo_browser.py``, real UI actions only: as the
admin, turn the setting on, see the banner, have the assistant build **and publish** an agent and a
workflow with no approval card at all, turn it off from the banner, and see the cards return.

**What counting cards does and does not prove, after OpenAgenticFramework#591.** When this gate was
written, a first build asked before it made anything, so "zero cards" was the whole claim. M15
section 3 *A first build, and building without asking* then made a first build ask nothing until
its **first publish**: with this setting off, a build raises exactly one card, at the publish. So
two things changed here. The card the ``cards return`` stage waits for arrives after a whole build,
not within two minutes (``live_yolo_browser.cards_return``), and zero cards during a build is no
longer evidence about *this* setting. That is why the run events are read for the rule that answered
(``_answers``): `act_without_asking` is this setting, `first_build` is #591. M09 reads the setting
first, so with it on **every** answered action of the two builds' own runs, test runs and publishes
alike, must name it. Not proved here: the rule on a call the gate let through with no action at all
(a create), and anything about the runs a test run starts.

Settings are ``AgentsLive``'s (``OAF_LIVE``, ``OAF_LIVE_KEEP_DIR``, ``OAF_LIVE_KEY``,
``OAF_LIVE_PROVIDER``, ``OAF_LIVE_MODEL``, ``OAF_LIVE_HOST``).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import unittest
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from test_phase3_agents_live import LIVE, PLAYWRIGHT_IMAGE, ROOT, AgentsLive  # noqa: E402

STAGES = ["turn on", "banner on home", "build an agent unasked", "build a workflow unasked",
          "turn off", "cards return"]

#: The two unasked builds, and the publish each of them makes.
PUBLISHES = {"build an agent unasked": "publishAgent",
             "build a workflow unasked": "publishWorkflow"}

#: The events of an answered pending action. (`cancelled` is the run ending, not an answer.)
ANSWERED = {"run.pending_action.approved", "run.pending_action.rejected",
            "run.pending_action.expired"}


@unittest.skipUnless(LIVE, "NOT RUN: set OAF_LIVE=1 and OAF_LIVE_KEY")
class ActWithoutAskingLive(AgentsLive):
    """The setting's whole life in one browser session: each stage is the next one's
    precondition."""

    def test_a_person_builds_and_publishes_with_no_card_then_cards_return(self) -> None:
        provider_id, model = self._provider()
        print(f"yolo: provider {provider_id} model {model}", flush=True)
        settings = self._ok("GET", "/v1/assistant/settings")
        self.assertFalse(settings["act_without_asking"], "the setting is not off by default")
        shown = self._yolo_browser(STAGES)
        for stage in STAGES:
            self.assertIn(stage, shown, f"stage {stage!r} missing from the browser's answer")
        self.assertEqual(shown["build an agent unasked"]["cards"], 0)
        self.assertEqual(shown["build a workflow unasked"]["cards"], 0)
        self.assertGreaterEqual(shown["cards return"]["cards"], 1)
        # Every check below reads one build's own run, found from the builder the browser was on.
        # An install is kept, so a workspace-wide list also holds what an earlier execution left.
        runs = {stage: self._builder_run(shown[stage]) for stage in (*PUBLISHES, "cards return")}
        self.assertEqual(len(set(runs.values())), len(runs), f"two stages share one run: {runs}")
        # **Which card came back.** A card on the builder is not the claim; the claim is that the
        # publish is waiting on a person again. With the setting off a first build keeps exactly
        # one card, at the first publish (M15 section 3, OpenAgenticFramework#591), and the action
        # itself says which call it confirms -- so this reads `confirms.operation_id` rather than
        # the card's wording. Nobody answered it, so it is still open, and it is this run's only one.
        confirms = list(self._changes(runs["cards return"], "open").values())
        print(f"yolo: open assistant_change actions confirm {confirms}", flush=True)
        self.assertEqual(confirms, ["publishAgent"],
                         "with the setting off, the card that came back is not the one holding the "
                         f"publish: this build's open actions confirm {confirms}. That is the "
                         "checkpoint the setting removed, so it is the one that has to return.")
        # The audit log says who turned it on and who turned it off, through the API the UI's
        # audit screen reads.
        audit = self._ok("GET", "/v1/audit?action=assistant.settings.updated&limit=10")
        changes = [((e.get("entry") or {}).get("after") or {}).get("act_without_asking")
                   for e in audit.get("items", [])]
        print(f"yolo: audit of the setting (newest first) {changes}", flush=True)
        self.assertEqual(sorted(changes[:2], key=str), [False, True])
        # **Which rule answered, not just that nothing was asked.** Since
        # OpenAgenticFramework#591 a first build asks nothing anyway: its test runs are answered by
        # `first_build` and, with the per-build switch on, so is its publish. So "zero cards" is no
        # longer evidence about *this* setting. The run events name the rule
        # (M15 section 3 *Acting without asking*: `approval` on `run.pending_action.approved` is
        # `act_without_asking`, `first_build` or `build_without_asking`). M09 reads the workspace
        # setting first, for a test run as for a publish, so while it is on it answers **every**
        # action of both builds, and each build's publish has to be among them.
        for stage, publish in PUBLISHES.items():
            seen = self._answers(runs[stage])
            print(f"yolo: {stage}: answered actions {seen}", flush=True)
            self.assertIn((publish, "act_without_asking"), seen,
                          f"{stage}: its {publish} was not answered by the workspace setting. "
                          f"Seen in its run: {seen} -- 'first_build' alone is "
                          "OpenAgenticFramework#591 doing the work, which would pass with this "
                          "setting never read at all.")
            self.assertEqual([a for a in seen if a[1] != "act_without_asking"], [],
                             f"{stage}: the workspace setting did not answer every action")

    def _builder_run(self, shown: dict) -> str:
        """The assistant run of the conversation whose builder the browser was on."""
        conversation_id = shown["builder url"].rstrip("/").rsplit("/", 1)[-1]
        self.assertTrue(conversation_id.startswith("asc_"),
                        f"the builder url names no conversation: {shown['builder url']}")
        return str(self._ok("GET", f"/v1/assistant/conversations/{conversation_id}")["run_id"])

    def _changes(self, run_id: str, status: str) -> dict[str, str | None]:
        """One run's `assistant_change` actions with this status: id to the operation confirmed."""
        page = self._ok("GET", f"/v1/pending-actions?status={status}&kind=assistant_change"
                               f"&run_id={run_id}&limit=200")
        self.assertFalse(page.get("next_cursor"), f"{run_id}: more than 200 {status} actions")
        for action in page["items"]:
            self.assertEqual(action["run_id"], run_id, "an action of another run was listed")
        return {a["id"]: (a.get("confirms") or {}).get("operation_id") for a in page["items"]}

    def _answers(self, run_id: str) -> list[tuple[str | None, str | None]]:
        """The operation and the rule of every answered pending action of ``run_id``, in order.

        The rule is `run.pending_action.approved`'s `approval`, which M15 and M09 define as
        `act_without_asking` (the workspace setting, OpenAgenticFramework#572), `first_build` or
        `build_without_asking` (OpenAgenticFramework#591); the operation is the action's own
        `confirms`, because the event does not carry it. An action a person answered, or its
        deadline did, names no rule: it is in the list with ``None``, never left out of it.

        **What this does not read:** the calls M09's gate let through without any action (a create,
        a draft edit), which are on `run.operation.*`, and the actions of the runs a test run starts.

        Every page of the run's events is read: a build writes more than one, and its publish is
        near the end. A read that fails is a failure, never "no answers".
        """
        operations = self._changes(run_id, "approved")
        seen: list[tuple[str | None, str | None]] = []
        after = ""
        for _ in range(200):
            items = self._ok("GET", f"/v1/runs/{run_id}/events?limit=200{after}")["items"]
            if not items:
                return seen
            for event in items:
                payload = event.get("payload") or {}
                if event.get("type") in ANSWERED:
                    seen.append((operations.get(payload.get("pending_action_id")),
                                 payload.get("approval")))
            after = f"&after={items[-1]['epoch']}.{items[-1]['seq']}"
        raise AssertionError(f"run {run_id}: more than 200 pages of events")

    def _yolo_browser(self, stages: list[str]) -> dict:
        cfg = {"stages": stages, "ui": self.ui, "email": self.admin["email"],
               "password": self.admin["password"], "otpauth": self.admin["otpauth"]}
        script = ("set -e; python3 -m pip install -q --no-cache-dir --disable-pip-version-check "
                  "--require-hashes --only-binary :all: --target /tmp/pkgs -r /e2e/requirements.txt "
                  "</dev/null >&2; exec python3 -I /live/live_yolo_browser.py")
        done = subprocess.run(
            ["docker", "run", "--rm", "-i", "--name", f"yolo-gate-{uuid.uuid4().hex[:6]}",
             "--network", "host", "--user", f"{os.getuid()}:{os.getgid()}", "-e", "HOME=/tmp",
             # The browser must not see Docker's own network changes (OpenAgenticFramework#137).
             "--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--security-opt",
             f"seccomp={ROOT / 'e2e' / 'first_run' / 'no-network-events.seccomp.json'}",
             "-v", f"{ROOT / 'e2e' / 'first_run'}:/e2e:ro", "-v", f"{HERE}:/live:ro", "-w", "/tmp",
             PLAYWRIGHT_IMAGE, "sh", "-c", script],
            input=json.dumps(cfg).encode(), capture_output=True, timeout=2400)
        err = done.stderr.decode(errors="replace")
        for value in (self.admin["password"], self.admin["otpauth"], os.environ["OAF_LIVE_KEY"]):
            err = err.replace(value, "[redacted]")
        out = done.stdout.decode().strip().splitlines()
        shown = json.loads(out[-1]) if out else {}
        print(f"yolo: browser -> {json.dumps(shown)[:1200]}", flush=True)
        if done.returncode != 0:
            print(f"yolo: runs at the failure: {self._recent_runs()}", flush=True)
        self.assertEqual(done.returncode, 0,
                         f"failed at {shown.get('failed at')} (the setting: "
                         f"{shown.get('setting')}):\n{err[-4000:]}")
        return shown


if __name__ == "__main__":
    unittest.main()
