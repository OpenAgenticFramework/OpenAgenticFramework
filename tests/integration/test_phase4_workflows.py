# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""Phase 4 Task 10's integration tests (OpenAgenticFramework#82), exit check E1.

    A workflow with a webhook trigger, an agent node, a branch, an approval and an output runs end
    to end and is inspected node by node. A run waits for an approval across a platform restart
    and resumes, after being approved from a chat message.

**How it runs.** On the HOST, against one throwaway install that `scripts/first_run.sh`
(`OAF_FIRSTRUN_SUITE=phase4`) brought up from the generated compose.yaml and set up through a real
browser (e2e/phase4/), with the model stub (tests/fixtures/llm-stub/) as the tenant's provider:

    OAF_FIRSTRUN_SUITE=phase4 OAF_FIRSTRUN_PROJECT=oaf-smoke-p4-<you> scripts/first_run.sh

Never point it at a stack you care about: it restarts that stack's api and orchestrator. Without
that handoff (`uv run pytest tests -q`, CI's unit job) every live test here skips, saying why; the
static compose check still runs.

What first_run.sh hands it, by environment:

  OAF_P4_HANDOFF     the 0600 file the setup wrote: `{api_key, provider_id, user_id, mm_username, mail_domain}`; read once, deleted
  OAF_P4_PROJECT     the compose project
  OAF_P4_COMPOSE     the compose file arguments, one per line
  OAF_P4_API_URL / OAF_P4_UI_URL / OAF_P4_LLM_URL
  OAF_P4_MM_URL / OAF_P4_MM_CA / OAF_P4_MM_TOKEN   the Mattermost stub, its CA, its planted bot token
  OAF_P4_SMTP_ADDR   the inbound-email listener (`triggers-smtp`, profile `inbound-email`) as host:port

**The workflow** (built and published through the public API, as a builder would):

    hook (trigger.webhook, header key, with result) -> ask (agent.published, the model stub)
      -> check (logic.if: the answer is the stub's)
           true  -> reply (output.respond_webhook: the agent's answer, to the waiting caller)
                      -> approve (human.approval, the admin): the last node, its output the run's
           false -> unexpected (logic.stop_error)

Two outputs, both asserted: the reply answers the webhook's caller while the run goes on to wait
for its approval (M09 P4S-26: the run continues after responding), and the approval's items are
the run's final output once it is approved.

**The agent node** is a published agent (`agent.published`, engine minimal@0.1.0, model `stub-1`),
made through the agents API first. Not `agent.quick`: oaf-orchestrator#100 starts every agent
child but a quick agent's, which waits on a contract gap (OpenAgenticFramework#361); the node is
the issue's "agent node" either way.

**The approval** is answered from a chat message, by `answer_approval`. The setup configured the
workspace's Mattermost adapter at the Mattermost stub (tests/fixtures/mattermost-stub/, https) and
verified the admin's own channel with the code M13 posted there. When the run asks, M13 posts each
recipient a message carrying an `approval_link` of their own (`notify_pending_action`,
oaf-api#516); the suite reads that post from the stub, takes the credential from the link's
fragment and answers `approvePendingAction` with it, as the approval page the link opens does.

**Secrets.** The API key, the webhook key and its address token, and the approval link are bearer
values: each goes in a header and nowhere else, and no message here quotes a
response body that could hold one.
"""

from __future__ import annotations

import json
import os
import re
import smtplib
import ssl
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from email.message import EmailMessage
from pathlib import Path
from urllib.parse import urlparse

import pytest

ROOT = Path(__file__).resolve().parents[2]
TERMINAL = frozenset({"succeeded", "failed", "cancelled", "timed_out"})
# oaf-triggers' header-key header (`oaf_triggers.webhooks.signature.HEADER_KEY`).
HOOK_KEY_HEADER = "OAF-Webhook-Key"
# The model stub answers `STUB-ANSWER: <the last user turn>` (tests/fixtures/llm-stub/stub.py).
STUB_PREFIX = "STUB-ANSWER: "
# Publish needs a completed passing test of the draft (M08 step 10b, OpenAgenticFramework#628), and
# these cases drive a published workflow, not the gate (a test run would wait on their approvals).
# So this publish says so and overrides, which M08 allows a caller under its own credential.
UNTESTED = {"override_failing_tests": {"reason": "phase 4 suite: the graph is the fixture"}}
# An agent node's item is `{task, fields?}` and `task` is the child's message
# (oaf-orchestrator interpreter/agents.py), so the edge into it maps one.
PROMPT = "What is 2+2?"
STUB_MODEL = "stub-1"
ENGINE = {"engine_id": "minimal", "version": "0.1.0"}
# The webhook holds its caller this long for the respond node, then answers 202 (M09 P4S-26). The
# reply comes after the agent's child run, which the model stub holds for 3 s.
RESPOND_TIMEOUT_S = 60
WAIT_BOUND_S = 180        # from the firing to the run waiting on its approval
READY_BOUND_S = 240       # the platform answering again after the restart
END_BOUND_S = 180         # from the approval to a terminal run
POLL_S = 1.0
# The platform containers restarted while the run waits (the issue: orchestrator and api).
RESTARTED = ("api", "api-internal", "orchestrator", "orchestrator-worker")
NODES = ("hook", "ask", "check", "reply", "approve", "unexpected")
# The inbound-email line's one allowed sender (the trigger node's allowlist).
INBOUND_SENDER = "sender@oaf-e2e.test"


# --------------------------------------------------------------------------- the platform


@dataclass
class Platform:
    api_url: str
    ui_url: str
    project: str
    compose: list[str]
    api_key: str = field(repr=False)
    provider_id: str = ""
    user_id: str = ""
    mm_username: str = ""
    mm_url: str = ""
    mm_ca: str = ""
    mm_token: str = field(default="", repr=False)
    mail_domain: str = ""
    #: The admin's session, and the refresh token that renews it (OpenAgenticFramework#413). Both
    #: empty unless a suite hands them over, and ``api`` renews nothing while they are: phase 4 calls
    #: with ``api_key`` and never sets either, so its behaviour does not change.
    session: str = field(default="", repr=False)
    refresh_token: str = field(default="", repr=False)
    refreshes: int = 0

    def api(self, method: str, path: str, body: object | None = None, *, bearer: str | None = None,
            headers: dict[str, str] | None = None, timeout: float = 30,
            _renew: bool = True) -> tuple[int, object]:
        """One API call, with the suite's key unless another bearer is named. A connection failure
        is status 0 (the platform may be down on purpose); the caller decides what that means."""
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(self.api_url + path, data=data, method=method)
        req.add_header("Authorization", f"Bearer {bearer or self.api_key}")
        req.add_header("Origin", self.ui_url)
        req.add_header("Accept", "application/json")
        if data is not None:
            req.add_header("Content-Type", "application/json")
        for name, value in (headers or {}).items():
            req.add_header(name, value)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw, status = resp.read(), resp.status
        except urllib.error.HTTPError as exc:
            raw, status = exc.read(), exc.code
        except OSError:
            return 0, None
        # A session access token lives `access_token_minutes` -- 1 to 15, default 15 (ADR 0009
        # amendment 6) -- and a suite can outlive that. Renew ON THE 401 and retry ONCE: a timer
        # would have to read that setting, and `_renew` is the only clock-free way to be right for
        # every value of it. One retry, so a 401 that is not an expiry is still answered as a 401.
        # Anything but the api_key. Gating on `bearer == self.session` was wrong: a check binds
        # `sess = session(p)` once and reuses it, so after the first renewal every later call carries
        # the PREVIOUS token -- which is exactly when renewal is needed, and exactly when that guard
        # refused it. The api_key does not expire and must never renew, which is the only distinction
        # this fence has to make.
        if (status == 401 and _renew is not False and bearer and bearer != self.api_key
                and self.refresh_token):
            if self._renew():
                return self.api(method, path, body, bearer=self.session, headers=headers,
                                timeout=timeout, _renew=False)
        try:
            return status, json.loads(raw) if raw else None
        except ValueError:
            return status, None

    def _renew(self) -> bool:
        """Exchange the refresh token for a new access token; True when the session moved on.

        ``POST /v1/auth/refresh`` rotates the token on every use (ADR 0009 point 2), so the new
        cookie is kept too -- using the old one again is what reuse detection revokes the family
        for. A failure here is not raised: the caller's original 401 is returned instead, which is
        the honest answer when the renewal is what failed.
        """
        req = urllib.request.Request(self.api_url + "/v1/auth/refresh", data=b"", method="POST")
        req.add_header("Cookie", f"__Secure-oaf_refresh={self.refresh_token}")
        # Both are required by the endpoints that read the refresh cookie (ADR 0009 point 4): the
        # configured UI origin AND this custom header, or the call is refused. Without the header the
        # renewal fails, `_renew` returns False, and the dead session's 401 is handed back -- a fix
        # that looks right, passes every control written against a fake wire, and does nothing at all
        # against a conforming server.
        req.add_header("Origin", self.ui_url)
        req.add_header("X-OAF-Auth", "1")
        req.add_header("Accept", "application/json")
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                body = json.loads(resp.read() or b"{}")
                cookies = resp.headers.get_all("Set-Cookie") or []
        except (urllib.error.HTTPError, OSError, ValueError):
            return False
        token = body.get("access_token") or body.get("session") or body.get("token")
        if not isinstance(token, str) or not token:
            return False
        rotated = ""
        for raw_cookie in cookies:
            if raw_cookie.startswith("__Secure-oaf_refresh="):
                rotated = raw_cookie.split("=", 1)[1].split(";", 1)[0]
                break
        self.session = token
        self.refreshes += 1
        # No successor cookie means this was the 10-second grace for an already-superseded token
        # (ADR 0009 point 2): it returns one access token and sets no cookie. The token we just used
        # is therefore spent, and using it again revokes the whole family -- so take the access token
        # and stop renewing rather than keep a dead one and find out later.
        self.refresh_token = rotated
        return True

    def hook(self, path: str, key: str, body: dict) -> tuple[int, object]:
        """One webhook delivery as an outside sender makes it: no platform credential at all."""
        req = urllib.request.Request(self.api_url + path, data=json.dumps(body).encode(), method="POST")
        req.add_header("Content-Type", "application/json")
        req.add_header("Accept", "application/json")
        req.add_header(HOOK_KEY_HEADER, key)
        try:
            with urllib.request.urlopen(req, timeout=RESPOND_TIMEOUT_S + 30) as resp:
                raw, status = resp.read(), resp.status
        except urllib.error.HTTPError as exc:
            raw, status = exc.read(), exc.code
        except OSError as exc:
            raise AssertionError(f"POST /v1/hooks/<token>: could not reach the API: {type(exc).__name__}") from None
        try:
            return status, json.loads(raw) if raw else {}
        except ValueError:
            return status, {}

    @staticmethod
    def code(body: object) -> str:
        if isinstance(body, dict) and isinstance(body.get("error"), dict):
            return str(body["error"].get("code"))
        return ""

    def ok(self, method: str, path: str, body: object | None = None, expect: tuple[int, ...] = (200,),
           bearer: str | None = None) -> dict:
        status, out = self.api(method, path, body, bearer=bearer)
        assert status in expect, f"{method} {path.split('?')[0]}: {status} {self.code(out)}"
        return out if isinstance(out, dict) else {}

    def wait_ready(self, bound_s: float) -> None:
        deadline = time.monotonic() + bound_s
        while time.monotonic() < deadline:
            try:
                with urllib.request.urlopen(self.api_url + "/readyz", timeout=3) as resp:
                    ready = resp.status == 200
            except OSError:
                ready = False
            if ready and self.api("GET", "/v1/tenant", timeout=5)[0] == 200:
                return
            time.sleep(1)
        raise AssertionError(f"the platform was not ready within {bound_s:g} s")

    # ------------------------------------------------------------------ docker

    def docker(self, *args: str, stdin: str | None = None, timeout: float = 120) -> str:
        done = subprocess.run(["docker", *args], input=stdin, capture_output=True, text=True, timeout=timeout)
        if done.returncode != 0:
            # stderr only, and its tail.
            raise AssertionError(f"docker {args[0]} {args[1] if len(args) > 1 else ''} exited "
                                 f"{done.returncode}: {done.stderr.strip()[-300:]}")
        return done.stdout

    def dc(self, *args: str, timeout: float = 300) -> str:
        return self.docker("compose", "-p", self.project, *self.compose, *args, timeout=timeout)

    def containers(self, service: str) -> list[str]:
        """Every running container of that service; at least one, or an assertion.

        `orchestrator-worker` runs `replicas: 2` since glue#460, so "the container of a service"
        is no longer a question with one answer. Zero remains an error: a caller handed an empty
        list does nothing and reports success.
        """
        ids = self.docker("ps", "-q", "--no-trunc",
                          "--filter", f"label=com.docker.compose.project={self.project}",
                          "--filter", f"label=com.docker.compose.service={service}").split()
        if not ids:
            raise AssertionError(f"no running {service} container in {self.project}")
        return ids

    @staticmethod
    def restarted_every_container(before: dict[str, dict[str, str]],
                                  after: dict[str, dict[str, str]]) -> list[str]:
        """The services where some container came through a restart untouched.

        A container restarted iff its (id, started-at) pair is gone: a surviving pair is the same
        container with the same start time, which is exactly what "did not restart" looks like. A
        replaced container has a new id, so its pair cannot survive either -- which is correct,
        since a new container did start.
        """
        return sorted(s for s in before if set(before[s].items()) & set(after[s].items()))

    def container(self, service: str) -> str:
        """The one running container of a service that has exactly one.

        Still strict: for a single service a second container is a surprise to fail on, not to
        choose from. Anything that may be replicated asks `containers` instead.
        """
        ids = self.containers(service)
        if len(ids) != 1:
            raise AssertionError(f"expected one running {service} container in {self.project}, found {len(ids)}")
        return ids[0]

    def started_at(self, service: str) -> dict[str, str]:
        """When each container of that service last started, keyed by container id.

        Keyed, not a sorted tuple. A tuple was the first shape here and it could not answer the
        question the caller asks: `(old1, old2) != (old1, new2)` is true with one worker never
        touched, so a comparison of tuples proves only that SOMETHING restarted. The caller pairs
        each id with its own timestamp instead -- see `restarted_every_container`.
        """
        return {cid: self.docker("inspect", "--format", "{{.State.StartedAt}}", cid).strip()
                for cid in self.containers(service)}



def _handoff_or_skip() -> dict | None:
    path = os.environ.get("OAF_P4_HANDOFF", "").strip()
    if not path:
        return None
    try:
        with open(path) as f:
            return json.load(f)
    finally:
        try:
            os.remove(path)
        except OSError:
            pass


@pytest.fixture(scope="module")
def platform() -> Platform:
    data = _handoff_or_skip()
    if data is None:
        pytest.skip("OAF_P4_HANDOFF is not set: the live phase 4 tests run only through "
                    "scripts/first_run.sh (OAF_FIRSTRUN_SUITE=phase4)")
    missing = [n for n in ("OAF_P4_API_URL", "OAF_P4_UI_URL", "OAF_P4_PROJECT", "OAF_P4_COMPOSE", "OAF_P4_MM_URL", "OAF_P4_MM_CA",
                         "OAF_P4_MM_TOKEN")
               if not os.environ.get(n, "").strip()]
    assert not missing, f"first_run.sh handed over no {missing}"
    p = Platform(
        api_url=os.environ["OAF_P4_API_URL"].rstrip("/"),
        ui_url=os.environ["OAF_P4_UI_URL"].rstrip("/"),
        project=os.environ["OAF_P4_PROJECT"],
        compose=[a for a in os.environ["OAF_P4_COMPOSE"].splitlines() if a],
        api_key=data["api_key"],
        provider_id=data["provider_id"],
        user_id=data["user_id"],
        mm_username=data["mm_username"],
        mm_url=os.environ.get("OAF_P4_MM_URL", "").rstrip("/"),
        mm_ca=os.environ.get("OAF_P4_MM_CA", ""),
        mm_token=os.environ.get("OAF_P4_MM_TOKEN", ""),
        mail_domain=data.get("mail_domain", ""),
    )
    p.wait_ready(120)
    return p


# --------------------------------------------------------------------------- the approval answer


def link_from_chat(p: Platform, action_id: str, *, deadline_s: float = 120.0) -> str:
    """The approval link M13 posted to the recipient's verified Mattermost channel for this action
    (oaf-api#516): the credential in the fragment of `<ui>/approve/<action id>#<credential>`,
    read from the Mattermost stub's record of the post. Polled under a deadline and an iteration
    cap; fails with what it saw, never with the link."""
    link = re.compile(r"https?://\S+/approve/" + re.escape(action_id) + r"#([^\s)>\]]+)")
    context = ssl.create_default_context(cafile=p.mm_ca)
    start, seen = time.monotonic(), 0
    for _ in range(120):
        req = urllib.request.Request(p.mm_url + "/stub/posts")
        req.add_header("Authorization", f"Bearer {p.mm_token}")
        with urllib.request.urlopen(req, timeout=10, context=context) as resp:
            posts = [x for x in json.load(resp).get("posts") or [] if x.get("username") == p.mm_username]
        seen = len(posts)
        for post in reversed(posts):
            match = link.search(post.get("message", ""))
            if match:
                return match.group(1)
        if time.monotonic() - start > deadline_s:
            break
        time.sleep(2)
    raise AssertionError(f"no Mattermost message with an approval link for {action_id} reached the "
                         f"recipient within {deadline_s:g} s ({seen} post(s) to them seen)")


def answer_approval(p: Platform, action: dict) -> dict:
    """Approve one pending action as its recipient would, from the chat message they were sent:
    the approval link in the Mattermost message M13 posted to their verified channel, followed
    (`approvePendingAction` with the link's credential as the bearer, as the approval page does)."""
    link = link_from_chat(p, action["id"])
    status, body = p.api("POST", f"/v1/pending-actions/{action['id']}/approve",
                         {"comment": "approved from the chat message"}, bearer=link)
    assert status == 200, f"approvePendingAction with the chat message's approval link: {status} {p.code(body)}"
    # Once M9 records the answer the link is refused (M01's current_approval_link reads nothing).
    again, body = p.api("POST", f"/v1/pending-actions/{action['id']}/approve", {}, bearer=link)
    assert again in (401, 403, 409), f"a second answer through the same link was {again} {p.code(body)}"
    return body if isinstance(body, dict) else {}


# --------------------------------------------------------------------------- the workflow


def _agent(p: Platform) -> str:
    """A published agent on the model stub: the workflow's agent node runs it as a child run."""
    status, agent = p.api("POST", "/v1/agents", {"name": f"Phase 4 agent {int(time.time())}"})
    assert status in (200, 201), f"POST /v1/agents: {status} {p.code(agent)}"
    req_headers = {"If-Match": f'"{agent["revision"]}"'}
    status, drafted = p.api("PATCH", f"/v1/agents/{agent['id']}", {
        "prompt": "You answer in one short sentence.",
        "model": {"provider_id": p.provider_id, "model_name": STUB_MODEL},
        "engine": ENGINE,
    }, headers=req_headers)
    assert status == 200, f"PATCH /v1/agents/<id>: {status} {p.code(drafted)}"
    status, version = p.api("POST", f"/v1/agents/{agent['id']}/publish", None,
                            headers={"If-Match": f'"{drafted["revision"]}"'})
    assert status in (200, 201), f"POST /v1/agents/<id>/publish: {status} {p.code(version)}"
    return agent["id"]


def _graph(agent_id: str, recipient_id: str) -> dict:
    def node(nid, slug, settings, mode, x):
        return {"id": nid, "kind": {"slug": slug, "version": 1}, "settings": settings,
                "mode": mode, "position": {"x": x, "y": 0}}

    def edge(a, port, b, mapping=None):
        e = {"from_node": a, "from_port": port, "to_node": b, "to_port": "main"}
        if mapping:
            e["mapping"] = {"fields": mapping}
        return e

    return {
        "nodes": [
            node("hook", "trigger.webhook",
                 {"auth_mode": "header_key", "response_mode": "with_result", "timeout_s": RESPOND_TIMEOUT_S},
                 "all_items", 0),
            node("ask", "agent.published", {"agent_id": agent_id}, "per_item", 200),
            node("check", "logic.if", {"condition": f'item.answer.startsWith("{STUB_PREFIX}")'},
                 "per_item", 400),
            node("reply", "output.respond_webhook",
                 {"status": 200, "headers": {"Content-Type": "application/json"},
                  "body": '{"answer": items[0].answer}'},
                 "all_items", 600),
            node("approve", "human.approval",
                 {"subject": "Phase 4 exit check: send the agent's answer?",
                  # All items at once (the kind's default mode), so the scope is `items`.
                  "description": "The agent answered: {{ items[0].answer }}",
                  "recipients": [recipient_id]},
                 "all_items", 800),
            node("unexpected", "logic.stop_error",
                 {"message": "the agent's answer was not the model stub's"}, "all_items", 600),
        ],
        "edges": [
            edge("hook", "main", "ask", {"task": json.dumps(PROMPT)}),
            edge("ask", "main", "check"),
            edge("check", "true", "reply"),
            edge("reply", "main", "approve"),
            edge("check", "false", "unexpected"),
        ],
    }


def _publish(p: Platform, agent_id: str, recipient_id: str) -> dict:
    created = p.ok("POST", "/v1/workflows", {
        "name": f"Phase 4 exit check {int(time.time())}",
        "description": "webhook -> agent -> branch -> reply -> approval",
        "graph": _graph(agent_id, recipient_id),
    }, expect=(201,))
    wf = created.get("workflow", created)
    problems = created.get("problems") or wf.get("problems") or []
    assert not problems, f"the draft has graph problems: {problems}"
    # Publish is a draft write: If-Match with the draft's revision (oaf-api m08 routes).
    status, published = p.api("POST", f"/v1/workflows/{wf['id']}/publish", UNTESTED,
                              headers={"If-Match": f'"{wf["revision"]}"'})
    assert status == 201, f"POST /v1/workflows/<id>/publish: {status} {p.code(published)}"
    published = published if isinstance(published, dict) else {}
    version = published.get("version")
    if isinstance(version, dict):
        version = version.get("version")
    assert isinstance(version, int) and version >= 1, f"publish answered no version: {sorted(published)}"
    return {"id": wf["id"], "version": version}


def _webhook(p: Platform, wf: dict) -> tuple[str, str, str]:
    """The webhook of the published version's `hook` node: its address, its key and its id.

    M11 creates a trigger for each trigger node when M8 tells it a version was published
    (oaf-api#511, oaf-triggers#32), with no secret until it is rotated. The suite never creates one
    itself: a publish that leaves the workflow without its trigger fails here."""
    page = p.ok("GET", "/v1/triggers?limit=200")
    mine = [t for t in page.get("items", [])
            if (t.get("target") or {}).get("kind") == "workflow" and t["target"].get("id") == wf["id"]]
    assert len(mine) == 1, (f"publish made {len(mine)} trigger(s) for {wf['id']} v{wf['version']}; its graph "
                            "has one trigger node, and M11 creates its trigger at publish")
    trigger = mine[0]
    assert trigger.get("enabled") is True, "the published workflow's webhook trigger is not enabled"
    secret = p.ok("POST", f"/v1/triggers/{trigger['id']}/rotate-secret", {}).get("secret")
    print(f"phase4: publish made webhook trigger {trigger['id']} from the hook node", flush=True)
    path = urlparse(trigger.get("url") or "").path
    assert isinstance(secret, str) and secret, "the webhook trigger shows no key"
    assert path.startswith("/v1/hooks/") and len(path) > len("/v1/hooks/"), "the trigger's url is not /v1/hooks/<token>"
    return path, secret, trigger["id"]


def _wait(p: Platform, run_id: str, bound_s: float, until) -> dict:
    deadline, last = time.monotonic() + bound_s, None
    while time.monotonic() < deadline:
        status, run = p.api("GET", f"/v1/runs/{run_id}", timeout=10)
        if status == 200 and isinstance(run, dict):
            last = run
            if until(run):
                return run
            if run.get("status") in TERMINAL:
                break
        time.sleep(POLL_S)
    raise AssertionError(f"run {run_id}: {(last or {}).get('status')!r} after the wait "
                         f"(reason {(last or {}).get('status_reason')!r}); {_explain(p, run_id)}")


def _explain(p: Platform, run_id: str, depth: int = 0) -> str:
    """What a run's events say happened, and its children's, for a failure message: event types,
    node ids and reasons only (an event payload carries no credential)."""
    st, page = p.api("GET", f"/v1/runs/{run_id}/events", timeout=10)
    if st != 200 or not isinstance(page, dict):
        return f"events of {run_id}: {st}"
    out, children = [], []
    for e in page.get("items", [])[:60]:
        pl = e.get("payload") or {}
        out.append((e.get("type"), pl.get("node_id"), pl.get("reason") or pl.get("error") or pl.get("code")))
        for k in ("child_run_id", "child_id"):
            if isinstance(pl.get(k), str) and pl[k] not in children:
                children.append(pl[k])
    text = f"events of {run_id}: {out}"
    if depth < 2:
        for child in children[:3]:
            st, run = p.api("GET", f"/v1/runs/{child}", timeout=10)
            reason = run.get("status_reason") if isinstance(run, dict) else st
            text += f"; child {child} {run.get('status') if isinstance(run, dict) else ''} ({reason}) "
            text += _explain(p, child, depth + 1)
    return text


def _pending(p: Platform, run_id: str) -> list[dict]:
    # The list filter's name for a waiting action is `open` (listPendingActions); the row's own
    # status is `pending`. Filtered again here, so an answered one is never taken for waiting.
    page = p.ok("GET", f"/v1/pending-actions?run_id={run_id}&kind=workflow_approval&status=open")
    return [a for a in page.get("items", []) if a.get("kind") == "workflow_approval"
            and a.get("answered_at") is None]


def _steps(p: Platform, run_id: str) -> list[dict]:
    rows, cursor = [], None
    for _ in range(50):
        page = p.ok("GET", f"/v1/runs/{run_id}/steps?limit=200" + (f"&cursor={cursor}" if cursor else ""))
        rows.extend(page.get("items", []))
        cursor = page.get("next_cursor")
        if not cursor:
            return rows
    raise AssertionError("listRunSteps did not end within 50 pages")


# --------------------------------------------------------------------------- the tests


def test_exit_check_workflow_end_to_end(platform: Platform) -> None:
    p = platform
    recipient = p.user_id  # the admin; `getMe` answers a session, so the setup read it
    assert recipient.startswith("usr_"), "the handoff names no user"

    agent_id = _agent(p)
    wf = _publish(p, agent_id, recipient)
    path, key, trigger_id = _webhook(p, wf)

    # 1. Fire the webhook. The reply node answers the waiting caller with the agent's answer,
    #    and the run goes on to its approval.
    expected_answer = f"{STUB_PREFIX}{PROMPT}"
    status, replied = p.hook(path, key, {"order": 42})
    firings = p.ok("GET", f"/v1/triggers/{trigger_id}/firings").get("items", [])
    runs = [f.get("run_id") for f in firings if f.get("run_id")]
    assert len(runs) == 1, f"one firing should have started one run: {[(f.get('outcome'), f.get('run_id')) for f in firings]}"
    run_id = runs[0]
    # The caller gets the reply's own status and body (oaf-triggers#36), not a {status, body} wrapper.
    body = replied
    assert status == 200 and isinstance(body, dict) and str(body.get("answer", "")).startswith(expected_answer), (
        f"POST /v1/hooks/<token>: {status} {json.dumps(replied)[:400]}, not the reply node's 200 with the "
        f"agent's answer; {_explain(p, run_id)}")
    print(f"phase4: webhook answered by the reply node; run {run_id} of {wf['id']} v{wf['version']}", flush=True)

    # 2. The run reaches the approval and waits, with one pending action for the admin.
    _wait(p, run_id, WAIT_BOUND_S, lambda r: r.get("status") == "waiting" and _pending(p, run_id))
    [action] = _pending(p, run_id)
    assert action.get("created_by_kind") == "run", action.get("created_by_kind")

    # 3. Restart the platform while it waits.
    before = {s: p.started_at(s) for s in RESTARTED}
    p.dc("restart", *RESTARTED, timeout=300)
    after = {s: p.started_at(s) for s in RESTARTED}
    stale = p.restarted_every_container(before, after)
    assert not stale, f"these services kept a container through the restart: {stale}; {before} -> {after}"
    p.wait_ready(READY_BOUND_S)
    run = _wait(p, run_id, 30, lambda r: True)
    assert run.get("status") == "waiting", f"after the restart the run is {run.get('status')!r}, not waiting"
    still = _pending(p, run_id)
    assert [a["id"] for a in still] == [action["id"]], "the restart changed the run's pending action"
    print(f"phase4: run {run_id} still waiting on {action['id']} after restarting {', '.join(RESTARTED)}", flush=True)

    # 4. Approve it as the recipient would, from the message they were sent.
    answer_approval(p, action)
    run = _wait(p, run_id, END_BOUND_S, lambda r: r.get("status") in TERMINAL)
    assert run.get("status") == "succeeded", (
        f"run {run_id} ended {run.get('status')!r}: reason {run.get('status_reason')!r}, "
        f"failed step {run.get('failed_step')!r}")
    answered = p.ok("GET", f"/v1/pending-actions/{action['id']}")
    assert answered.get("status") == "approved", answered.get("status")
    assert answered.get("answered_by_kind") == "approval_link", answered.get("answered_by_kind")

    # 5. The run's final output: the last node's items -- the agent's answer and the approval.
    out = run.get("output")
    final = out.get("items") if isinstance(out, dict) else out
    assert isinstance(final, list) and len(final) == 1, f"the run's output is not one item: {json.dumps(out)[:600]}"
    assert str(final[0].get("answer", "")).startswith(expected_answer), final[0]
    assert (final[0].get("approval") or {}).get("decision") == "approved", final[0].get("approval")

    # 6a. Node by node, from the run's own step events (M09 section 4).
    events, after = [], None
    for _ in range(50):
        st, page = p.api("GET", f"/v1/runs/{run_id}/events" + (f"?after={after}" if after else ""))
        assert st == 200 and isinstance(page, dict), f"GET /v1/runs/<id>/events: {st} {p.code(page)}"
        items = page.get("items", [])
        if not items:
            break
        events.extend(items)
        after = f"{items[-1]['epoch']}.{items[-1]['seq']}"
    ends: dict[str, tuple[str, object]] = {}
    for e in events:
        pl = e.get("payload") or {}
        if e.get("type") in ("run.step.succeeded", "run.step.failed", "run.step.skipped") and pl.get("node_id"):
            ends[pl["node_id"]] = (e["type"], pl.get("reason"))
    for n in ("hook", "ask", "check", "reply", "approve"):
        assert ends.get(n, ("none",))[0] == "run.step.succeeded", f"node {n}: {ends.get(n)}"
    assert ends.get("unexpected") == ("run.step.skipped", "branch_not_taken"), ends.get("unexpected")

    # 6b. Node by node, from the run view's step rows: each node's row, its port and its output.
    rows = _steps(p, run_id)
    node_rows: dict[str, list[dict]] = {}
    for row in rows:
        if row.get("item_index") is None and row.get("node_id"):
            node_rows.setdefault(row["node_id"], []).append(row)
    seqs = [r.get("seq") for r in rows]
    assert seqs == sorted(seqs) and len(set(seqs)) == len(seqs), "step rows are not in strictly increasing seq"
    assert set(node_rows) == set(NODES), f"node rows for {sorted(node_rows)}, expected {sorted(NODES)}"
    last = {n: max(rs, key=lambda r: r.get("attempt", 1)) for n, rs in node_rows.items()}
    for n in ("hook", "ask", "check", "reply", "approve"):
        assert last[n].get("status") == "succeeded", f"node {n}: {last[n].get('status')!r}"
        assert last[n].get("node_finished") is True, f"node {n} is not finished"
    assert last["check"].get("port") == "true", last["check"].get("port")
    assert last["approve"].get("port") == "approved", last["approve"].get("port")
    assert last["unexpected"].get("status") == "skipped", last["unexpected"].get("status")
    assert last["unexpected"].get("skip_reason") == "branch_not_taken", last["unexpected"].get("skip_reason")
    ask_out = (last["ask"].get("outputs") or {}).get("main") or {}
    items = ask_out.get("items") if isinstance(ask_out, dict) else None
    assert ask_out.get("count") == 1 and isinstance(items, list), f"the agent node's output: {ask_out}"
    assert set(items[0]) == {"answer", "data", "files", "run"}, sorted(items[0])
    assert items[0]["answer"].startswith(expected_answer), items[0]["answer"]
    # A published agent's item names the child run it came from (a quick agent's would name a
    # DefinitionRef); that run is of the agent, as a child of this one.
    child = items[0]["run"]
    assert isinstance(child, str) and child.startswith("run_"), f"the agent item's run: {child!r}"
    child_run = p.ok("GET", f"/v1/runs/{child}")
    definition = child_run.get("definition") or {}
    assert (definition.get("kind"), definition.get("id")) == ("agent", agent_id), definition
    assert child_run.get("parent_run_id") == run_id and child_run.get("status") == "succeeded", (
        child_run.get("parent_run_id"), child_run.get("status"))
    print(f"phase4: run {run_id} succeeded; {len(rows)} step rows, every node as expected", flush=True)


def test_respond_to_webhook_answers_the_caller(platform: Platform) -> None:
    """A with-result webhook's caller gets what the first "respond to webhook" node sends: its
    status, its allowlisted headers and its body (M09 P4S-26), from a workflow of the two nodes."""
    p = platform

    def node(nid, slug, settings, x):
        return {"id": nid, "kind": {"slug": slug, "version": 1}, "settings": settings,
                "mode": "all_items", "position": {"x": x, "y": 0}}

    graph = {
        "nodes": [
            node("hook", "trigger.webhook",
                 {"auth_mode": "header_key", "response_mode": "with_result", "timeout_s": 30}, 0),
            node("reply", "output.respond_webhook",
                 {"status": 201, "headers": {"Content-Type": "application/json", "Cache-Control": "no-store"},
                  "body": '{"replied": true, "count": size(items)}'}, 200),
        ],
        "edges": [{"from_node": "hook", "from_port": "main", "to_node": "reply", "to_port": "main"}],
    }
    created = p.ok("POST", "/v1/workflows", {"name": f"Phase 4 respond {int(time.time())}", "graph": graph},
                   expect=(201,))
    wf = created.get("workflow", created)
    assert not (created.get("problems") or wf.get("problems")), created.get("problems") or wf.get("problems")
    status, published = p.api("POST", f"/v1/workflows/{wf['id']}/publish", UNTESTED,
                              headers={"If-Match": f'"{wf["revision"]}"'})
    assert status == 201, f"POST /v1/workflows/<id>/publish: {status} {p.code(published)}"
    version = (published or {}).get("version")
    path, key, trigger_id = _webhook(p, {"id": wf["id"], "version": version.get("version") if isinstance(version, dict) else version})
    status, replied = p.hook(path, key, {"order": 7})
    firings = p.ok("GET", f"/v1/triggers/{trigger_id}/firings").get("items", [])
    run_id = next((f.get("run_id") for f in firings if f.get("run_id")), None)
    # The caller gets the reply's own status and body (oaf-triggers#36), not a {status, body} wrapper.
    body = replied
    assert status == 201 and body == {"replied": True, "count": 1}, (
        f"POST /v1/hooks/<token>: {status} {json.dumps(replied)[:400]}, not the reply's 201; "
        f"{_explain(p, run_id) if run_id else 'no run'}")
    run = _wait(p, run_id, END_BOUND_S, lambda r: r.get("status") in TERMINAL)
    assert run.get("status") == "succeeded", (run.get("status"), run.get("status_reason"))


def _inbound_graph(subject: str) -> dict:
    """An email trigger node (only SENDER may write to it) and a branch on the message's subject:
    the run succeeds only if the subject the message carried reached the run's items."""
    def node(nid, slug, settings, mode, x):
        return {"id": nid, "kind": {"slug": slug, "version": 1}, "settings": settings,
                "mode": mode, "position": {"x": x, "y": 0}}

    return {
        "nodes": [
            node("mail", "trigger.email", {"sender_allowlist": [INBOUND_SENDER]}, "all_items", 0),
            # `logic.if` is per item only (oaf-kernel node_kinds).
            node("check", "logic.if", {"condition": f"item.subject == {json.dumps(subject)}"}, "per_item", 200),
            node("unexpected", "logic.stop_error", {"message": "the run's item is not the email's subject"},
                 "all_items", 400),
        ],
        "edges": [
            {"from_node": "mail", "from_port": "main", "to_node": "check", "to_port": "main"},
            {"from_node": "check", "from_port": "false", "to_node": "unexpected", "to_port": "main"},
        ],
    }


def _send(addr: str, sender: str, rcpt: str, message: EmailMessage) -> None:
    host, port = addr.rsplit(":", 1)
    with smtplib.SMTP(host, int(port), timeout=30) as smtp:
        smtp.ehlo("phase4.oaf-e2e.test")
        smtp.send_message(message, from_addr=sender, to_addrs=[rcpt])


def test_inbound_email_profile_starts_a_run(platform: Platform) -> None:
    """`docker compose --profile inbound-email up` runs `triggers-smtp` (oaf-triggers `smtp`), and a
    message to a published workflow's inbound address starts its run, whose items carry the
    message's subject. A sender off the trigger's allowlist is refused at RCPT and starts nothing.

    The inbound path is the test stack's own: first_run.sh publishes the listener on a free
    127.0.0.1 port (OAF_P4_SMTP_ADDR) and the setup set the operator's mail domain to the test
    domain (`PUT /v1/operator/inbound-email`). The hosted inbox's domain and MX are not chosen yet
    (decision D5, OpenAgenticFramework#47), so this checks the self-hosted listener an operator
    points their MX at."""
    p = platform
    smtp_addr = os.environ.get("OAF_P4_SMTP_ADDR", "").strip()
    assert smtp_addr, "first_run.sh handed over no OAF_P4_SMTP_ADDR (the triggers-smtp port)"
    assert p.mail_domain, "the setup set no inbound mail domain"
    stamp = int(time.time())
    subject = f"Phase 4 inbound email {stamp}"

    created = p.ok("POST", "/v1/workflows", {"name": f"Phase 4 inbound email {stamp}",
                                             "graph": _inbound_graph(subject)}, expect=(201,))
    wf = created.get("workflow", created)
    assert not (created.get("problems") or wf.get("problems")), created.get("problems") or wf.get("problems")
    status, published = p.api("POST", f"/v1/workflows/{wf['id']}/publish", UNTESTED,
                              headers={"If-Match": f'"{wf["revision"]}"'})
    assert status == 201, f"POST /v1/workflows/<id>/publish: {status} {p.code(published)}"

    # M11 creates the email trigger from the `mail` node at publish (oaf-triggers#38), with its
    # address `<local>@in.<mail domain>`.
    page = p.ok("GET", "/v1/triggers?limit=200")
    mine = [t for t in page.get("items", [])
            if (t.get("target") or {}).get("kind") == "workflow" and t["target"].get("id") == wf["id"]]
    assert len(mine) == 1, f"publish made {len(mine)} trigger(s) for {wf['id']}; its graph has one email node"
    trigger = mine[0]
    assert trigger.get("kind") == "email" and trigger.get("enabled") is True, (trigger.get("kind"), trigger.get("enabled"))
    address = trigger.get("address") or ""
    assert address.endswith(f"@in.{p.mail_domain}"), f"the email trigger's address is {address!r}"
    print(f"phase4: publish made email trigger {trigger['id']} at {address}", flush=True)

    message = EmailMessage()
    message["From"] = INBOUND_SENDER
    message["To"] = address
    message["Subject"] = subject
    message["Message-ID"] = f"<phase4-{stamp}@oaf-e2e.test>"
    message.set_content("Sent by the phase 4 exit run to a workflow's inbound address.")

    # A sender off the allowlist: refused at RCPT (550 5.7.1), so nothing is queued.
    stranger = EmailMessage()
    stranger["From"], stranger["To"], stranger["Subject"] = "stranger@elsewhere.test", address, "not allowed"
    stranger.set_content("This sender is not on the trigger's allowlist.")
    with pytest.raises(smtplib.SMTPRecipientsRefused) as refused:
        _send(smtp_addr, "stranger@elsewhere.test", address, stranger)
    code, reply = refused.value.recipients[address]
    assert code == 550 and b"sender_not_allowed" in reply, (code, reply)

    _send(smtp_addr, INBOUND_SENDER, address, message)

    # The intake loop starts the run; its firing names it.
    deadline, firings = time.monotonic() + 120, []
    while time.monotonic() < deadline:
        firings = p.ok("GET", f"/v1/triggers/{trigger['id']}/firings").get("items", [])
        if any(f.get("run_id") for f in firings) or any(f.get("outcome") in ("refused", "abandoned") for f in firings):
            break
        time.sleep(2)
    runs = [f.get("run_id") for f in firings if f.get("run_id")]
    assert len(runs) == 1, f"one message should have started one run: {[(f.get('outcome'), f.get('run_id')) for f in firings]}"
    run_id = runs[0]
    run = _wait(p, run_id, END_BOUND_S, lambda r: r.get("status") in TERMINAL)
    assert run.get("status") == "succeeded", (
        f"run {run_id} ended {run.get('status')!r} ({run.get('status_reason')!r}); {_explain(p, run_id)}")

    # The run shows the email: the trigger node's item is the message, subject and sender included.
    rows = _steps(p, run_id)
    mail = [r for r in rows if r.get("node_id") == "mail" and r.get("item_index") is None]
    assert mail, f"no step row for the email node: {sorted({r.get('node_id') for r in rows})}"
    out = (max(mail, key=lambda r: r.get("attempt", 1)).get("outputs") or {}).get("main") or {}
    items = out.get("items") if isinstance(out, dict) else None
    assert isinstance(items, list) and len(items) == 1, f"the email node's output: {json.dumps(out)[:400]}"
    assert items[0].get("subject") == subject, items[0].get("subject")
    assert items[0].get("from") == INBOUND_SENDER and items[0].get("to") == address, (items[0].get("from"), items[0].get("to"))
    check = [r for r in rows if r.get("node_id") == "check" and r.get("item_index") is None]
    assert check and check[-1].get("port") == "true", [r.get("port") for r in check]
    print(f"phase4: email to {address} started run {run_id}, which carries the subject; "
          "a sender off the allowlist was refused at RCPT", flush=True)

    # The same message delivered again (same Message-ID) is a duplicate and starts nothing.
    _send(smtp_addr, INBOUND_SENDER, address, message)
    time.sleep(8)
    again = p.ok("GET", f"/v1/triggers/{trigger['id']}/firings").get("items", [])
    assert [f.get("run_id") for f in again if f.get("run_id")] == [run_id], (
        f"a re-delivered message started another run: {[(f.get('outcome'), f.get('run_id')) for f in again]}")


def test_compose_up_has_no_new_required_setting() -> None:
    """`docker compose up` with no edits and no `.env` (global constraint): the generated file
    interpolates no variable without a default, so nothing new is required to bring it up."""
    text = (ROOT / "compose.yaml").read_text()
    # Compose itself always sets the project name: the one variable that needs no default.
    bare = [v for v in re.findall(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}", text) if v != "COMPOSE_PROJECT_NAME"]
    required = re.findall(r"\$\{([A-Za-z_][A-Za-z0-9_]*):?\?", text)
    simple = re.findall(r"(?<![$\\])\$([A-Za-z_][A-Za-z0-9_]*)", text)
    assert not bare, f"compose.yaml interpolates {sorted(set(bare))} with no default"
    assert not required, f"compose.yaml requires {sorted(set(required))}"
    assert not simple, f"compose.yaml interpolates ${sorted(set(simple))} with no default"


# --------------------------------------------------------------------------- exit line 2 (glue#85)
#
# The plan's exit line 2 (Task 14, from Task 11): a workflow run waits on an approval, the platform
# restarts, and the approval is then given from a chat message's link -- once through Mattermost,
# once through Telegram -- and the run resumes and succeeds with its approval spent once. Each
# channel is its own run of its own workflow, so one channel's link can never answer the other's.


def _approval_graph(agent_id: str, recipient_id: str, channel: str) -> dict:
    def node(nid, slug, settings, mode, x):
        return {"id": nid, "kind": {"slug": slug, "version": 1}, "settings": settings,
                "mode": mode, "position": {"x": x, "y": 0}}

    return {
        "nodes": [
            node("hook", "trigger.webhook", {"auth_mode": "header_key", "response_mode": "at_once"},
                 "all_items", 0),
            node("approve", "human.approval",
                 {"subject": f"Phase 4 exit line 2 ({channel}): let the agent answer?",
                  "description": "This run waits here across a platform restart.",
                  "recipients": [recipient_id]}, "all_items", 200),
            node("ask", "agent.published", {"agent_id": agent_id}, "per_item", 400),
        ],
        "edges": [
            {"from_node": "hook", "from_port": "main", "to_node": "approve", "to_port": "main"},
            {"from_node": "approve", "from_port": "approved", "to_node": "ask", "to_port": "main",
             "mapping": {"fields": {"task": json.dumps(PROMPT)}}},
        ],
    }


def _mattermost_posts_linking(p: Platform, action_id: str) -> int:
    """How many Mattermost messages to the recipient carry an approval link for this action."""
    link = re.compile(r"https?://\S+/approve/" + re.escape(action_id) + r"#")
    req = urllib.request.Request(p.mm_url + "/stub/posts")
    req.add_header("Authorization", f"Bearer {p.mm_token}")
    with urllib.request.urlopen(req, timeout=10, context=ssl.create_default_context(cafile=p.mm_ca)) as resp:
        posts = json.load(resp).get("posts") or []
    return sum(1 for x in posts if x.get("username") == p.mm_username and link.search(x.get("message", "")))


def test_restart_during_approval_answered_from_mattermost(platform: Platform) -> None:
    p = platform
    recipient = p.user_id
    assert recipient.startswith("usr_"), "the handoff names no user"
    agent_id = _agent(p)
    created = p.ok("POST", "/v1/workflows", {
        "name": f"Phase 4 exit line 2 mattermost {int(time.time())}",
        "graph": _approval_graph(agent_id, recipient, "Mattermost"),
    }, expect=(201,))
    wf = created.get("workflow", created)
    problems = created.get("problems") or wf.get("problems") or []
    assert not problems, f"the draft has graph problems: {problems}"
    status, published = p.api("POST", f"/v1/workflows/{wf['id']}/publish", UNTESTED,
                              headers={"If-Match": f'"{wf["revision"]}"'})
    assert status == 201, f"POST /v1/workflows/<id>/publish: {status} {p.code(published)}"
    version = (published or {}).get("version")
    version = version.get("version") if isinstance(version, dict) else version
    path, key, _ = _webhook(p, {"id": wf["id"], "version": version})

    status, body = p.hook(path, key, {"line": 2, "channel": "mattermost"})
    run_id = body.get("run_id") if isinstance(body, dict) else None
    assert status == 202 and isinstance(run_id, str) and run_id, f"POST /v1/hooks/<token>: {status}, no run id"

    # 1. The run waits on its one approval.
    _wait(p, run_id, WAIT_BOUND_S, lambda r: r.get("status") == "waiting" and _pending(p, run_id))
    [action] = _pending(p, run_id)

    # 2. The platform restarts: every container of api, api-internal, orchestrator and
    #    orchestrator-worker, each checked to have started again.
    before = {s: p.started_at(s) for s in RESTARTED}
    p.dc("restart", *RESTARTED, timeout=300)
    after = {s: p.started_at(s) for s in RESTARTED}
    stale = p.restarted_every_container(before, after)
    assert not stale, f"these services kept a container through the restart: {stale}"
    p.wait_ready(READY_BOUND_S)
    run = _wait(p, run_id, 30, lambda r: True)
    assert run.get("status") == "waiting", f"after the restart the run is {run.get('status')!r}, not waiting"
    assert [a["id"] for a in _pending(p, run_id)] == [action["id"]], "the restart changed the run's pending action"
    print(f"phase4: line 2 mattermost: run {run_id} still waiting on {action['id']} after restarting "
          f"{', '.join(RESTARTED)}", flush=True)

    # 3. Approved from the link in the Mattermost message, as the recipient would; a second answer
    #    through the same link is refused (answer_approval asserts it).
    answer_approval(p, action)
    run = _wait(p, run_id, END_BOUND_S, lambda r: r.get("status") in TERMINAL)
    assert run.get("status") == "succeeded", (
        f"run {run_id} ended {run.get('status')!r}: reason {run.get('status_reason')!r}; {_explain(p, run_id)}")

    # 4. Spent once: one approval request, answered approved by its link, one message carrying it,
    #    and the step after it ran once (one agent child run).
    answered = p.ok("GET", f"/v1/pending-actions/{action['id']}")
    assert (answered.get("status"), answered.get("answered_by_kind")) == ("approved", "approval_link"), (
        answered.get("status"), answered.get("answered_by_kind"))
    actions = [a for a in p.ok("GET", f"/v1/pending-actions?run_id={run_id}&kind=workflow_approval&limit=200")
               .get("items", []) if a.get("kind") == "workflow_approval"]
    assert len(actions) == 1, f"run {run_id} has {len(actions)} approval requests, not one"
    posts = _mattermost_posts_linking(p, action["id"])
    assert posts == 1, f"{posts} Mattermost messages carry a link to {action['id']}, not one"
    children = [r for r in p.ok("GET", f"/v1/runs?parent_run_id={run_id}&limit=200").get("items", [])
                if (r.get("definition") or {}).get("kind") == "agent"]
    assert len(children) == 1, f"run {run_id} has {len(children)} agent child runs, not one"
    print(f"phase4: line 2 mattermost: run {run_id} succeeded after the restart; approval "
          f"{action['id']} approved once by its Mattermost link", flush=True)


def test_restart_during_approval_answered_from_telegram(platform: Platform) -> None:
    """The same case answered from a Telegram message. It needs M13's Telegram adapter
    (`configureTelegramAdapter` / `getTelegramAdapter`, contract M13 section 3), which oaf-api does
    not serve yet (oaf-api#534: the bot token goes in Telegram's URL path, which M10's proxy cannot
    place without a contract ruling). Until it is served no approval can reach a Telegram chat, so
    this fails, naming that, rather than pass on Mattermost's evidence or be skipped. When the
    adapter lands, this test gets a Telegram stub (beside tests/fixtures/mattermost-stub/) and the
    Mattermost case's body.

    Only in the exit run (tests/exit/phase4.sh sets `OAF_P4_EXIT_LINES=1`): the release gate runs
    this file too, and a check that cannot pass until oaf-api#534 lands would hold every release on
    a gap the gate is not about. The exit run's line reads it as FAIL, never as a skip."""
    if os.environ.get("OAF_P4_EXIT_LINES") != "1":
        pytest.skip("exit run only (OAF_P4_EXIT_LINES=1, tests/exit/phase4.sh)")
    p = platform
    status, _ = p.api("GET", "/v1/operator/notifications/telegram")
    if status == 404:
        pytest.fail("oaf-api#534: the Telegram adapter is not served (GET /v1/operator/notifications/telegram "
                    "answers 404), so no approval link can reach a Telegram chat")
    pytest.fail(f"GET /v1/operator/notifications/telegram answers {status}: the Telegram adapter may be "
                "served now; this check's Telegram stub and flow are still to be written (oaf-api#534)")
