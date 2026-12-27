# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""Unit tests for the release manifest tools. Run from the repository root:

    python3 -I -m unittest discover -s tests -v
"""

import contextlib
import hashlib
import importlib.util
import io
import ipaddress
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
import unittest.mock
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
kmaj = _load("check_kernel_major")
topo = _load("check_topology")

D = "sha256:" + "a" * 64
GOOD = f"""\
release: unreleased
pieces:
  postgres:
    version: 16
    image: postgres:16@{D}
    kernel: none
  api:
    version: 0.0.1
    image: ghcr.io/openagenticframework/oaf-api@{D}
    kernel: 0.2.0  # trailing comment
  ui:
    version: 0.0.1
    image: ghcr.io/openagenticframework/oaf-ui@{D}
    kernel: none
"""

# A release whose api image provides all four extra entry points, and which pins a runner image,
# an orchestrator and the minimal engine. release.yaml pins neither `worker`, `sweeper` nor the
# orchestrator, so this is where those services get measured.
RUNNER = f"  runner:\n    version: 0.0.1\n    image: ghcr.io/openagenticframework/oaf-runner@{D}\n    kernel: 0.2.0\n"
ORCHESTRATOR = (f"  orchestrator:\n    version: 0.0.1\n"
                f"    image: ghcr.io/openagenticframework/oaf-orchestrator@{D}\n    kernel: 0.2.0\n")
TRIGGERS = (f"  triggers:\n    version: 0.0.1\n"
            f"    image: ghcr.io/openagenticframework/oaf-triggers@{D}\n    kernel: 0.2.0\n")
ENGINE_IMAGE = f"ghcr.io/openagenticframework/oaf-engines-minimal@{D}"
ENGINES = f"  engines-minimal:\n    version: 0.0.1\n    image: {ENGINE_IMAGE}\n    kernel: 0.2.0\n"
EVERYTHING = GOOD.replace(
    "    kernel: 0.2.0  # trailing comment\n",
    "    kernel: 0.2.0  # trailing comment\n"
    "    entry_points: auth firstboot internal worker sweeper files\n",
) + RUNNER + ORCHESTRATOR + TRIGGERS + ENGINES
# The same release without the orchestrator, for the tests that take away an entry point or the
# runner: the orchestrator needs `firstboot`, `internal` and the runner, so with it pinned each of
# those tests would be refused for the orchestrator's sake rather than measuring what it names.
# Triggers go with it: a trigger's firing is a start the orchestrator takes, so triggers without
# the orchestrator are refused for the same kind of reason.
WITHOUT_ORCHESTRATOR = EVERYTHING.replace(ORCHESTRATOR, "").replace(TRIGGERS, "")
# And without the engine as well, for the tests that take the RUNNER away. Same reasoning as the
# line above, one piece further on: an engine pinned with no runner is refused, because nothing
# would start that box image and its `pull-*` one-shot would have no service able to wait for it
# (#259). So with the engine still pinned, each of those tests would be refused for the engine's
# sake rather than measuring the entry point or the token writer it names.
WITHOUT_ORCHESTRATOR_OR_ENGINE = WITHOUT_ORCHESTRATOR.replace(ENGINES, "")

# The release's engine descriptor as oaf-engines' images workflow writes it: a bare digest in
# `image_digest`. Written out here rather than read from the repository's engines.json, so a test
# about the generator does not move when the release does.
DESCRIPTOR = json.dumps({"engines": [{
    "engine_id": "minimal", "version": "0.1.0", "image_digest": D,
    "optional_events": ["run.llm_call.completed"], "can_resume": True,
    "supported_settings": [], "supported_provider_protocols": ["openai_chat"],
    "needs_workspace": False, "needs_git_checkout": False}]})

# The smallest release a runner is accepted in. oaf-runner v0.1.0 refuses to start without its own
# service token, which only `firstboot` writes, and its audit call lands on `internal`; so a runner
# pinned without both is refused (`test_a_runner_without_the_writer_and_the_listener_is_refused`).
PINNED = GOOD.replace(
    "    kernel: 0.2.0  # trailing comment\n",
    "    kernel: 0.2.0  # trailing comment\n"
    "    entry_points: firstboot internal\n",
) + RUNNER

# The compose service each entry point is emitted as, written out rather than read from the
# generator. Three are named after the entry point; `internal` is the api's internal listener
# (ADR 0020 point 1) and the service says whose listener it is, so the mapping is not the identity
# and a test that assumed it was would look up a service that is not there.
SERVICE_OF = {"auth": "auth", "firstboot": "first-boot", "internal": "api-internal",
              "worker": "worker", "sweeper": "sweeper", "files": "files-maintenance"}

# The service-token interface (ADR 0020 point 3), written out here rather than read from the
# generator: one volume per token, named after the service that reads it, holding one file. These
# four paths are what oaf-api#133's `first-boot` writes to, so a test that took them from the code
# under test would agree with every path that code could hold.
TOKEN_DIR = "/run/oaf/tokens"
TOKEN_FILE = "service.token"
TOKEN_CALLERS = ("api", "auth", "worker", "runner", "orchestrator", "triggers")


def token_mount(service: str) -> list[str]:
    """The test's own copy of one service's read-only token mount."""
    return [
        "      - type: volume",
        f"        source: oaf-token-{service}",
        f"        target: {TOKEN_DIR}/{TOKEN_FILE}",
        "        read_only: true",
        "        volume:",
        f"          subpath: {TOKEN_FILE}",
    ]


def manifest(text: str = GOOD, descriptor: str = DESCRIPTOR) -> dict:
    """What `gen.load` returns, from text: the descriptor is attached when an engine is pinned."""
    m = gen.parse_manifest(text)
    gen.check_pieces(m)
    if "engines-minimal" in m["pieces"]:
        m["engines"] = gen.read_descriptor(m, descriptor)
    return m


# ------------------------------------------------------------------ reading the generated compose

def _networks(block: str) -> list[str]:
    """The complete network names on a service block's `networks:` line, or none.

    Parsed, not matched as a substring, for the reason `gen._networks_of` gives: `edge-private`
    would otherwise read as `edge`. Written here rather than imported from the generator, so this
    file does not take its reading of the emitted text from the code that emitted it.
    """
    line = re.search(r"^    networks: \[([a-z0-9, _-]*)\]$", block, re.M)
    if line is not None:
        return [n for n in line.group(1).split(", ") if n]
    # The block form, which `runner` uses for its fixed address (rulings RA2 and RA3).
    body = re.search(r"^    networks:\n((?:      [a-z0-9_-]+:.*\n(?:        .*\n)*)+)", block, re.M)
    return [] if body is None else re.findall(r"^      ([a-z0-9_-]+):", body.group(1), re.M)


def services(text: str) -> dict[str, str]:
    """The compose file's services, by name, as text.

    The key pattern is deliberately wider than what this generator emits: it used to be
    `[a-z][a-z0-9-]*`, so a service called `extra_service`, or a quoted `"leak"`, was not a service
    as far as every assertion built on this was concerned — invisible rather than caught.
    """
    blocks = re.split(r"""(?m)^  (?=["']?[A-Za-z0-9_][A-Za-z0-9_.-]*["']?:$)""",
                      text.split("\nnetworks:")[0])
    return {b.split(":")[0].strip("\"'"): b for b in blocks[1:]}


def _strip_c(line: str) -> str:
    """The line without its `#` comment, for scans that must not fire on prose."""
    cut = line.find("#")
    return line if cut < 0 else line[:cut]


def holders_of(text: str, needle: str) -> set[str]:
    """Every service whose own lines mention `needle`, comments excluded.

    A deliberately blunt text test, to sit under the exact `volumes:` assertions rather than
    instead of them. Those parse a service's mount list, and anything the parse does not recognise
    as a mount — an inline `volumes: ["oaf-secrets:/loot"]`, a key order nobody thought of — is
    invisible to them while being perfectly visible here.

    What neither reaches: indirection. A mount of a volume ALIAS whose top-level definition carries
    `name:` resolving to the same underlying volume mentions nothing, and a named volume bound to a
    host directory can expose a path inside it. That is stated as the bound rather than claimed as
    covered; `check_compose_drift.sh` is what stands behind it, since the generator is the file's
    only author.
    """
    return {n for n, b in services(text).items()
            if any(needle in line for line in b.splitlines()
                   if not line.lstrip().startswith("#"))}


def publishing(text: str) -> list[str]:
    """Which services a plain `docker compose up` starts that publish a host port. The assertion
    behind done-when 4. A service under a compose profile is not started by `up` and is left to
    `profiled_publishing`, which names every one of them exactly."""
    return sorted(n for n, b in services(text).items()
                  if "\n    ports:" in b and "\n    profiles:" not in b)


def profiled_publishing(text: str) -> dict[str, str]:
    """The services that publish a host port only under a profile, with that profile's line."""
    out = {}
    for n, b in services(text).items():
        if "\n    ports:" in b and "\n    profiles:" in b:
            out[n] = re.search(r"(?m)^    profiles: (.*)$", b).group(1)
    return out


# Written out, not read from the generator: a test that takes the path from the code it checks
# passes just as happily when that path is wrong.
SOCKET = "/var/run/docker.sock"


def socket_holders(text: str) -> list[str]:
    """Which services are given the container engine's socket."""
    return sorted(n for n, b in services(text).items() if SOCKET in b)


def volume_lines(block: str) -> list[str]:
    """One service's `volumes:` entries, comments dropped.

    An exact list, rather than a count of the spellings we thought of: an extra mount escapes a
    count whenever it is written a way the count does not recognise — quoted, short-form, or
    through a volume alias that resolves to the same volume.
    """
    out, inside = [], False
    for line in block.splitlines():
        if line.startswith("    volumes:") and line[len("    volumes:"):].strip():
            # The inline flow form, `volumes: ["a:/b", "c:/d"]`, which the block scan below walks
            # straight past: it required the line to be exactly `    volumes:`.
            out.extend(f"      - {item.strip().strip(chr(34) + chr(39))}"
                       for item in line.split(":", 1)[1].strip().strip("[]").split(",") if item.strip())
            continue
        if line == "    volumes:":
            inside = True
            continue
        if inside:
            if re.match(r"^    [a-z_]", line):  # the next setting at the service's own level
                break
            if not line.lstrip().startswith("#"):
                out.append(line)
    return out


def mount_of(name: str, volume: str = "oaf-secrets",
             at: str = "/run/oaf/secrets") -> list[str]:
    """The test's own copy of one read-only password-file mount, path and shape written out."""
    return [
        "      - type: volume",
        f"        source: {volume}",
        f"        target: {at}/{name}",
        "        read_only: true",
        "        volume:",
        f"          subpath: {name}",
    ]


# What `api` gained with M3's vault (OpenAgenticFramework#173), in the generator's own emission
# order and derived from its constants so these expectations cannot drift from it. Written once:
# the exact-list assertions below are what prove a service holds nothing else, so each of them has
# to gain exactly this and nothing more.
def mount_blocks(lines: list[str]) -> list[dict]:
    """One service's `volumes:` entries as mappings, short and long form alike.

    Standard-library only, like every other reader here. Short form is `- volume:target`; long form
    is a `- type: volume` block whose keys are deeper, including `subpath:` under `volume:`. Written
    because a line-oriented check for a long-form mount cannot work: its source and its target are
    never on the same line, so such an assertion silently never fires.
    """
    out: list[dict] = []
    inside = False
    for raw in lines:
        line = raw.strip()
        if not line.startswith("- ") and not inside:
            continue
        if line.startswith("- type:"):
            inside = True
            out.append({"type": line.split(":", 1)[1].strip()})
            continue
        if line.startswith("- "):
            inside = False
            body = line[2:]
            if ":" in body and not body.endswith(":"):
                source, _, rest = body.partition(":")
                target = rest.split(":")[0]
                out.append({"source": source, "target": target})
            continue
        if inside and ":" in line:
            key, _, value = line.partition(":")
            key, value = key.strip(), value.strip()
            if key in ("source", "target", "subpath") and value:
                out[-1].setdefault(key, value)
            elif key == "read_only":
                out[-1]["read_only"] = value
    return out


def key_path_violations(services: dict) -> list[str]:
    """Every way a service reaches the master-key path other than through its own whole volume.

    One policy, called by the rendered-output assertion AND by its control, because a control that
    re-states its own fixture's shape proves nothing about the check: deleting the real assertion
    left such a control passing. Found by a review round.
    """
    out = []
    for name, lines in services.items():
        for block in mount_blocks(lines):
            target = block.get("target", "")
            if target != gen.MASTER_KEYS and not target.startswith(gen.MASTER_KEYS + "/"):
                continue
            if block.get("source") != gen.MASTER_KEY_VOLUME:
                out.append(f"{name} reaches {target} through {block.get('source')!r}")
            if block.get("subpath") is not None:
                out.append(f"{name} reaches {target} by subpath {block['subpath']!r}")
    return out


# M18's object volume, as `api` holds it whole and writable and `secrets-init` prepares it.
FILES_MOUNT = f"      - {gen.FILES_VOLUME}:{gen.FILES_DIR}"
# The broker's spend journal (oaf-runner#74, #78): the one volume the broker writes.
BROKER_JOURNAL_MOUNT = f"      - {gen.BROKER_JOURNAL_VOLUME}:{gen.BROKER_JOURNAL_DIR}"


def vault_mounts() -> list[str]:
    """The vault's two logins, the admission cache's login and the key volume, as both api
    processes hold them. The admission cache's (OpenAgenticFramework#339) is not the vault's, but
    the same two processes hold it, so it sits with the others the generator emits beside them."""
    return (mount_of(gen.VAULT_SERVICE_PASSWORD) + mount_of(gen.NOTIFY_PASSWORD)
            + mount_of(gen.ADMISSION_PASSWORD)
            + [f"      - {gen.MASTER_KEY_VOLUME}:{gen.MASTER_KEYS}"])


NAME = r"[A-Za-z_][A-Za-z0-9_]*"
# Compose substitutes a value when the variable is unset for these, and errors for the others.
SUPPLIES_A_VALUE = (":-", "-", ":+", "+")
BRACED_INNER = re.compile(rf"({NAME})(?:(:?[-+?])(.*))?", re.S)


def yaml_without_comments(text: str) -> str:
    """The file with its `#` comments removed.

    Compose interpolates the *parsed* document, so a comment is never interpolated: measured with
    `docker compose config`, `# Override $PORTX ...` produces no substitution and no "variable is
    not set" warning, while the same text in a value produces both. A scan over the raw file would
    therefore report a comment's `$NAME` as a missing default -- a false positive, and the kind
    that gets "fixed" by loosening the scan until it stops scanning.

    Quote-aware, because a `#` inside a quoted scalar is content. **It is not a YAML parser**, and
    standard-library-only rules out one, so it mis-reads four forms, each found by an adversarial
    round rather than guessed at: a block scalar's body (`|` or `>`), a backslash-escaped quote
    inside a double-quoted scalar, a quoted scalar continued across a line break, and an escape
    that decodes to a dollar (`"\u0024PORTX"`), which YAML resolves before compose interpolates.

    Naming a gap is not closing one, so the bound is asserted rather than hoped for:
    `test_the_comment_strip_is_bounded_by_what_this_file_contains` fails the moment the generator
    emits any of those forms, which is the moment this scan would go blind.
    """
    kept = []
    for line in text.split("\n"):
        single = double = False
        cut = None
        for k, ch in enumerate(line):
            if ch == "'" and not double:
                single = not single
            elif ch == '"' and not single:
                double = not double
            elif ch == "#" and not single and not double and (k == 0 or line[k - 1] in " \t"):
                cut = k
                break
        kept.append(line if cut is None else line[:cut])
    return "\n".join(kept)


def closing_brace(text: str, opening: int) -> int:
    """The index of the `}` that closes the `{` at `opening`, or -1 if nothing does."""
    depth = 0
    for k in range(opening, len(text)):
        if text[k] == "{":
            depth += 1
        elif text[k] == "}":
            depth -= 1
            if depth == 0:
                return k
    return -1


def interpolation_problems(text: str) -> list[str]:
    """Everything `docker compose` would object to about this file's interpolation.

    Two kinds, both of which stop a clean clone coming up, so both are reported:

    * a variable substituted with **no default** -- reported as the bare variable name. Compose's
      own rules, not a guess at them: `$$` escapes a literal dollar, `${NAME:-x}`, `${NAME-x}`,
      `${NAME:+x}` and `${NAME+x}` all substitute something when NAME is unset, while `${NAME}`,
      `$NAME`, `${NAME:?x}` and `${NAME?x}` do not. The braceless form can carry no default at
      all, so it always counts.
    * an expression Compose **refuses to parse** -- reported as `malformed ${...}`. Measured:
      `${}`, `${1}`, `${A.foo}` and an unterminated `${A:-x` each make `docker compose config`
      exit 1 with `invalid interpolation format`. The earlier version of this helper matched a
      *prefix* of a braced expression, so all four returned "no problems" and this file's
      assertion passed a compose file compose itself rejects.

    Comments are stripped first; quoted strings are not, because compose interpolates inside them
    (measured: `$PORTX` inside a single-quoted shell string still substitutes).
    """
    problems: list[str] = []
    scan_for_interpolation(yaml_without_comments(text), problems)
    return problems


# Variables compose itself sets for interpolation, so a reference with no default still substitutes
# a value on a clean clone. Measured on Compose 2.40.3 with an empty environment: a file with
# `name: oafx` renders `${COMPOSE_PROJECT_NAME}` as `oafx`, and `-p zzproj` renders it `zzproj`.
SET_BY_COMPOSE = frozenset({"COMPOSE_PROJECT_NAME"})


def scan_for_interpolation(text: str, problems: list[str]) -> None:
    """Append this text's interpolation problems, in the order they appear.

    A default's own text is scanned where it sits, so `${A:-${B}}` reports `B`. That descent is an
    explicit stack of frames rather than recursion: at ~1100 levels of nesting the recursive form
    raised `RecursionError` instead of returning an answer, which is a scan that stops scanning on
    an input it should simply report.
    """
    frames = [[text, 0]]
    while frames:
        chunk, i = frames[-1]
        j = chunk.find("$", i)
        if j == -1:
            frames.pop()
            continue
        after = chunk[j + 1:j + 2]
        if after == "$":  # escaped: compose emits a literal dollar and substitutes nothing
            frames[-1][1] = j + 2
            continue
        if after == "{":
            end = closing_brace(chunk, j + 1)
            if end == -1:
                problems.append(f"malformed {chunk[j:j + 24]}")
                frames[-1][1] = j + 2
                continue
            inner = chunk[j + 2:end]
            frames[-1][1] = end + 1
            expression = BRACED_INNER.fullmatch(inner)
            if not expression:
                problems.append(f"malformed ${{{inner}}}")
                continue
            name, operator, default = expression.groups()
            if operator not in SUPPLIES_A_VALUE and not (operator is None and name in SET_BY_COMPOSE):
                problems.append(name)
            if default:
                frames.append([default, 0])
            continue
        bare = re.match(NAME, chunk[j + 1:])
        if bare:
            problems.append(bare.group(0))
            frames[-1][1] = j + 1 + bare.end()
            continue
        frames[-1][1] = j + 1


def password_files(block: str) -> set[str]:
    """The login password files one service mounts by subpath.

    Password files only: the service tokens of ADR 0020 point 3 are mounted by subpath as well, and
    every caller of this is asserting about a login. The token mounts have their own exact-list
    assertions, and `volume_lines` is what stands behind both.
    """
    return {f for f in re.findall(r"(?m)^          subpath: (\S+)$", block)
            if f.endswith(".password")}


def login(block: str) -> str | None:
    """The database login one service connects as, read from the service, not from the generator."""
    m = re.search(r"(?m)^      OAF_DATABASE_USER: (\S+)$", block)
    return m.group(1) if m else None


class ParseManifest(unittest.TestCase):
    def test_good_manifest_parses(self):
        m = manifest()
        self.assertEqual(m["release"], "unreleased")
        self.assertEqual(m["pieces"]["api"]["kernel"], "0.2.0")

    def test_image_by_tag_only_is_refused(self):
        with self.assertRaisesRegex(gen.ManifestError, "image"):
            manifest(GOOD.replace(f"oaf-api@{D}", "oaf-api:v0.0.1"))

    def test_short_digest_is_refused(self):
        with self.assertRaisesRegex(gen.ManifestError, "image"):
            manifest(GOOD.replace(f"oaf-ui@{D}", "oaf-ui@sha256:abc"))

    def test_missing_kernel_is_refused(self):
        text = GOOD.replace("    kernel: 0.2.0  # trailing comment\n", "")
        with self.assertRaisesRegex(gen.ManifestError, "missing kernel"):
            manifest(text)

    def test_unknown_field_is_refused(self):
        with self.assertRaisesRegex(gen.ManifestError, "unknown field"):
            manifest(GOOD.replace("    kernel: none\n", "    kernel: none\n    password: x\n", 1))

    def test_quoted_value_is_refused(self):
        with self.assertRaisesRegex(gen.ManifestError, "plain scalars"):
            manifest(GOOD.replace("version: 16", 'version: "16"'))

    def test_duplicate_piece_is_refused(self):
        with self.assertRaisesRegex(gen.ManifestError, "given twice"):
            manifest(GOOD + f"  ui:\n    version: 1\n    image: x@{D}\n    kernel: none\n")

    def test_required_piece_missing_is_refused(self):
        text = GOOD.split("  ui:")[0]
        with self.assertRaisesRegex(gen.ManifestError, "required pieces missing: ui"):
            manifest(text)

    def test_unknown_piece_is_refused(self):
        extra = f"  billing:\n    version: 1\n    image: x@{D}\n    kernel: 0.2.0\n"
        with self.assertRaisesRegex(gen.ManifestError, "does not know: billing"):
            manifest(GOOD + extra)

    # A library piece (gen.LIBRARY_PIECES): oaf-box ships no image, so its pin is version, commit
    # and kernel only. Written out here, not read from the generator's map.
    BOX = f"  box:\n    version: 0.1.0\n    commit: {'c' * 40}\n    kernel: 0.2.0\n"

    def test_a_library_piece_parses_without_an_image(self):
        m = manifest(GOOD + self.BOX)
        self.assertEqual(m["pieces"]["box"], {"version": "0.1.0", "commit": "c" * 40, "kernel": "0.2.0"})

    def test_a_library_piece_that_names_an_image_is_refused(self):
        extra = self.BOX + f"    image: ghcr.io/openagenticframework/oaf-box@{D}\n"
        with self.assertRaisesRegex(gen.ManifestError, "library piece ships no image"):
            manifest(GOOD + extra)

    def test_a_library_piece_needs_its_commit_and_kernel(self):
        for field in ("commit", "kernel", "version"):
            with self.subTest(field):
                text = GOOD + "".join(line + "\n" for line in self.BOX.splitlines()
                                      if not line.strip().startswith(field + ":"))
                self.assertNotEqual(text, GOOD + self.BOX)
                with self.assertRaisesRegex(gen.ManifestError, f"missing {field}"):
                    manifest(text)

    def test_an_image_piece_without_its_image_is_still_refused(self):
        # The library exemption is by name: any other piece without an image stays refused.
        text = GOOD.replace(f"    image: ghcr.io/openagenticframework/oaf-ui@{D}\n", "")
        self.assertNotEqual(text, GOOD)
        with self.assertRaisesRegex(gen.ManifestError, "missing image"):
            manifest(text)

    def test_a_library_piece_adds_nothing_to_compose_or_the_image_list(self):
        for base in (GOOD, EVERYTHING):
            with self.subTest(everything=base is EVERYTHING):
                self.assertEqual(gen.render(manifest(base + self.BOX)), gen.render(manifest(base)))
                self.assertEqual(gen.images(manifest(base + self.BOX)), gen.images(manifest(base)))

    def test_an_entry_point_named_as_a_piece_is_refused(self):
        # Every entry point runs the api image, so a pin of its own would be a second,
        # unchecked claim about it. The message has to send the reader to the right field.
        for name in gen.API_ENTRY_POINTS:
            extra = f"  {name}:\n    version: 1\n    image: x@{D}\n    kernel: 0.2.0\n"
            with self.assertRaisesRegex(gen.ManifestError, "not a piece"):
                manifest(GOOD + extra)

    def test_runner_pinned_by_tag_only_is_refused(self):
        # The one piece with no image yet is also the one somebody is most tempted to pin loosely.
        extra = "  runner:\n    version: 0.0.1\n    image: ghcr.io/openagenticframework/oaf-runner:v0.0.1\n    kernel: 0.2.0\n"
        with self.assertRaisesRegex(gen.ManifestError, "image"):
            manifest(GOOD + extra)

    def test_a_runner_pinned_by_digest_is_accepted(self):
        m = manifest(PINNED)
        self.assertEqual(m["pieces"]["runner"]["kernel"], "0.2.0")

    def test_no_entry_points_field_means_none(self):
        self.assertEqual(gen.entry_points(manifest()), ())

    def test_entry_points_none_is_spelled_out(self):
        # This first case used to replace a string with ITSELF, so it was a second copy of
        # test_no_entry_points_field_means_none and the spelled-out `none` was only covered by the
        # case below. `api` is the piece the field belongs to, so plant it there.
        # Inserted at the end of the `api` piece, which is the one the field belongs to; `ui`
        # follows it, so that boundary is the anchor rather than a line carrying a comment.
        with_none = GOOD.replace("  ui:\n", "    entry_points: none\n  ui:\n", 1)
        self.assertNotEqual(with_none, GOOD)
        self.assertEqual(manifest(with_none)["pieces"]["api"]["entry_points"], "none")
        self.assertEqual(gen.entry_points(manifest(with_none)), ())
        # No runner: a runner with no entry points is refused for wanting a token nothing writes.
        m = manifest(WITHOUT_ORCHESTRATOR.replace("entry_points: auth firstboot internal worker sweeper files",
                                        "entry_points: none").replace(RUNNER, ""))
        self.assertEqual(gen.entry_points(m), ())

    def test_entry_points_are_read_in_a_fixed_order(self):
        # Whatever order the manifest gives them, the compose file is the same file.
        m = manifest(WITHOUT_ORCHESTRATOR.replace("auth firstboot internal worker sweeper files",
                                        "sweeper auth firstboot internal"))
        self.assertEqual(gen.entry_points(m), ("firstboot", "auth", "internal", "sweeper"))

    def test_an_unknown_entry_point_name_is_refused(self):
        # A typo that were accepted would emit nothing and read exactly like an image that
        # cannot run the process, so the field would stop meaning anything.
        with self.assertRaisesRegex(gen.ManifestError, "not an entry point"):
            manifest(WITHOUT_ORCHESTRATOR.replace("auth firstboot internal worker sweeper files", "auth wroker"))

    def test_an_entry_point_named_twice_is_refused(self):
        with self.assertRaisesRegex(gen.ManifestError, "named twice"):
            manifest(WITHOUT_ORCHESTRATOR.replace("auth firstboot internal worker sweeper files", "auth auth"))

    def test_the_field_is_validated_where_it_is_read_not_only_at_load(self):
        # check_dependents.py parses without check_pieces, so a caller can reach render() around
        # it. `none auth` is the sharp input: invalid, and it used to emit auth anyway.
        bad = [WITHOUT_ORCHESTRATOR.replace("auth firstboot internal worker sweeper files", f) for f in
               ("auth wroker", "auth auth", "none auth")]
        # And the same field on a piece whose image does not provide them: read off one piece, so
        # anywhere else it would be ignored in silence.
        bad.append(WITHOUT_ORCHESTRATOR.replace(
            "    image: ghcr.io/openagenticframework/oaf-ui@" + D + "\n",
            "    image: ghcr.io/openagenticframework/oaf-ui@" + D + "\n    entry_points: auth\n",
        ))
        for text in bad:
            with self.subTest(manifest=text.splitlines()[-1]):
                m = gen.parse_manifest(text)
                with self.assertRaises(gen.ManifestError):
                    gen.entry_points(m)
                with self.assertRaises(gen.ManifestError):
                    gen.render(m)
                with self.assertRaises(gen.ManifestError):
                    gen.check_pieces(m)

    def test_entry_points_on_a_piece_that_does_not_provide_them_is_refused(self):
        text = WITHOUT_ORCHESTRATOR.replace(
            "    image: ghcr.io/openagenticframework/oaf-ui@" + D + "\n",
            "    image: ghcr.io/openagenticframework/oaf-ui@" + D + "\n    entry_points: auth\n",
        )
        with self.assertRaisesRegex(gen.ManifestError, "belongs to the api piece"):
            manifest(text)

    def test_diagnostic_box_moves_with_the_box(self):
        # OpenAgenticFramework#516, #622: a diagnostic box on an older kernel refuses a field the
        # orchestrator's ledger answer has gained, and every chaos scenario ends `box_exited`.
        m = gen.load(str(ROOT / "release.yaml"))["pieces"]
        box, diag = m["box"]["commit"], m["box-diagnostic"]["commit"]
        # A box commit that changes no input of oaf-box's image workflow (its `paths` filter)
        # publishes no diagnostic image, so the diagnostic pin stays on the commit before it.
        # Each entry is checked by hand against `git diff --stat <diag> <box>` in oaf-box and
        # applies only while the box sits on exactly that commit.
        # Empty while the box commit has its own diagnostic image. Earlier entry: 8e07132 -> 384e1ac
        # (oaf-box#104 touched only .github/).
        no_image_input: dict[str, str] = {}
        self.assertEqual(diag, no_image_input.get(box, box))
        self.assertEqual(m["box-diagnostic"]["kernel"], m["box"]["kernel"])

    def test_repository_release_yaml_parses(self):
        gen.load(str(ROOT / "release.yaml"))


class Render(unittest.TestCase):
    def setUp(self):
        self.text = gen.render(manifest())

    def test_every_image_comes_from_the_manifest(self):
        used = set(re.findall(r"^\s+image: (\S+)$", self.text, re.M))
        self.assertEqual(used, set(gen.images(manifest())))

    def test_no_password_in_the_compose_file(self):
        self.assertNotRegex(self.text, r"oaf:oaf|:-oaf\}")
        self.assertNotRegex(self.text, r"(?m)PASSWORD:")
        # No URL with credentials outside the one-shot steps' shell, where it is built from a file.
        for line in self.text.splitlines():
            if re.search(r"postgresql://[^@\s]*:[^@\s]*@", line):
                self.assertIn("$$pw@", line)

    def test_api_reads_its_password_from_its_own_file_read_only(self):
        api = self.text.split("\n  api:\n")[1].split("\n  ui:\n")[0]
        self.assertIn("OAF_DATABASE_PASSWORD_FILE: /run/oaf/secrets/oaf_app.password", api)
        self.assertIn("OAF_DATABASE_USER: oaf_app", api)
        self.assertNotIn("OAF_DATABASE_URL", api)
        self.assertIn("subpath: oaf_app.password", api)
        self.assertIn("read_only: true", api)
        self.assertNotIn("oaf_owner", api)
        self.assertNotIn("pg-admin", api)
        self.assertNotIn("oaf-secrets:/", api)  # never the whole volume

    def test_only_api_and_ui_publish_ports(self):
        services = re.split(r"(?m)^  (?=[a-z][a-z0-9-]*:$)", self.text.split("\nnetworks:")[0])
        publishing = sorted(s.split(":")[0] for s in services if "\n    ports:" in s)
        self.assertEqual(publishing, ["api", "ui"])

    def test_postgres_on_the_internal_network_only(self):
        pg = self.text.split("\n  postgres:\n")[1].split("\n\n")[0]
        self.assertIn("networks: [internal]", pg)
        self.assertIn("internal: true", self.text)

    def test_postgres_reaps_a_client_lost_to_a_partition(self):
        # OpenAgenticFramework#516: a client cut off by a partition never closes its connections,
        # and an idle backend sends nothing, so without keepalives the server holds each one for
        # the kernel's 2 h default. Measured: about 6 leaked backends per 30 s partition of the
        # orchestrator, and the 9th partition filled max_connections for good.
        pg = service_blocks(self.text)["postgres"]
        command = next((l for l in pg if l.strip().startswith("command:")), "")
        settings = dict(re.findall(r'"(tcp_keepalives_[a-z]+)=(\d+)"', command))
        self.assertEqual(set(settings), {"tcp_keepalives_idle", "tcp_keepalives_interval",
                                         "tcp_keepalives_count"}, command)
        self.assertTrue(command.strip().startswith('command: ["postgres", "-c", '), command)
        # Dead within two minutes of going quiet, so a few partitions cannot fill the server.
        reap_s = int(settings["tcp_keepalives_idle"]) + (
            int(settings["tcp_keepalives_interval"]) * int(settings["tcp_keepalives_count"]))
        self.assertLessEqual(reap_s, 120)

    def test_owner_password_only_in_migrate(self):
        holders = [
            s.split(":")[0]
            for s in re.split(r"(?m)^  (?=[a-z][a-z0-9-]*:$)", self.text.split("\nnetworks:")[0])
            if "oaf_owner.password" in s
        ]
        self.assertEqual(holders, ["migrate-api"])

    def test_render_is_deterministic(self):
        self.assertEqual(self.text, gen.render(manifest()))


class RenderEntryPointServices(unittest.TestCase):
    """What the generator emits, and does not, as a release gains the five other processes."""

    def setUp(self):
        self.none = gen.render(manifest())
        self.all = gen.render(manifest(EVERYTHING))

    def test_a_release_that_runs_none_of_them_emits_none_of_them(self):
        self.assertEqual(
            sorted(services(self.none)),
            ["api", "bootstrap", "migrate-api", "postgres", "secrets-init", "ui"],
        )

    def test_a_release_that_runs_them_emits_one_service_each(self):
        self.assertEqual(
            sorted(services(self.all)),
            ["api", "api-internal", "auth", "bootstrap", "broker", "files-maintenance", "first-boot",
             "migrate-api", "migrate-orchestrator", "migrate-runner", "migrate-triggers",
             "orchestrator", "orchestrator-consumers", "orchestrator-worker", "postgres",
             "pull-engines-minimal", "runner", "secrets-init", "sweeper", "triggers",
             "triggers-smtp", "ui", "worker"],
        )

    def test_every_entry_point_has_a_service_name_written_out_here(self):
        # `SERVICE_OF` is what every test below looks a service up by, so a new entry point with
        # no row here would be asserted about under a name that is not in the file -- which reads
        # as "the service is absent" in some tests and raises KeyError in others.
        self.assertEqual(sorted(SERVICE_OF), sorted(gen.API_ENTRY_POINTS))

    def test_one_entry_point_at_a_time(self):
        for name in gen.API_ENTRY_POINTS:
            with self.subTest(entry_point=name):
                # `auth` and `worker` cannot be run by a release that does not also run the
                # writer, so for those the smallest valid release is the pair.
                # The runner is dropped for the same reason: it needs the writer and the listener,
                # so with it pinned no entry point could be asked about alone.
                needs = gen.INTERNAL_CALLER_NEEDS.get(name, ())
                field = " ".join((name, *needs))
                text = gen.render(manifest(
                    WITHOUT_ORCHESTRATOR_OR_ENGINE
                    .replace("auth firstboot internal worker sweeper files", field)
                    .replace(RUNNER, "")))
                emitted = set(services(text)) & set(SERVICE_OF.values())
                want = {SERVICE_OF[n] for n in field.split(" ")}
                self.assertEqual(emitted, want)

    def test_every_entry_point_runs_the_api_image_and_pins_nothing(self):
        api_image = manifest(EVERYTHING)["pieces"]["api"]["image"]
        for name in gen.API_ENTRY_POINTS:
            self.assertIn(f"    image: {api_image}", services(self.all)[SERVICE_OF[name]])
        # Exactly one image line per service, and each one is the image of the piece that service
        # belongs to. Two earlier versions of this were weaker than the comment above them: the
        # first compared against `gen.images()`, the module under test; the second compared SETS,
        # which lost attribution and multiplicity -- `secrets-init` runs the postgres image and
        # `bootstrap` the api one, so deleting a service's image line left the set unchanged.
        pieces = manifest(EVERYTHING)["pieces"]
        belongs = {"secrets-init": "postgres", "postgres": "postgres", "bootstrap": "api",
                   "migrate-api": "api", "first-boot": "api", "api": "api",
                   "api-internal": "api", "auth": "api", "worker": "api", "sweeper": "api",
                   "files-maintenance": "api", "orchestrator-consumers": "orchestrator",
                   # `migrate-runner` runs the RUNNER image, not the api's: those migration
                   # scripts ship in oaf-runner and in no other image.
                   "migrate-runner": "runner", "runner": "runner", "ui": "ui",
                   # The broker is a second process of the runner image (`oaf-runner-broker`).
                   "broker": "runner",
                   # The same for `migrate-orchestrator`, and both orchestrator processes run
                   # one image; the engine's one-shot runs the box image it exists to pull.
                   "migrate-orchestrator": "orchestrator", "orchestrator": "orchestrator",
                   "orchestrator-worker": "orchestrator",
                   # oaf-triggers' service and its migration one-shot run the triggers image.
                   "migrate-triggers": "triggers", "triggers": "triggers",
                   # And its inbound-email listener (`oaf-triggers smtp`, oaf-triggers#38).
                   "triggers-smtp": "triggers",
                   "pull-engines-minimal": "engines-minimal"}
        s = services(self.all)
        self.assertEqual(set(s), set(belongs))
        for service, piece in belongs.items():
            with self.subTest(service=service):
                # Two claims, deliberately separate: exactly one line DECLARES an image, counted
                # without looking at the value, and that value is the right piece's. A second
                # `image:` line carrying a trailing comment matched neither half of the combined
                # version, because the value pattern required the line to end at the value.
                self.assertEqual(len(re.findall(r"^    image:", s[service], re.M)), 1)
                self.assertEqual(re.findall(r"^    image:\s+(\S+?)(?:\s+#.*)?\s*$",
                                            s[service], re.M),
                                 [pieces[piece]["image"]])

    def test_each_command_names_the_documented_entry_point(self):
        s = services(self.all)
        self.assertIn('"uvicorn", "oaf_api.auth_app:create_auth_app", "--factory"', s["auth"])
        self.assertIn('"uvicorn", "oaf_api.app:create_internal_app", "--factory"', s["api-internal"])
        self.assertIn('    command: ["oaf-worker"]', s["worker"])
        self.assertIn('    command: ["oaf-sweeper"]', s["sweeper"])

    def test_the_worker_and_the_sweeper_run_on_a_read_only_root(self):
        # A service-level `read_only` (four spaces), not a volume's (eight): a mount flag would
        # leave the container's own filesystem writable.
        s = services(self.all)
        for name in ("worker", "sweeper"):
            with self.subTest(service=name):
                self.assertRegex(s[name], r"(?m)^    read_only: true$")
                self.assertNotRegex(s[name], r"(?m)^    tmpfs:")

    def test_the_internal_listeners_keep_the_ports_their_settings_fixed(self):
        # Written out rather than read from the generator: a test that takes the number from the
        # code it is checking agrees with every value that code could hold. Ruling I3 and the api's
        # own defaults fix the first two, and the api forwards to them, so they must also differ.
        # 9000 is ADR 0020 point 1 and the api's `internal_port` default, which the server must be
        # told: the setting declares the port and binds nothing.
        self.assertEqual((gen.AUTH_PORT, gen.RUNNER_PORT, gen.INTERNAL_PORT), (8001, 8002, 9000))
        self.assertEqual(len({gen.AUTH_PORT, gen.RUNNER_PORT, gen.INTERNAL_PORT}), 3)
        self.assertIn('"--port", "8001"', services(self.all)["auth"])
        self.assertIn('"--port", "9000"', services(self.all)["api-internal"])
        self.assertIn("      OAF_AUTH_URL: http://auth:8001", services(self.all)["api"])
        # By the runner's fixed address (ruling RA3): the name can resolve to its `edge` address.
        api = services(self.all)["api"]
        self.assertIn("      OAF_RUNNER_URL: http://${OAF_RUNNER_ADDRESS:-172.28.0.10}:8002", api)
        self.assertIn("      OAF_RUNNER_INTERNAL_URL: http://${OAF_RUNNER_ADDRESS:-172.28.0.10}:9000", api)
        self.assertNotIn("http://runner:", api)

    # ------------------------------------------------- the internal listener (ADR 0020 point 1)

    def test_the_internal_listener_is_emitted_only_when_the_image_provides_it(self):
        # The same gate as the other three entry points, and for the same measured reason: the
        # pinned image has no `create_internal_app`, so a service written ahead of its image
        # restart-loops inside an install that otherwise came up.
        self.assertNotIn("api-internal", services(self.none))
        self.assertIn("api-internal", services(self.all))

    def test_the_internal_listener_publishes_no_port_and_stays_on_the_internal_network(self):
        listener = services(self.all)["api-internal"]
        self.assertNotIn("\n    ports:", listener)
        self.assertIn("    networks: [internal]", listener)
        self.assertNotIn("edge", listener)
        # And the rule as a set, over the whole file: 9000 is published by nobody, in any spelling
        # of a ports entry. The assertion above is about one service; this one is about the port.
        self.assertEqual(publishing(self.all), ["api", "ui"])
        # Every caller names the port in exactly one place, the address it is told to call; nothing
        # else outside the listener mentions it.
        callers = {n for n, b in services(self.all).items()
                   if f"      OAF_API_INTERNAL_URL: {gen.API_INTERNAL_URL}\n" in b}
        # The token holders, which are the callers: the orchestrator's worker holds the same
        # identity's token as its listeners, so it is a caller under that name.
        # The broker likewise holds the runner's, and the api's internal listener the api's
        # (oaf-kernel#185: it calls oaf-orchestrator's get_run_pins as `api`).
        # And oaf-triggers' inbound-email listener holds the `triggers` identity's token.
        self.assertEqual(callers,
                         set(gen.TOKEN_CALLERS) | {"orchestrator-worker", "broker", "api-internal",
                                                   "triggers-smtp"})
        # And `api`'s address for the runner's own internal listener, which also serves on 9000.
        stripped = (self.all
                    .replace(f"      OAF_API_INTERNAL_URL: {gen.API_INTERNAL_URL}\n", "")
                    .replace("      OAF_RUNNER_INTERNAL_URL: http://${OAF_RUNNER_ADDRESS:-172.28.0.10}:9000\n", "")
                    # And the runner's address for the orchestrator's internal listener.
                    .replace("      OAF_ORCHESTRATOR_INTERNAL_URL: http://orchestrator:9000\n", ""))
        self.assertEqual(holders_of(stripped, str(gen.INTERNAL_PORT)), {"api-internal"})
        self.assertEqual(gen.API_INTERNAL_URL, "http://api-internal:9000")

    def test_the_port_rule_catches_a_published_internal_port(self):
        # The negative control for the test above. Planted so that the listener keeps everything
        # else it has, which is what makes a presence-only assertion pass it.
        listener_command = '    command: ["uvicorn", "oaf_api.app:create_internal_app",'
        planted = self.all.replace(
            listener_command,
            '    ports:\n      - "9000:9000"\n' + listener_command,
        )
        self.assertNotEqual(planted, self.all)
        self.assertEqual(publishing(planted), ["api", "api-internal", "ui"])

    def test_the_listener_reads_the_api_token_and_no_other(self):
        # Since oaf-api#475 `create_internal_app` reads OAF_SERVICE_TOKEN_FILE for one outward
        # call, oaf-orchestrator's get_run_pins, whose declaration names the caller `api`
        # (oaf-kernel#185). So it holds the `api` identity's token -- the same file -- and no
        # volume of a token under its own name, which that declaration would refuse.
        listener = services(self.all)["api-internal"]
        self.assertIn(f"      OAF_SERVICE_TOKEN_FILE: {TOKEN_DIR}/{TOKEN_FILE}", listener)
        self.assertIn("      OAF_ORCHESTRATOR_INTERNAL_URL: http://orchestrator:9000", listener)
        self.assertEqual(re.findall(r"source: (oaf-token-[a-z-]+)", listener), ["oaf-token-api"])
        self.assertNotIn("oaf-token-api-internal", self.all)
        # Without a writer no token exists, so the listener reads none; it still serves.
        self.assertNotIn("SERVICE_TOKEN", services(self.none).get("api-internal", ""))

    # ------------------------------------------------------------------ done-when 4: the port rule

    def test_only_api_and_ui_publish_ports_with_every_service_present(self):
        self.assertEqual(publishing(self.all), ["api", "ui"])

    def test_the_inbound_email_listener_publishes_only_under_its_profile(self):
        # The one exception to the rule above, and only off by default: `triggers-smtp` publishes
        # port 25 (overridable) to the listener's 2525 under the `inbound-email` profile alone
        # (oaf-triggers#38), so `docker compose up` publishes nothing new.
        self.assertEqual(profiled_publishing(self.all), {"triggers-smtp": "[inbound-email]"})
        self.assertEqual(profiled_publishing(self.none), {})
        smtp = services(self.all)["triggers-smtp"]
        # The listener's own bind variable, falling back to the shared one: binding the api and
        # the ui to loopback for a proxy must not unbind port 25, which production-readiness.md
        # requires on a public address.
        self.assertEqual(re.findall(r'(?m)^      - "(.*)"$', smtp.split("\n    ports:\n")[1]),
                         ["${OAF_SMTP_BIND_ADDR:-${OAF_BIND_ADDR:-0.0.0.0}}:${OAF_SMTP_PORT:-25}:2525"])
        self.assertIn('    command: ["oaf-triggers", "smtp"]', smtp)
        self.assertIn("    networks: [internal, edge]", smtp)

    def test_the_profile_rule_catches_a_second_profiled_publisher(self):
        # The negative control for the test above: a port and a profile planted on the worker are
        # reported there, so a profile cannot hide a published port from both rules.
        planted = self.all.replace(
            '    command: ["oaf-worker"]',
            '    command: ["oaf-worker"]\n    profiles: [x]\n    ports:\n      - "9999:9999"',
        )
        self.assertNotEqual(planted, self.all)
        self.assertEqual(sorted(profiled_publishing(planted)), ["triggers-smtp", "worker"])

    def test_the_port_rule_catches_a_published_port_on_a_new_service(self):
        # The negative control for the test above: plant what it forbids and see it reported.
        planted = self.all.replace(
            '    command: ["oaf-worker"]',
            '    command: ["oaf-worker"]\n    ports:\n      - "9999:9999"',
        )
        self.assertNotEqual(planted, self.all)
        self.assertEqual(publishing(planted), ["api", "ui", "worker"])

    # ------------------------------------------------------- the socket, and nothing else near it

    def test_the_container_engine_socket_reaches_runner_only(self):
        # The constant and the literal are checked against each other, so moving the constant
        # cannot move the assertion with it.
        self.assertEqual(gen.DOCKER_SOCKET, SOCKET)
        self.assertIn(f"      - {SOCKET}:{SOCKET}", services(self.all)["runner"])
        self.assertEqual(socket_holders(self.all), ["runner"])
        # And the socket's group, which it needs to use the socket at all, taken by the runner
        # itself at start from the mounted socket (OpenAgenticFramework#518) -- never from a
        # variable, whose default could only be right on some hosts. So no service adds a group,
        # and nothing in the file names the old setting.
        grouped = [name for name, b in services(self.all).items() if "\n    group_add:" in b]
        self.assertEqual(grouped, [])
        self.assertNotIn("OAF_DOCKER_GID", self.all)
        runner = services(self.all)["runner"]
        self.assertIn('    user: "0:0"', runner)
        self.assertIn(f"    entrypoint: {json.dumps(['python', '-c', gen.RUNNER_START])}", runner)
        self.assertIn('    command: ["oaf-runner"]', runner)
        # The broker runs the same image and holds no socket, so it does not get the step.
        self.assertNotIn("RUNNER_START", services(self.all)["broker"])
        self.assertNotIn("setgroups", services(self.all)["broker"])
        self.assertEqual(socket_holders(self.none), [])
        # And ANY spelling of the socket, on ANY service: the two assertions above look for one
        # literal path, and `- /run/docker.sock:/run/docker.sock` planted on `postgres` satisfied
        # both. Read from each service's parsed `volumes:` list so a comment cannot register.
        for label, text, holders in (("every service", self.all, {"runner"}), ("none", self.none, set())):
            with self.subTest(release=label):
                self.assertEqual(holders_of(text, "docker.sock"), holders)
                self.assertEqual(holders_of(text, "/var/run"), holders)

    def test_the_socket_rule_catches_a_second_holder(self):
        planted = self.all.replace(
            "          subpath: oaf_sweeper.password",
            f"          subpath: oaf_sweeper.password\n      - {SOCKET}:{SOCKET}",
        )
        self.assertNotEqual(planted, self.all)
        self.assertEqual(socket_holders(planted), ["runner", "sweeper"])

    # ------------------------------------------------------------------- one login, one file, each

    def test_every_service_mounts_its_own_login_file_and_no_other(self):
        # The logins the architecture fixes for each process (section 1, Background work).
        want = {
            "api": "oaf_app",
            # The same login as `api`: a second process over the same image, with the same grants
            # and the same password file (oaf-api#153). It holds the `api` identity's token for
            # get_run_pins (oaf-kernel#185) -- asserted below, where its whole `volumes:` list is
            # compared.
            "api-internal": "oaf_app",
            "auth": "oaf_auth",
            "worker": "oaf_worker",
            "sweeper": "oaf_sweeper",
            "runner": "oaf_worker",
            "migrate-api": "oaf_owner",
            # The second migration one-shot, for the module oaf-runner migrates (ADR 0010). Same
            # login as `migrate-api` because it is the same job on another chain.
            "migrate-runner": "oaf_owner",
            "migrate-orchestrator": "oaf_owner",
            # The orchestrator's listeners on the api's login and its run worker on `oaf_worker`,
            # which are the two its schema grants (oaf-orchestrator migrations 0001 and 0002).
            "orchestrator": "oaf_app",
            "orchestrator-worker": "oaf_worker",
            # The broker reads the egress allowlist on the runner's login.
            "broker": "oaf_worker",
            # The lifecycle consumer reads M2's outbox as `oaf_worker`; its second login's file is
            # added below. M18's maintenance pass on its own login (oaf-api#406).
            "orchestrator-consumers": "oaf_worker",
            "files-maintenance": "oaf_files_maintenance",
            # oaf-triggers' listeners on the api's login; `oaf_worker`'s file is added below.
            "triggers": "oaf_app",
            "migrate-triggers": "oaf_owner",
            # Its inbound-email listener on its firing login alone (A17 and the RCPT definer are
            # `oaf_triggers_worker`'s, and so is the intake job's dequeue), plus its token below.
            "triggers-smtp": "oaf_triggers_worker",
        }
        for release in ("every service", "none"):
            with self.subTest(release=release):
                self._assert_every_mount(want, self.all if release == "every service" else self.none,
                                         release == "every service")

    def _assert_every_mount(self, want: dict, text: str, emitting: bool) -> None:
        s = services(text)
        if not emitting:  # the entry points and the runner are not emitted without their gates
            want = {k: v for k, v in want.items() if k in s}
        for name, expected in want.items():
            with self.subTest(service=name):
                # Two separate claims: the login is the one the architecture names, and the file
                # it mounts is that login's. A service connecting as one role while holding
                # another's password file satisfies neither half on its own.
                if not name.startswith("migrate-"):  # the one-shots build the URL in-process
                    self.assertEqual(login(s[name]), expected)
                # Its whole `volumes:` section, not "its own file is somewhere in there": an extra
                # mount of the secrets volume leaves the right subpath in place, so any assertion
                # that only looks for what should be present cannot see what should not.
                want_lines = mount_of(f"{expected}.password")
                if name == "api":  # M3's service login, the master-key volume and M18's objects
                    want_lines = want_lines + vault_mounts() + [FILES_MOUNT]
                if name == "api-internal":  # the same vault, serving M3 to `oaf-auth`; M18's
                    # objects, for the runner's package archives (oaf-kernel#185)
                    want_lines = want_lines + vault_mounts() + [FILES_MOUNT]
                if emitting and name == "api-internal":
                    # The `api` identity's token, which it presents to get_run_pins.
                    want_lines = want_lines + token_mount("api")
                if emitting and name in TOKEN_CALLERS:
                    # Its own service token, and the exact list is what proves it is only its own.
                    want_lines = want_lines + token_mount(name)
                if emitting and name == "orchestrator-worker":
                    # The `orchestrator` identity's token, which both of its processes present.
                    want_lines = want_lines + token_mount("orchestrator")
                if emitting and name == "broker":
                    # The `runner` identity's token: the broker is service `runner` to its callees.
                    want_lines = want_lines + token_mount("runner")
                if name == "broker":
                    # Its spend reservation journal (oaf-runner#74, #78), a volume of its own.
                    want_lines = want_lines + [BROKER_JOURNAL_MOUNT]
                if name == "runner":
                    # Its own login, its maintenance login (oaf-api#406), its token, the socket.
                    want_lines = (mount_of(f"{expected}.password")
                                  + mount_of("oaf_runner_maintenance.password")
                                  + (token_mount("runner") if emitting else [])
                                  + [f"      - {SOCKET}:{SOCKET}"])
                if name == "orchestrator-consumers":
                    want_lines = want_lines + mount_of("oaf_orchestrator_consumers.password")
                if name in ("files-maintenance", "migrate-api"):
                    # migrate-api: `oaf-platform-install` stores what it installs as M18
                    # installation objects (oaf-api#556, OpenAgenticFramework#403).
                    want_lines = want_lines + [FILES_MOUNT]
                if name == "triggers":
                    # The api's login, the webhook handler's `oaf_worker`, its own two logins
                    # (oaf-triggers#24: the schedule loop's and the lifecycle consumer's), then
                    # its own token.
                    want_lines = (mount_of(f"{expected}.password") + mount_of("oaf_worker.password")
                                  + mount_of("oaf_triggers_worker.password")
                                  + mount_of("oaf_triggers_maintenance.password")
                                  + (token_mount("triggers") if emitting else []))
                if name == "triggers-smtp":
                    # The `triggers` identity's token, for M9's start and M18's attachment store.
                    want_lines = want_lines + (token_mount("triggers") if emitting else [])
                self.assertEqual(volume_lines(s[name]), want_lines)
        # "Every service" above means every service in `want`, which is six of the ten emitted --
        # planting the whole `oaf-secrets` volume, read-write, on `ui` satisfied every assertion in
        # this file. So: the set of services that touch that volume at all is exactly the six plus
        # the two that populate it. A service added later is a failure here until it is accounted
        # for, which is the point.
        # `first-boot` is in `rest` below rather than in `want`: it holds the api login's file to
        # connect with, and every token volume, which is a different claim from "its own login".
        self.assertEqual(holders_of(text, "oaf-secrets"),
                         set(want) | {"secrets-init", "bootstrap"}
                         | ({"first-boot"} if emitting else set()))
        # And every OTHER service's `volumes:` list exactly, so "six of ten asserted" stops being
        # the gap it has twice been. A bind of a parent directory -- `["/var:/loot"]` on `ui` --
        # exposes the engine socket at `/loot/run/docker.sock` while mentioning no needle any
        # substring test looks for; the only assertion that catches it is an exact list.
        tokens = [f"      - oaf-token-{c}:{TOKEN_DIR}/{c}" for c in TOKEN_CALLERS] if emitting else []
        rest = {
            # It prepares each token volume for the api image's user and writes no token into any
            # of them: it runs `network_mode: none` and so can never register a hash, and one
            # owner holds a secret's whole lifecycle (oaf-api#133's `first-boot`).
            # It does NOT hold M3's master-key volume (OpenAgenticFramework#211). It used to, to
            # chown a fresh root-owned volume for the api image's user; the api image prepares its
            # own key directory now and drops privileges, so the one-shot has no reason to see it.
            # An exact list is what keeps that true: a mount added back fails here.
            # It prepares M18's object volume for the api image's user too, as it does the login
            # volume (a fresh named volume is root-owned and the api drops to uid 10001).
            "secrets-init": ["      - pg-admin:/run/oaf/pg-admin",
                             "      - oaf-secrets:/run/oaf/secrets", FILES_MOUNT] + tokens,
            "postgres": ["      - pgdata:/var/lib/postgresql/data"]
                        + mount_of("postgres.password", "pg-admin", "/run/oaf/pg-admin"),
            "bootstrap": mount_of("bootstrap-admin.password", "pg-admin", "/run/oaf/pg-admin")
                         + ["      - oaf-secrets:/run/oaf/secrets"],
            "ui": [],
        }
        if emitting:
            rest["pull-engines-minimal"] = []
            # The writer: every token volume whole and writable, and its own login's file. It is
            # the only service that holds more than one token volume.
            rest["first-boot"] = mount_of("oaf_firstboot.password") + tokens
        for service, expected in rest.items():
            with self.subTest(service=service):
                self.assertEqual(volume_lines(s[service]), expected)
        self.assertEqual(set(want) | set(rest), set(s), "a service is asserted by neither list")

    def test_the_mount_rule_catches_an_extra_mount_however_it_is_spelled(self):
        # Three negative controls for the test above, one per spelling an earlier count missed.
        # Each keeps the service's own password mount, which is what made them invisible.
        own = "          subpath: oaf_auth.password"
        for label, extra in (
            ("long form", "      - type: volume\n        source: oaf-secrets\n"
                          "        target: /run/all-secrets"),
            ("quoted source", '      - type: volume\n        source: "oaf-secrets"\n'
                              "        target: /run/all-secrets"),
            ("short form", "      - oaf-secrets:/run/all-secrets:ro"),
        ):
            with self.subTest(spelling=label):
                planted = self.all.replace(own, own + "\n" + extra)
                self.assertNotEqual(planted, self.all)
                # Still holds its own file, so a presence-only assertion passes it.
                self.assertEqual(password_files(services(planted)["auth"]), {"oaf_auth.password"})
                # The exact list does not. Compared against what `auth` legitimately holds --
                # its login file AND its own service token -- so the inequality is the plant's
                # doing and not the token mount's.
                self.assertNotEqual(volume_lines(services(planted)["auth"]),
                                    mount_of("oaf_auth.password") + token_mount("auth"))
                self.assertEqual(volume_lines(services(self.all)["auth"]),
                                 mount_of("oaf_auth.password") + token_mount("auth"))

    def test_the_interpolation_scan_follows_compose_s_rules(self):
        # The scan is checked in both directions before it is trusted on the real file: a scan
        # that flags legitimate input is as broken as one that misses a real hole, and it would be
        # "fixed" by loosening it until it stopped scanning. Every expectation below was measured
        # against `docker compose config` on Compose v5.6.1, not reasoned from the documentation.
        self.assertEqual(interpolation_problems(
            "${A:-1} ${B-2} ${C:+3} ${D+4} $$E $${F} ${G:-${H:-5}} ${I:-}"), [])
        self.assertEqual(interpolation_problems("${J} $K ${L:?x} ${M?x} ${N:-$O}"),
                         ["J", "K", "L", "M", "O"])

    def test_the_interpolation_scan_reports_what_compose_refuses_to_parse(self):
        # Each of these makes `docker compose config` exit 1 with `invalid interpolation format`.
        # The earlier scan matched only a PREFIX of a braced expression, so the first three
        # returned no problems at all and the assertion below them passed a file compose rejects.
        for expression in ("${}", "${1}", "${A:-x", "${A.foo}", "${${A}}"):
            with self.subTest(expression=expression):
                problems = interpolation_problems(f'command: ["echo", "{expression}"]')
                self.assertTrue(problems, f"{expression} reported no problem")
                self.assertTrue(problems[0].startswith("malformed"),
                                f"{expression} reported {problems[0]!r}, not malformed")

    def test_a_comment_is_not_interpolated_so_the_scan_ignores_one(self):
        # Measured: `$PORTX` in a comment yields no substitution and no "variable is not set"
        # warning from `docker compose config`; the same text in a value yields both. A raw-text
        # scan would fail this file for a comment compose never reads.
        self.assertEqual(interpolation_problems("    # Override $PORTX in your environment"), [])
        self.assertEqual(interpolation_problems('    command: ["echo", "$PORTX"]'), ["PORTX"])
        # A `#` inside a quoted scalar is content, not a comment, so what follows it still counts.
        # Both halves of that are asserted separately, and separately from a `#` glued to a quote:
        # this file single-quotes a JSON default containing a nested substitution, so the
        # single-quote half is load-bearing, and a mutation sweep found it unexercised.
        self.assertEqual(interpolation_problems('    command: ["echo", "#$PORTX"]'), ["PORTX"])
        self.assertEqual(interpolation_problems("    OAF_X: 'a # $PORTX'"), ["PORTX"])
        self.assertEqual(interpolation_problems('    OAF_X: "a # $PORTX"'), ["PORTX"])
        # And YAML needs whitespace before a `#` for it to open a comment at all, so an unquoted
        # `a#$PORTX` is one scalar and still substitutes.
        self.assertEqual(interpolation_problems("    OAF_X: a#$PORTX"), ["PORTX"])
        # And compose interpolates inside quotes, including a single-quoted shell string.
        self.assertEqual(interpolation_problems("""    command: ["sh", "-c", "echo '$PORTX'"]"""),
                         ["PORTX"])

    def _run_start(self, path):
        """Run RUNNER_START against `path` instead of the socket, with every privileged call faked.

        Not root here, so `setgroups` and the rest are recorded rather than made; what is real is
        the stat of a real socket (or of a directory) and the statement order of the step itself.
        """
        code = gen.RUNNER_START.replace(f"'{gen.DOCKER_SOCKET}'", repr(str(path)))
        self.assertNotEqual(code, gen.RUNNER_START, "the step stopped naming the socket path")
        calls = []
        user = unittest.mock.Mock(pw_uid=10001, pw_gid=999, pw_dir="/home/oaf")
        fake = {name: unittest.mock.DEFAULT for name in ("setgroups", "setgid", "setuid", "execvp")}
        env = {}
        with unittest.mock.patch.multiple(os, **fake) as m, \
                unittest.mock.patch("pwd.getpwnam", return_value=user) as getpwnam, \
                unittest.mock.patch.object(sys, "argv", ["-c", "oaf-runner"]), \
                unittest.mock.patch.dict(os.environ, env), \
                contextlib.redirect_stdout(io.StringIO()):
            for name in fake:
                m[name].side_effect = lambda *a, _n=name: calls.append((_n, a))
            exec(compile(code, "RUNNER_START", "exec"), {})
            home = os.environ.get("HOME")
        getpwnam.assert_called_once_with(gen.RUNNER_USER)
        return calls, home

    def test_the_runner_start_joins_the_sockets_group_then_drops_and_execs(self):
        import socket as socket_mod
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "docker.sock"
            sock = socket_mod.socket(socket_mod.AF_UNIX, socket_mod.SOCK_STREAM)
            try:
                sock.bind(str(path))
                calls, home = self._run_start(path)
                gid = path.stat().st_gid
            finally:
                sock.close()
        # The group first, then the primary group, then the uid -- after `setuid` the other two
        # would be refused -- and only then the image's command, as PID 1.
        self.assertEqual(calls, [("setgroups", ([gid],)), ("setgid", (999,)), ("setuid", (10001,)),
                                 ("execvp", ("oaf-runner", ["oaf-runner"]))])
        self.assertEqual(home, "/home/oaf")

    def test_the_runner_start_refuses_a_path_that_is_not_a_socket(self):
        # A bind of a missing host path makes an empty directory, which stats fine with root's
        # group: the step must stop there with the reason, before it changes any credential.
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(SystemExit) as stop:
                self._run_start(Path(d))
            self.assertIn("is not a socket", str(stop.exception.code))
            with self.assertRaises(SystemExit):
                self._run_start(Path(d) / "absent.sock")

    def test_the_comment_strip_is_bounded_by_what_this_file_contains(self):
        # `yaml_without_comments` is line-based and quote-aware, not a YAML parser, and four forms
        # defeat it: a block scalar's body, a backslash-escaped quote in a double-quoted scalar, a
        # quoted scalar continued across a line break, and an escape that decodes to a dollar.
        # Each breaks exactly one of the three checks below, so this fails if the generator ever
        # emits one -- a gap that is asserted instead of described.
        for label, text in (("no entry points", self.none), ("every service", self.all)):
            with self.subTest(release=label):
                lines = text.split("\n")
                self.assertEqual(
                    [n for n, line in enumerate(lines, 1)
                     if re.search(r"(?:^\s*(?:-\s*)?|:\s*)(?:&\S+\s+)?[|>][-+0-9]*\s*(?:#.*)?$",
                                  line)], [],
                    "a block scalar's body is not comment-stripped correctly")
                self.assertEqual(
                    [n for n, line in enumerate(lines, 1) if "\\" in line], [],
                    "a backslash may be an escaped quote or a dollar escape YAML resolves first")
                stripped = yaml_without_comments(text).split("\n")
                self.assertEqual(
                    [n for n, line in enumerate(stripped, 1)
                     if line.count("'") % 2 or line.count('"') % 2], [],
                    "an unbalanced quote after stripping means a scalar ran past a line end")

    def test_a_deeply_nested_default_is_reported_not_raised(self):
        # The recursive form raised RecursionError at ~1100 levels, so a pathological input made
        # the scan fail rather than answer. Depth here is well past that.
        deep = "${N:-" * 2000 + "x" + "}" * 2000
        self.assertEqual(interpolation_problems(deep), [])
        self.assertEqual(interpolation_problems("${M:-" * 2000 + "${P}" + "}" * 2000), ["P"])

    def test_every_variable_the_file_substitutes_has_a_working_default(self):
        # `docker compose up` must work on a clean clone with no .env and no file edited.
        for label, text in (("no entry points", self.none), ("every service", self.all)):
            with self.subTest(release=label):
                self.assertEqual(interpolation_problems(text), [])

    def test_the_interpolation_scan_catches_a_planted_variable_with_no_default(self):
        # A negative control for the test above: it must be capable of failing on this file.
        planted = self.all.replace("${OAF_UI_PORT:-8080}", "${OAF_UI_PORT}", 1)
        self.assertNotEqual(planted, self.all)
        self.assertEqual(interpolation_problems(planted), ["OAF_UI_PORT"])

    def test_the_login_file_rule_catches_a_service_holding_another_login(self):
        planted = self.all.replace("          subpath: oaf_auth.password",
                                   "          subpath: oaf_owner.password")
        self.assertNotEqual(planted, self.all)
        self.assertEqual(password_files(services(planted)["auth"]), {"oaf_owner.password"})

    def test_the_owner_password_reaches_the_migration_one_shots_and_nothing_else(self):
        holders = sorted(n for n, b in services(self.all).items() if "oaf_owner.password" in b)
        # `migrate-runner` joined this list deliberately: oaf-runner's migrations run as
        # `oaf_owner` too (its `oaf_runner/migrations` docstring says so). What this test is
        # really protecting is that no LONG-RUNNING service ever holds the owner's file, so that
        # claim is asserted separately rather than left implicit in the list above.
        self.assertEqual(holders, ["migrate-api", "migrate-orchestrator", "migrate-runner",
                                   "migrate-triggers"])
        for name in holders:
            with self.subTest(service=name):
                self.assertIn('    restart: "no"', services(self.all)[name])

    def test_no_password_in_the_compose_file(self):
        self.assertNotRegex(self.all, r"oaf:oaf|:-oaf\}")
        self.assertNotRegex(self.all, r"(?m)PASSWORD:")
        for line in self.all.splitlines():
            if re.search(r"postgresql://[^@\s]*:[^@\s]*@", line):
                self.assertIn("$$pw@", line)

    # ------------------------------------------------------------------------- where they listen

    def test_the_generated_file_is_in_the_canonical_form_every_extractor_assumes(self):
        """The one assertion that closes a class, rather than the next spelling in it.

        Every helper in this file reads generated YAML as text, so each is a pattern over one
        spelling of a key -- and YAML accepts others. Eight review rounds found eight of them:
        an inline flow mount list, a quoted `"volumes":`, a service named `1leak`, one named
        `.leak`, `image:` with two spaces, a second `image:` behind a trailing comment, a block
        scalar behind `!!str`, a quoted `"networks":`. Adding the ninth pattern was losing.

        So this inverts it. The generator is this file's only author -- `check_compose_drift.sh`
        proves that on every push -- so the file may be held to the narrow form the extractors
        assume, and anything outside it fails HERE instead of passing silently somewhere else.
        A future generator that needs a quoted key or a tag will fail this test, which is the
        point: it is the moment the extractors would have gone blind.

        **It is no longer the guard for the three topology rules** (OpenAgenticFramework#158).
        `scripts/check_topology.py`, driven by `scripts/check_topology.sh` in the
        `Smoke (docker compose)` job, asserts those against resolved `docker compose config`
        output, where no spelling of a key survives -- and where a volume ALIAS can be resolved to
        the volume it actually names, which that checker does for itself from the resolved
        top-level `volumes` map, because compose leaves the alias in the service's own mount. This
        test, and every text assertion above it, can reach neither. They
        stay because they are cheap and they fail fast; the guard is the resolved-output one, and a
        change that narrows one of them is not a change to the guard.
        """
        for label, text in (("no entry points", self.none), ("every service", self.all)):
            with self.subTest(release=label):
                body = text.split("\nvolumes:")[0]
                offenders = {
                    # A quoted key reads as the same key to YAML and as nothing to every pattern
                    # in this file.
                    "quoted key": [l for l in body.splitlines()
                                   if re.match(r"""^\s*["']""", l)],
                    # A tag or an anchor before a value changes what follows without changing the
                    # key, which is how `!!str |` walked past the block-scalar guard.
                    "yaml tag or anchor": [l for l in body.splitlines()
                                           if re.search(r"(?<![\w$])[&*]\w|!!?\w", _strip_c(l))],
                    # Service keys, at exactly two spaces: `.leak` and `-leak` are valid names and
                    # were invisible to the splitter, which also discards anything before the
                    # first key it does recognise.
                    "service key": [l for l in body.splitlines()
                                    if re.match(r"^  \S.*:\s*$", l)
                                    and not re.match(r"^  [a-z][a-z0-9-]*:$", l)],
                }
                for kind, lines in offenders.items():
                    self.assertEqual(lines, [], f"{kind}: outside the form the extractors assume")


    def test_the_internal_network_comment_names_its_actual_residents(self):
        # That comment is derived from the emitted text rather than written by hand, because the
        # hand-written one was wrong twice -- once naming residents the network had gained, once
        # claiming "everything but `ui`" while `secrets-init` runs `network_mode: none`. Checked
        # from the other direction here: against the services' own `networks:` lines.
        #
        # **A third way it was wrong, found on OpenAgenticFramework#157:** the sentence said "No
        # route out and no published port" of a list whose members include `api`, which has a route
        # out through `edge` and publishes 8000. The derivation was right and the subject was
        # wrong, so the claim is now about the network -- which is what `internal: true` is a
        # property of -- and the services that do reach outward are named from the text as well.
        for label, text in (("no entry points", self.none), ("every service", self.all)):
            with self.subTest(release=label):
                named = re.search(
                    r"^  # only by being on `edge` too\. Here: (.+)\.$", text, re.M)
                self.assertIsNotNone(named, "the internal network's comment is missing")
                attached = [n for n, b in services(text).items() if "internal" in _networks(b)]
                self.assertEqual(named.group(1).split(", "), attached)
                outward_named = re.search(
                    r"^  # On both, and so reaching outward: (.+)\.$", text, re.M)
                self.assertIsNotNone(outward_named, "the outward-reaching list is missing")
                outward = [n for n, b in services(text).items()
                           if {"internal", "edge"} <= set(_networks(b))]
                self.assertEqual(outward_named.group(1).split(", "), outward)
                # `api` is named rather than left to the derivation, which pins a member the list
                # must contain. The empty case is already refused by the `(.+)` above, so what this
                # adds is that the **right** service is in it rather than merely some service.
                self.assertIn("api", outward)

                # Both the derivation and the assertion above read two forms: the flow line
                # `networks: [a, b]`, and the block form only `runner` and `broker` use, for their
                # fixed addresses.
                # Any other spelling would attach a service neither reads, so the forms are
                # asserted rather than assumed.
                block = [n for n, b in services(text).items()
                         if re.search(r"^    networks:$", b, re.M)]
                self.assertEqual(block, ["runner", "broker"] if "runner" in services(text) else [])
                self.assertEqual(
                    [line for line in text.splitlines()
                     if re.match(r"^    networks:", line)
                     and not re.match(r"^    networks:( \[[a-z, ]+\])?$", line)], [])
                # The two that are deliberately not on it, asserted by name.
                self.assertNotIn("secrets-init", attached)  # network_mode: none
                self.assertNotIn("ui", attached)            # edge only

    def test_the_resident_derivations_read_whole_network_names(self):
        # A network whose name merely begins with `edge` must not count as `edge`. Both derivations
        # tested the line with `in`, so `[internal, edge-private]` read as reaching outward --
        # raised by a review round. Planted here because the generator emits no such network, so
        # nothing else would ever exercise it.
        self.assertEqual(gen._networks_of("    networks: [internal, edge-private]"),
                         ["internal", "edge-private"])
        planted = ["  svc:", "    networks: [internal, edge-private]"]
        self.assertEqual(gen._internal_residents(planted), "svc")
        self.assertEqual(gen._outward_residents(planted), "")
        self.assertEqual(gen._outward_residents(["  svc:", "    networks: [internal, edge]"]),
                         "svc")
        # And the test module's own parser agrees, since it is deliberately a second reading.
        self.assertEqual(_networks("    networks: [internal, edge-private]\n"),
                         ["internal", "edge-private"])

    def test_each_service_is_on_only_the_networks_its_job_needs(self):
        # `internal: true` means no route out, which is right for every entry point here: they make
        # internal calls and fetch nothing.
        #
        # **`runner` is the exception, and it is now a ruling rather than an open question**
        # (OpenAgenticFramework#157, 2026-11-02): `[internal, edge]`. Its job is `proxy_fetch` of
        # tenant-supplied and builder-allowed addresses, so it needs a route out, and what
        # restricts those reaches is the allowlist it enforces in its own code -- `oaf_runner`'s
        # own table, policy and two operations -- never reachability at the network layer. The
        # predecessor of this test asserted `[internal]` for `runner` and so **refused the ruled
        # option**; its own comment said that was not an endorsement, which is a test pinning a
        # decision nobody had taken.
        #
        # Network membership only, which is the split the issue's done-when asks for. That
        # `runner` still publishes no port is a different claim, asserted over this same
        # every-service release by `test_only_api_and_ui_publish_ports_with_every_service_present`
        # with its negative control in `test_the_port_rule_catches_a_published_port_on_a_new_service`
        # -- so it is cited here rather than restated, because two copies of one claim drift.
        s = services(self.all)
        for name in SERVICE_OF.values():
            with self.subTest(service=name):
                self.assertIn("    networks: [internal]", s[name])
                self.assertNotIn("edge", s[name])
        with self.subTest(service="runner"):
            # Both networks, and on `internal` at the fixed address every listener binds to
            # (ruling RA3), which the runner is also told; RA2's ranges are what it refuses.
            self.assertEqual(_networks(s["runner"]), ["internal", "edge"])
            self.assertIn(f"        ipv4_address: {gen.RUNNER_ADDRESS}", s["runner"])
            self.assertIn(f"      OAF_BIND_ADDRESS: {gen.RUNNER_ADDRESS}", s["runner"])
            self.assertIn(f"      OAF_EGRESS_PLATFORM_NETWORKS: '{gen.PLATFORM_NETWORKS}'",
                          s["runner"])
            self.assertEqual(gen.RUNNER_ADDRESS, "${OAF_RUNNER_ADDRESS:-172.28.0.10}")
            self.assertEqual(gen.PLATFORM_NETWORKS, '["172.28.0.0/16","172.30.0.0/16"]')

    def test_the_networks_sit_at_the_fixed_subnets_with_ipv6_off(self):
        # Ruling RA2: oaf-runner refuses to start unless every connected subnet of its interfaces
        # lies inside its platform networks, so the subnets cannot be left to Docker's pool.
        for label, text in (("no entry points", self.none), ("every service", self.all)):
            with self.subTest(release=label):
                nets = text[text.index("\nnetworks:\n"):text.index("\nvolumes:\n")]
                self.assertIn("  internal:\n    internal: true\n    enable_ipv6: false\n"
                              "    ipam:\n      config:\n"
                              "        - subnet: ${OAF_INTERNAL_SUBNET:-172.28.0.0/24}\n", nets)
                self.assertIn("  edge:\n    enable_ipv6: false\n    ipam:\n      config:\n"
                              "        - subnet: ${OAF_EDGE_SUBNET:-172.28.1.0/24}\n", nets)

    def test_no_dynamic_address_can_take_the_runners_or_the_brokers(self):
        # oaf-orchestrator#68: with no `ip_range`, a whole-platform restart let Docker give .10 or
        # .11 to a service that started first, and the runner or the broker then failed to start
        # with "Address already in use". Every fixed address must lie inside the `internal` subnet
        # and outside the range Docker hands out, read from the rendered compose with the defaults
        # applied.
        import ipaddress

        def default(value: str) -> str:
            return re.sub(r"\$\{[A-Z0-9_]+:-([^}]*)\}", r"\1", value.strip())

        for label, text in (("no entry points", self.none), ("every service", self.all)):
            with self.subTest(release=label):
                nets = text[text.index("\nnetworks:\n"):text.index("\nvolumes:\n")]
                internal = nets[nets.index("\n  internal:\n"):nets.index("\n  edge:\n")]
                subnet = ipaddress.ip_network(default(re.search(r"- subnet: (.+)", internal)[1]))
                found = re.search(r"\n          ip_range: (.+)", internal)
                self.assertIsNotNone(found, "Docker may hand out every address on internal")
                dynamic = ipaddress.ip_network(default(found[1]))
                self.assertTrue(dynamic.subnet_of(subnet))
                fixed = {name: default(m[1]) for name, block in services(text).items()
                         for m in re.finditer(r"ipv4_address: (.+)", block)}
                if label == "every service":
                    self.assertEqual(sorted(fixed), ["broker", "runner"])
                for name, address in fixed.items():
                    self.assertIn(ipaddress.ip_address(address), subnet, name)
                    self.assertNotIn(ipaddress.ip_address(address), dynamic, name)

    def test_the_per_project_subnets_keep_the_fixed_addresses_out_of_the_dynamic_range(self):
        # scripts/lib/subnets.sh moves every value together for a parallel install; a range it
        # forgot would be the default's, outside the moved subnet, and `up` would be refused.
        import ipaddress
        import tempfile
        with tempfile.TemporaryDirectory() as bin_dir:
            fake = Path(bin_dir) / "docker"
            fake.write_text("#!/bin/sh\nexit 0\n")
            fake.chmod(0o755)
            done = subprocess.run(
                ["bash", "-c", '. scripts/lib/subnets.sh && pick_subnets && printf "%s %s %s %s" '
                 '"$OAF_INTERNAL_SUBNET" "$OAF_INTERNAL_IP_RANGE" "$OAF_RUNNER_ADDRESS" "$OAF_BROKER_ADDRESS"'],
                cwd=ROOT, capture_output=True, text=True, timeout=60,
                env={**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}"})
        self.assertEqual(done.returncode, 0, done.stderr)
        subnet, dynamic, runner, broker = done.stdout.split()
        self.assertTrue(ipaddress.ip_network(dynamic).subnet_of(ipaddress.ip_network(subnet)))
        for address in (runner, broker):
            self.assertIn(ipaddress.ip_address(address), ipaddress.ip_network(subnet))
            self.assertNotIn(ipaddress.ip_address(address), ipaddress.ip_network(dynamic))

    def test_auth_and_api_read_the_same_origins(self):
        # oaf-auth checks the browser's Origin on every cookie-setting call against
        # OAF_ALLOWED_ORIGINS. Left unset it falls back to http://localhost:8080 and refuses a UI on
        # any other port with 403 auth.origin_refused, which the first-run E2E hit at sign-in.
        s = services(self.all)
        for name in ("api", "auth"):
            with self.subTest(service=name):
                self.assertIn(f"      OAF_ALLOWED_ORIGINS: {gen.ALLOWED_ORIGINS}", s[name])
                self.assertIn(f"      OAF_API_PUBLIC_ORIGIN: {gen.API_PUBLIC_ORIGIN}", s[name])
        self.assertEqual(gen.ALLOWED_ORIGINS,
                         """'${OAF_ALLOWED_ORIGINS:-["http://localhost:${OAF_UI_PORT:-8080}"]}'""")

    def test_a_forward_is_written_only_when_its_service_exists(self):
        self.assertIn("OAF_AUTH_URL", services(self.all)["api"])
        self.assertIn("OAF_RUNNER_URL", services(self.all)["api"])
        self.assertNotIn("OAF_AUTH_URL", self.none)
        self.assertNotIn("OAF_RUNNER_URL", self.none)

    def test_each_forward_names_a_service_the_file_defines(self):
        for host in re.findall(r"(?m)^      OAF_\w+_URL: http://([a-z-]+):", self.all):
            self.assertIn(host, services(self.all))

    def test_a_release_with_a_runner_and_no_auth_forwards_to_the_runner_only(self):
        # The runner's smallest release: the writer and the listener it needs, and no `auth`.
        text = gen.render(manifest(PINNED))
        self.assertIn("OAF_RUNNER_URL", text)
        self.assertNotIn("OAF_AUTH_URL", text)
        self.assertIn("runner", services(text))

    def test_each_new_service_waits_for_the_migrations(self):
        s = services(self.all)
        for name in (*SERVICE_OF.values(), "runner"):
            with self.subTest(service=name):
                self.assertIn("      migrate-api:\n        condition: service_completed_successfully",
                              s[name])

    def test_render_is_deterministic(self):
        self.assertEqual(self.all, gen.render(manifest(EVERYTHING)))


def top_level_volumes(text: str) -> list[str]:
    """The compose file's top-level volume keys, in order."""
    block = text.split("\nvolumes:\n")[1].split("\nconfigs:\n")[0]
    return [line.strip().rstrip(":") for line in block.splitlines() if line.startswith("  ")]


class RunMigrateApi(unittest.TestCase):
    """`migrate-api` migrates every chain the api image ships (OpenAgenticFramework#192, #202).

    GUARANTEE: migrate-api upgrades every chain `shipped_modules()` names, in that order (the
    image's `MIGRATION_ORDER`, filtered), each from its `MIGRATION_PACKAGES` package, only after
    `static_findings()` is empty, and refuses an empty list. Before #200 it upgraded `oaf` alone,
    so `m01_identity` was never created and the api went unhealthy at startup.

    The generated entrypoint is RUN, not read: `sh` executes the rendered command with a fake
    `oaf_api` package on the path and a fake `oaf-migrate` that records each call. Reverting
    #200's change to the single `exec oaf-migrate upgrade --module oaf` makes these fail.
    """

    CHAINS = ("oaf", "m01_identity", "m13_audit")

    def run_entrypoint(self, shipped=CHAINS, findings=(), migrate_fails=False, release=None,
                       fails=None):
        text = gen.render(release if release is not None else manifest())
        block = text.split("\n  migrate-api:\n")[1].split("\n\n")[0]
        line = next(x for x in block.splitlines() if x.startswith("    entrypoint: "))
        argv = json.loads(line.split("entrypoint: ", 1)[1])  # _q's escapes are JSON's
        self.assertEqual(argv[:2], ["sh", "-c"])
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (tmp / "secrets").mkdir()
        (tmp / "secrets" / "oaf_owner.password").write_text("s3cret\n")
        # Compose turns `$$` into `$`; the only other change is where the secrets live.
        script = argv[2].replace("$$", "$").replace(gen.SECRETS + "/", f"{tmp}/secrets/")
        pkg = tmp / "lib" / "oaf_api" / "db"
        (pkg / "guard").mkdir(parents=True)
        (pkg / "migrations").mkdir()
        for d in (pkg.parent, pkg, pkg / "guard"):
            (d / "__init__.py").write_text("")
        (pkg / "guard" / "coverage.py").write_text(
            f"def shipped_modules():\n    return {list(shipped)!r}\n"
            f"def static_findings():\n    return {list(findings)!r}\n")
        (pkg / "migrations" / "__init__.py").write_text(
            "MIGRATION_PACKAGES = {k: 'oaf_api.db.migrations.' + k for k in "
            f"{list(self.CHAINS)!r}}}\n")
        bin_ = tmp / "bin"
        bin_.mkdir()
        log = tmp / "calls"
        (bin_ / "python").write_text(f'#!/bin/sh\nexec "{sys.executable}" "$@"\n')
        (bin_ / "oaf-migrate").write_text(
            f'#!/bin/sh\n[ -n "$OAF_DATABASE_URL" ] || exit 9\n'
            f'{migrate_fails and "exit 4" or ""}\necho "$*" >> "{log}"\n')
        # The platform install records what it was given: its argv, whether the URL (which holds
        # the password) is still set, and the login it would build from the settings.
        (bin_ / "oaf-platform-install").write_text(
            '#!/bin/sh\n'
            f'echo "platform-install [$*] url=${{OAF_DATABASE_URL:+set}} '
            '$OAF_DATABASE_HOST:$OAF_DATABASE_PORT/$OAF_DATABASE_NAME '
            f'$OAF_DATABASE_USER $OAF_DATABASE_PASSWORD_FILE pw=${{pw:-}}" >> "{log}"\n'
            f'{fails == "oaf-platform-install" and "exit 3" or ""}\n')
        # The release generation's two steps (#34) record their name and the login they were
        # given, and fail when asked to.
        for step in gen.GENERATION_STEPS[1:]:
            (bin_ / step).write_text(
                '#!/bin/sh\n'
                f'echo "{step} [$*] url=${{OAF_DATABASE_URL:+set}} $OAF_DATABASE_USER '
                f'$OAF_DATABASE_PASSWORD_FILE" >> "{log}"\n'
                f'{fails == step and "exit 5" or ""}\n')
        for f in bin_.iterdir():
            f.chmod(0o755)
        env = {"PATH": f"{bin_}:/usr/bin:/bin", "PYTHONPATH": str(tmp / "lib")}
        done = subprocess.run(["sh", "-c", script], env=env, capture_output=True, text=True)
        lines = log.read_text().splitlines() if log.exists() else []
        self.lines = lines
        self.secrets = f"{tmp}/secrets/"
        calls = [x for x in lines if not x.startswith("platform-install ")
                 and not x.startswith(gen.GENERATION_STEPS[1:])]
        return done, calls

    def steps(self):
        """The steps after the chains that ran, by name, in order."""
        names = {"platform-install": "oaf-platform-install"}
        return [names.get(x.split()[0], x.split()[0]) for x in self.lines
                if not x.startswith("upgrade ")]

    # The release generation (OpenAgenticFramework#34; M17, rulings U6-12): with an engine
    # descriptor the platform install is followed by `oaf-release-record` and then
    # `oaf-frozen-generation-backfill`, each of which must succeed before the next, and the last
    # before migrate-api completes (which every service waits on).

    def test_with_a_descriptor_the_three_steps_run_in_order_after_the_chains(self):
        done, calls = self.run_entrypoint(release=manifest(EVERYTHING))
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(len(calls), len(self.CHAINS))
        self.assertEqual(self.lines[:len(self.CHAINS)], calls)
        self.assertEqual(self.steps(), list(gen.GENERATION_STEPS))
        self.assertEqual(gen.GENERATION_STEPS, ("oaf-platform-install", "oaf-release-record",
                                                "oaf-frozen-generation-backfill"))
        for want in ("installing the platform packages", "recording the release generation",
                     "backfilling the frozen versions"):
            self.assertIn(f"migrate-api: {want}", done.stdout)

    def test_the_generation_steps_log_in_as_the_owner_from_its_password_file(self):
        done, _ = self.run_entrypoint(release=manifest(EVERYTHING))
        self.assertEqual(done.returncode, 0, done.stderr)
        for line in self.lines[-2:]:
            self.assertTrue(line.endswith(
                f"[] url= oaf_owner {self.secrets}oaf_owner.password"), line)
        self.assertNotIn("s3cret", "\n".join(self.lines))

    def test_a_failed_step_stops_migrate_api_before_the_next(self):
        for i, step in enumerate(gen.GENERATION_STEPS):
            with self.subTest(fails=step):
                done, _ = self.run_entrypoint(release=manifest(EVERYTHING), fails=step)
                self.assertNotEqual(done.returncode, 0)
                self.assertEqual(self.steps(), list(gen.GENERATION_STEPS[:i + 1]))

    def test_a_failed_migration_never_reaches_the_generation_steps(self):
        done, _ = self.run_entrypoint(release=manifest(EVERYTHING), migrate_fails=True)
        self.assertNotEqual(done.returncode, 0)
        self.assertEqual(self.lines, [])

    def test_without_a_descriptor_the_platform_install_stays_last(self):
        # The record refuses to run without the descriptor file, so a release with no engine pin
        # gets neither generation step rather than a migrate-api that always fails.
        done, _ = self.run_entrypoint()
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(self.steps(), ["oaf-platform-install"])

    def test_the_shipped_release_runs_every_step(self):
        # The release this repository ships pins engines, so a dropped step shows here too.
        shipped = gen.load(str(ROOT / "release.yaml"))
        done, _ = self.run_entrypoint(release=shipped)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(self.steps(), list(gen.GENERATION_STEPS))

    def test_migrates_every_shipped_chain_in_image_order(self):
        done, calls = self.run_entrypoint()
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(calls, [f"upgrade --module {k} --migrations oaf_api.db.migrations.{k}"
                                 for k in self.CHAINS])

    def test_order_is_the_images_not_this_files(self):
        shipped = ("m13_audit", "oaf", "m01_identity")
        done, calls = self.run_entrypoint(shipped=shipped)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual([c.split()[2] for c in calls], list(shipped))

    def test_a_static_finding_stops_it_before_any_chain(self):
        done, calls = self.run_entrypoint(findings=("m02_x on disk, not in MIGRATION_ORDER",))
        self.assertNotEqual(done.returncode, 0)
        self.assertEqual(calls, [])

    def test_an_empty_chain_list_is_refused(self):
        done, calls = self.run_entrypoint(shipped=())
        self.assertNotEqual(done.returncode, 0)
        self.assertEqual(calls, [])

    def test_the_owner_password_is_not_in_oaf_migrates_argv(self):
        done, calls = self.run_entrypoint()
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertTrue(calls)
        self.assertFalse([c for c in calls if "s3cret" in c])

    def test_the_platform_install_runs_last_as_the_owner_from_its_password_file(self):
        # OpenAgenticFramework#403: after every chain, once, with no argument; the URL that holds
        # the password is gone (oaf-api's Settings refuses a password in it outside OAF_ENV=dev)
        # and the login is host, port, name, `oaf_owner` and the owner's password FILE.
        done, _ = self.run_entrypoint()
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(len(self.lines), len(self.CHAINS) + 1, self.lines)
        self.assertEqual(self.lines[-1],
                         f"platform-install [] url= postgres:5432/oaf oaf_owner "
                         f"{self.secrets}oaf_owner.password pw=")
        self.assertNotIn("s3cret", "\n".join(self.lines))
        self.assertIn("migrate-api: installing the platform packages", done.stdout)

    def test_a_failed_migration_never_reaches_the_platform_install(self):
        done, calls = self.run_entrypoint(migrate_fails=True)
        self.assertNotEqual(done.returncode, 0)
        self.assertEqual(self.lines, [])

    def test_no_platform_install_when_the_chain_list_is_refused(self):
        for kwargs in ({"shipped": ()}, {"findings": ("m02_x on disk, not in MIGRATION_ORDER",)}):
            with self.subTest(**{k: str(v) for k, v in kwargs.items()}):
                done, _ = self.run_entrypoint(**kwargs)
                self.assertNotEqual(done.returncode, 0)
                self.assertEqual(self.lines, [])


class RenderMigrateApiGeneration(unittest.TestCase):
    """What `oaf-release-record` needs in `migrate-api` (OpenAgenticFramework#34): the descriptor
    path in its environment and the descriptor file at that path, the same way the orchestrator has
    them, and the services still waiting on migrate-api completing successfully."""

    def setUp(self):
        self.all = gen.render(manifest(EVERYTHING))
        self.s = services(self.all)
        self.block = self.s["migrate-api"]

    def test_the_descriptor_env_and_file_are_the_orchestrators(self):
        env = f"      OAF_ENGINES_DESCRIPTOR: {gen.DESCRIPTOR_PATH}\n"
        mount = (f"      - source: {gen.DESCRIPTOR_CONFIG}\n"
                 f"        target: {gen.DESCRIPTOR_PATH}\n")
        for name in ("migrate-api", "orchestrator"):
            with self.subTest(service=name):
                self.assertIn(env, self.s[name])
                self.assertIn(mount, self.s[name])

    def test_the_entrypoint_names_each_step_once_in_order(self):
        at = [self.block.index(step + ";") if step != gen.GENERATION_STEPS[-1]
              else self.block.index("exec " + step) for step in gen.GENERATION_STEPS]
        self.assertEqual(at, sorted(at))
        for step in gen.GENERATION_STEPS:
            self.assertEqual(self.block.count(step), 1, step)

    def test_no_descriptor_no_generation_steps_and_no_descriptor_mount(self):
        bare = services(gen.render(manifest()))["migrate-api"]
        self.assertIn("exec oaf-platform-install", bare)
        for absent in gen.GENERATION_STEPS[1:] + ("OAF_ENGINES_DESCRIPTOR", "engines-descriptor"):
            self.assertNotIn(absent, bare)

    def test_every_service_still_waits_on_migrate_api_completing(self):
        waits = {n for n, b in self.s.items()
                 if "      migrate-api:\n        condition: service_completed_successfully" in b}
        self.assertTrue({"api", "orchestrator", "orchestrator-worker", "runner"} <= waits, waits)


class RenderMigrateRunner(unittest.TestCase):
    """`migrate-runner`: the module another repository migrates (OpenAgenticFramework#156).

    `m10_runner`'s chain ships in oaf-runner and runs after this chain -- ADR 0010, and oaf-api's
    guard manifest lists the module in `EXTERNAL_MODULES`. So it is a second migration one-shot,
    on the same owner login, gated on the same pin as the `runner` service it precedes.
    """

    def setUp(self):
        self.none = gen.render(manifest())                   # no runner pinned
        self.pinned = gen.render(manifest(PINNED))           # a runner, and what it needs
        self.all = gen.render(manifest(EVERYTHING))          # a runner and every entry point

    def test_it_appears_exactly_when_a_runner_is_pinned(self):
        # The pair appear and vanish together: there is no release in which one is emitted and
        # not the other, because a chain with no image to migrate and an image with no chain are
        # both halves of a broken install rather than a smaller one.
        for label, text, want in (("no runner", self.none, False),
                                  ("a runner", self.pinned, True),
                                  ("a runner and the entry points", self.all, True)):
            with self.subTest(release=label):
                s = services(text)
                self.assertEqual("migrate-runner" in s, want)
                self.assertEqual("runner" in s, want)

    def test_the_gate_is_the_runner_pin_and_not_the_entry_points(self):
        # A release that runs every api entry point but pins no runner gets neither, so the gate
        # is the pin. Asserted because the two gates sit beside each other in `render`.
        text = gen.render(manifest(WITHOUT_ORCHESTRATOR_OR_ENGINE.replace(RUNNER, "")))
        self.assertNotIn("migrate-runner", services(text))
        self.assertIn("first-boot", services(text))

    def test_the_runner_waits_on_it_in_the_rendered_dependency(self):
        # On the DEPENDENCY, not on file order: what makes the ordering correct is `depends_on`,
        # and a service can be written anywhere in the file. The tables this image reads are
        # created by this one-shot, so starting in parallel is a broken install, not a slow one.
        runner = services(self.all)["runner"]
        self.assertIn("      migrate-runner:\n        condition: service_completed_successfully",
                      runner)
        # And it still waits on the api's chain, which it did before: one dependency was added,
        # not substituted.
        self.assertIn("      migrate-api:\n        condition: service_completed_successfully",
                      runner)
        # One `depends_on:` key, not two -- compose reads a duplicate key as one and silently
        # keeps whichever it saw last, so a second block would drop half of this.
        self.assertEqual(runner.count("    depends_on:"), 1)

    def test_the_dependency_assertion_catches_its_removal(self):
        # A negative control for the test above. Deleting the dependency leaves the service, its
        # image, its login and its mounts untouched, so nothing else in this file can see it.
        # Inside the runner's own block: `migrate-orchestrator` waits on the same one-shot and is
        # emitted first, so a file-wide first replacement would plant in the wrong service.
        runner = services(self.all)["runner"]
        planted = self.all.replace(runner, runner.replace(
            "      migrate-runner:\n        condition: service_completed_successfully\n", "", 1))
        self.assertNotEqual(planted, self.all)
        self.assertNotIn("      migrate-runner:\n        condition: service_completed_successfully",
                         services(planted)["runner"])

    def test_it_waits_on_the_api_chain_and_on_no_token_writer(self):
        # It is not a token reader: it connects as the owner and reads no service token, so
        # waiting on `first-boot` would be a dependency that says something untrue.
        #
        # Asserted on the `depends_on` SECTION, not the whole service block: `services()` splits
        # on service headers, so the comment introducing the NEXT service lands in this one's
        # text. A whole-block `assertNotIn("first-boot")` therefore failed on `first-boot`'s own
        # comment while the dependency was already correct -- the test was wrong, not the code.
        block = services(self.all)["migrate-runner"]
        deps = block.split("    depends_on:\n")[1].split("    entrypoint:")[0]
        self.assertIn("      migrate-api:\n        condition: service_completed_successfully", deps)
        self.assertNotIn("first-boot", deps)
        self.assertNotIn("SERVICE_TOKEN", block.split("  # One-shot")[0])

    def test_it_runs_the_runner_image(self):
        # Not the api image: these migration scripts ship in oaf-runner and in no other image, so
        # the api image could not run this command at all.
        images = manifest(EVERYTHING)["pieces"]
        block = services(self.all)["migrate-runner"]
        self.assertIn(f"    image: {images['runner']['image']}", block)
        self.assertNotIn(images["api"]["image"], block)

    def test_the_command_is_the_chain_oaf_runner_ships_with_the_guard_flag(self):
        # The command oaf-runner's own `oaf_runner/migrations` docstring names. `--no-guard` is
        # required rather than chosen: `oaf-migrate` comes from oaf-kernel, which this image has,
        # while the `guard` hook is an oaf-api entry point and oaf-runner depends on oaf-kernel
        # and not on oaf-api -- so without the flag oaf-kernel's migrate refuses the run outright.
        # Asserted because dropping the flag leaves a service that looks entirely correct and
        # fails only when an install runs it.
        block = services(self.all)["migrate-runner"]
        self.assertIn("--module m10_runner", block)
        self.assertIn("--migrations oaf_runner.migrations", block)
        self.assertIn("--no-guard", block)
        # The owner URL is built inside the one-shot from the password file, never written here.
        self.assertEqual(login(block), None)
        self.assertIn("$$pw@", block)
        self.assertIn("subpath: oaf_owner.password", block)

    def test_it_is_a_one_shot_on_the_internal_network_and_publishes_nothing(self):
        block = services(self.all)["migrate-runner"]
        self.assertIn('    restart: "no"', block)
        self.assertIn("    networks: [internal]", block)
        self.assertNotIn("\n    ports:", block)
        self.assertNotIn(SOCKET, block)          # the engine socket is the runner's alone
        self.assertEqual(publishing(self.all), ["api", "ui"])

    def test_a_pinned_runner_leaves_the_unrelated_services_byte_identical(self):
        # Additive, asserted against the same release with the runner removed -- it has to keep
        # `firstboot internal`, because a runner is refused without them. Excluded services each
        # differ for a reason named and then asserted below, so an exclusion cannot become a place
        # for a real change to hide: `api` gains `OAF_RUNNER_URL`; `secrets-init` and `first-boot`
        # gain the runner's token directory, which they hold whole like every other; and
        # `migrate-api` and `api-internal` differ only in the comment `services()` attaches from
        # the service written after them.
        before = services(gen.render(manifest(PINNED.replace(RUNNER, ""))))
        after = services(self.pinned)
        for name in ("postgres", "bootstrap", "ui"):
            with self.subTest(service=name):
                self.assertEqual(before[name], after[name])
        self.assertIn("OAF_RUNNER_URL", after["api"])
        self.assertNotIn("OAF_RUNNER_URL", before["api"])
        # The release list names every piece, so it gains the runner: compared apart from the rest.
        def pieces_line(block: str) -> str:
            return next(x for x in block.split("\n") if x.startswith("      OAF_RELEASE_PIECES: ")) + "\n"
        self.assertIn('"name":"runner"', pieces_line(after["api"]))
        self.assertNotIn('"name":"runner"', pieces_line(before["api"]))
        self.assertEqual(before["api"].replace(pieces_line(before["api"]), "", 1),
                         after["api"].replace(pieces_line(after["api"]), "", 1)
                         .replace("      OAF_RUNNER_URL: http://${OAF_RUNNER_ADDRESS:-172.28.0.10}:8002\n", "", 1)
                         .replace("      OAF_RUNNER_INTERNAL_URL: http://${OAF_RUNNER_ADDRESS:-172.28.0.10}:9000\n", "", 1))
        runner_dir = "      - oaf-token-runner:/run/oaf/tokens/runner\n"
        chown = "; chown 10001 /run/oaf/tokens/runner; chmod 0700 /run/oaf/tokens/runner"
        self.assertEqual(before["first-boot"], after["first-boot"].replace(runner_dir, "", 1))
        self.assertEqual(before["secrets-init"],
                         after["secrets-init"].replace(runner_dir, "", 1).replace(chown, "", 1))
        self.assertEqual(before["migrate-api"].split("\n  # One-shot")[0],
                         after["migrate-api"].split("\n  # One-shot")[0])
        self.assertEqual(before["api-internal"].rstrip("\n"),
                         after["api-internal"].split("\n  # Its own service token")[0].rstrip("\n"))


class RenderServiceTokens(unittest.TestCase):
    """The service tokens of ADR 0020 point 3, and the writer they appear and vanish with.

    The install DECLARES one secret per token and writes none: oaf-api#133's `first-boot` generates
    each token and registers its hash, which is one owner for a secret's whole lifecycle. The
    install's part is the volumes, the modes, which service reads which path, and the ordering that
    makes a reader start after the writer.
    """

    def setUp(self):
        self.none = gen.render(manifest())
        self.all = gen.render(manifest(EVERYTHING))

    # ------------------------------------------------------- the gate: together, or not at all

    def test_no_token_and_no_writer_without_the_entry_point(self):
        # Two releases, and the second is the sharp one: it runs every entry point that is allowed
        # without the writer, so the absence below is the gate working and not just an empty
        # release. `auth`, `worker` and a pinned runner cannot appear here -- a release with any of
        # them and no writer is refused, which the tests below hold.
        others = WITHOUT_ORCHESTRATOR_OR_ENGINE.replace(
            "auth firstboot internal worker sweeper files", "internal sweeper").replace(RUNNER, "")
        self.assertNotEqual(others, EVERYTHING)
        for label, text in (("no entry points", self.none),
                            ("every entry point the writer is not required for",
                             gen.render(manifest(others)))):
            with self.subTest(release=label):
                body = yaml_without_comments(text)
                self.assertNotIn("first-boot", body, "the writer, in a release that cannot run it")
                self.assertNotIn("oaf-token", body, "a token volume with no writer")
                self.assertNotIn("SERVICE_TOKEN", body, "a token setting with no writer")
                self.assertEqual(
                    top_level_volumes(text),
                    ["pgdata", "pg-admin", "oaf-secrets", gen.MASTER_KEY_VOLUME, gen.FILES_VOLUME],
                )

    def test_an_internal_caller_refuses_a_release_missing_what_it_needs(self):
        # The other half of "together or not at all", in the manifest rather than in the render,
        # and it covers BOTH things a caller needs: the writer that gives it a token and the
        # listener that answers the call. Nothing distinguishes an image whose `auth` needs neither
        # from one whose `auth` cannot work without them, and only the second exists: R23 gives
        # `oaf-auth` no grant on any M3 function, so the internal call is the only route by which
        # sign-in works at all. A release naming `auth firstboot` and no `internal` was accepted
        # before this, and emitted a caller whose every call reached no listener.
        for field in ("auth", "worker", "auth worker", "auth internal worker sweeper",
                      "auth firstboot", "worker firstboot", "auth internal", "worker internal"):
            with self.subTest(entry_points=field):
                bad = WITHOUT_ORCHESTRATOR.replace("auth firstboot internal worker sweeper files", field)
                with self.assertRaisesRegex(gen.ManifestError, "internal calls"):
                    manifest(bad)
                # And it is refused where it is READ as well as at load: `check_dependents.py`
                # parses without `check_pieces`, so a caller can reach `render` around it.
                with self.assertRaisesRegex(gen.ManifestError, "internal calls"):
                    gen.render(gen.parse_manifest(bad))

    def test_a_runner_without_the_writer_and_the_listener_is_refused(self):
        # oaf-runner v0.1.0 refuses to start without `OAF_SERVICE_TOKEN_FILE`: its allowlist writes
        # audit through M13's `record_installation_audit` on the internal listener. So a pinned
        # runner needs both, like `auth` and `worker`, and a release missing either is refused
        # rather than emitted with a runner that restart-loops. The message names the runner and
        # exactly what it lacks; the last case is the smallest accepted release, so the refusal is
        # the gate and not the runner piece itself.
        for field, lacks in (("", "`firstboot` and `internal`"),
                             ("sweeper", "`firstboot` and `internal`"),
                             ("firstboot", "`internal`"),
                             ("internal sweeper", "`firstboot`")):
            with self.subTest(entry_points=field):
                text = GOOD + RUNNER if not field else GOOD.replace(
                    "    kernel: 0.2.0  # trailing comment\n",
                    f"    kernel: 0.2.0  # trailing comment\n    entry_points: {field}\n") + RUNNER
                want = re.escape(f"runner makes internal calls and cannot work without {lacks}:")
                with self.assertRaisesRegex(gen.ManifestError, want):
                    manifest(text)
                with self.assertRaisesRegex(gen.ManifestError, want):
                    gen.render(gen.parse_manifest(text))
        self.assertIn("runner", services(gen.render(manifest(PINNED))))

    def test_a_release_without_the_writer_is_fine_when_nothing_needs_one(self):
        # `api` is emitted by every release and is not in that list, deliberately: its token has one
        # use site, the operator routes forwarded to `oaf-runner`, which answer 503 without one. So
        # this release -- the two entry points that need no token, and no runner, which does -- is
        # accepted and tokenless.
        text = gen.render(manifest(
            WITHOUT_ORCHESTRATOR_OR_ENGINE
            .replace("auth firstboot internal worker sweeper files", "internal sweeper")
            .replace(RUNNER, "")))
        self.assertEqual(sorted(gen.INTERNAL_CALLER_NEEDS), ["auth", "worker"])
        for needs in gen.INTERNAL_CALLER_NEEDS.values():
            self.assertEqual(needs, ("firstboot", "internal"))
        self.assertNotIn("runner", services(text))
        body = yaml_without_comments(text)
        self.assertNotIn("oaf-token", body, "a token volume in a release with no writer")
        self.assertNotIn("SERVICE_TOKEN", body, "a token setting in a release with no writer")

    def test_the_writer_and_the_tokens_appear_together(self):
        # And with the writer alone, which is the other half of the gate: `api` is emitted by every
        # release, so its token is the one that would otherwise be declared with nothing behind it.
        # No runner here: a runner with the writer and no listener is refused.
        only = WITHOUT_ORCHESTRATOR_OR_ENGINE.replace(
            "auth firstboot internal worker sweeper files", "firstboot").replace(RUNNER, "")
        text = gen.render(manifest(only))
        self.assertIn("  first-boot:", text)
        # `api` is the only token holder this release emits.
        self.assertEqual(
            top_level_volumes(text),
            ["pgdata", "pg-admin", "oaf-secrets", gen.MASTER_KEY_VOLUME, gen.FILES_VOLUME, "oaf-token-api"],
        )
        self.assertNotIn("oaf-token-runner", text)
        self.assertEqual(volume_lines(services(text)["api"]),
                         mount_of("oaf_app.password") + vault_mounts() + [FILES_MOUNT]
                         + token_mount("api"))
        # And the runner's smallest release adds exactly its own token, mounted the same way.
        text = gen.render(manifest(PINNED))
        self.assertEqual(
            top_level_volumes(text),
            ["pgdata", "pg-admin", "oaf-secrets", gen.MASTER_KEY_VOLUME, gen.FILES_VOLUME,
             gen.BROKER_JOURNAL_VOLUME, "oaf-token-api", "oaf-token-runner"],
        )
        runner = services(text)["runner"]
        lines, mount = volume_lines(runner), token_mount("runner")
        self.assertTrue(any(lines[i:i + len(mount)] == mount for i in range(len(lines))), lines)
        self.assertEqual([l for l in lines if "oaf-token" in l], [mount[1]])
        self.assertIn(f"      OAF_SERVICE_TOKEN_FILE: {TOKEN_DIR}/{TOKEN_FILE}", runner)
        self.assertIn("      first-boot:\n        condition: service_completed_successfully",
                      runner)

    def test_the_token_volumes_declared_are_exactly_the_callers_emitted(self):
        # A volume per token and no more: a token volume for a service this release does not run is
        # a secret nothing reads, and a missing one is a service that cannot start.
        self.assertEqual(top_level_volumes(self.all),
                         ["pgdata", "pg-admin", "oaf-secrets", gen.MASTER_KEY_VOLUME, gen.FILES_VOLUME,
                          gen.BROKER_JOURNAL_VOLUME]
                         + [f"oaf-token-{c}" for c in TOKEN_CALLERS])
        # The callers are the services the contracts declare as internal callers, plus `api` for
        # its forward to the runner -- not every service. Written out, so adding a service does
        # not silently add a token for it.
        self.assertEqual(TOKEN_CALLERS, gen.TOKEN_CALLERS)
        self.assertNotIn("sweeper", TOKEN_CALLERS)
        self.assertNotIn("api-internal", TOKEN_CALLERS)

    # --------------------------------------------------------- one token each, and only its own

    def test_each_caller_sets_its_own_token_file_path(self):
        s = services(self.all)
        for name in TOKEN_CALLERS:
            with self.subTest(service=name):
                self.assertIn(f"      OAF_SERVICE_TOKEN_FILE: {TOKEN_DIR}/{TOKEN_FILE}", s[name])
                # One setting, once: a second line with another path would leave this one in place.
                self.assertEqual(len(re.findall(r"(?m)^      OAF_SERVICE_TOKEN_FILE:", s[name])), 1)

    def test_the_sweeper_reads_no_token(self):
        # `sweeper` is in no contract's caller list (ADR 0020 point 4: its work goes through
        # definers keyed on its own rows), so a token for it would be unread. (`api-internal`
        # used to be here too; since oaf-kernel#185 it presents the `api` token, asserted in
        # `test_the_listener_reads_the_api_token_and_no_other`.)
        s = services(self.all)
        for name in ("sweeper",):
            with self.subTest(service=name):
                # Comments dropped: a service's leading comment block sits inside the PREVIOUS
                # service's text, so prose about `runner`'s token would read as `sweeper` holding
                # one. Measured -- that is exactly what this assertion did first.
                body = "\n".join(_strip_c(line) for line in s[name].splitlines())
                self.assertNotIn("SERVICE_TOKEN", body)
                self.assertNotIn("oaf-token", body)

    def test_the_token_rule_catches_another_service_s_token_however_it_is_spelled(self):
        # Three negative controls for the exact-list assertion in `_assert_every_mount`. Each keeps
        # the service's own token mount, which is what makes a presence-only assertion pass it.
        own = f"          subpath: {TOKEN_FILE}"
        for label, extra in (
            ("long form", "      - type: volume\n        source: oaf-token-auth\n"
                          "        target: /run/oaf/tokens/auth.token"),
            ("quoted source", '      - type: volume\n        source: "oaf-token-auth"\n'
                              "        target: /run/oaf/tokens/auth.token"),
            ("short form", "      - oaf-token-auth:/run/oaf/tokens/auth.token:ro"),
        ):
            with self.subTest(spelling=label):
                # Planted on `worker`, whose own token mount is the last thing in its list.
                worker = services(self.all)["worker"]
                self.assertEqual(worker.count(own), 1)  # its own token mount, and only it
                planted = self.all.replace(worker, worker.replace(own, own + "\n" + extra, 1))
                self.assertNotEqual(planted, self.all)
                got = volume_lines(services(planted)["worker"])
                # Still holds its own, so a presence-only assertion passes it.
                self.assertTrue(set(token_mount("worker")) <= set(got))
                self.assertNotEqual(got, mount_of("oaf_worker.password") + token_mount("worker"))

    def test_a_token_mount_must_be_read_only_and_by_subpath(self):
        # The two ways a mount of the right volume still hands over the wrong thing: the whole
        # volume rather than the one file, and a writable file. Both are caught by the exact list,
        # and `check_topology.py` rule 3 reads them from resolved output as well.
        for label, planted in (
            ("no subpath", self.all.replace(f"          subpath: {TOKEN_FILE}\n", "", 1)),
            ("writable", self.all.replace("        read_only: true\n"
                                          "        volume:\n"
                                          f"          subpath: {TOKEN_FILE}",
                                          "        volume:\n"
                                          f"          subpath: {TOKEN_FILE}", 1)),
        ):
            with self.subTest(planted=label):
                self.assertNotEqual(planted, self.all)
                self.assertNotEqual(volume_lines(services(planted)["api"]),
                                    mount_of("oaf_app.password") + token_mount("api"))

    # ------------------------------------------------------------------- the writer, and the order

    def test_every_token_reader_waits_for_the_writer(self):
        # Measured, not stylistic: a `volume.subpath` naming a file the volume does not hold makes
        # `up -d` exit 1 with that service never started, and oaf-api's `_read_service_token`
        # raises on a missing or empty file from inside `build_gateway`, at construction. So a
        # reader that starts before the writer has finished is a broken install.
        s = services(self.all)
        for name in (*TOKEN_CALLERS, "api-internal"):
            with self.subTest(service=name):
                self.assertIn("      first-boot:\n        condition: service_completed_successfully",
                              s[name])
        # And nothing that reads no token waits for it, so the dependency says what it means.
        for name in ("sweeper", "ui"):
            with self.subTest(service=name):
                self.assertNotIn("first-boot", s[name])

    def test_the_writer_says_beside_the_link_when_the_release_pins_no_platform_root(self):
        # OpenAgenticFramework#518: a plain install with the all-zero root installs no platform
        # package, and the setup link's output is where an installer looks. Written out here, not
        # read from the generator's constant, so emptying that constant cannot pass this.
        m = manifest(EVERYTHING)
        for root, noted in (("sha256:" + "0" * 64, True), ("sha256:" + "a" * 64, False), (None, False)):
            with self.subTest(root=root):
                m["platform_root_fingerprint"] = root
                writer = services(gen.render(m))["first-boot"]
                if noted:
                    self.assertIn('    command: ["sh", "-c", "oaf-admin first-boot || exit $$?; '
                                  "echo 'first-boot: this release pins no platform root yet "
                                  "(glue#77), so the platform packages oaf/builtin and "
                                  "oaf/assistant are not installed", writer)
                    self.assertIn("What a plain install lacks", writer)
                else:
                    self.assertIn('    command: ["oaf-admin", "first-boot"]', writer)
                    self.assertNotIn("platform root", writer.split("    command:", 1)[1].split("\n")[0])
        # The note sits inside single quotes in a `sh -c`, so one of its own would end the string.
        self.assertNotIn("'", gen.NO_PLATFORM_ROOT_NOTE)
        self.assertNotIn("$", gen.NO_PLATFORM_ROOT_NOTE)
        # And the committed file carries the note exactly while the committed release pins the
        # placeholder, so the day glue#77 lands the note goes with it.
        placeholder = "platform_root_fingerprint: sha256:" + "0" * 64
        self.assertEqual("this release pins no platform root yet" in (ROOT / "compose.yaml").read_text(),
                         placeholder in (ROOT / "release.yaml").read_text().split("\n"))

    def test_the_writer_runs_the_documented_command_under_its_own_login(self):
        writer = services(self.all)["first-boot"]
        self.assertIn('    command: ["oaf-admin", "first-boot"]', writer)
        # `oaf_firstboot` (oaf-api#133): two EXECUTEs, spent once setup completes. Not `oaf_app`,
        # which can do neither write.
        self.assertEqual(login(writer), "oaf_firstboot")
        # Told the UI's address, because it prints the setup link under it and its login cannot
        # read the recorded origins.
        self.assertIn(f"      OAF_UI_ORIGIN: {gen.UI_ORIGIN}", writer)
        # A one-shot, like the other install steps, and on the internal network.
        self.assertIn('    restart: "no"', writer)
        self.assertIn("    networks: [internal]", writer)
        self.assertNotIn("\n    ports:", writer)
        # It holds no token of its own: it writes every service's and reads none.
        self.assertNotIn("SERVICE_TOKEN", writer)

    def test_the_writer_is_emitted_before_every_service_that_reads_a_token(self):
        # What makes the ordering CORRECT is the `depends_on` asserted above; this is the install's
        # documented order (phase 1 plan Task 27 lists `first-boot` before `api`) and what a reader
        # of the file meets first. Asserted because a mutation that moved the writer below `api`
        # changed nothing else a test could see.
        where = {name: self.all.index(f"\n  {name}:") for name in ("first-boot", *TOKEN_CALLERS)}
        for name in TOKEN_CALLERS:
            with self.subTest(service=name):
                self.assertLess(where["first-boot"], where[name])

    def test_the_writer_s_comment_states_every_requirement_on_the_command(self):
        # These three sentences ARE the interface oaf-api#133 implements against -- the command is
        # not built, and the volumes mounted here are its input, so nothing else says what it must
        # do. Losing one silently is the failure mode: #133 then implements the version without it.
        # Asserted because a planted deletion of the third changed nothing else any test could see.
        # Read from the whole file rather than from the service's block: a service's leading
        # comment sits inside the PREVIOUS service's text, which is what this assertion tripped on
        # first. Once each, so a copy somewhere else does not satisfy it.
        # Each phrase is the ACTIONABLE half, not the label on it: a planted deletion of the
        # third requirement's instruction left the words "the file the source of truth" in place
        # and passed, which is a test checking that a heading exists.
        for requirement in ("that is MOUNTED and skip the",
                            "never rewrite a token file that already holds one",
                            "register the hash of whatever the file holds"):
            with self.subTest(requirement=requirement):
                self.assertEqual(self.all.count(requirement), 1)
        # And only in a release that runs the writer, since that is the only one it describes.
        self.assertNotIn("register the hash of whatever", self.none)

    def test_the_writer_holds_every_token_volume_whole_and_writable(self):
        # The one service that may: it creates the files the others mount by subpath. Asserted as
        # the whole list, so an extra mount of the secrets volume would be caught here too.
        self.assertEqual(
            volume_lines(services(self.all)["first-boot"]),
            mount_of("oaf_firstboot.password")
            + [f"      - oaf-token-{c}:{TOKEN_DIR}/{c}" for c in TOKEN_CALLERS],
        )

    def test_secrets_init_prepares_each_token_directory_and_writes_no_token(self):
        # The split that keeps one owner per secret: `secrets-init` is root and makes each volume
        # writable by the api image's user; `first-boot` is the only thing that writes a token
        # value, because only it can also register the hash.
        init = services(self.all)["secrets-init"]
        for caller in TOKEN_CALLERS:
            with self.subTest(service=caller):
                self.assertIn(f"chown {gen.API_UID} {TOKEN_DIR}/{caller};", init)
                self.assertIn(f"chmod 0700 {TOKEN_DIR}/{caller}", init)
        # No token value is generated here, in any of the three shapes that would do it.
        self.assertNotIn(TOKEN_FILE, init)
        self.assertEqual(init.count("/dev/urandom"), 1)  # the Postgres superuser password, only

    def test_the_token_interface_is_the_one_the_command_writes_to(self):
        # The interface oaf-api#133 implements, written out here so a change to either side fails
        # a test rather than an install: the writer creates <dir>/<service>/service.token 0400, and
        # the reader finds its own at <dir>/service.token.
        self.assertEqual((gen.TOKENS, gen.TOKEN_FILE), (TOKEN_DIR, TOKEN_FILE))
        self.assertEqual(gen.TOKENS, "/run/oaf/tokens")
        self.assertEqual(gen.TOKEN_FILE, "service.token")

    def test_render_is_deterministic(self):
        self.assertEqual(self.all, gen.render(manifest(EVERYTHING)))


def service_blocks(text: str) -> dict:
    """The rendered file's `services:` mapping, as name -> that service's own lines.

    Standard-library only, like `yaml_without_comments` above and for the same reason, so this is
    an indentation reader rather than a parser: `services:` at column 0, each name at two spaces,
    each body deeper. That is the only shape this generator emits, and
    `test_the_service_split_matches_the_generator` fails if it ever emits another.
    """
    body = yaml_without_comments(text)
    lines = body.splitlines()
    start = next(i for i, l in enumerate(lines) if l.rstrip() == "services:")
    out, name = {}, None
    for line in lines[start + 1:]:
        if line.strip() == "":
            continue
        if not line.startswith(" "):
            break  # a new top-level key: networks:, volumes:
        if re.fullmatch(r"  ([a-z0-9-]+):", line.rstrip()):
            name = line.strip().rstrip(":")
            out[name] = []
        elif name is not None:
            out[name].append(line)
    return out


class RenderMasterKeyVolume(unittest.TestCase):
    """M3's master-key volume and M3's service login (OpenAgenticFramework#173).

    Both settings or neither: `build_master_keys` returns `VaultNotConfigured` when either is
    missing, and every operator vault route then answers `vault.unavailable`. So a test that only
    found the volume would pass with the vault still unbuilt.
    """

    def setUp(self):
        self.none = gen.render(manifest())
        self.all = gen.render(manifest(EVERYTHING))
        self.services = service_blocks(self.none)

    def test_the_service_split_matches_the_generator(self):
        # The bound on the reader above. If these are not the services, every assertion that walks
        # them is answering about the wrong set -- silently, and in the direction of passing.
        self.assertIn("api", self.services)
        self.assertIn("secrets-init", self.services)
        self.assertEqual(
            sorted(self.services),
            ["api", "bootstrap", "migrate-api", "postgres", "secrets-init", "ui"],
        )
        for name, lines in self.services.items():
            self.assertTrue(lines, f"{name} came out with no body")

    def test_the_volume_is_its_own_and_is_not_nested_in_another(self):
        # The part that matters, and the part a mount-exists assertion would pass with the key
        # material inside the database volume: oaf-api requires it "outside the database volume and
        # the backup set", which is the whole point of a sealed backup.
        self.assertNotIn(gen.MASTER_KEY_VOLUME, ("pgdata", "pg-admin", "oaf-secrets"))
        body = yaml_without_comments(self.none)
        volumes = body[body.rindex("\nvolumes:"):]
        self.assertIn(f"\n  {gen.MASTER_KEY_VOLUME}:", volumes)
        # The other way to nest it: a long-form mount whose TARGET is the key path but whose
        # source is another volume, with a subpath. The first version walked single lines for
        # `source:` and the key path together -- which can never match, because long form puts them
        # on separate lines, so the assertion could not fire at all.
        self.assertEqual(key_path_violations(self.services), [])
        self.assertEqual(key_path_violations(service_blocks(self.all)), [])

    def test_the_mount_reader_sees_both_forms(self):
        # The bound on `mount_blocks`. If it cannot read long form, the nesting assertion below
        # walks an empty list and passes for nothing -- which is the fault it replaced.
        blocks = mount_blocks([
            "      - oaf-master-keys:/run/oaf/master-keys",
            "      - type: volume",
            "        source: oaf-secrets",
            "        target: /run/oaf/secrets/oaf_app.password",
            "        read_only: true",
            "        volume:",
            "          subpath: oaf_app.password",
        ])
        self.assertEqual(
            blocks,
            [
                {"source": "oaf-master-keys", "target": "/run/oaf/master-keys"},
                {"type": "volume", "source": "oaf-secrets",
                 "target": "/run/oaf/secrets/oaf_app.password", "read_only": "true",
                 "subpath": "oaf_app.password"},
            ],
        )

    def test_the_nesting_check_catches_a_subpath_of_another_volume(self):
        # The control for the assertion above: the exact shape the ticket forbids -- the key path
        # served out of the password volume by subpath, with the key volume still declared so a
        # top-level-volume assertion would not notice.
        nested = [
            "      - type: volume",
            "        source: oaf-secrets",
            "        target: /run/oaf/master-keys",
            "        volume:",
            "          subpath: vault-keys",
        ]
        # The POLICY is called, not the fixture re-described: this is the same function the
        # assertion above uses, so deleting that assertion cannot leave this control passing.
        found = key_path_violations({"api": nested})
        self.assertEqual(
            found,
            [f"api reaches {gen.MASTER_KEYS} through 'oaf-secrets'",
             f"api reaches {gen.MASTER_KEYS} by subpath 'vault-keys'"],
        )

    def test_only_the_vault_builders_hold_it_and_the_one_shot_does_not(self):
        """OpenAgenticFramework#211: `secrets-init` no longer holds the key volume at all.

        The holders are exactly the processes that BUILD a vault -- `api` in `create_app`, and the
        internal listener in `create_internal_app` to serve M3 to `oaf-auth` (oaf-api#281). A mount
        on any other process would make the topology check pass that service for holding key
        material rather than for being able to use it.
        """
        holders = {n for n, lines in self.services.items()
                   if any(gen.MASTER_KEY_VOLUME in l for l in lines)}
        self.assertEqual(holders, {"api"})
        every = service_blocks(self.all)
        self.assertEqual(
            {n for n, lines in every.items() if any(gen.MASTER_KEY_VOLUME in l for l in lines)},
            {"api", "api-internal"},
            "a service other than api and api-internal was given the key volume",
        )
        # Named rather than left to the set comparison: this is the mount the ticket removed, and
        # the assertion that says so in the failure message is the one worth having.
        for label, blocks in (("none", self.services), ("every service", every)):
            with self.subTest(release=label):
                self.assertNotIn(
                    gen.MASTER_KEY_VOLUME, "\n".join(blocks["secrets-init"]),
                    "the one-shot holds the key volume again; the api image prepares its own "
                    "directory, so this is reach nothing needs",
                )
        listener = [l.strip() for l in every["api-internal"] if gen.MASTER_KEY_VOLUME in l]
        self.assertEqual(listener, [f"- {gen.MASTER_KEY_VOLUME}:{gen.MASTER_KEYS}"])

    def test_api_holds_it_whole_and_writable(self):
        mounts = [l.strip() for l in self.services["api"] if gen.MASTER_KEY_VOLUME in l]
        self.assertEqual(mounts, [f"- {gen.MASTER_KEY_VOLUME}:{gen.MASTER_KEYS}"])
        # Short form, so there is no read_only and no subpath to get wrong: the api process creates
        # each key file and writes the sealed backups into the same directory.
        self.assertNotIn(":ro", mounts[0])

    def test_both_settings_are_emitted_on_api(self):
        api = "\n".join(self.services["api"])
        self.assertIn(f"OAF_MASTER_KEY_DIR: {gen.MASTER_KEYS}", api)
        self.assertIn(
            f"OAF_VAULT_SERVICE_PASSWORD_FILE: {gen.SECRETS}/{gen.VAULT_SERVICE_PASSWORD}", api
        )

    def test_the_service_login_is_read_only_and_by_subpath(self):
        api = "\n".join(self.services["api"])
        self.assertIn(f"subpath: {gen.VAULT_SERVICE_PASSWORD}", api)
        block = api[api.index(f"target: {gen.SECRETS}/{gen.VAULT_SERVICE_PASSWORD}"):]
        self.assertIn("read_only: true", block.split("- type:")[0])

    def test_the_one_shot_does_not_touch_the_key_path_at_all(self):
        """The mount went, so the chown and its ownership guard went with it.

        An absence assertion proves nothing on its own, so the positive half is asserted in the
        same test: the one-shot still prepares the volumes it is for. Without that, this would pass
        just as well for a one-shot whose script had become empty.
        """
        init = "\n".join(self.services["secrets-init"])
        self.assertNotIn(gen.MASTER_KEYS, init)
        self.assertNotIn(gen.MASTER_KEY_VOLUME, init)
        # The positive half, on the volumes that ARE its job.
        self.assertIn(f"chown {gen.API_UID} {gen.SECRETS}", init)
        self.assertIn(f"chmod 0700 {gen.SECRETS}", init)
        self.assertIn("chown root:root", init)

    def test_the_two_holders_are_root_so_they_can_prepare_a_fresh_volume(self):
        """The ruling on oaf-api#227: the grant is in compose, on these services, not in the image.

        A fresh named volume is root-owned. Each holder's entry point prepares the key directory
        and then drops to uid 10001 before it execs, so without the grant the first start refuses
        -- and `api-internal` CAN reach the volume before `api` does, because it waits only on
        `migrate-api` while `api` also waits on `first-boot`. Eligible earlier, not ordered
        earlier; eligible is enough to break an install. The refusal itself
        is oaf-api's, tested there by
        `test_unprivileged_against_a_directory_it_does_not_own_refuses_with_the_remedy`; this is
        the compose-side reason an install never reaches it.
        """
        # The LITERAL, not `gen.ROOT_USER`. Read from the module under test, this assertion would
        # agree with every value that constant could hold -- including a non-root uid, which is the
        # one thing it exists to rule out.
        every = service_blocks(self.all)
        for name in ("api", "api-internal"):
            with self.subTest(service=name):
                self.assertIn('user: "0:0"', "\n".join(l.strip() for l in every[name]))
        self.assertEqual(gen.ROOT_USER, "0:0", "the generator's constant stopped being root")
        # And the grant is not handed to anything else that holds no keys. `secrets-init` keeps it
        # for the login and token volumes, so it is named rather than swept up by a bare count.
        # `runner` holds no key volume: it is root only until its start step has joined the
        # engine socket's group and dropped to its own user (OpenAgenticFramework#518).
        rooted = {n for n, lines in every.items() if any('user: "0:0"' in l for l in lines)}
        self.assertEqual(rooted, {"api", "api-internal", "secrets-init", "runner"})

    def test_the_wiring_does_not_depend_on_the_entry_points(self):
        # A release with no optional entry point and one with all of them: the vault is the api
        # service's, so neither the volume nor either setting may come and go with them.
        for label, text in (("none", self.none), ("everything", self.all)):
            with self.subTest(release=label):
                api = "\n".join(service_blocks(text)["api"])
                self.assertIn("OAF_MASTER_KEY_DIR", api)
                self.assertIn("OAF_VAULT_SERVICE_PASSWORD_FILE", api)
                self.assertIn(gen.MASTER_KEY_VOLUME, api)


class RenderAdmissionLogin(unittest.TestCase):
    """The admission cache's own login (OpenAgenticFramework#339, oaf-api#464).

    M1's and M2's `read_outbox` are executable by `oaf_admission` and `oaf_worker` only, never by
    `oaf_app`, so both api processes are told where its password file is. Without it the api still
    serves, but its admission cache is invalidated only by its 5-second expiry.
    """

    def setUp(self):
        self.all = service_blocks(gen.render(manifest(EVERYTHING)))
        self.none = service_blocks(gen.render(manifest()))

    def test_the_file_name_is_the_login_bootstrap_writes(self):
        # The literal: read from the module under test it would agree with any value.
        self.assertEqual(gen.ADMISSION_PASSWORD, "oaf_admission.password")

    def test_both_api_processes_get_the_setting_and_the_file(self):
        for label, every in (("everything", self.all), ("none", self.none)):
            for name in ("api", "api-internal"):
                if name not in every:
                    continue
                with self.subTest(release=label, service=name):
                    body = "\n".join(every[name])
                    self.assertIn(
                        "OAF_ADMISSION_PASSWORD_FILE: /run/oaf/secrets/oaf_admission.password", body)
                    lines = volume_lines("\n".join(every[name]))
                    mount = mount_of("oaf_admission.password")
                    self.assertTrue(any(lines[i:i + len(mount)] == mount
                                        for i in range(len(lines))), lines)
        self.assertIn("api", self.none)
        self.assertIn("api-internal", self.all)

    def test_no_other_service_holds_it(self):
        holders = {n for n, lines in self.all.items()
                   if any("oaf_admission" in l for l in lines if not l.lstrip().startswith("#"))}
        self.assertEqual(holders, {"api", "api-internal"})


class RenderThinSlice(unittest.TestCase):
    """The thin slice's services (S9): the orchestrator's three, and the minimal engine's pin."""

    def setUp(self):
        self.all = gen.render(manifest(EVERYTHING))
        self.none = gen.render(manifest())

    # --------------------------------------------------------------------------- the orchestrator

    def test_the_orchestrator_is_emitted_exactly_when_it_is_pinned(self):
        three = {"orchestrator", "orchestrator-worker", "migrate-orchestrator"}
        self.assertEqual(set(services(self.all)) & three, three)
        self.assertEqual(set(services(self.none)) & three, set())
        without = gen.render(manifest(WITHOUT_ORCHESTRATOR))
        self.assertEqual(set(services(without)) & three, set())
        self.assertNotIn("OAF_ORCHESTRATOR_URL", without)

    # --------------------------------------------------------------------------------- the broker

    def test_the_broker_is_emitted_exactly_when_the_runner_is(self):
        self.assertIn("broker", services(self.all))
        self.assertNotIn("broker", services(self.none))
        self.assertIn("broker", services(gen.render(manifest(WITHOUT_ORCHESTRATOR))))
        broker = services(self.all)["broker"]
        runner_image = manifest(EVERYTHING)["pieces"]["runner"]["image"]
        self.assertIn(f"    image: {runner_image}", broker)
        self.assertIn('    command: ["oaf-runner-broker"]', broker)

    def test_the_broker_binds_its_fixed_address_and_publishes_nothing(self):
        broker = services(self.all)["broker"]
        self.assertIn(f"      OAF_BIND_ADDRESS: {gen.BROKER_ADDRESS}", broker)
        self.assertIn(f"        ipv4_address: {gen.BROKER_ADDRESS}", broker)
        self.assertEqual(_networks(broker), ["internal", "edge"])
        self.assertNotIn("\n    ports:", broker)
        self.assertNotIn(SOCKET, broker)
        # The runner calls its control listener by that address, never by the name, which can
        # resolve to the broker's `edge` address where nothing listens.
        runner = services(self.all)["runner"]
        self.assertIn(f"      OAF_BROKER_CONTROL_URL: http://{gen.BROKER_ADDRESS}:8090", runner)

    def test_the_relay_may_reach_only_the_two_compose_networks(self):
        broker = services(self.all)["broker"]
        self.assertIn("      OAF_PUBLIC_API_URL: http://api:8000", broker)
        self.assertIn("      OAF_RELAY_GATEWAY_NETWORKS: "
                      f"'[\"{gen.INTERNAL_SUBNET}\",\"{gen.EDGE_SUBNET}\"]'", broker)

    def test_the_runner_finds_this_projects_broker_by_its_compose_labels(self):
        runner = services(self.all)["runner"]
        self.assertIn("      OAF_BROKER_CONTAINER_LABELS: "
                      "'[\"com.docker.compose.project=${COMPOSE_PROJECT_NAME}\","
                      "\"com.docker.compose.service=broker\"]'", runner)

    def test_the_box_urls_agree_between_the_spec_writer_and_the_broker(self):
        # The orchestrator writes them into each box's spec; the runner turns their host names
        # into the broker's aliases on the run's network; the broker serves them. One value.
        s = services(self.all)
        for name in ("orchestrator", "orchestrator-worker", "runner", "broker"):
            with self.subTest(service=name):
                self.assertIn("      OAF_BOX_BROKER_URL: http://broker:8080\n", s[name])
                self.assertIn("      OAF_BOX_API_URL: http://broker:8081\n", s[name])

    def test_the_runners_box_ceilings_are_operator_settings_with_the_runners_own_defaults(self):
        # An empty value is not "unset" for a number: the runner's settings refuse it at startup,
        # so each default is the value the runner already uses, and nothing changes for an install
        # that sets nothing.
        runner = services(self.all)["runner"]
        for key, default in (("CPU", "4"), ("MEMORY_MB", "8192"), ("DISK_MB", "20480"),
                             ("RUN_TIME_S", "604800"), ("WORKSPACE_MB", "2048")):
            with self.subTest(setting=key):
                self.assertIn(f"      OAF_BOX_MAX_{key}: ${{OAF_BOX_MAX_{key}:-{default}}}\n", runner)
        self.assertEqual(runner.count("OAF_BOX_MAX_"), 10)

    def test_the_api_passes_the_trusted_proxies_setting_through_empty_by_default(self):
        line = "      OAF_TRUSTED_PROXIES: ${OAF_TRUSTED_PROXIES:-}\n"
        s = services(self.all)
        self.assertIn(line, s["api"])
        self.assertEqual(sum(line in body for body in s.values()), 1)

    def test_auth_trusts_both_networks_and_the_operators_proxies(self):
        # Read back from the file, so a network moved without the setting fails here.
        def subnet(name):
            block = self.all.split("\nnetworks:\n")[1].split(f"  {name}:\n")[1]
            return re.search(r"(?m)^        - subnet: (.+)$", block).group(1)

        auth = services(self.all)["auth"]
        self.assertIn("    networks: [internal]\n", auth)
        (value,) = re.findall(r"(?m)^      OAF_TRUSTED_PROXIES: (.+)$", auth)
        self.assertEqual(value, f"{subnet('internal')},{subnet('edge')}"
                                "${OAF_TRUSTED_PROXIES:+,${OAF_TRUSTED_PROXIES:-}}")
        # As the shell expands it, which is also compose's rule for these two forms.
        for proxies, want in (("", ""), ("10.0.0.0/8,10.1.2.3", ",10.0.0.0/8,10.1.2.3")):
            with self.subTest(proxies=proxies):
                done = subprocess.run(["sh", "-c", f'printf %s "{value}"'], capture_output=True, text=True,
                                      check=True, env={"OAF_TRUSTED_PROXIES": proxies})
                self.assertEqual(done.stdout, "172.28.0.0/24,172.28.1.0/24" + want)
                for entry in done.stdout.split(","):
                    ipaddress.ip_network(entry)

    def test_the_runner_reaches_the_orchestrator_only_when_one_is_pinned(self):
        line = "      OAF_ORCHESTRATOR_INTERNAL_URL: http://orchestrator:9000"
        self.assertIn(line, services(self.all)["runner"])
        self.assertNotIn(line, services(gen.render(manifest(WITHOUT_ORCHESTRATOR)))["runner"])

    def test_an_orchestrator_without_its_runner_writer_or_listener_is_refused(self):
        # Every run is a box the runner starts, and every call it makes carries a token the writer
        # wrote to a listener that answers it; pinned without one of the three it can only fail.
        for label, text in (
            ("no runner", EVERYTHING.replace(RUNNER, "")),
            ("no writer", EVERYTHING.replace("auth firstboot internal worker sweeper files",
                                             "internal sweeper")),
            ("no listener", EVERYTHING.replace("auth firstboot internal worker sweeper files",
                                               "firstboot sweeper")),
        ):
            with self.subTest(release=label):
                self.assertNotEqual(text, EVERYTHING)
                with self.assertRaisesRegex(gen.ManifestError, "orchestrator makes internal calls"):
                    manifest(text)

    def test_the_two_processes_are_one_identity_with_their_own_logins(self):
        s = services(self.all)
        self.assertEqual(login(s["orchestrator"]), "oaf_app")
        self.assertEqual(login(s["orchestrator-worker"]), "oaf_worker")
        # The image's default command for the listeners, the worker's console script for it.
        self.assertNotIn("command:", s["orchestrator"])
        self.assertIn('    command: ["oaf-orchestrator-worker"]', s["orchestrator-worker"])
        # One token volume between them, the `orchestrator` identity's, and first-boot writes
        # exactly one token for it.
        for name in ("orchestrator", "orchestrator-worker"):
            self.assertIn("        source: oaf-token-orchestrator\n", s[name])
        self.assertNotIn("oaf-token-orchestrator-worker", self.all)
        self.assertIn(f"      - oaf-token-orchestrator:{TOKEN_DIR}/orchestrator", s["first-boot"])

    def test_neither_process_publishes_or_leaves_the_internal_network(self):
        s = services(self.all)
        for name in ("orchestrator", "orchestrator-worker", "migrate-orchestrator"):
            with self.subTest(service=name):
                self.assertEqual(_networks(s[name]), ["internal"])
                self.assertNotIn("\n    ports:", s[name])

    def test_both_processes_call_the_runner_by_its_fixed_address(self):
        # The name can resolve to the runner's `edge` address, where nothing listens (RA3).
        s = services(self.all)
        for name in ("orchestrator", "orchestrator-worker"):
            with self.subTest(service=name):
                self.assertIn(
                    "      OAF_RUNNER_INTERNAL_URL: http://${OAF_RUNNER_ADDRESS:-172.28.0.10}:9000\n",
                    s[name])
        self.assertIn("      OAF_ORCHESTRATOR_URL: http://orchestrator:8003\n", s["api"])

    def test_the_migration_runs_after_the_api_and_runner_chains_as_the_owner(self):
        block = services(self.all)["migrate-orchestrator"]
        deps = block.split("    depends_on:\n")[1].split("    entrypoint:")[0]
        self.assertEqual(re.findall(r"^      ([a-z-]+):$", deps, re.M),
                         ["migrate-api", "migrate-runner"])
        self.assertIn("--module m09_orchestrator --migrations oaf_orchestrator.migrations"
                      " --no-guard", block)
        self.assertIn('    restart: "no"', block)
        for name in ("orchestrator", "orchestrator-worker"):
            with self.subTest(service=name):
                self.assertIn("      migrate-orchestrator:\n        condition: "
                              "service_completed_successfully", services(self.all)[name])

    # ------------------------------------------------------------------- the engine and its pin

    def test_the_descriptor_is_read_from_the_release_and_points_at_the_pin(self):
        content = re.search(r"^    content: '(.*)'$", self.all, re.M).group(1)
        engines = json.loads(content)["engines"]
        self.assertEqual([e["engine_id"] for e in engines], ["minimal"])
        # The pinned reference, not the bare digest the artifact holds: the daemon reads a bare
        # `sha256:` as an image ID, and the registry digest is not one.
        self.assertEqual(engines[0]["image_digest"], ENGINE_IMAGE)
        # Everything else verbatim.
        original = json.loads(DESCRIPTOR)["engines"][0]
        self.assertEqual({k: v for k, v in engines[0].items() if k != "image_digest"},
                         {k: v for k, v in original.items() if k != "image_digest"})

    def test_the_runner_admits_exactly_the_engine_pins(self):
        runner = services(self.all)["runner"]
        self.assertIn(f"      OAF_ALLOWED_BOX_IMAGES: '[\"{ENGINE_IMAGE}\"]'\n", runner)
        # Unset without an engine pin: the runner then admits no image, which is the right answer.
        bare = gen.render(manifest(WITHOUT_ORCHESTRATOR.replace(ENGINES, "")))
        self.assertNotIn("OAF_ALLOWED_BOX_IMAGES", bare)
        self.assertNotIn("configs:", bare)
        self.assertNotIn("OAF_ENGINES_DESCRIPTOR", bare)

    def test_exactly_the_descriptor_readers_hold_it(self):
        readers = {n for n, b in services(self.all).items()
                   if f"      OAF_ENGINES_DESCRIPTOR: {gen.DESCRIPTOR_PATH}\n" in b}
        holders = {n for n, b in services(self.all).items()
                   if "      - source: engines-descriptor\n" in b}
        # migrate-api: `oaf-release-record` reads it to record the release generation (#34).
        self.assertEqual(readers, {"api", "migrate-api", "orchestrator", "orchestrator-worker"})
        self.assertEqual(holders, readers)
        self.assertEqual(gen.DESCRIPTOR_PATH, "/run/oaf/engines.json")

    def test_every_descriptor_holder_is_labelled_with_the_descriptor_it_holds(self):
        # OpenAgenticFramework#607: Compose does not recreate a container when only a config's
        # content changes, so an upgrade that moved only an engine image left the orchestrator on
        # the old descriptor and every run on `box.image_not_allowed`. The label is what makes a
        # new descriptor a new service definition. It must be the digest of the content the file
        # actually carries, on every holder, or a holder can still miss the change.
        content = re.search(r"^    content: '(.*)'$", self.all, re.M).group(1)
        want = hashlib.sha256(content.encode("ascii")).hexdigest()
        holders = {n: b for n, b in services(self.all).items()
                   if "      - source: engines-descriptor\n" in b}
        self.assertEqual(set(holders), {"api", "migrate-api", "orchestrator", "orchestrator-worker"})
        for name, block in holders.items():
            with self.subTest(service=name):
                self.assertIn(f'    labels:\n      {gen.DESCRIPTOR_LABEL}: "{want}"\n', block)
        # Nothing else carries it: a reader without the mount would be recreated for nothing.
        self.assertEqual(self.all.count(gen.DESCRIPTOR_LABEL), len(holders))

    def test_a_new_engine_image_changes_every_holder_definition(self):
        # The upgrade #607 measured: one engine image replaced, nothing else. Each holder's block
        # must differ, or Compose keeps the running container and its old descriptor.
        good = json.loads(DESCRIPTOR)
        other = "ghcr.io/openagenticframework/oaf-engines-minimal@sha256:" + "c" * 64
        moved = manifest(EVERYTHING.replace(ENGINE_IMAGE, other),
                         json.dumps({"engines": [{**good["engines"][0],
                                                  "image_digest": "sha256:" + "c" * 64}]}))
        before, after = services(self.all), services(gen.render(moved))
        for name in ("api", "orchestrator", "orchestrator-worker"):
            with self.subTest(service=name):
                self.assertNotEqual(before[name], after[name])
                self.assertNotEqual(
                    re.search(rf"{re.escape(gen.DESCRIPTOR_LABEL)}: \"(\w+)\"", before[name]).group(1),
                    re.search(rf"{re.escape(gen.DESCRIPTOR_LABEL)}: \"(\w+)\"", after[name]).group(1))

    def test_the_engine_image_is_pulled_and_self_tested_with_nothing_else(self):
        block = services(self.all)["pull-engines-minimal"]
        self.assertIn(f"    image: {ENGINE_IMAGE}\n", block)
        self.assertIn('    command: ["--self-test"]', block)
        self.assertIn("    network_mode: none", block)
        self.assertNotIn("volumes:", block)
        self.assertNotIn("environment:", block)
        self.assertIn('    restart: "no"', block)

    def test_one_image_may_carry_several_versions_of_its_engine(self):
        # oaf-engines' image publishes minimal@0.1.0 and minimal@0.2.0 from one build (slice 2).
        good = json.loads(DESCRIPTOR)["engines"][0]
        two = {"engines": [good, {**good, "version": "0.2.0", "supported_settings": ["git"],
                                  "needs_workspace": True, "needs_git_checkout": True}]}
        m = manifest(EVERYTHING, json.dumps(two))
        self.assertEqual([(e["version"], e["image_digest"]) for e in m["engines"]],
                         [("0.1.0", ENGINE_IMAGE), ("0.2.0", ENGINE_IMAGE)])
        content = re.search(r"^    content: '(.*)'$", gen.render(m), re.M).group(1)
        self.assertEqual([e["version"] for e in json.loads(content)["engines"]], ["0.1.0", "0.2.0"])

    def test_a_descriptor_that_disagrees_with_the_release_is_refused(self):
        good = json.loads(DESCRIPTOR)
        cases = {
            "another digest": {"engines": [{**good["engines"][0],
                                            "image_digest": "sha256:" + "b" * 64}]},
            "no entry": {"engines": []},
            "two entries": {"engines": good["engines"] * 2},
            "a second version on another digest": {"engines": good["engines"] + [{
                **good["engines"][0], "version": "0.2.0", "image_digest": "sha256:" + "b" * 64}]},
            "two entries, one with no version": {"engines": good["engines"] + [{
                k: v for k, v in good["engines"][0].items() if k != "version"}]},
            "an engine nobody pins": {"engines": good["engines"]
                                      + [{**good["engines"][0], "engine_id": "other"}]},
            "not the shape": {"minimal": good["engines"][0]},
            "a quote the file cannot carry": {"engines": [{**good["engines"][0],
                                                           "version": "0.1.0'"}]},
            "a dollar compose would interpolate": {"engines": [{**good["engines"][0],
                                                                "version": "$HOME"}]},
        }
        for label, data in cases.items():
            with self.subTest(case=label):
                with self.assertRaises(gen.ManifestError):
                    manifest(EVERYTHING, json.dumps(data))
        with self.assertRaises(gen.ManifestError):
            manifest(EVERYTHING, "{not json")

    def test_an_engine_pin_rendered_without_its_descriptor_is_refused(self):
        m = gen.parse_manifest(EVERYTHING)
        gen.check_pieces(m)
        with self.assertRaisesRegex(gen.ManifestError, "engines.json"):
            gen.render(m)

    def test_load_reads_the_descriptor_beside_the_manifest(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "release.yaml").write_text(EVERYTHING)
            with self.assertRaises(OSError):
                gen.load(str(Path(d) / "release.yaml"))
            (Path(d) / "engines.json").write_text(DESCRIPTOR)
            self.assertEqual(gen.render(gen.load(str(Path(d) / "release.yaml"))), self.all)

    def test_the_repository_release_and_its_descriptor_agree(self):
        m = gen.load(str(ROOT / "release.yaml"))
        self.assertEqual(m["engines"][0]["image_digest"], m["pieces"]["engines-minimal"]["image"])


class KernelMajor(unittest.TestCase):
    def test_one_major_passes(self):
        self.assertEqual(kmaj.check(manifest()), ([], []))

    def test_two_majors_fail(self):
        m = manifest()
        m["pieces"]["ui"]["kernel"] = "1.0.0"
        failures, _ = kmaj.check(m)
        self.assertEqual(len(failures), 1)
        self.assertIn("different oaf-kernel majors", failures[0])

    def test_two_minors_warn(self):
        m = manifest()
        m["pieces"]["ui"]["kernel"] = "0.3.1"
        self.assertEqual(kmaj.check(m)[0], [])
        self.assertEqual(len(kmaj.check(m)[1]), 1)

    def test_no_kernel_at_all_fails(self):
        m = manifest()
        m["pieces"]["api"]["kernel"] = "none"
        self.assertEqual(len(kmaj.check(m)[0]), 1)


class KernelRevForm(unittest.TestCase):
    """`kernel: X.Y.Z+<commit>` (OpenAgenticFramework#201): a rev-pinned kernel can be recorded,
    every comparison reads the tag part, and two trees of one version no longer look equal."""

    REV_A, REV_B = "a" * 40, "b" * 40

    def _api(self, value: str) -> str:
        return GOOD.replace("kernel: 0.2.0  # trailing comment", f"kernel: {value}")

    def test_the_rev_form_parses_and_keeps_both_parts(self):
        m = manifest(self._api(f"0.2.0+{self.REV_A}"))
        self.assertEqual(m["pieces"]["api"]["kernel"], f"0.2.0+{self.REV_A}")
        self.assertEqual(gen.kernel_tag(m["pieces"]["api"]["kernel"]), "0.2.0")
        self.assertEqual(gen.kernel_rev(m["pieces"]["api"]["kernel"]), self.REV_A)
        self.assertIsNone(gen.kernel_rev("0.2.0"))

    def test_a_malformed_rev_form_is_refused(self):
        # Each is one way the field could be loosened: a short or upper-case sha, a bare sha with no
        # tag part (the major could not be read), a `v` prefix, a two-part version, an empty rev.
        for bad in (f"0.2.0+{'a' * 39}", f"0.2.0+{'A' * 40}", self.REV_A, f"v0.2.0+{self.REV_A}",
                    "00.2.0", "0.02.0", f"0.2.00+{self.REV_A}",
                    f"0.2+{self.REV_A}", "0.2.0+", f"0.2.0+{self.REV_A}+{self.REV_B}", f"none+{self.REV_A}"):
            with self.subTest(bad=bad), self.assertRaisesRegex(gen.ManifestError, "kernel"):
                manifest(self._api(bad))

    def test_the_floor_reads_the_tag_part(self):
        floored = "release: unreleased\nkernel_floor: 0.2.0\n"
        manifest(self._api(f"0.2.0+{self.REV_A}").replace("release: unreleased\n", floored))
        with self.assertRaisesRegex(gen.ManifestError, r"kernel_floor 0\.2\.0: api \(0\.1\.0\+a{40}\)"):
            manifest(self._api(f"0.1.0+{self.REV_A}").replace("release: unreleased\n", floored))

    def test_majors_are_read_from_the_tag_part(self):
        m = manifest(self._api(f"0.2.0+{self.REV_A}"))
        m["pieces"]["ui"]["kernel"] = f"1.0.0+{self.REV_A}"
        failures, _ = kmaj.check(m)
        self.assertEqual(len(failures), 1)
        self.assertIn("different oaf-kernel majors", failures[0])

    def test_two_trees_of_one_version_warn(self):
        # The case the issue exists for: two pieces whose kernels both declare 0.2.0 but are
        # different commits. As bare `0.2.0` they compared equal; recorded with their revs they don't.
        m = manifest(self._api(f"0.2.0+{self.REV_A}"))
        m["pieces"]["ui"]["kernel"] = f"0.2.0+{self.REV_B}"
        failures, warnings = kmaj.check(m)
        self.assertEqual(failures, [])
        self.assertEqual(len(warnings), 1)
        self.assertIn("different oaf-kernel trees", warnings[0])
        m["pieces"]["ui"]["kernel"] = f"0.2.0+{self.REV_A}"
        self.assertEqual(kmaj.check(m), ([], []), "one tree twice is not two trees")

    def test_the_exit_gate_looks_up_the_tag_part(self):
        ec = _load("exit_checks")
        m = manifest(self._api(f"0.2.0+{self.REV_A}"))
        m["pieces"]["ui"]["kernel"] = "0.2.0"
        self.assertEqual(ec.kernel_versions(m), ["0.2.0"])


def _git(cwd, *args: str) -> str:
    env = {"PATH": "/usr/bin:/bin:/usr/local/bin", "HOME": str(cwd), "GIT_CONFIG_NOSYSTEM": "1",
           "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid"}
    return subprocess.run(["git", *args], cwd=cwd, env=env, check=True, capture_output=True,
                          text=True).stdout.strip()


class KernelValuesAgainstHistory(unittest.TestCase):
    """check_kernel_major.py with an oaf-kernel checkout: every `kernel:` value is verified against
    the kernel's history, so a recorded value can be false and is caught (OpenAgenticFramework#201).

    The history: c1 (v0.1.0) - c2 - c3 (v0.2.0) - c4, and c5 on a branch from c2."""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.repo = Path(cls._tmp.name) / "kernel"
        cls.repo.mkdir()
        _git(cls.repo, "init", "-q", "-b", "main")
        cls.c = {}
        for i in range(1, 5):
            _git(cls.repo, "commit", "-q", "--allow-empty", "-m", f"c{i}")
            cls.c[i] = _git(cls.repo, "rev-parse", "HEAD")
            if i in (1, 3):
                _git(cls.repo, "tag", f"v0.{1 if i == 1 else 2}.0")
        _git(cls.repo, "tag", "-a", "ann", "-m", "annotated", cls.c[4])
        _git(cls.repo, "checkout", "-q", "-b", "side", cls.c[2])
        _git(cls.repo, "commit", "-q", "--allow-empty", "-m", "c5")
        cls.c[5] = _git(cls.repo, "rev-parse", "HEAD")

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def _m(self, api: str, ui: str = "none") -> dict:
        m = manifest()
        m["pieces"]["api"]["kernel"] = api
        m["pieces"]["ui"]["kernel"] = ui
        return m

    def test_true_values_pass(self):
        for value in ("0.2.0", "0.1.0", f"0.2.0+{self.c[3]}", f"0.2.0+{self.c[4]}",
                      f"0.1.0+{self.c[1]}", f"0.1.0+{self.c[2]}", f"0.1.0+{self.c[5]}"):
            with self.subTest(value=value):
                self.assertEqual(kmaj.verify(self._m(value), self.repo), [])

    def test_a_tag_part_below_the_highest_ancestor_tag_fails(self):
        failures = kmaj.verify(self._m(f"0.1.0+{self.c[4]}"), self.repo)
        self.assertEqual(len(failures), 1)
        self.assertIn("also descends from v0.2.0", failures[0])

    def test_a_commit_that_does_not_descend_from_its_tag_fails(self):
        for rev in (self.c[2], self.c[5]):
            with self.subTest(rev=rev):
                failures = kmaj.verify(self._m(f"0.2.0+{rev}"), self.repo)
                self.assertEqual(len(failures), 1)
                self.assertIn("does not descend from v0.2.0", failures[0])

    def test_a_tag_that_does_not_exist_fails(self):
        for value in ("0.3.0", f"0.3.0+{self.c[4]}"):
            with self.subTest(value=value):
                failures = kmaj.verify(self._m(value), self.repo)
                self.assertEqual(len(failures), 1)
                self.assertIn("v0.3.0, which is not an oaf-kernel tag", failures[0])

    def test_a_commit_not_in_the_kernel_fails(self):
        failures = kmaj.verify(self._m(f"0.2.0+{'e' * 40}"), self.repo)
        self.assertEqual(len(failures), 1)
        self.assertIn("is not a commit in oaf-kernel", failures[0])

    def test_the_tag_is_matched_by_its_exact_name(self):
        # `00.2.0` is numerically v0.2.0 but names no tag; the parser refuses it, and so does the
        # history check on its own (a caller can reach verify() with a parsed-around manifest).
        failures = kmaj.verify(self._m("00.2.0"), self.repo)
        self.assertEqual(len(failures), 1)
        self.assertIn("v00.2.0, which is not an oaf-kernel tag", failures[0])

    def test_an_annotated_tag_object_is_not_a_commit(self):
        tag_object = _git(self.repo, "rev-parse", "ann")
        self.assertNotEqual(tag_object, self.c[4], "the fixture's tag object must not be the commit id")
        failures = kmaj.verify(self._m(f"0.2.0+{tag_object}"), self.repo)
        self.assertEqual(len(failures), 1)
        self.assertIn("is not a commit in oaf-kernel", failures[0])

    def test_every_piece_is_checked_not_only_the_first(self):
        failures = kmaj.verify(self._m(f"0.2.0+{self.c[4]}", f"0.1.0+{self.c[4]}"), self.repo)
        self.assertEqual(len(failures), 1)
        self.assertTrue(failures[0].startswith("ui: "), failures)

    def test_what_git_cannot_answer_is_an_error_never_a_pass(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(kmaj.GitError, "kernel checkout missing"):
                kmaj.verify(self._m("0.2.0"), Path(tmp))
            # An empty directory inside the kernel repository: git would answer from the parent's
            # history and pass; the checkout must be its own top level.
            nested = self.repo / "empty"
            nested.mkdir(exist_ok=True)
            with self.assertRaisesRegex(kmaj.GitError, "kernel checkout missing"):
                kmaj.verify(self._m("0.2.0"), nested)
            shallow = Path(tmp) / "shallow"
            # At the tag, so the tag is present and only the history is missing: the guard, not
            # the tag lookup, is what has to refuse it.
            _git(tmp, "clone", "-q", "--depth", "1", "--branch", "v0.2.0", f"file://{self.repo}", str(shallow))
            self.assertIn("v0.2.0", _git(shallow, "tag", "-l"))
            with self.assertRaisesRegex(kmaj.GitError, "shallow"):
                kmaj.verify(self._m("0.2.0"), shallow)
            untagged = Path(tmp) / "untagged"
            _git(tmp, "clone", "-q", "--no-tags", f"file://{self.repo}", str(untagged))
            with self.assertRaisesRegex(kmaj.GitError, "no vX.Y.Z tags"):
                kmaj.verify(self._m("0.2.0"), untagged)

    def test_the_cli_fails_on_a_false_value_and_passes_a_true_one(self):
        def run(text: str, *checkout: str) -> subprocess.CompletedProcess:
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "release.yaml"
                path.write_text(text)
                return subprocess.run([sys.executable, "-I", str(SCRIPTS / "check_kernel_major.py"),
                                       str(path), *checkout], capture_output=True, text=True, cwd=ROOT)
        good = GOOD.replace("kernel: 0.2.0  # trailing comment", f"kernel: 0.2.0+{self.c[4]}")
        r = run(good, str(self.repo))
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("verified against oaf-kernel's history", r.stdout)
        r = run(good.replace("kernel: 0.2.0+", "kernel: 0.1.0+"), str(self.repo))
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("FAIL api: kernel 0.1.0+", r.stdout)
        # Offline, the same false value passes: without the history the tag part is trusted.
        r = run(good.replace("kernel: 0.2.0+", "kernel: 0.1.0+"))
        self.assertEqual(r.returncode, 0, r.stdout)
        r = run(good, str(ROOT / "no-such-checkout"))
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("cannot verify the kernel values", r.stdout)


class SharedContractTexts(unittest.TestCase):
    """check_kernel_major.py with a checkout: pieces that exchange a kernel file (SHARED_CONTRACTS)
    must be built against the same text of it. v2026.12.7 had the api and runner on a kernel with
    the keyless provider route and the orchestrator on one without.

    The history: c1 (v0.1.0) adds the contract, c2 changes an unrelated file, c3 changes the
    contract. c4 adds the step contract and c5 changes it."""

    PATH = "src/oaf_kernel/contracts/m04_providers.py"
    STEPS = "src/oaf_kernel/contracts/m09_orchestrator.py"

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.repo = Path(cls._tmp.name) / "kernel"
        (cls.repo / "src/oaf_kernel/contracts").mkdir(parents=True)
        _git(cls.repo, "init", "-q", "-b", "main")
        cls.c = {}
        for i, (name, text) in enumerate(
            [(cls.PATH, "v1"), ("README", "other"), (cls.PATH, "v2"),
             (cls.STEPS, "v1"), (cls.STEPS, "v2")], start=1
        ):
            (cls.repo / name).write_text(text)
            _git(cls.repo, "add", name)
            _git(cls.repo, "commit", "-q", "-m", f"c{i}")
            cls.c[i] = _git(cls.repo, "rev-parse", "HEAD")
            if i == 1:
                _git(cls.repo, "tag", "v0.1.0")

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def _m(self, **kernels: str) -> dict:
        m = manifest()
        for name, value in kernels.items():
            piece = m["pieces"].setdefault(name, dict(m["pieces"]["api"]))
            piece["kernel"] = value
        return m

    def test_one_text_passes_even_across_different_commits(self):
        m = self._m(api=f"0.1.0+{self.c[2]}", runner=f"0.1.0+{self.c[1]}", orchestrator="0.1.0")
        self.assertEqual(kmaj.verify(m, self.repo), [])

    def test_a_consumer_on_an_older_text_fails_and_is_named(self):
        m = self._m(api=f"0.1.0+{self.c[3]}", runner=f"0.1.0+{self.c[3]}",
                    orchestrator=f"0.1.0+{self.c[2]}")
        failures = kmaj.verify(m, self.repo)
        self.assertEqual(len(failures), 1, failures)
        self.assertIn(f"different texts of it: api=0.1.0+{self.c[3]}, runner=0.1.0+{self.c[3]}; "
                      f"orchestrator=0.1.0+{self.c[2]}", failures[0])

    def test_pieces_outside_the_exchange_are_not_compared(self):
        m = self._m(api=f"0.1.0+{self.c[3]}", runner=f"0.1.0+{self.c[3]}", ui=f"0.1.0+{self.c[1]}")
        self.assertEqual(kmaj.verify(m, self.repo), [])

    def test_a_kernel_without_the_file_fails_rather_than_passing(self):
        empty = Path(self._tmp.name) / "bare"
        empty.mkdir()
        _git(empty, "init", "-q", "-b", "main")
        _git(empty, "commit", "-q", "--allow-empty", "-m", "c1")
        _git(empty, "tag", "v0.1.0")
        failures = kmaj.verify(self._m(api="0.1.0", runner="0.1.0"), empty)
        self.assertEqual(failures, [f"no kernel of api, runner has {self.PATH}; update SHARED_CONTRACTS"])

    def test_the_workflow_box_and_the_orchestrator_share_the_step_contract(self):
        """OpenAgenticFramework#31: a new workflow box refuses every step of an older orchestrator."""
        old, new = f"0.1.0+{self.c[4]}", f"0.1.0+{self.c[5]}"
        for orchestrator, box in ((old, new), (new, old)):
            m = self._m(**{"api": new, "orchestrator": orchestrator, "box-workflow": box})
            failures = kmaj.verify(m, self.repo)
            self.assertEqual(len(failures), 1, failures)
            self.assertIn(f"exchange {self.STEPS} were built against different texts", failures[0])
        m = self._m(**{"api": new, "orchestrator": new, "box-workflow": new})
        self.assertEqual(kmaj.verify(m, self.repo), [])

    def test_one_piece_alone_is_not_compared(self):
        self.assertEqual(kmaj.verify(self._m(api=f"0.1.0+{self.c[3]}"), self.repo), [])


class KernelFloor(unittest.TestCase):
    """`kernel_floor` (S39): no piece built against an older oaf-kernel reaches compose."""

    FLOORED = GOOD.replace("release: unreleased\n", "release: unreleased\nkernel_floor: 0.2.0\n")
    BOX = f"  box:\n    version: 0.1.0\n    commit: {'c' * 40}\n    kernel: 0.2.0\n"

    def test_pieces_at_the_floor_pass(self):
        self.assertEqual(manifest(self.FLOORED)["kernel_floor"], "0.2.0")
        gen.render(manifest(self.FLOORED))

    def test_a_piece_below_the_floor_is_refused_by_name(self):
        text = self.FLOORED.replace("kernel_floor: 0.2.0", "kernel_floor: 0.10.0")
        with self.assertRaisesRegex(gen.ManifestError, r"kernel_floor 0\.10\.0: api \(0\.2\.0\)"):
            manifest(text)

    def test_versions_compare_as_numbers_not_text(self):
        # "0.10.0" < "0.9.0" as text; a floor of 0.9.0 must still admit a piece at 0.10.0.
        text = self.FLOORED.replace("kernel_floor: 0.2.0", "kernel_floor: 0.9.0").replace(
            "kernel: 0.2.0  # trailing comment", "kernel: 0.10.0")
        manifest(text)

    def test_a_library_piece_below_the_floor_is_refused(self):
        text = (self.FLOORED.replace("kernel_floor: 0.2.0", "kernel_floor: 0.3.0")
                .replace("kernel: 0.2.0  # trailing comment", "kernel: 0.3.0") + self.BOX)
        with self.assertRaisesRegex(gen.ManifestError, r"box \(0\.2\.0\)"):
            manifest(text)

    def test_a_piece_with_no_kernel_is_not_counted(self):
        # ui and postgres carry `kernel: none`; a floor compares only pieces with a version.
        self.assertEqual(manifest(self.FLOORED)["pieces"]["ui"]["kernel"], "none")

    def test_a_malformed_or_repeated_floor_is_refused(self):
        for bad in ("kernel_floor: v0.7.0\n", "kernel_floor: 0.7\n", "kernel_floor: 00.7.0\n", "kernel_floor: 0.2.0\nkernel_floor: 0.2.0\n"):
            with self.subTest(bad=bad), self.assertRaises(gen.ManifestError):
                gen.parse_manifest(GOOD.replace("release: unreleased\n", "release: unreleased\n" + bad))

    def test_the_repository_release_holds_the_slices_3_4_floor(self):
        # The floor is what makes the drift check fail on a piece left behind on oaf-kernel 0.6.0;
        # dropping or lowering it would pass silently, so its value is pinned here.
        m = gen.load(str(ROOT / "release.yaml"))
        self.assertEqual(m.get("kernel_floor"), "0.7.0")

    def test_the_drift_check_fails_on_a_piece_left_behind(self):
        # Planted on a copy: the runner put back on oaf-kernel 0.6.0, the slice 2 build.
        with tempfile.TemporaryDirectory() as tmp:
            text = (ROOT / "release.yaml").read_text()
            planted = re.sub(r"(  runner:\n(?:    .*\n|    #.*\n)*?    kernel: )[0-9][0-9a-f.+]*", r"\g<1>0.6.0", text, count=1)
            self.assertNotEqual(planted, text, "could not plant: no runner kernel line")
            (Path(tmp) / "release.yaml").write_text(planted)
            (Path(tmp) / "engines.json").write_text((ROOT / "engines.json").read_text())
            with self.assertRaisesRegex(gen.ManifestError, r"runner \(0\.6\.0\)"):
                gen.load(str(Path(tmp) / "release.yaml"))


    def test_the_repository_release_runs_every_engine_it_pins(self):
        # glue#77: Engine A beside the minimal engine. Each pinned engine image is pulled and
        # self-tested by its own one-shot, admitted by the runner, and named by the descriptor the
        # api reads, with the same digest in all three places. The runner waits on every engine
        # pull (see OpencodeIsPulledByDefault).
        m = gen.load(str(ROOT / "release.yaml"))
        text = gen.render(m)
        s = services(text)
        self.assertEqual({n for n in gen.ENGINE_PIECES if n in m["pieces"]}, set(gen.ENGINE_PIECES))
        allowed = json.loads(re.search(r"OAF_ALLOWED_BOX_IMAGES: '(.*)'", s["runner"]).group(1))
        for piece, engine_id in gen.ENGINE_PIECES.items():
            with self.subTest(piece=piece):
                image = m["pieces"][piece]["image"]
                self.assertIn(f"    image: {image}\n", s[f"pull-{piece}"])
                self.assertIn('    command: ["--self-test"]\n', s[f"pull-{piece}"])
                waits = f"      pull-{piece}:\n        condition: service_completed_successfully\n"
                self.assertIn(waits, s["runner"])
                self.assertIn(image, allowed)
                entries = [e for e in m["engines"] if e["engine_id"] == engine_id]
                self.assertTrue(entries)
                self.assertEqual({e["image_digest"] for e in entries}, {image})

    def test_the_broker_journal_is_a_volume_of_its_own(self):
        # oaf-runner#78: in-flight spend reservations survive a recreated broker only if its
        # journal directory is a named volume, mounted where the broker writes it, and nowhere else.
        text = gen.render(gen.load(str(ROOT / "release.yaml")))
        s = services(text)
        self.assertIn(gen.BROKER_JOURNAL_VOLUME, top_level_volumes(text))
        self.assertIn(BROKER_JOURNAL_MOUNT, volume_lines(s["broker"]))
        self.assertIn(f"      OAF_BROKER_STATE_DIR: {gen.BROKER_JOURNAL_DIR}", s["broker"])
        self.assertEqual(holders_of(text, gen.BROKER_JOURNAL_VOLUME), {"broker"})


# --------------------------------------------------------------- the topology gate's own checker

def secret(login: str, volume: str = "oaf-secrets", at: str = "/run/oaf/secrets") -> dict:
    """One resolved read-only password-file mount, in the shape Compose 2.40.3 returns."""
    return {"type": "volume", "source": volume, "target": f"{at}/{login}",
            "read_only": True, "volume": {"subpath": login}}


def whole(volume: str, at: str) -> dict:
    return {"type": "volume", "source": volume, "target": at, "volume": {}}


def keys(read_only: bool = False) -> dict:
    """M3's master-key volume, whole: writable for its writer, read-only for a reader."""
    mount = whole("oaf-master-keys", "/run/oaf/master-keys")
    return {**mount, "read_only": True} if read_only else mount


def token(service: str) -> dict:
    """One service's resolved read-only token mount: its own volume, its one file."""
    return {"type": "volume", "source": f"oaf-token-{service}",
            "target": f"{TOKEN_DIR}/{TOKEN_FILE}", "read_only": True,
            "volume": {"subpath": TOKEN_FILE}}


def reads_token() -> dict:
    """The two halves of the token interface that are not a mount, as Compose 2.40.3 resolves them:
    `environment` normalised to a mapping and `depends_on` to a mapping with `required`."""
    return {"environment": {"OAF_SERVICE_TOKEN_FILE": f"{TOKEN_DIR}/{TOKEN_FILE}"},
            "depends_on": {"first-boot": {"condition": "service_completed_successfully",
                                          "required": True}}}


def token_dirs() -> list[dict]:
    """Every token volume, whole: what the two writers hold."""
    return [whole(f"oaf-token-{c}", f"{TOKEN_DIR}/{c}") for c in TOKEN_CALLERS]


def descriptor() -> dict:
    """The engine descriptor's config entry on a service, as Compose 2.40.3 resolves it."""
    return {"source": "engines-descriptor", "target": "/run/oaf/engines.json"}


def descriptor_label() -> dict:
    # Written out, not read from either module (OpenAgenticFramework#607).
    return {"org.openagenticframework.engines-descriptor-sha256": "b" * 64}


def port(published: str, target: int) -> dict:
    return {"mode": "ingress", "host_ip": "0.0.0.0", "target": target,
            "published": published, "protocol": "tcp"}


def socket_mount() -> dict:
    """The runner's engine-socket bind, built fresh.

    A function rather than a module-level dict: `dict(SHARED)` is a shallow copy, so a test that
    reached into the nested `bind` mapping edited every later document in the run. Each test passed
    alone and twenty-three failed together, which is the signature worth remembering.
    """
    return {"type": "bind", "source": SOCKET, "target": SOCKET,
            "bind": {"create_host_path": True}}


def resolved() -> dict:
    """A resolved document for the release that emits every service.

    Written out here, in the shape `docker compose config --format json` returns on Compose 2.40.3
    -- which is what the `Smoke (docker compose)` job's runner has. These tests are about the
    CHECKER's logic, and a document written by the same hand cannot prove what compose does with a
    spelling. That claim belongs to `scripts/check_topology.sh`, which resolves the real files and
    the three planted controls through the real `docker compose config`; it runs in CI and nothing
    here replaces it. What these tests add is the half that needs no container: that each rule
    fires on each violation, and that an output shape the checker does not recognise is a failure
    rather than a quiet pass.
    """
    return {
        "name": "oaf",
        "services": {
            # `user` is modelled from OpenAgenticFramework#211 on: the two key-volume holders
            # start as root to prepare the directory and drop in the entry point, and the rule
            # reads the combination, so a document that omits it is not the one compose resolves.
            "api": {"ports": [port("8000", 8000)], "user": "0:0",
                    "volumes": [secret("oaf_app.password"), secret("oaf_vault_service.password"),
                                secret("oaf_notify.password"), secret("oaf_admission.password"),
                                keys(), token("api")],
                    "configs": [descriptor()], "labels": descriptor_label(), **reads_token()},
            "api-internal": {"user": "0:0",
                             "volumes": [secret("oaf_app.password"),
                                         secret("oaf_vault_service.password"),
                                         secret("oaf_notify.password"),
                                         secret("oaf_admission.password"),
                                         # The `api` identity's token, for get_run_pins
                                         # (oaf-kernel#185). Before the keys, which the key
                                         # tests below replace as the last mount.
                                         token("api"), keys()],
                             **reads_token()},
            "ui": {"ports": [port("8080", 80)]},
            "auth": {"volumes": [secret("oaf_auth.password"), token("auth")], **reads_token()},
            "worker": {"volumes": [secret("oaf_worker.password"), token("worker")],
                       **reads_token()},
            "sweeper": {"volumes": [secret("oaf_sweeper.password")]},
            "runner": {"volumes": [secret("oaf_worker.password"), socket_mount(), token("runner")],
                       "group_add": ["125"], **reads_token()},
            # The broker is service `runner` to every callee, so it reads the runner's token.
            "broker": {"volumes": [secret("oaf_worker.password"), token("runner")],
                       **reads_token()},
            "migrate-api": {"volumes": [secret("oaf_owner.password")]},
            "migrate-runner": {"volumes": [secret("oaf_owner.password")]},
            "migrate-orchestrator": {"volumes": [secret("oaf_owner.password")]},
            "migrate-triggers": {"volumes": [secret("oaf_owner.password")]},
            # oaf-triggers: the api's login, `oaf_worker` for the webhook handler's definers, its
            # own two logins (oaf-triggers#24), and its own token.
            "triggers": {"volumes": [secret("oaf_app.password"), secret("oaf_worker.password"),
                                     secret("oaf_triggers_worker.password"),
                                     secret("oaf_triggers_maintenance.password"),
                                     token("triggers")], **reads_token()},
            # The orchestrator's two processes share ONE token, the `orchestrator` identity's.
            "orchestrator": {"volumes": [secret("oaf_app.password"), token("orchestrator")],
                             "configs": [descriptor()], "labels": descriptor_label(), **reads_token()},
            "orchestrator-worker": {"volumes": [secret("oaf_worker.password"),
                                                token("orchestrator")],
                                    "configs": [descriptor()], "labels": descriptor_label(), **reads_token()},
            "pull-engines-minimal": {"command": ["--self-test"], "network_mode": "none"},
            # glue#506: the one service with a tmpfs, and it mounts nothing.
            "pull-box-workflow": {"command": ["oaf-box-diagnostic", "--self-test"],
                                  "network_mode": "none", "read_only": True,
                                  "tmpfs": ["/tmp:rw,noexec,nosuid,nodev,size=64m,mode=0700,uid=10001"]},
            "first-boot": {"volumes": [secret("oaf_firstboot.password"), *token_dirs()]},
            "postgres": {"volumes": [whole("pgdata", "/var/lib/postgresql/data"),
                                     secret("postgres.password", "pg-admin", "/run/oaf/pg-admin")]},
            "bootstrap": {"volumes": [secret("bootstrap-admin.password", "pg-admin",
                                             "/run/oaf/pg-admin"),
                                      whole("oaf-secrets", "/run/oaf/secrets")]},
            "secrets-init": {"user": "0:0",
                             "volumes": [whole("pg-admin", "/run/oaf/pg-admin"),
                                         whole("oaf-secrets", "/run/oaf/secrets"),
                                         *token_dirs()]},
        },
        "volumes": {"oaf-secrets": {"name": "oaf_oaf-secrets"},
                    "oaf-master-keys": {"name": "oaf_oaf-master-keys"},
                    "pg-admin": {"name": "oaf_pg-admin"},
                    "pgdata": {"name": "oaf_pgdata"},
                    **{f"oaf-token-{c}": {"name": f"oaf_oaf-token-{c}"} for c in TOKEN_CALLERS}},
        # Measured on Compose 2.40.3: an inline config resolves to its `name` and `content`.
        "configs": {"engines-descriptor": {"name": "oaf_engines-descriptor",
                                           "content": '{"engines": []}'}},
    }


class Topology(unittest.TestCase):
    """`scripts/check_topology.py`: every rule fires, and an unreadable shape fails."""

    def failures(self, doc: dict) -> list[str]:
        return topo.failures(doc)

    # The three rule names, written out. Read from `topo.RULES` they would agree with every value
    # that tuple could hold, so deleting a rule from the module and from the mapping together would
    # pass -- which is the one thing these assertions exist to prevent.
    THREE_RULES = ("rule 1 (published ports)", "rule 2 (engine socket)", "rule 3 (one secret each)")

    def test_check_names_every_rule_it_claims_to_run(self):
        # The mapping `check` returns is what distinguishes "this rule found nothing" from "this
        # rule was not run". Deleting a rule from it must be visible here and in the exit code,
        # not printed as a PASS for that rule.
        self.assertEqual(sorted(topo.check(resolved())), sorted(self.THREE_RULES))
        self.assertEqual(sorted(topo.RULES), sorted(self.THREE_RULES))

    def rules(self, doc: dict) -> set[str]:
        """Which rule numbers reported a failure."""
        return {line.split()[2] for line in self.failures(doc)}

    def unreadable(self, doc: dict) -> str:
        with self.assertRaises(topo.Unreadable) as caught:
            topo.check(doc)
        return str(caught.exception)

    # ------------------------------------------------------------------ the legitimate document

    def test_the_legitimate_document_passes(self):
        self.assertEqual(self.failures(resolved()), [])

    def test_the_one_shot_holding_it_again_fails_FOR_NOT_BEING_A_HOLDER(self):
        """The allowlist removal, asserted on the message that is specific to it.

        `secrets-init` is root, so putting the key volume back on it trips the root rule as well,
        and `check_topology.sh` reads only the rule number -- so control 19 would stay red even if
        the `WHOLE_VOLUME` row came back. Only the "may not touch it" message separates the two,
        and that is this ticket's actual deliverable.
        """
        doc = resolved()
        doc["services"]["secrets-init"]["volumes"].append(keys())
        self.assertEqual(self.rules(doc), {"3"})
        text = "\n".join(self.failures(doc))
        self.assertIn("secrets-init mounts oaf-master-keys", text)
        self.assertIn("may not touch it", text)

    def test_a_third_service_taking_root_over_the_key_volume_fails_AS_root(self):
        """The root half of the rule, asserted on its MESSAGE and not on rule 3 going red.

        A third service holding this volume already fails for being in none of the secret tables,
        so a control that only checks "rule 3 failed" passes whether the root half fires or not --
        and a mutation sweep proved it: removing the root check left every control still red. The
        message is the only thing that distinguishes the two, so it is what this asserts.

        The mirror is the legitimate document, where `secrets-init` is root and holds no key volume
        and passes: the rule is about the COMBINATION, not about root.
        """
        doc = resolved()
        doc["services"]["worker"]["user"] = "0:0"
        doc["services"]["worker"]["volumes"].append(keys())
        self.assertEqual(self.rules(doc), {"3"})
        text = "\n".join(self.failures(doc))
        self.assertIn("worker holds oaf-master-keys as root", text)
        self.assertIn("only api and api-internal may", text)

    def test_a_key_volume_holder_that_is_not_root_fails(self):
        """The direction that breaks an install rather than widening it.

        A fresh named volume is root-owned, so a holder that does not start as root cannot prepare
        the key directory and its entry point refuses. `api-internal` can reach a fresh volume
        before `api` does -- it waits only on `migrate-api` -- so a gate that checked only `api`
        would pass a shape that breaks a clean install.
        """
        for name in ("api", "api-internal"):
            with self.subTest(service=name):
                doc = resolved()
                doc["services"][name]["user"] = "10001:10001"
                self.assertEqual(self.rules(doc), {"3"})
                self.assertIn(f"{name} holds oaf-master-keys and is not root",
                              "\n".join(self.failures(doc)))

    def test_root_is_read_by_uid_and_a_user_NAME_is_refused(self):
        """`user` may be "0", "0:0", "root" or "root:root", and comparing against one spelling is a
        check on one spelling of the same fact. A name cannot be resolved against the image's
        passwd database from this document, so it is refused rather than guessed at -- it may well
        BE root."""
        for spelling in ("0", "0:0", "0:10001"):
            with self.subTest(user=spelling):
                doc = resolved()
                doc["services"]["worker"]["user"] = spelling
                doc["services"]["worker"]["volumes"].append(keys())
                self.assertIn("worker holds oaf-master-keys as root",
                              "\n".join(self.failures(doc)))
        for name in ("root", "root:root", "oaf"):
            with self.subTest(user=name):
                doc = resolved()
                doc["services"]["worker"]["user"] = name
                doc["services"]["worker"]["volumes"].append(keys())
                self.assertIn("names a user rather than a uid", self.unreadable(doc))
        # An INTEGER, which is how a bare `user: 0` resolves, and the branch a string-only test
        # leaves unread.
        doc = resolved()
        doc["services"]["worker"]["user"] = 0
        doc["services"]["worker"]["volumes"].append(keys())
        self.assertIn("worker holds oaf-master-keys as root", "\n".join(self.failures(doc)))
        # And NO `user` key at all, which is not root and so fails the holder half.
        doc = resolved()
        del doc["services"]["api-internal"]["user"]
        self.assertIn("api-internal holds oaf-master-keys and is not root",
                      "\n".join(self.failures(doc)))
        # A shape that is neither, which cannot be read and so must be refused.
        doc = resolved()
        doc["services"]["worker"]["user"] = ["0", "0"]
        doc["services"]["worker"]["volumes"].append(keys())
        self.assertIn("is neither a string nor a number", self.unreadable(doc))

    def test_every_control_fixture_is_wired_into_the_gate(self):
        """A control nobody runs is not a control.

        Found by a mutation sweep: deleting a control's line from `check_topology.sh` was caught by
        nothing at all, so the controls this repository relies on could be unwired one at a time in
        silence. Both directions, because either alone is half a check: every fixture on disk is
        referenced, and every path referenced exists. No count is written here -- the set is read
        from disk, and a number in a docstring is one more thing to go stale.
        """
        script = (ROOT / "scripts" / "check_topology.sh").read_text()
        on_disk = {p.name for p in (ROOT / "tests" / "fixtures" / "topology").glob("control-*.yaml")}
        self.assertTrue(on_disk, "no control fixtures found, so this test checked nothing")
        referenced = set(re.findall(r"control-[0-9a-z-]+\.yaml", script))
        self.assertEqual(on_disk - referenced, set(),
                         "a control fixture exists that the gate never runs")
        self.assertEqual(referenced - on_disk, set(),
                         "the gate references a control fixture that is not on disk")

    def test_the_listener_holding_the_key_volume_read_only_fails(self):
        # The image's entry point refuses a read-only key directory, so this shape does not start.
        doc = resolved()
        doc["services"]["api-internal"]["volumes"][-1] = keys(read_only=True)
        self.assertEqual(self.rules(doc), {"3"})
        self.assertIn("api-internal populates oaf-master-keys and mounts it read-only",
                      "\n".join(self.failures(doc)))

    def test_the_listener_holding_the_key_volume_by_subpath_fails(self):
        doc = resolved()
        doc["services"]["api-internal"]["volumes"][-1] = {**keys(), "volume": {"subpath": "key-1"}}
        self.assertEqual(self.rules(doc), {"3"})

    def test_a_release_that_emits_none_of_the_five_passes(self):
        doc = resolved()
        for gone in ("api-internal", "auth", "first-boot", "worker", "sweeper", "runner", "broker",
                     "migrate-orchestrator", "orchestrator", "orchestrator-worker",
                     "migrate-triggers", "triggers"):
            del doc["services"][gone]
        # No writer, so no token: the two are gated together, and `api` keeps its login file only.
        for holder in ("api", "secrets-init"):
            doc["services"][holder]["volumes"] = [
                m for m in doc["services"][holder]["volumes"]
                if not str(m.get("source", "")).startswith("oaf-token-")]
        for key in ("environment", "depends_on"):
            doc["services"]["api"].pop(key, None)
        for caller in TOKEN_CALLERS:
            del doc["volumes"][f"oaf-token-{caller}"]
        self.assertEqual(self.failures(doc), [])

    def test_the_listener_without_the_api_token_fails(self):
        # oaf-kernel#185: emitted beside the writer, the internal listener holds the `api` token,
        # or get_run_pins cannot be called and every package mount answers 503.
        doc = resolved()
        doc["services"]["api-internal"]["volumes"] = [
            m for m in doc["services"]["api-internal"]["volumes"]
            if m.get("source") != "oaf-token-api"]
        self.assertEqual(self.rules(doc), {"3"})
        self.assertIn("api-internal mounts oaf-token-api", "\n".join(self.failures(doc)))

    def test_the_api_token_without_the_api_fails_even_beside_the_listener(self):
        # The optional reader does not stand in for the required one.
        doc = resolved()
        doc["services"]["api"]["volumes"] = [
            m for m in doc["services"]["api"]["volumes"] if m.get("source") != "oaf-token-api"]
        del doc["services"]["api"]
        self.assertIn("the processes of one service identity appear together",
                      "\n".join(self.failures(doc)))

    def test_the_listener_holding_a_second_password_file_fails(self):
        # It is in rule 3's tables as `oaf_app.password` and nothing else: a second file on the
        # process that answers every internal call is what this rule is for.
        doc = resolved()
        doc["services"]["api-internal"]["volumes"].append(secret("oaf_auth.password"))
        self.assertEqual(self.rules(doc), {"3"})

    # ------------------------------------------------------------------------ rule 1: host ports

    def test_a_published_port_on_another_service_fails(self):
        doc = resolved()
        doc["services"]["worker"]["ports"] = [port("9999", 9999)]
        self.assertEqual(self.rules(doc), {"1"})

    def test_a_publisher_that_publishes_nothing_fails(self):
        doc = resolved()
        del doc["services"]["api"]["ports"]
        self.assertEqual(self.rules(doc), {"1"})

    # --------------------------------------------------------------------- rule 2: the socket

    def test_the_socket_on_a_second_service_fails(self):
        doc = resolved()
        doc["services"]["postgres"]["volumes"].append(socket_mount())
        self.assertEqual(self.rules(doc), {"2"})

    def test_every_bind_but_the_engine_socket_is_refused(self):
        # The route the third round found, and the reason this is a refusal rather than a rule: a
        # bind of the engine's own volume storage IS every login's password file, and it mentions no
        # volume, so rule 3 -- which reads `type: volume` mounts -- never saw it. Measured: it
        # passed all three rules. A bind's source is a host path and this document says nothing
        # about what is under it, so only the one bind the install uses is read at all.
        for source in ("/var/lib/docker/volumes/oaf_oaf-secrets/_data", "/var/lib/docker",
                       "/var", "/var/run", "/", "/etc", "/var/runner", "/va"):
            with self.subTest(source=source):
                doc = resolved()
                doc["services"]["ui"]["volumes"] = [
                    {"type": "bind", "source": source, "target": "/loot"}]
                self.assertIn("binds the host path", self.unreadable(doc))

    def test_a_bind_source_this_check_cannot_compare_is_refused(self):
        # A relative source cannot be compared to an absolute path without a filesystem this check
        # is not looking at; `/var/../run` IS the socket's directory; and `//var/run` holds an empty
        # component that Linux collapses and a string comparison does not. An earlier version
        # returned False for all of them, which reads as "no socket here".
        for source in ("relative/path", "/var/../run", "/var/run/./docker.sock", ".",
                       "//var/run", "/var//run/docker.sock"):
            with self.subTest(source=source):
                doc = resolved()
                doc["services"]["ui"]["volumes"] = [
                    {"type": "bind", "source": source, "target": "/loot"}]
                self.assertIn("cannot compare", self.unreadable(doc))

    def test_either_spelling_of_the_engine_socket_is_the_same_socket(self):
        # `/var/run` is a symlink to `/run`, read from the box the Smoke job runs on, so
        # `/run/docker.sock` is the same socket and a bind of it is the same route in. Both are
        # allowed binds, and both make a second holder fail rule 2.
        for source in ("/var/run/docker.sock", "/run/docker.sock", "/var/run/docker.sock/"):
            with self.subTest(source=source):
                doc = resolved()
                doc["services"]["postgres"]["volumes"].append(
                    {"type": "bind", "source": source, "target": "/loot"})
                self.assertEqual(self.rules(doc), {"2"})

    def test_the_socket_missing_from_the_runner_fails(self):
        doc = resolved()
        # Its login file and its token stay: removing those too would fail rule 3 as well, and the
        # assertion below would then pass without rule 2 having been exercised at all.
        doc["services"]["runner"]["volumes"] = [secret("oaf_worker.password"), token("runner")]
        self.assertEqual(self.rules(doc), {"2"})

    # ------------------------------------------------------- rule 3: one login, one file, each

    def test_a_volume_alias_resolving_to_the_secrets_volume_fails(self):
        # The spelling no text assertion can reach: a second top-level key whose explicit `name:`
        # is the same underlying volume. The service's own mount stays in place, so every
        # presence-only assertion still passes.
        doc = resolved()
        doc["volumes"]["loot"] = {"name": "oaf_oaf-secrets"}
        doc["services"]["auth"]["volumes"].append(whole("loot", "/loot"))
        self.assertEqual(self.rules(doc), {"3"})
        self.assertIn("loot", self.failures(doc)[0])

    def test_an_alias_of_a_different_volume_is_not_the_secrets_volume(self):
        # The other direction, or the rule would fire on any second key at all: an explicit `name:`
        # is used verbatim, so an unprefixed `oaf-secrets` is a DIFFERENT volume.
        doc = resolved()
        doc["volumes"]["loot"] = {"name": "oaf-secrets"}
        doc["services"]["auth"]["volumes"].append(whole("loot", "/loot"))
        self.assertEqual(self.failures(doc), [])

    def test_the_whole_secrets_volume_on_a_service_that_may_not_see_it_fails(self):
        doc = resolved()
        doc["services"]["ui"]["volumes"] = [whole("oaf-secrets", "/loot")]
        self.assertEqual(self.rules(doc), {"3"})

    def test_a_second_mount_of_the_secrets_volume_fails(self):
        doc = resolved()
        doc["services"]["auth"]["volumes"].append(whole("oaf-secrets", "/run/all-secrets"))
        self.assertEqual(self.rules(doc), {"3"})

    def test_a_service_holding_another_logins_file_fails(self):
        doc = resolved()
        doc["services"]["auth"]["volumes"] = [secret("oaf_owner.password")]
        self.assertEqual(self.rules(doc), {"3"})

    def test_a_password_file_not_mounted_read_only_fails(self):
        doc = resolved()
        del doc["services"]["auth"]["volumes"][0]["read_only"]
        self.assertEqual(self.rules(doc), {"3"})
        doc["services"]["auth"]["volumes"][0]["read_only"] = "true"  # not the boolean
        self.assertEqual(self.rules(doc), {"3"})

    def test_a_service_with_no_password_file_at_all_fails(self):
        doc = resolved()
        doc["services"]["sweeper"]["volumes"] = []
        self.assertEqual(self.rules(doc), {"3"})

    def test_a_populator_given_a_subpath_fails(self):
        # `secrets-init` writes every login's file, so it holds the volume whole. A subpath there
        # means it is writing into one file's place.
        doc = resolved()
        doc["services"]["secrets-init"]["volumes"][1]["volume"] = {"subpath": "oaf_app.password"}
        self.assertEqual(self.rules(doc), {"3"})

    def test_a_service_in_none_of_the_tables_fails(self):
        doc = resolved()
        doc["services"]["extra"] = {"volumes": []}
        self.assertEqual(self.rules(doc), {"3"})
        self.assertIn("undecided", self.failures(doc)[0])

    # ------------------------------------------- rule 3: one service token each, and its writer

    def test_a_second_service_holding_another_s_token_fails(self):
        # The whole point of a volume per token: `worker` keeps its own, so every presence-only
        # assertion still passes, and it now also sees `auth`'s. At a target of its own, because
        # every token is mounted at the same path -- the shadowing case is the test below.
        doc = resolved()
        doc["services"]["worker"]["volumes"].append(
            {"type": "volume", "source": "oaf-token-auth", "target": f"{TOKEN_DIR}/auth.token",
             "read_only": True, "volume": {"subpath": TOKEN_FILE}})
        failures = self.failures(doc)
        self.assertEqual(self.rules(doc), {"3"})
        self.assertIn("may not touch it", " ".join(failures))

    def test_another_s_token_at_the_same_path_is_refused_rather_than_read(self):
        # Every token is mounted at the same path, so a second one sits exactly on top of the
        # first. Which of the two the service would then see is not in a resolved document, and
        # both halves of this rule read presence -- so the only honest answer is that it cannot be
        # read, and the gate fails on the refusal.
        doc = resolved()
        doc["services"]["worker"]["volumes"].append(token("auth"))
        self.assertIn("sit one at or under the other", self.unreadable(doc))

    # glue#506: the workflow box image's one-shot verifies its built-ins into a private /tmp.
    TMP = "/tmp:rw,noexec,nosuid,nodev,size=64m,mode=0700,uid=10001"

    def test_a_tmpfs_on_a_service_that_mounts_nothing_is_read(self):
        doc = resolved()
        doc["services"]["pull-box-workflow"] = {
            "image": "x", "command": ["oaf-box-diagnostic", "--self-test"], "entrypoint": None,
            "network_mode": "none", "read_only": True, "restart": "no", "tmpfs": [self.TMP]}
        self.assertEqual(self.failures(doc), [])

    def test_a_tmpfs_beside_a_mount_is_refused_rather_than_read(self):
        # The one thing a tmpfs does to a route is shadow another mount, and the nesting check
        # reads `volumes`, not `tmpfs`: so a tmpfs is read only where there is nothing to shadow.
        for key, value in (("volumes", [token("worker")]), ("configs", [{"source": "engines"}])):
            with self.subTest(key=key):
                doc = resolved()
                doc["services"]["worker"]["tmpfs"] = [self.TMP]
                doc["services"]["worker"].setdefault(key, value)
                self.assertIn("carries tmpfs beside a mount", self.unreadable(doc))

    # OpenAgenticFramework#607: the descriptor's holders carry its digest as a label.
    DIGEST = "a" * 64

    def test_the_descriptor_label_is_spelled_once(self):
        self.assertEqual(topo.DESCRIPTOR_LABEL, gen.DESCRIPTOR_LABEL)

    def test_the_descriptor_digest_on_a_config_holder_is_read(self):
        doc = resolved()
        doc["services"]["api"]["configs"] = [{"source": "engines-descriptor",
                                              "target": "/run/oaf/engines.json"}]
        doc["services"]["api"]["labels"] = {topo.DESCRIPTOR_LABEL: self.DIGEST}
        self.assertEqual(self.failures(doc), [])

    def test_any_other_label_is_refused_rather_than_read(self):
        # Labels are how the runner finds the broker; a second "broker" stops every box.
        for labels in ({"com.docker.compose.service": "broker"},
                       {topo.DESCRIPTOR_LABEL: self.DIGEST, "com.docker.compose.service": "broker"}):
            with self.subTest(labels=labels):
                doc = resolved()
                doc["services"]["api"]["configs"] = [{"source": "engines-descriptor",
                                                      "target": "/run/oaf/engines.json"}]
                doc["services"]["api"]["labels"] = labels
                self.assertIn("carries com.docker.compose.service", self.unreadable(doc))

    def test_a_descriptor_label_that_is_not_a_digest_or_holds_nothing_is_refused(self):
        cases = (({topo.DESCRIPTOR_LABEL: "x"}, True, "is not a sha256 hex digest"),
                 ({topo.DESCRIPTOR_LABEL: self.DIGEST.upper()}, True, "is not a sha256 hex digest"),
                 ([f"{topo.DESCRIPTOR_LABEL}={self.DIGEST}"], True, "is not a mapping"),
                 ({topo.DESCRIPTOR_LABEL: self.DIGEST}, False, "mounts no config"))
        for labels, holds, want in cases:
            with self.subTest(labels=labels, holds=holds):
                doc = resolved()
                if holds:
                    doc["services"]["api"]["configs"] = [{"source": "engines-descriptor",
                                                          "target": "/run/oaf/engines.json"}]
                else:
                    doc["services"]["api"].pop("configs", None)
                doc["services"]["api"]["labels"] = labels
                self.assertIn(want, self.unreadable(doc))

    def test_a_tmpfs_that_is_not_a_list_of_paths_is_refused(self):
        for value in ("/tmp", [""], [{"target": "/tmp"}]):
            with self.subTest(value=value):
                doc = resolved()
                doc["services"]["ui"]["tmpfs"] = value
                self.assertIn("is not a list of paths", self.unreadable(doc))

    def test_a_caller_emitted_with_no_token_at_all_fails(self):
        # The backstop for the generator's manifest guard, and deliberately not derived from it: a
        # check that relies on the code it is checking agrees with every value that code could
        # hold, so relaxing or losing that guard would otherwise defeat this rule in silence. The
        # document is internally consistent -- no writer, no token volumes, nothing claiming a
        # token -- and `auth` cannot sign anybody in.
        doc = resolved()
        del doc["services"]["first-boot"]
        for name in ("api", "api-internal", "auth", "worker", "runner", "broker", "orchestrator",
                     "orchestrator-worker", "triggers", "secrets-init"):
            doc["services"][name]["volumes"] = [
                m for m in doc["services"][name]["volumes"]
                if not str(m.get("source", "")).startswith("oaf-token-")]
            for key in ("environment", "depends_on"):
                doc["services"][name].pop(key, None)
        for caller in TOKEN_CALLERS:
            del doc["volumes"][f"oaf-token-{caller}"]
        failures = self.failures(doc)
        self.assertEqual(self.rules(doc), {"3"})
        # One line per service that must hold one, and `api` is not one of them.
        self.assertEqual(len(failures), len(topo.TOKEN_REQUIRED), failures)
        self.assertEqual(topo.TOKEN_REQUIRED,
                         ("auth", "worker", "runner", "broker", "orchestrator",
                          "orchestrator-worker", "triggers"))
        for line in failures:
            self.assertIn("holds no service token", line)

    def test_the_runner_emitted_with_no_token_fails(self):
        # The runner alone, with every other caller holding its own: oaf-runner v0.1.0 refuses to
        # start without `OAF_SERVICE_TOKEN_FILE`, because its allowlist audits through M13 on the
        # internal listener. Its volume, its setting and its wait on the writer all go, so the
        # document is consistent and only "a runner holds no token" is left for the rule to see.
        doc = resolved()
        doc["services"]["runner"]["volumes"] = [secret("oaf_worker.password"), socket_mount()]
        for key in ("environment", "depends_on"):
            doc["services"]["runner"].pop(key, None)
        # The broker holds the same identity's token, so it is stripped the same way; its own
        # line is the all-callers test's business, and this one counts only the runner's.
        doc["services"]["broker"]["volumes"] = [secret("oaf_worker.password")]
        for key in ("environment", "depends_on"):
            doc["services"]["broker"].pop(key, None)
        for holder in ("secrets-init", "first-boot"):
            doc["services"][holder]["volumes"] = [
                m for m in doc["services"][holder]["volumes"]
                if m.get("source") != "oaf-token-runner"]
        del doc["volumes"]["oaf-token-runner"]
        failures = self.failures(doc)
        self.assertEqual(self.rules(doc), {"3"})
        # Three lines, all about the `runner` identity: the writer is emitted, so a reader without
        # its volume is also the volume rule's business, and the broker presents the same token.
        # The one this control is for is the runner's own, and the isolated proof of it -- no
        # writer, so no volume rule -- is the all-callers test above.
        self.assertEqual(len(failures), 3, failures)
        self.assertTrue(all("runner" in line or "broker" in line for line in failures), failures)
        self.assertIn("runner is emitted and holds no service token", " ".join(failures))

    def test_a_token_volume_with_no_reader_fails(self):
        # A secret nothing reads. The service is gone and its volume was left behind.
        doc = resolved()
        del doc["services"]["auth"]
        self.assertEqual(self.rules(doc), {"3"})

    def test_a_reader_with_no_token_volume_fails(self):
        # The other direction, and the one that breaks an install: the subpath names a file no
        # volume holds, so `up -d` exits 1 with that service never started.
        doc = resolved()
        del doc["volumes"]["oaf-token-auth"]
        doc["services"]["auth"]["volumes"] = [secret("oaf_auth.password")]
        for holder in ("secrets-init", "first-boot"):
            doc["services"][holder]["volumes"] = [
                m for m in doc["services"][holder]["volumes"] if m.get("source") != "oaf-token-auth"]
        self.assertEqual(self.rules(doc), {"3"})

    def test_a_token_declared_without_its_writer_fails(self):
        # The gate itself. Every token volume is declared and mounted exactly as it should be, and
        # nothing has generated a token or registered a hash -- which is the state this ticket
        # exists to make impossible, so the checker has to see it.
        doc = resolved()
        del doc["services"]["first-boot"]
        failures = self.failures(doc)
        self.assertEqual(self.rules(doc), {"3"})
        self.assertEqual(len(failures), len(TOKEN_CALLERS), failures)
        for line in failures:
            self.assertIn("first-boot is absent", line)

    def test_a_token_mounted_whole_rather_than_by_subpath_fails(self):
        # The volume holds one file today, so a whole mount looks equivalent -- and it hands the
        # service a writable directory in the volume its token lives in.
        doc = resolved()
        doc["services"]["api"]["volumes"] = [secret("oaf_app.password"),
                                             whole("oaf-token-api", TOKEN_DIR)]
        self.assertEqual(self.rules(doc), {"3"})

    def test_a_writable_token_fails(self):
        doc = resolved()
        doc["services"]["api"]["volumes"][1]["read_only"] = False
        self.assertEqual(self.rules(doc), {"3"})

    def test_the_writer_holding_a_token_read_only_fails(self):
        # It has to create the file every reader then mounts, so read-only here is an install that
        # does not come up rather than a tighter one.
        doc = resolved()
        for mount in doc["services"]["first-boot"]["volumes"]:
            if mount.get("source") == "oaf-token-api":
                mount["read_only"] = True
        self.assertEqual(self.rules(doc), {"3"})

    def test_the_writer_holding_one_token_by_subpath_fails(self):
        # It writes the file, so it cannot be handed the file: a subpath mount of a path the
        # volume does not hold yet is what breaks the install this service exists to set up.
        doc = resolved()
        doc["services"]["first-boot"]["volumes"] = [
            token("api") if m.get("source") == "oaf-token-api" else m
            for m in doc["services"]["first-boot"]["volumes"]]
        self.assertEqual(self.rules(doc), {"3"})

    def test_a_token_volume_this_check_does_not_name_is_refused(self):
        # The one place where the set of names in a resolved document grows by itself. Measured
        # before this refusal existed: `oaf-token-sweeper`, declared and mounted whole and writable
        # on two services with no writer holding it, PASSED all three rules -- every property this
        # check asserts about a token was simply never asked about it.
        doc = resolved()
        doc["volumes"]["oaf-token-sweeper"] = {"name": "oaf_oaf-token-sweeper"}
        doc["services"]["ui"]["volumes"] = [whole("oaf-token-sweeper", TOKEN_DIR)]
        self.assertIn("oaf-token-* family", self.unreadable(doc))
        # And under an alias: a key with no prefix whose resolved `name` has one is the same
        # volume, and the key is the only half the generator controls.
        doc = resolved()
        doc["volumes"]["loot"] = {"name": "oaf_oaf-token-sweeper"}
        doc["services"]["ui"]["volumes"] = [whole("loot", TOKEN_DIR)]
        self.assertIn("oaf-token-* family", self.unreadable(doc))
        # But an alias of a member it DOES name is answered rather than declined: rule 3 attributes
        # the mount and says which service may not touch it, which is the more useful failure.
        doc = resolved()
        doc["volumes"]["loot"] = {"name": doc["volumes"]["oaf-token-auth"]["name"]}
        doc["services"]["ui"]["volumes"] = [whole("loot", TOKEN_DIR)]
        self.assertEqual(self.rules(doc), {"3"})
        self.assertIn("may not touch it", " ".join(self.failures(doc)))
        # And the four it does name are all in the family, so the prefix covers the table.
        for service, volume in topo.TOKEN_VOLUME.items():
            with self.subTest(service=service):
                self.assertTrue(volume.startswith(topo.TOKEN_PREFIX), volume)

    def test_a_reader_naming_a_token_file_it_does_not_hold_fails(self):
        # The half no mount assertion can see: the mount is right and the setting is not, so the
        # service reads a path nothing mounts and restart-loops inside a correct topology.
        doc = resolved()
        doc["services"]["api"]["environment"]["OAF_SERVICE_TOKEN_FILE"] = f"{TOKEN_DIR}/api.token"
        self.assertEqual(self.rules(doc), {"3"})

    def test_a_reader_that_sets_no_token_file_fails(self):
        doc = resolved()
        del doc["services"]["auth"]["environment"]["OAF_SERVICE_TOKEN_FILE"]
        self.assertEqual(self.rules(doc), {"3"})

    def test_a_service_naming_a_token_file_it_has_no_volume_for_fails(self):
        # The opposite direction: `sweeper` holds no token volume and claims to read one, which is
        # either a mount that was removed or a service that was never given one.
        doc = resolved()
        doc["services"]["sweeper"]["environment"] = {
            "OAF_SERVICE_TOKEN_FILE": f"{TOKEN_DIR}/{TOKEN_FILE}"}
        self.assertEqual(self.rules(doc), {"3"})

    def test_a_reader_that_does_not_wait_for_the_writer_fails(self):
        # Three shapes, because each is a different way to start before the token exists.
        for label, mutate in (
            ("no dependency", lambda s: s.pop("depends_on")),
            ("the wrong condition", lambda s: s["depends_on"]["first-boot"].update(
                {"condition": "service_started"})),
            ("not required", lambda s: s["depends_on"]["first-boot"].update({"required": False})),
        ):
            with self.subTest(shape=label):
                doc = resolved()
                mutate(doc["services"]["worker"])
                self.assertEqual(self.rules(doc), {"3"})

    def test_an_environment_or_depends_on_that_is_not_a_mapping_is_refused(self):
        # Compose normalises both to a mapping; a document where it did not is one this check
        # cannot read, not one with nothing set.
        for key in ("environment", "depends_on"):
            with self.subTest(key=key):
                doc = resolved()
                doc["services"]["api"][key] = ["OAF_SERVICE_TOKEN_FILE=/x"]
                self.assertIn("not a mapping", self.unreadable(doc))

    def test_a_missing_secret_volume_is_a_failure_not_a_pass(self):
        # Every service could be clean because the volume is not there to mount. That is "the rule
        # was not checked", which fails -- and the case has to be isolated to be tested at all: in
        # the document above, removing `pg-admin` also leaves `postgres` holding no password file,
        # so the rule fails for THAT reason and proves nothing about this one. So: a document with
        # only the two services that touch neither.
        api = dict(resolved()["services"]["api"])
        # Its login file only: this document has no token writer, so declaring a token volume here
        # would fail the rule for that reason instead of the one under test.
        api["volumes"] = [secret("oaf_app.password")]
        for key in ("environment", "depends_on", "configs", "labels"):
            api.pop(key, None)
        doc = {"services": {"api": api, "ui": resolved()["services"]["ui"]},
               "volumes": {"oaf-secrets": {"name": "oaf_oaf-secrets"}}}
        self.assertEqual(self.rules(doc), {"3"})
        self.assertIn("no top-level volume pg-admin", self.failures(doc)[0])
        # And with both volumes present it is clean, so the failure above is the missing volume and
        # not the two-service document. (A `--host` slice that legitimately holds neither volume --
        # phase 2's Task 12 -- has to teach this check about slices; it is not waved through.)
        doc["volumes"]["pg-admin"] = {"name": "oaf_pg-admin"}
        self.assertEqual(self.failures(doc), [])

    def test_a_populator_mounting_its_volume_read_only_fails(self):
        # It writes the files every other service reads, so read-only here is an install that does
        # not come up -- and the comment on WHOLE_VOLUME says read-write, which has to be true.
        doc = resolved()
        doc["services"]["secrets-init"]["volumes"][1]["read_only"] = True
        self.assertEqual(self.rules(doc), {"3"})

    # ----------------------------------- routes in that none of the three rules' own fields name

    def test_host_networking_fails_rule_1_although_there_is_no_ports_key(self):
        # `network_mode: host` puts every listener on the host's ports with no `ports:` to read.
        doc = resolved()
        doc["services"]["secrets-init"]["network_mode"] = "host"
        self.assertEqual(self.rules(doc), {"1"})
        # `none` is what the install uses and must stay clean.
        doc["services"]["secrets-init"]["network_mode"] = "none"
        self.assertEqual(self.failures(doc), [])

    def test_a_key_this_check_does_not_model_is_refused(self):
        # The inversion, and the reason for it: seven routes into a container were found across
        # three review rounds, each a field none of the three rules reads, and the round that was
        # asked whether any were left found the eighth. `docker compose config` emits only the keys
        # that are SET, so the set of keys in a resolved document is bounded -- measured as exactly
        # SERVICE_KEYS over both documents -- and an unmodelled key is refused whatever it holds.
        # Each value below was measured to survive resolution as its own field.
        for field, value in (("volumes_from", ["bootstrap"]),
                             ("secrets", [{"source": "planted", "target": "/loot"}]),
                             ("devices", ["/dev/sda:/dev/sda"]),
                             ("device_cgroup_rules", ["c 8:0 rwm"]),
                             ("cap_add", ["SYS_PTRACE"]),
                             ("privileged", True),
                             ("pid", "service:runner"),
                             ("ipc", "service:runner"),
                             ("userns_mode", "host"),
                             ("tmpfs", ["/var/run"]),
                             ("something_invented_later", "x")):
            with self.subTest(field=field):
                doc = resolved()
                doc["services"]["sweeper"][field] = value
                self.assertIn(field, self.unreadable(doc))

    def test_a_group_added_to_any_service_but_the_runner_fails_rule_2(self):
        doc = resolved()
        doc["services"]["broker"]["group_add"] = ["125"]
        self.assertEqual(self.rules(doc), {"2"})
        self.assertIn("broker adds a group (group_add)", "\n".join(self.failures(doc)))

    def test_a_key_is_refused_whatever_it_holds(self):
        # An allowlist does not care about the value, which is what makes it bounded. The earlier
        # denylist tested each field's value for emptiness, and `0 == False` in Python let a numeric
        # `0` read as "not set" -- a whole class of question this no longer asks.
        for value in (True, False, None, [], {}, 0, "", "host"):
            with self.subTest(value=value):
                doc = resolved()
                doc["services"]["sweeper"]["privileged"] = value
                self.assertIn("privileged", self.unreadable(doc))

    def test_the_legitimate_documents_keys_are_exactly_the_allowlist(self):
        # The other direction, and the one that would make this refusal useless if it were wrong: a
        # document built from the keys the generator emits must pass. Written out here rather than
        # read from the module, so widening the allowlist does not widen this test with it.
        # `configs` since the thin slice (the engine descriptor), on both levels; what it may
        # hold is narrowed by `CONFIG_KEYS` and `SERVICE_CONFIG_KEYS`, tested below. `read_only`
        # since the worker and the sweeper run on a read-only root (glue#36). `deploy` since the run
        # worker is replicated (glue#460): what it may hold is narrowed by `DEPLOY_KEYS` just below,
        # and two of those three are readable only while they are empty, because compose's own
        # normalisation writes them whether the author did or not. `tmpfs` since the workflow box
        # image's one-shot (glue#506), read only on a service that mounts nothing (tested above).
        # `labels` since OpenAgenticFramework#607: the engine descriptor's digest on its holders,
        # and nothing else (tested above). `logging` since every service caps its log (#172).
        self.assertEqual(
            sorted(topo.SERVICE_KEYS),
            ["command", "configs", "depends_on", "deploy", "entrypoint", "environment", "group_add",
             "healthcheck", "image", "labels", "logging", "network_mode", "networks", "ports",
             "read_only", "restart", "tmpfs", "user", "volumes"])
        self.assertEqual(sorted(topo.DEPLOY_KEYS), ["placement", "replicas", "resources"])
        self.assertEqual(sorted(topo.DEPLOY_EMPTY_ONLY), ["placement", "resources"])
        self.assertEqual(sorted(topo.TOP_KEYS),
                         ["configs", "name", "networks", "services", "volumes"])
        self.assertEqual(sorted(topo.CONFIG_KEYS), ["content", "name"])
        self.assertEqual(sorted(topo.SERVICE_CONFIG_KEYS), ["source", "target"])
        self.assertEqual(sorted(topo.VOLUME_KEYS), ["name"])
        # `enable_ipv6` since rulings RA2 and RA3 (#227): both networks carry it, set false.
        self.assertEqual(sorted(topo.NETWORK_KEYS), ["enable_ipv6", "internal", "ipam", "name"])
        self.assertEqual(self.failures(resolved()), [])

    def test_a_nested_mapping_key_this_check_does_not_model_is_refused(self):
        # The allowlist one level down. Without these, a future route beneath an already-allowed
        # key -- a new field on a mount entry, a new field on a ports entry -- would be a quiet
        # pass, which is the fault this file exists to avoid. Each level's keys were measured over
        # both documents.
        doc = resolved()
        doc["services"]["auth"]["volumes"][0]["invented"] = "x"
        self.assertIn("invented", self.unreadable(doc))
        doc = resolved()
        doc["services"]["auth"]["volumes"][0]["volume"]["invented"] = "x"
        self.assertIn("invented", self.unreadable(doc))
        doc = resolved()
        bind = next(m for m in doc["services"]["runner"]["volumes"] if m["type"] == "bind")
        bind["bind"]["invented"] = "x"
        self.assertIn("invented", self.unreadable(doc))
        doc = resolved()
        doc["services"]["api"]["ports"][0]["invented"] = "x"
        self.assertIn("invented", self.unreadable(doc))

    def test_the_nested_allowlists_are_the_measured_ones(self):
        # Written out, not read from the module: these came from `docker compose config` over both
        # documents, and reading them from the code they check would agree with any value.
        self.assertEqual(sorted(topo.MOUNT_KEYS),
                         ["bind", "read_only", "source", "target", "type", "volume"])
        self.assertEqual(sorted(topo.MOUNT_VOLUME_KEYS), ["subpath"])
        self.assertEqual(sorted(topo.MOUNT_BIND_KEYS), ["create_host_path"])
        self.assertEqual(sorted(topo.PORT_KEYS),
                         ["host_ip", "mode", "protocol", "published", "target"])
        self.assertEqual(sorted(topo.MOUNT_TYPES), ["bind", "tmpfs", "volume"])
        self.assertEqual(self.failures(resolved()), [])

    def test_a_mount_type_this_check_does_not_model_is_refused(self):
        # `image` puts a chosen image's files in the container, which is a route; `npipe` and
        # `cluster` are not modelled either. `tmpfs` stays allowed deliberately: it carries nothing
        # IN, so a tmpfs over another mount's target should be caught as shadowing rather than here.
        for mount_type in ("image", "npipe", "cluster"):
            with self.subTest(type=mount_type):
                doc = resolved()
                doc["services"]["ui"]["volumes"] = [
                    {"type": mount_type, "source": "something", "target": "/loot"}]
                self.assertIn(mount_type, self.unreadable(doc))
        doc = resolved()
        doc["services"]["ui"]["volumes"] = [{"type": "tmpfs", "target": "/loot"}]
        self.assertEqual(self.failures(doc), [])

    def test_a_top_level_key_this_check_does_not_model_is_refused(self):
        for key in ("secrets", "include", "x-anything"):
            with self.subTest(key=key):
                doc = resolved()
                doc[key] = {"planted": {}}
                self.assertIn(key, self.unreadable(doc))

    def test_a_config_whose_content_is_not_in_the_document_is_refused(self):
        # What made `configs` a route is its SOURCE. `file:` puts a host path's contents in the
        # container and `environment:` a variable of whoever runs compose; neither is in this
        # document, so the right answer is that it cannot be read -- the same as `secrets:`, which
        # carries the same two sources. Inline `content` is the document, and passes.
        for source in ({"file": "/etc/shadow"}, {"environment": "HOME"}, {"external": True},
                       {"content": "x", "file": "/etc/shadow"}, {}):
            with self.subTest(source=source):
                doc = resolved()
                doc["configs"]["engines-descriptor"] = {"name": "oaf_engines-descriptor",
                                                        **source}
                self.assertIn("engines-descriptor", self.unreadable(doc))
        self.assertEqual(self.failures(resolved()), [])

    def test_a_service_config_is_read_as_a_source_and_a_target_only(self):
        # `uid`, `gid` and `mode` are not emitted, so none of them is modelled; a service config
        # naming no top-level config is a file of unknown origin; and one with no target cannot
        # be compared with the mounts it might shadow.
        for planted, needle in (
            ({"source": "engines-descriptor", "target": "/run/oaf/engines.json", "mode": 511},
             "mode"),
            ({"source": "planted", "target": "/run/oaf/engines.json"}, "planted"),
            ({"source": "engines-descriptor"}, "a config without both"),
        ):
            with self.subTest(planted=planted):
                doc = resolved()
                doc["services"]["orchestrator"]["configs"] = [planted]
                self.assertIn(needle, self.unreadable(doc))

    def test_a_config_over_a_mount_is_refused_as_shadowing(self):
        # A config is a file at a target, so it shadows like a mount: over the service's own
        # password file it would hide the file rule 3 then reports as held.
        doc = resolved()
        doc["services"]["orchestrator"]["configs"] = [
            {"source": "engines-descriptor", "target": "/run/oaf/secrets/oaf_app.password"}]
        self.assertIn("sit one at or under the other", self.unreadable(doc))

    def test_the_orchestrator_token_is_read_by_both_processes_or_neither(self):
        # One service identity, two processes, one token volume. Emitting one process without the
        # other is a release this check names rather than passes, and a third service holding the
        # same token is another service's token like any other.
        doc = resolved()
        del doc["services"]["orchestrator-worker"]
        self.assertEqual(self.rules(doc), {"3"})
        self.assertIn("only orchestrator is emitted", "\n".join(self.failures(doc)))
        doc = resolved()
        doc["services"]["worker"]["volumes"].append(
            {**token("orchestrator"), "target": "/run/oaf/tokens/other.token"})
        self.assertEqual(self.rules(doc), {"3"})
        self.assertIn("worker mounts oaf-token-orchestrator", "\n".join(self.failures(doc)))

    def test_a_volume_entry_with_any_key_but_name_is_refused(self):
        # `driver`, `driver_opts` and `external` each point the volume at storage this document
        # does not describe. Measured: `{type: none, device: /var/run, o: bind}` reached the engine
        # socket behind a `type: volume` mount and passed all three rules.
        for key, value in (("driver_opts", {"type": "none", "device": "/var/run", "o": "bind"}),
                           ("driver", "some-plugin"),
                           ("external", True),
                           ("labels", {})):
            with self.subTest(key=key):
                doc = resolved()
                doc["volumes"]["sockdir"] = {"name": "oaf_sockdir", key: value}
                doc["services"]["ui"]["volumes"] = [whole("sockdir", "/loot")]
                self.assertIn(key, self.unreadable(doc))

    def test_a_host_network_reached_through_networks_is_refused(self):
        # `external: true` with `name: host` attaches the service to the host's network stack --
        # every listener on a host port, with no `ports:` key and no `network_mode:` key to read.
        # Measured: it passed all three rules. A top-level network appears in this map only when a
        # service joins it, so the refusal is on the map rather than on the service's list.
        doc = resolved()
        doc["networks"] = {"internal": {"name": "oaf_internal", "internal": True, "ipam": {}},
                           "hostnet": {"name": "host", "external": True, "ipam": {}}}
        self.assertIn("external", self.unreadable(doc))
        # And the legitimate pair the generator emits passes.
        del doc["networks"]["hostnet"]
        doc["networks"]["edge"] = {"name": "oaf_edge", "ipam": {}}
        self.assertEqual(self.failures(doc), [])

    def test_a_mount_nested_under_another_is_refused(self):
        # A nested mount hides what is beneath it, and both rules read presence: a shadowed socket
        # would be reported as reaching `runner`, and a shadowed password file as seen. Refusing is
        # the only answer that is right in both directions.
        doc = resolved()
        doc["services"]["runner"]["volumes"].append({"type": "tmpfs", "target": "/var/run"})
        self.assertIn("sit one at or under the other", self.unreadable(doc))
        # The simplest shadow of all: two mounts at the SAME target, where the later one wins.
        # `startswith(outer + "/")` is false for equal strings, so a test of nesting alone let it by.
        doc = resolved()
        doc["services"]["runner"]["volumes"].append(
            {"type": "tmpfs", "target": "/var/run/docker.sock"})
        self.assertIn("sit one at or under the other", self.unreadable(doc))
        # And the other order: the EARLIER mount sitting under the later one, which a comparison
        # written one way round does not see.
        doc = resolved()
        doc["services"]["runner"]["volumes"].insert(0, {"type": "tmpfs", "target": "/var"})
        self.assertIn("sit one at or under the other", self.unreadable(doc))
        # The install's own pairs share a parent and nest in neither direction, and stay clean --
        # or this refusal would refuse every document.
        self.assertEqual(topo.failures(resolved()), [])

    def test_a_mount_with_no_target_is_refused(self):
        doc = resolved()
        del doc["services"]["auth"]["volumes"][0]["target"]
        self.assertIn("`target` is None", self.unreadable(doc))

    # --------------------------------------------------- what it refuses to answer about at all

    def test_a_document_it_cannot_read_is_refused_not_passed(self):
        for label, doc, expect in (
            ("not a mapping", [], "not a mapping"),
            ("no services", {"volumes": {}}, "no `services` mapping"),
            ("empty services", {"services": {}}, "no `services` mapping"),
            ("a service is not a mapping", {"services": {"api": "x"}}, "api is not a mapping"),
        ):
            with self.subTest(case=label):
                self.assertIn(expect, self.unreadable(doc))

    def test_a_top_level_volume_with_no_resolved_name_is_refused(self):
        doc = resolved()
        doc["volumes"]["oaf-secrets"] = {}
        self.assertIn("carries no resolved `name`", self.unreadable(doc))

    def test_an_unnormalised_mount_is_refused(self):
        # A bare string means compose did not normalise the entry, so nothing below can read it.
        # Across a Compose major version this is the shape that would change, and a checker that
        # skipped what it did not recognise would report a clean topology.
        doc = resolved()
        doc["services"]["auth"]["volumes"] = ["oaf-secrets:/loot"]
        self.assertIn("not a mapping", self.unreadable(doc))

    def test_an_unknown_mount_type_is_refused(self):
        doc = resolved()
        doc["services"]["auth"]["volumes"][0]["type"] = "something-new"
        self.assertIn("is not one this check knows", self.unreadable(doc))

    def test_a_volume_mount_naming_no_top_level_volume_is_refused(self):
        doc = resolved()
        doc["services"]["auth"]["volumes"].append(whole("nowhere", "/loot"))
        self.assertIn("cannot be resolved", self.unreadable(doc))

    def test_a_bind_with_no_source_is_refused(self):
        doc = resolved()
        doc["services"]["runner"]["volumes"][1] = {"type": "bind", "target": SOCKET}
        self.assertIn("`source` is None", self.unreadable(doc))

    def test_a_ports_entry_it_cannot_read_is_refused(self):
        doc = resolved()
        doc["services"]["api"]["ports"] = ["8000:8000"]
        self.assertIn("not a mapping", self.unreadable(doc))
        doc["services"]["api"]["ports"] = [{"target": 8000}]
        self.assertIn("no `published`", self.unreadable(doc))

    def test_a_volumes_or_ports_key_that_is_not_a_list_is_refused(self):
        doc = resolved()
        doc["services"]["api"]["ports"] = {"8000": "8000"}
        self.assertIn("`ports` is not a list", self.unreadable(doc))
        doc = resolved()
        doc["services"]["auth"]["volumes"] = {"a": "b"}
        self.assertIn("`volumes` is not a list", self.unreadable(doc))

    def test_main_refuses_a_result_that_is_missing_a_rule(self):
        # The other half of `test_check_names_every_rule_it_claims_to_run`. That one asserts the
        # mapping names all three; this one asserts the OUTPUT refuses a mapping that does not, so
        # neither "a rule stopped running" nor "a rule that did not run prints nothing" can pass.
        # Measured as a gap: before this test, deleting the branch in `main` survived a sweep.
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "resolved.json"
            path.write_text(json.dumps(resolved()))
            for label, result in (
                ("a rule missing",
                 {k: v for k, v in topo.check(resolved()).items()
                  if k != "rule 2 (engine socket)"}),
                ("a rule this script does not name",
                 dict(topo.check(resolved()), **{"rule 4 (invented)": ["FAIL rule 4: x"]})),
            ):
                with self.subTest(case=label):
                    out = io.StringIO()
                    with unittest.mock.patch.object(topo, "check", lambda doc: result), \
                            contextlib.redirect_stdout(out):
                        code = topo.main([str(path)])
                    self.assertEqual(code, 1, out.getvalue())
                    if label == "a rule missing":
                        self.assertIn("rule 2 (engine socket): this rule did not run",
                                      out.getvalue())
                        self.assertNotIn("PASS rule 2", out.getvalue())
                    else:
                        self.assertIn("a rule this script does not name", out.getvalue())

    def test_a_mounts_nested_mapping_that_is_not_a_mapping_is_refused(self):
        # `"volume": "x"` where a mapping belongs used to reach `.get("subpath")` on a string and
        # raise AttributeError, which `main` let out as exit 1 -- read in the gate as a rule having
        # been evaluated and violated. It is now refused by name, before any rule reads it.
        doc = resolved()
        doc["services"]["auth"]["volumes"][0]["volume"] = "x"
        self.assertIn("a mount's `volume` is not a mapping", self.unreadable(doc))

    def test_an_unexpected_exception_is_a_refusal_not_a_violated_rule(self):
        # The handler behind the test above, which is defence in depth: with every nested mapping
        # now allowlisted there is no input left that reaches it, so it is exercised by injection
        # and that is said rather than dressed up as a reachable case. What it must guarantee is
        # that "this check broke" leaves by the same door as "I could not read this" -- exit 2 --
        # and never by the door marked "a rule was evaluated and violated".
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "resolved.json"
            path.write_text(json.dumps(resolved()))
            def boom(doc):
                raise ValueError("planted")
            out = io.StringIO()
            with unittest.mock.patch.object(topo, "check", boom), \
                    contextlib.redirect_stdout(out):
                code = topo.main([str(path)])
            self.assertEqual(code, 2, out.getvalue())
            self.assertIn("ValueError", out.getvalue())

    def test_failures_refuses_to_answer_for_a_rule_that_did_not_run(self):
        # Every assertion in this class goes through `failures`, so a helper that returned `[]` for
        # a rule absent from the mapping would hide the one fault this script is built around,
        # inside the assertions meant to catch it.
        short = {k: v for k, v in topo.check(resolved()).items() if k != "rule 2 (engine socket)"}
        with unittest.mock.patch.object(topo, "check", lambda doc: short):
            with self.assertRaises(topo.Unreadable) as caught:
                topo.failures(resolved())
        self.assertIn("rule 2 (engine socket)", str(caught.exception))

    # ------------------------------------------------------------------------- the command line

    def test_the_exit_codes_separate_a_violation_from_an_unreadable_document(self):
        with tempfile.TemporaryDirectory() as tmp:
            good = Path(tmp) / "good.json"
            good.write_text(json.dumps(resolved()))
            bad = Path(tmp) / "bad.json"
            doc = resolved()
            doc["services"]["worker"]["ports"] = [port("9999", 9999)]
            bad.write_text(json.dumps(doc))
            junk = Path(tmp) / "junk.json"
            junk.write_text("{not json")
            for path, want in ((good, 0), (bad, 1), (junk, 2)):
                with self.subTest(file=path.name):
                    r = subprocess.run(
                        [sys.executable, "-I", str(SCRIPTS / "check_topology.py"), str(path)],
                        capture_output=True, text=True, timeout=60)
                    self.assertEqual(r.returncode, want, r.stdout + r.stderr)
            # Every rule is named in the output, so a rule that stopped being checked is visible
            # rather than silently absent.
            r = subprocess.run(
                [sys.executable, "-I", str(SCRIPTS / "check_topology.py"), str(good)],
                capture_output=True, text=True, timeout=60)
            self.assertEqual(sorted(r.stdout.split("\n")[:3]),
                             sorted(f"PASS {rule}" for rule in self.THREE_RULES))


# ------------------------------------------- one-shots and what waits for them (#259)

ONE_SHOT = '    restart: "no"'
COMPLETED = "service_completed_successfully"


def one_shots_and_waited_for(text: str) -> tuple[set[str], set[str]]:
    """The generated file's one-shots, and the services some other service waits to COMPLETE.

    Read from the emitted text rather than from the generator's own tuples, so a release whose
    `depends_on` and whose `pull-*` services name different sets is a failure here rather than an
    agreement between two reads of one variable.

    Parsed, and **raises on a `depends_on` entry it cannot read** rather than returning what it
    managed to match. A silent skip is the whole fault this is written against: an entry this does
    not understand would make a dependant invisible, and an invisible dependant reads as a one-shot
    nobody waits for -- or, worse in the other direction, a mis-parse that drops the condition would
    count `service_healthy` as a completion and pass a one-shot that compose still waits on forever.
    """
    one_shots: set[str] = set()
    waited_for: set[str] = set()
    for name, block in services(text).items():
        lines = block.splitlines()
        # A one-shot under a profile is left out: a plain `up --wait` does not start it, so it is
        # not the #259 shape. No engine pull is under a profile today (OpencodeIsPulledByDefault).
        if (any(_strip_c(line).rstrip() == ONE_SHOT for line in lines)
                and not any(_strip_c(line).startswith("    profiles:") for line in lines)):
            one_shots.add(name)
        i = 0
        while i < len(lines):
            here = _strip_c(lines[i]).rstrip()
            if not here.startswith("    depends_on:"):
                i += 1
                continue
            if here != "    depends_on:":
                # The short form, `depends_on: [migrate-api]`, which compose accepts and which
                # carries no condition. Caught by this check's own control: the first version
                # looked for the block form by equality, so a short form was not a `depends_on` to
                # it at all and every name in it vanished from the waiter set -- silently, in the
                # direction that reports a correct install as broken.
                raise ValueError(
                    f"{name}: unreadable `depends_on` entry {lines[i]!r}; this check must not "
                    f"skip what it cannot parse"
                )
            i += 1
            while i < len(lines):
                entry = _strip_c(lines[i]).rstrip()
                if not entry:                       # a blank line, or a comment-only line
                    i += 1
                    continue
                if re.match(r"^    \S", entry):     # the next key at service level ends the section
                    break
                named = re.match(r"^      (\S+):$", entry)
                if not named:
                    raise ValueError(
                        f"{name}: unreadable `depends_on` entry {lines[i]!r}; this check must not "
                        f"skip what it cannot parse"
                    )
                condition = _strip_c(lines[i + 1]).rstrip() if i + 1 < len(lines) else ""
                got = re.match(r"^        condition: (\S+)$", condition)
                if not got:
                    raise ValueError(
                        f"{name}: `depends_on` on {named.group(1)} is followed by {condition!r}, "
                        f"not a single `condition:` line"
                    )
                if got.group(1) == COMPLETED:
                    waited_for.add(named.group(1))
                i += 2
    return one_shots, waited_for


def one_shots_nobody_waits_for(text: str) -> set[str]:
    """Every one-shot in the generated text that no service waits to complete."""
    one_shots, waited_for = one_shots_and_waited_for(text)
    return one_shots - waited_for


class OneShotsAreWaitedFor(unittest.TestCase):
    """#259: every one-shot in the generated file is some service's completion dependency.

    The defect this is the gate for: `pull-engines-minimal` is `restart: "no"` and nothing
    depended on it, so `docker compose up --wait` waited on it as though it were long-running and
    read its **exit 0** as a failure. The documented first command of a clean install could not
    return 0, on an install where everything else was correct.

    Asserted as a PROPERTY over the emitted text, not as a list of the services that have the
    dependency today, because the shape is *"a one-shot nobody waits for"* and the next one-shot
    added will not be in any list written now.

    The rejected home for this rule was `scripts/check_topology.py`, which is where a reader looks
    for a claim about the install's shape. It was rejected on a measurement: `resolved()` carries
    no `restart` and no `depends_on` keys at all, so a rule reading them would find **zero**
    one-shots there and pass over an empty set -- the vacuous-control fault, installed inside the
    gate meant to prevent it. Putting the rule there means growing that hand-written fixture by two
    keys across every service first, which is a second claim about what compose emits and belongs
    to its own ticket. This reads the artifact the generator actually produces.
    """

    def setUp(self):
        self.all = gen.render(manifest(EVERYTHING))

    # -------------------------------------------------------------- the releases, as generated

    def test_every_one_shot_in_the_full_release_is_waited_for(self):
        one_shots, waited_for = one_shots_and_waited_for(self.all)
        # The floor is asserted so a release that emitted NO one-shot could not pass this by having
        # nothing to check: an empty set is a subset of everything.
        self.assertGreaterEqual(len(one_shots), 6, sorted(one_shots))
        self.assertIn("pull-engines-minimal", one_shots)
        self.assertEqual(one_shots - waited_for, set())

    def test_every_one_shot_is_waited_for_in_every_release_this_suite_can_build(self):
        """The property over more than one release, since `depends_on` is emitted conditionally.

        A release without the orchestrator emits fewer one-shots and fewer waiters, and the
        smallest release emits no runner at all -- so the one that proves the rule holds when the
        engine's dependant is absent is the one with no engine either.
        """
        for label, text in (("everything", EVERYTHING),
                            ("without the orchestrator", WITHOUT_ORCHESTRATOR),
                            ("the smallest release", GOOD)):
            with self.subTest(release=label):
                rendered = gen.render(manifest(text))
                self.assertEqual(one_shots_nobody_waits_for(rendered), set())

    def test_the_committed_compose_file_has_no_one_shot_nobody_waits_for(self):
        """The artifact an operator runs, not only what the generator can produce now.

        The drift check ties this file to the generator, so this is the same claim by a second
        route -- and it is the one that would still fail if somebody landed a hand edit ahead of a
        regenerated file.
        """
        committed = Path("compose.yaml").read_text(encoding="utf-8")
        self.assertEqual(one_shots_nobody_waits_for(committed), set())

    def test_the_runner_is_what_waits_for_the_engine_pull(self):
        """Named, because WHICH service waits is the ordering claim and not a detail.

        The runner creates a box per run and pulls nothing, so the pull must have completed before
        a run can ask for the image. Any other dependant would make `up --wait` return 0 while
        leaving that ordering untrue.
        """
        runner = services(self.all)["runner"]
        deps = runner.split("    depends_on:\n")[1].split("    environment:")[0]
        self.assertIn(f"      pull-engines-minimal:\n        condition: {COMPLETED}", deps)
        # One `depends_on:` key, not two: compose reads a duplicate key as one and silently keeps
        # whichever it saw last, so a second block would drop the migration waits.
        self.assertEqual(runner.count("    depends_on:"), 1)

    # -------------------------------------------------------------- the controls

    def test_it_reports_a_one_shot_nobody_waits_for(self):
        """The negative control: the defect itself, put back by hand."""
        broken = self.all.replace(
            f"      pull-engines-minimal:\n        condition: {COMPLETED}\n", "", 1)
        self.assertEqual(one_shots_nobody_waits_for(broken), {"pull-engines-minimal"})

    def test_a_one_shot_waited_for_as_HEALTHY_is_still_reported(self):
        """The condition is load-bearing, and this is the case a laxer check would pass.

        A one-shot has no healthcheck and never becomes healthy, so `service_healthy` on one is a
        dependency `up --wait` can never satisfy -- a worse install than the defect, and one that
        reads as fixed to any check that only asks whether the name appears.
        """
        healthy = self.all.replace(
            f"      pull-engines-minimal:\n        condition: {COMPLETED}",
            "      pull-engines-minimal:\n        condition: service_healthy", 1)
        self.assertEqual(one_shots_nobody_waits_for(healthy), {"pull-engines-minimal"})

    def test_a_one_shot_named_only_in_a_COMMENT_is_still_reported(self):
        """Prose must not satisfy the rule -- the `a test disabled by writing prose near it` shape."""
        commented = self.all.replace(
            f"      pull-engines-minimal:\n        condition: {COMPLETED}",
            f"      # pull-engines-minimal:\n      #   condition: {COMPLETED}", 1)
        self.assertEqual(one_shots_nobody_waits_for(commented), {"pull-engines-minimal"})

    def test_it_RAISES_on_a_depends_on_entry_it_cannot_read(self):
        """An unreadable entry must fail loudly, never be skipped into invisibility.

        Compose accepts a short list form (`depends_on: [migrate-api]`) which carries no condition
        at all. This generator never emits it; if it ever did, every name in it would vanish from
        the waiter set and the rule would start reporting correct installs as broken -- or, with the
        condition dropped, pass broken ones. Either way the check must say so rather than guess.
        """
        short = self.all.replace(
            f"    depends_on:\n      migrate-api:\n        condition: {COMPLETED}",
            "    depends_on: [migrate-api]", 1)
        with self.assertRaises(ValueError) as caught:
            one_shots_nobody_waits_for(short)
        self.assertIn("unreadable `depends_on` entry", str(caught.exception))

    def test_a_condition_line_that_is_missing_RAISES(self):
        """The other half of the parse: a named dependency with no condition under it."""
        headless = self.all.replace(
            f"      migrate-api:\n        condition: {COMPLETED}\n",
            "      migrate-api:\n", 1)
        with self.assertRaises(ValueError) as caught:
            one_shots_nobody_waits_for(headless)
        self.assertIn("not a single `condition:` line", str(caught.exception))

    def test_a_release_pinning_an_engine_with_no_runner_is_REFUSED(self):
        """The generator cannot emit the shape the rule above would have to fail on.

        `runner` is not in REQUIRED_PIECES, so a hand-written release can pin an engine and no
        runner. Nothing would start that box image and its `pull-*` one-shot would have no service
        able to wait for it, so this is refused at the manifest rather than generated into a file
        whose own gate rejects it.

        Without the orchestrator in the fixture: with it pinned, an earlier guard refuses the
        release for the orchestrator's sake and this one is never reached -- measured, and it is why
        this test names its fixture.
        """
        m = manifest(WITHOUT_ORCHESTRATOR)
        del m["pieces"]["runner"]
        with self.assertRaises(gen.ManifestError) as caught:
            gen.render(m)
        self.assertIn("engines-minimal pinned but no runner", str(caught.exception))

    def test_that_release_WITH_a_runner_is_still_emitted(self):
        """The positive half: the guard refuses the combination, not the engine."""
        rendered = gen.render(manifest(WITHOUT_ORCHESTRATOR))
        self.assertIn("  pull-engines-minimal:", rendered)
        self.assertEqual(one_shots_nobody_waits_for(rendered), set())


class OpencodeIsPulledByDefault(unittest.TestCase):
    """The coding engine's image is public, so every install pulls it and offers it (glue#116).

    Before this, Engine A's image was private and its pull sat under the `engine-a` profile, while
    the api still listed the engine: an install without registry access offered an engine whose
    image it could not pull. The piece is now `engines-opencode`, its image is public, and its pull
    is a default one-shot the runner waits on, like the minimal engine's.

    Read from the real release and from the committed compose.yaml, the file an operator runs.
    """

    PULL = "pull-engines-opencode"
    IMAGE = "ghcr.io/openagenticframework/oaf-engines-opencode@"
    OLD_IMAGE = "oaf-engines-engine-a"

    def texts(self):
        return (("generated from release.yaml", gen.render(gen.load(str(ROOT / "release.yaml")))),
                ("committed compose.yaml", (ROOT / "compose.yaml").read_text(encoding="utf-8")))

    def test_the_real_release_pins_opencode(self):
        m = gen.load(str(ROOT / "release.yaml"))
        self.assertIn("engines-opencode", m["pieces"])
        self.assertTrue(m["pieces"]["engines-opencode"]["image"].startswith(self.IMAGE))
        self.assertEqual(gen.ENGINE_PIECES["engines-opencode"], "engine_a.opencode")

    def test_the_pull_has_no_profile(self):
        for label, text in self.texts():
            with self.subTest(source=label):
                block = services(text)[self.PULL]
                self.assertNotIn("\n    profiles:", block)
                self.assertIn(f"    image: {self.IMAGE}", block)
                self.assertIn('    command: ["--self-test"]', block)

    def test_the_runner_waits_for_the_opencode_pull(self):
        for label, text in self.texts():
            with self.subTest(source=label):
                self.assertIn(self.PULL, one_shots_and_waited_for(text)[1])
                self.assertIn(f"      {self.PULL}:\n        condition: service_completed_successfully\n",
                              services(text)["runner"])

    def test_no_service_names_the_old_private_image(self):
        self.assertEqual(gen.OPTIONAL_ENGINE_PROFILES, {})
        m = gen.load(str(ROOT / "release.yaml"))
        self.assertNotIn("engines-engine-a", m["pieces"])
        for label, text in self.texts():
            with self.subTest(source=label):
                self.assertNotIn(self.OLD_IMAGE, text)
                self.assertNotIn("profiles: [engine-a]", text)

    def test_the_minimal_engine_pull_is_still_default_and_waited_for(self):
        for label, text in self.texts():
            with self.subTest(source=label):
                self.assertNotIn("\n    profiles:", services(text)["pull-engines-minimal"])
                self.assertIn("pull-engines-minimal", one_shots_and_waited_for(text)[1])


class Scripts(unittest.TestCase):
    """The checks as CI runs them, including their negative controls."""

    def run_(self, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run(args, cwd=ROOT, capture_output=True, text=True, timeout=60)

    def test_committed_compose_has_no_drift(self):
        r = self.run_("scripts/check_compose_drift.sh")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_hand_edit_is_caught(self):
        with tempfile.TemporaryDirectory() as tmp:
            edited = Path(tmp) / "compose.yaml"
            edited.write_text((ROOT / "compose.yaml").read_text().replace("retries: 20", "retries: 21", 1))
            r = self.run_("scripts/check_compose_drift.sh", str(edited))
            self.assertEqual(r.returncode, 1, r.stdout)
            self.assertIn("differs from the generator", r.stdout)

    def test_kernel_major_cli_fails_on_mixed_majors(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "release.yaml"
            bad.write_text(GOOD.replace("kernel: 0.2.0", "kernel: 1.0.0").replace(
                "oaf-ui@" + D + "\n    kernel: none", "oaf-ui@" + D + "\n    kernel: 0.2.0"))
            r = self.run_(sys.executable, "-I", "scripts/check_kernel_major.py", str(bad))
            self.assertEqual(r.returncode, 1, r.stdout)
            self.assertIn("FAIL", r.stdout)
            r = self.run_(sys.executable, "-I", "scripts/check_kernel_major.py", "release.yaml")
            self.assertEqual(r.returncode, 0, r.stdout)



# The phase 2 box images that are not engines (OpenAgenticFramework#71): written out here rather
# than read from the generator.
DIAG_IMAGE = f"ghcr.io/openagenticframework/oaf-box-diagnostic@{D}"
CHECK_IMAGE = f"busybox:1.36@{D}"
DIAGNOSTIC = f"  box-diagnostic:\n    version: 0.0.1\n    image: {DIAG_IMAGE}\n    kernel: 0.2.0\n"
RUNNER_CHECK = f"  runner-check:\n    version: 1.36\n    image: {CHECK_IMAGE}\n    kernel: none\n"


class BoxImagePieces(unittest.TestCase):
    """The diagnostic box image and the runner check's test box: pulled, allowed where they must
    be and nowhere else, and refused when nothing could start them."""

    def setUp(self):
        self.text = gen.render(manifest(EVERYTHING + DIAGNOSTIC + RUNNER_CHECK))
        self.s = services(self.text)

    def test_each_is_pulled_by_a_one_shot_with_no_network_volume_or_secret(self):
        for piece, image, command in (("box-diagnostic", DIAG_IMAGE, '["--self-test"]'),
                                      ("runner-check", CHECK_IMAGE, '["true"]')):
            with self.subTest(piece=piece):
                block = self.s[f"pull-{piece}"]
                self.assertIn(f"    image: {image}\n", block)
                self.assertIn(f"    command: {command}\n", block)
                self.assertIn("    network_mode: none\n", block)
                # The diagnostic image's self-test refuses a writable root (oaf-box, exit 70).
                self.assertRegex(block, r"(?m)^    read_only: true$")
                self.assertEqual(volume_lines(block), [])
                self.assertNotIn("environment:", block)

    def test_the_runner_waits_on_both_pulls(self):
        runner = self.s["runner"]
        for piece in ("box-diagnostic", "runner-check"):
            self.assertIn(f"      pull-{piece}:\n        condition: service_completed_successfully",
                          runner)

    def test_the_allowlist_holds_the_engine_and_the_diagnostic_image_and_not_the_check_image(self):
        line = next(l for l in self.s["runner"].splitlines() if "OAF_ALLOWED_BOX_IMAGES" in l)
        allowed = json.loads(line.split(": ", 1)[1].strip("'"))
        self.assertEqual(allowed, [ENGINE_IMAGE, DIAG_IMAGE])
        self.assertNotIn(CHECK_IMAGE, allowed)

    def test_the_runner_check_uses_the_pulled_image(self):
        self.assertIn(f"      OAF_RUNNER_CHECK_IMAGE: {CHECK_IMAGE}\n", self.s["runner"])

    def test_both_orchestrator_processes_and_nobody_else_get_the_diagnostic_image(self):
        holders = sorted(n for n, b in self.s.items() if "OAF_DIAGNOSTIC_IMAGE" in b)
        self.assertEqual(holders, ["orchestrator", "orchestrator-worker"])
        for name in holders:
            self.assertIn(f"      OAF_DIAGNOSTIC_IMAGE: {DIAG_IMAGE}\n", self.s[name])

    def test_without_the_pieces_nothing_of_them_is_emitted(self):
        text = gen.render(manifest(EVERYTHING))
        for needle in ("pull-box-diagnostic", "pull-runner-check", "OAF_DIAGNOSTIC_IMAGE",
                       "OAF_RUNNER_CHECK_IMAGE", "oaf-box-diagnostic"):
            self.assertNotIn(needle, text)

    def test_a_box_image_without_a_runner_is_refused(self):
        bare = WITHOUT_ORCHESTRATOR_OR_ENGINE.replace(RUNNER, "")
        for piece in (RUNNER_CHECK, DIAGNOSTIC):
            with self.subTest(piece=piece.split(":")[0].strip()), \
                    self.assertRaisesRegex(gen.ManifestError, "no runner"):
                gen.render(manifest(bare + piece))

    def test_the_diagnostic_image_without_an_orchestrator_is_refused(self):
        with self.assertRaisesRegex(gen.ManifestError, "no orchestrator"):
            gen.render(manifest(WITHOUT_ORCHESTRATOR + DIAGNOSTIC))
        # The check image needs only the runner: the runner starts it itself.
        gen.render(manifest(WITHOUT_ORCHESTRATOR + RUNNER_CHECK))

    def test_the_repository_release_pins_both(self):
        m = gen.load(str(ROOT / "release.yaml"))
        self.assertIn("box-diagnostic", m["pieces"])
        self.assertIn("runner-check", m["pieces"])


INGEST_IMAGE = f"ghcr.io/openagenticframework/oaf-engines-minimal@sha256:{'e' * 64}"
INGESTION = f"  box-ingestion:\n    version: 0.0.1\n    image: {INGEST_IMAGE}\n    kernel: 0.2.0\n"


class IngestionBoxImage(unittest.TestCase):
    """The knowledge ingestion box image (oaf-engines#32): pulled and import-checked by a one-shot,
    in the runner's allowlist, and given to both orchestrator processes as OAF_INGESTION_IMAGE."""

    def setUp(self):
        self.s = services(gen.render(manifest(EVERYTHING + DIAGNOSTIC + INGESTION)))

    def test_the_one_shot_replaces_the_task_entry_point_with_the_import_check(self):
        block = self.s["pull-box-ingestion"]
        self.assertIn(f"    image: {INGEST_IMAGE}\n", block)
        # The image's own entry point is the task, which needs a run token and would fail here.
        self.assertIn('    entrypoint: ["python"]\n', block)
        self.assertIn('    command: ["-c", "import oaf_box.ingestion.task"]\n', block)
        self.assertIn("    network_mode: none\n", block)
        self.assertRegex(block, r"(?m)^    read_only: true$")
        self.assertEqual(volume_lines(block), [])
        self.assertNotIn("environment:", block)
        # No other box image's one-shot gets an entry point.
        self.assertNotIn("entrypoint:", self.s["pull-box-diagnostic"])

    def test_the_runner_waits_on_it_and_allows_it(self):
        runner = self.s["runner"]
        self.assertIn("      pull-box-ingestion:\n        condition: service_completed_successfully",
                      runner)
        line = next(l for l in runner.splitlines() if "OAF_ALLOWED_BOX_IMAGES" in l)
        self.assertEqual(json.loads(line.split(": ", 1)[1].strip("'")),
                         [ENGINE_IMAGE, DIAG_IMAGE, INGEST_IMAGE])

    def test_both_orchestrator_processes_and_nobody_else_get_the_ingestion_image(self):
        holders = sorted(n for n, b in self.s.items() if "OAF_INGESTION_IMAGE" in b)
        self.assertEqual(holders, ["orchestrator", "orchestrator-worker"])
        for name in holders:
            self.assertIn(f"      OAF_INGESTION_IMAGE: {INGEST_IMAGE}\n", self.s[name])

    def test_without_the_piece_nothing_of_it_is_emitted(self):
        text = gen.render(manifest(EVERYTHING + DIAGNOSTIC))
        for needle in ("pull-box-ingestion", "OAF_INGESTION_IMAGE", INGEST_IMAGE):
            self.assertNotIn(needle, text)

    def test_without_an_orchestrator_or_a_runner_it_is_refused(self):
        with self.assertRaisesRegex(gen.ManifestError, "no orchestrator"):
            gen.render(manifest(WITHOUT_ORCHESTRATOR + INGESTION))
        with self.assertRaisesRegex(gen.ManifestError, "no runner"):
            gen.render(manifest(WITHOUT_ORCHESTRATOR_OR_ENGINE.replace(RUNNER, "") + INGESTION))

    def test_the_repository_release_pins_it_from_the_minimal_engine_build(self):
        m = gen.load(str(ROOT / "release.yaml"))
        ing, eng = m["pieces"]["box-ingestion"], m["pieces"]["engines-minimal"]
        self.assertEqual(ing["commit"], eng["commit"])
        self.assertTrue(ing["image"].startswith("ghcr.io/openagenticframework/oaf-engines-minimal@"))
        self.assertNotEqual(ing["image"], eng["image"])


WORKFLOW_IMAGE = f"ghcr.io/openagenticframework/oaf-workflow@sha256:{'f' * 64}"
WORKFLOW = f"  box-workflow:\n    version: 0.0.1\n    image: {WORKFLOW_IMAGE}\n    kernel: 0.2.0\n"


class WorkflowBoxImage(unittest.TestCase):
    """The workflow box image (glue#506): without OAF_WORKFLOW_IMAGE every data, code and tool node
    of a workflow fails `engine.not_found`. Pulled and self-checked by a one-shot with the /tmp its
    entry point verifies into, in the runner's allowlist, and given to both orchestrator processes."""

    def setUp(self):
        self.s = services(gen.render(manifest(EVERYTHING + DIAGNOSTIC + INGESTION + WORKFLOW)))

    def test_the_one_shot_runs_the_self_test_on_a_read_only_root_with_a_private_tmp(self):
        block = self.s["pull-box-workflow"]
        self.assertIn(f"    image: {WORKFLOW_IMAGE}\n", block)
        # The image's own entry point stays: it is what verifies the built-ins first.
        self.assertNotIn("entrypoint:", block)
        self.assertIn('    command: ["oaf-box-diagnostic", "--self-test"]\n', block)
        self.assertIn('    tmpfs: ["/tmp:rw,noexec,nosuid,nodev,size=64m,mode=0700,uid=10001"]\n',
                      block)
        self.assertIn("    network_mode: none\n", block)
        self.assertRegex(block, r"(?m)^    read_only: true$")
        self.assertEqual(volume_lines(block), [])
        self.assertNotIn("environment:", block)
        # No other box image's one-shot gets a tmpfs.
        for other in ("pull-box-diagnostic", "pull-box-ingestion"):
            self.assertNotIn("tmpfs:", self.s[other])

    def test_the_runner_waits_on_it_and_allows_it(self):
        runner = self.s["runner"]
        self.assertIn("      pull-box-workflow:\n        condition: service_completed_successfully",
                      runner)
        line = next(l for l in runner.splitlines() if "OAF_ALLOWED_BOX_IMAGES" in l)
        self.assertEqual(json.loads(line.split(": ", 1)[1].strip("'")),
                         [ENGINE_IMAGE, DIAG_IMAGE, INGEST_IMAGE, WORKFLOW_IMAGE])

    def test_both_orchestrator_processes_and_nobody_else_get_the_workflow_image(self):
        holders = sorted(n for n, b in self.s.items() if "OAF_WORKFLOW_IMAGE" in b)
        self.assertEqual(holders, ["orchestrator", "orchestrator-worker"])
        for name in holders:
            self.assertIn(f"      OAF_WORKFLOW_IMAGE: {WORKFLOW_IMAGE}\n", self.s[name])

    def test_without_the_piece_nothing_of_it_is_emitted(self):
        text = gen.render(manifest(EVERYTHING + DIAGNOSTIC + INGESTION))
        for needle in ("pull-box-workflow", "OAF_WORKFLOW_IMAGE", WORKFLOW_IMAGE):
            self.assertNotIn(needle, text)

    def test_without_an_orchestrator_or_a_runner_it_is_refused(self):
        with self.assertRaisesRegex(gen.ManifestError, "no orchestrator"):
            gen.render(manifest(WITHOUT_ORCHESTRATOR + WORKFLOW))
        with self.assertRaisesRegex(gen.ManifestError, "no runner"):
            gen.render(manifest(WITHOUT_ORCHESTRATOR_OR_ENGINE.replace(RUNNER, "") + WORKFLOW))


class FilesVolume(unittest.TestCase):
    """M18's object store: a volume of its own, held by `api`, prepared by `secrets-init`."""

    def setUp(self):
        self.text = gen.render(manifest(EVERYTHING))
        self.s = services(self.text)

    def test_the_api_reads_its_files_dir_from_the_volume(self):
        self.assertIn(f"      OAF_FILES_DIR: {gen.FILES_DIR}\n", self.s["api"])
        self.assertIn(f"      - {gen.FILES_VOLUME}:{gen.FILES_DIR}\n", self.s["api"])

    def test_it_is_separate_from_the_database_and_the_master_keys(self):
        self.assertNotIn(gen.FILES_VOLUME, ("pgdata", gen.MASTER_KEY_VOLUME))
        self.assertIn(gen.FILES_VOLUME, top_level_volumes(self.text))
        for path in ("/var/lib/postgresql/data", gen.MASTER_KEYS):
            self.assertFalse(gen.FILES_DIR.startswith(path) or path.startswith(gen.FILES_DIR))

    def test_only_the_api_processes_its_maintenance_pass_and_the_one_shot_that_prepares_it_hold_it(
        self,
    ):
        # `api-internal` since oaf-kernel#185: M18's get_installation_object_for_run streams a
        # pinned package's archive from the volume to the runner, and is told where it is.
        holders = sorted(n for n, b in self.s.items() if f"- {gen.FILES_VOLUME}:" in b)
        # `migrate-api` since OpenAgenticFramework#403: its `oaf-platform-install` stores the
        # verified platform packages there.
        self.assertEqual(holders, ["api", "api-internal", "files-maintenance", "migrate-api",
                                   "secrets-init"])
        self.assertIn(f"      OAF_FILES_DIR: {gen.FILES_DIR}\n", self.s["migrate-api"])
        self.assertIn(f"      OAF_FILES_DIR: {gen.FILES_DIR}\n", self.s["api-internal"])
        self.assertIn(f"chown {gen.API_UID} {gen.FILES_DIR}; chmod 0700 {gen.FILES_DIR}",
                      self.s["secrets-init"])

    def test_the_api_is_told_the_orchestrator_internal_listener(self):
        self.assertIn("      OAF_ORCHESTRATOR_INTERNAL_URL: http://orchestrator:9000\n", self.s["api"])
        self.assertNotIn("OAF_ORCHESTRATOR_INTERNAL_URL",
                         services(gen.render(manifest(WITHOUT_ORCHESTRATOR)))["api"])

    def test_no_service_logs_in_as_the_operator_held_maintenance_login(self):
        # `oaf_maint`'s password is printed once and stored nowhere (ADR 0010 point 7a), so no
        # service may name it: not as its login, not as a second login, not as a password file.
        body = yaml_without_comments(gen.render(manifest(EVERYTHING + DIAGNOSTIC + RUNNER_CHECK)))
        self.assertNotRegex(body, r"\boaf_maint\b")
        # And each maintenance setting names its own login's file, never the operator's.
        self.assertIn("OAF_MAINTENANCE_PASSWORD_FILE: /run/oaf/secrets/oaf_runner_maintenance.password", body)
        self.assertIn("OAF_MAINT_DATABASE_PASSWORD_FILE: /run/oaf/secrets/oaf_orchestrator_consumers.password",
                      body)
        self.assertIn("OAF_DATABASE_USER: oaf_files_maintenance", body)
        # oaf-triggers#24: the trigger service's consumer and schedule loop on their own logins.
        self.assertIn("OAF_MAINT_DATABASE_PASSWORD_FILE: /run/oaf/secrets/oaf_triggers_maintenance.password",
                      body)
        self.assertIn("OAF_MAINT_DATABASE_USER: oaf_triggers_maintenance", body)
        self.assertIn(
            "OAF_TRIGGERS_WORKER_DATABASE_PASSWORD_FILE: /run/oaf/secrets/oaf_triggers_worker.password",
            body)


class PlatformRoot(unittest.TestCase):
    """The release's platform root fingerprint (oaf-api#466): both api processes, from the file."""

    FP = "sha256:" + "0" * 64

    def test_both_api_processes_read_it_and_nothing_else_does(self):
        text = gen.render(manifest(EVERYTHING.replace(
            "pieces:\n", f"platform_root_fingerprint: {self.FP}\npieces:\n", 1)))
        line = f"      OAF_PLATFORM_ROOT_FINGERPRINT: {self.FP}\n"
        holders = sorted(n for n, b in services(text).items() if "OAF_PLATFORM_ROOT_FINGERPRINT" in b)
        # `migrate-api` verifies the image's platform packages against it (OpenAgenticFramework#403).
        self.assertEqual(holders, ["api", "api-internal", "migrate-api"])
        for name in holders:
            with self.subTest(service=name):
                # Written out, never `${...}`: the release's trust anchor is not a shell override.
                self.assertIn(line, services(text)[name])

    def test_a_release_without_one_emits_none(self):
        self.assertNotIn("OAF_PLATFORM_ROOT_FINGERPRINT", gen.render(manifest(EVERYTHING)))

    def test_a_malformed_or_repeated_value_is_refused(self):
        for bad in ("sha256:" + "A" * 64, "sha256:" + "0" * 63, "0" * 64, "sha512:" + "0" * 64):
            with self.subTest(value=bad), self.assertRaisesRegex(gen.ManifestError, "platform_root"):
                gen.parse_manifest(GOOD.replace("pieces:\n", f"platform_root_fingerprint: {bad}\npieces:\n", 1))
        twice = f"platform_root_fingerprint: {self.FP}\n" * 2
        with self.assertRaisesRegex(gen.ManifestError, "given twice"):
            gen.parse_manifest(GOOD.replace("pieces:\n", twice + "pieces:\n", 1))

    def test_the_repository_release_names_one(self):
        self.assertRegex(gen.load(str(ROOT / "release.yaml"))["platform_root_fingerprint"],
                         r"^sha256:[0-9a-f]{64}$")

    #: Images known to carry the pgvector extension. Ours is first; the extension project's own
    #: convenience image stays listed because reverting to it is a pin change, not a code change.
    PGVECTOR_IMAGES = ("ghcr.io/openagenticframework/oaf-postgres@", "pgvector/pgvector:")

    def test_the_repository_release_runs_pgvector(self):
        """oaf-api from #459 on creates the `vector` extension at bootstrap (glue#77's gate), so a
        database image without it makes every api pin from that merge on fail to start.

        This asserts the image is one of a known list rather than that its NAME contains pgvector.
        #191 moved the database to an image we build, whose name says nothing about the extension,
        and the old assertion read the name — so the guard would have had to be deleted to make the
        pin land, which is how a guard stops guarding. What proves the extension is actually in
        there is oaf-postgres's own self-test, which runs `CREATE EXTENSION vector`, a real distance
        query and an hnsw index build on every pull request and before every publish. A manifest
        test cannot pull an image, so a known-good list is the strongest check available here, and
        it still fails on a plain `postgres:` pin, which is the mistake worth catching."""
        image = gen.load(str(ROOT / "release.yaml"))["pieces"]["postgres"]["image"]
        self.assertTrue(image.startswith(self.PGVECTOR_IMAGES),
                        f"{image} is not a known pgvector-carrying image")


class RunnerCheckHostPorts(unittest.TestCase):
    """docs/operations/runner-check.md tells an operator with no SSH server to set
    OAF_RUNNER_CHECK_HOST_PORTS. That only works if compose hands it to the runner, and an unset or
    empty value must still mean a port the host listens on, never an empty list (which it refuses).

    The default is the UI port rather than 22 (glue#724). The check requires the RUNNER itself to
    connect to the target before a refusal from inside a box means anything, so a default naming a
    port nothing listens on makes the check unable to pass and setup unable to finish -- measured on
    a host with no SSH server, where `[22]` left step 6 stuck. The UI port is the one port the
    install guarantees: `ui` is in REQUIRED_PIECES and publishes it."""

    def setUp(self):
        self.rendered = services(gen.render(manifest(EVERYTHING + RUNNER_CHECK)))
        self.runner = self.rendered["runner"]
        self.doc = (ROOT / "docs" / "operations" / "runner-check.md").read_text()

    def test_the_runner_receives_the_setting_with_its_default_for_unset_and_empty(self):
        self.assertIn(
            "      OAF_RUNNER_CHECK_HOST_PORTS: "
            "'${OAF_RUNNER_CHECK_HOST_PORTS:-[${OAF_UI_PORT:-8080}]}'\n",
            self.runner)

    def test_only_the_runner_receives_it(self):
        s = services(gen.render(manifest(EVERYTHING + RUNNER_CHECK)))
        self.assertEqual([n for n, b in s.items() if "OAF_RUNNER_CHECK_HOST_PORTS" in b], ["runner"])

    @staticmethod
    def _host_port_expression(published):
        """The host-port field of a compose `ports:` line, as an expression.

        Split on colons at brace depth 0 only: every field here is a `${VAR:-default}` that
        contains its own colon, so a plain `.split(":")` tears them apart.
        """
        spec = published.strip().removeprefix("- ").strip().strip('"')
        fields, depth, start = [], 0, 0
        for i, ch in enumerate(spec):
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
            elif ch == ":" and depth == 0:
                fields.append(spec[start:i])
                start = i + 1
        fields.append(spec[start:])
        # host:container, or bind:host:container.
        return fields[-2]

    def test_the_default_is_the_PORT_THE_UI_PUBLISHES_not_a_second_literal(self):
        """The two must move together. A hand-copied 8080 in the default would keep working while
        OAF_UI_PORT was changed, and the check would then probe a port nothing listens on -- the
        exact fault glue#724 is about, reintroduced silently.

        Asserted as EQUALITY, not containment. Checking only that both strings *contain*
        `${OAF_UI_PORT:-8080}` passes on `[9${OAF_UI_PORT:-8080}]` and on
        `${OAF_UI_PORT:-8080}0` -- both of which probe a port nothing listens on while reading
        as though the two were pinned together. `test_the_substring_form_of_this_test_would_not_
        have_caught_a_wrapped_expression` below is the negative control for that.
        """
        published = [l for l in self.rendered["ui"].splitlines() if ":80\"" in l]
        self.assertTrue(published, f"the ui publishes no host port: {self.rendered['ui']}")
        host_port = self._host_port_expression(published[0])
        self.assertEqual("${OAF_UI_PORT:-8080}", host_port)
        self.assertEqual(f"'${{OAF_RUNNER_CHECK_HOST_PORTS:-[{host_port}]}}'",
                         gen.RUNNER_CHECK_HOST_PORTS)

    def test_the_substring_form_of_this_test_would_not_have_caught_a_wrapped_expression(self):
        """A control on the test above, not on the code.

        An assertion is only worth what it rejects. These three values all CONTAIN the UI port
        expression and all probe a port nothing listens on, so a containment check passes every
        one of them; the equality above rejects all three. Without this, a later edit could
        quietly relax that assertion back to `assertIn` and nothing would say so.
        """
        ui = "${OAF_UI_PORT:-8080}"
        for wrong in (f"'${{OAF_RUNNER_CHECK_HOST_PORTS:-[9{ui}]}}'",
                      f"'${{OAF_RUNNER_CHECK_HOST_PORTS:-[{ui}0]}}'",
                      f"'${{OAF_RUNNER_CHECK_HOST_PORTS:-[22, {ui}]}}'"):
            self.assertIn(ui, wrong, "the control is wrong: this must pass a containment check")
            self.assertNotEqual(f"'${{OAF_RUNNER_CHECK_HOST_PORTS:-[{ui}]}}'", wrong)
        # And the real value is the one that survives equality.
        self.assertEqual(f"'${{OAF_RUNNER_CHECK_HOST_PORTS:-[{ui}]}}'", gen.RUNNER_CHECK_HOST_PORTS)

    def test_the_ui_is_required_so_the_default_always_has_a_listener(self):
        """If `ui` ever becomes optional, the default stops being a port the host listens on, and
        this fails rather than the install silently going back to an unpassable check. That a
        manifest without it is refused is already covered by RequiredPieces above."""
        self.assertIn("ui", gen.REQUIRED_PIECES)

    def test_the_doc_names_the_variable_compose_reads_and_its_default(self):
        exported = re.search(r"export (OAF_RUNNER_CHECK_HOST_PORTS)='(\[[0-9, ]+\])'", self.doc)
        self.assertIsNotNone(exported, "the doc gives no export of the setting")
        self.assertIn(f"${{{exported.group(1)}:-", self.runner)
        json.loads(exported.group(2))  # the form the doc shows is the JSON list the runner parses
        self.assertIn("unset or empty means the UI port", self.doc)

    def test_the_committed_install_carries_it(self):
        committed = services((ROOT / "compose.yaml").read_text())["runner"]
        self.assertIn(
            "OAF_RUNNER_CHECK_HOST_PORTS: '${OAF_RUNNER_CHECK_HOST_PORTS:-[${OAF_UI_PORT:-8080}]}'",
            committed)



class TriggersPiece(unittest.TestCase):
    """oaf-triggers (OpenAgenticFramework#71): its service and its migration one-shot appear with
    the pin, in the plan's migration order, reachable only on the internal network, and refused
    without the orchestrator its firings start runs on."""

    def setUp(self):
        self.s = services(gen.render(manifest(EVERYTHING)))

    def test_migrate_triggers_runs_after_every_other_chain(self):
        # The phase 2 plan: migrate-api -> migrate-runner -> migrate-orchestrator ->
        # migrate-triggers. Each predecessor is a completed-successfully dependency.
        block = self.s["migrate-triggers"]
        for before in ("migrate-api", "migrate-runner", "migrate-orchestrator"):
            with self.subTest(before=before):
                self.assertIn(f"      {before}:\n        condition: service_completed_successfully",
                              block)
        self.assertIn("oaf-migrate upgrade --module m11_triggers --migrations "
                      "oaf_triggers.migrations --no-guard", block)
        self.assertIn('    restart: "no"', block)

    def test_the_service_waits_on_its_chain_and_the_token_writer(self):
        block = self.s["triggers"]
        for before in ("migrate-api", "first-boot", "migrate-triggers"):
            with self.subTest(before=before):
                self.assertIn(f"      {before}:\n        condition: service_completed_successfully",
                              block)

    def test_the_service_is_told_its_two_logins_its_token_and_both_listeners(self):
        block = self.s["triggers"]
        self.assertEqual(login(block), "oaf_app")
        for line in ("      OAF_WORKER_DATABASE_USER: oaf_worker",
                     "      OAF_WORKER_DATABASE_PASSWORD_FILE: /run/oaf/secrets/oaf_worker.password",
                     f"      OAF_SERVICE_TOKEN_FILE: {TOKEN_DIR}/{TOKEN_FILE}",
                     "      OAF_API_INTERNAL_URL: http://api-internal:9000",
                     "      OAF_ORCHESTRATOR_INTERNAL_URL: http://orchestrator:9000",
                     "      OAF_PUBLIC_URL: ${OAF_API_PUBLIC_ORIGIN:-http://localhost:${OAF_API_PORT:-8000}}"):
            with self.subTest(line=line):
                self.assertIn(line + "\n", block)

    def test_the_service_publishes_nothing_and_stays_on_the_internal_network(self):
        block = self.s["triggers"]
        self.assertNotIn("ports:", block)
        self.assertIn("    networks: [internal]\n", block)

    def test_the_gateway_forwards_to_it_only_when_it_is_pinned(self):
        self.assertIn("      OAF_TRIGGERS_URL: http://triggers:8004\n", self.s["api"])
        bare = services(gen.render(manifest(EVERYTHING.replace(TRIGGERS, ""))))
        self.assertNotIn("OAF_TRIGGERS_URL", bare["api"])
        self.assertNotIn("triggers", bare)
        self.assertNotIn("migrate-triggers", bare)

    def test_triggers_without_the_orchestrator_are_refused(self):
        with self.assertRaisesRegex(gen.ManifestError, r"triggers makes internal calls and "
                                                       r"cannot work without `orchestrator`"):
            gen.render(manifest(WITHOUT_ORCHESTRATOR + TRIGGERS))

    def test_triggers_without_the_token_writer_are_refused(self):
        no_writer = EVERYTHING.replace("entry_points: auth firstboot internal worker sweeper files",
                                       "entry_points: none").replace(RUNNER, "").replace(
                                           ORCHESTRATOR, "").replace(ENGINES, "")
        with self.assertRaisesRegex(gen.ManifestError, r"triggers makes internal calls"):
            gen.render(manifest(no_writer))

    def test_the_repository_release_pins_triggers(self):
        m = gen.load(str(ROOT / "release.yaml"))
        piece = m["pieces"]["triggers"]
        self.assertRegex(piece["image"],
                         r"^ghcr\.io/openagenticframework/oaf-triggers@sha256:[0-9a-f]{64}$")
        self.assertRegex(piece.get("commit", ""), r"^[0-9a-f]{40}$")
        committed = services((ROOT / "compose.yaml").read_text())
        self.assertIn("triggers", committed)
        self.assertIn("migrate-triggers", committed)



class ReleasePieces(unittest.TestCase):
    """``OAF_RELEASE_PIECES`` on ``api`` (contract M17, amended 2026-12-10): Platform health's
    release pins, rendered from the committed manifest."""

    def setUp(self):
        self.manifest = gen.load(str(ROOT / "release.yaml"))
        # Rendered here, not read from compose.yaml, so the generator itself is what is tested;
        # the drift check proves the committed file is this rendering.
        self.blocks = services(gen.render(self.manifest))

    def _value(self, block: str) -> dict:
        line = next(x for x in block.split("\n") if x.startswith("      OAF_RELEASE_PIECES: "))
        quoted = line.split(": ", 1)[1]
        self.assertTrue(quoted.startswith("'") and quoted.endswith("'"), quoted[:40])
        return json.loads(quoted[1:-1].replace("''", "'").replace("$$", "$"))

    def test_a_dollar_or_quote_in_a_value_reaches_the_api_unchanged(self):
        import copy
        odd = copy.deepcopy(self.manifest)
        odd["release"] = "it's $HOME"
        line = next(x for x in gen.render(odd).split("\n") if x.startswith("      OAF_RELEASE_PIECES: "))
        self.assertIn("$$HOME", line)
        self.assertIn("it''s", line)
        self.assertEqual(self._value(services(gen.render(odd))["api"])["release"], "it's $HOME")

    def test_a_value_json_would_escape_is_refused_not_written(self):
        import copy
        odd = copy.deepcopy(self.manifest)
        odd["release"] = 'say "hi"'
        with self.assertRaises(gen.ManifestError):
            gen.render(odd)

    def test_only_the_api_carries_the_release_list(self):
        holders = {n for n, b in self.blocks.items() if "OAF_RELEASE_PIECES:" in b}
        self.assertEqual(holders, {"api"})

    def test_the_list_is_the_release_and_every_piece_with_an_image(self):
        value = self._value(self.blocks["api"])
        self.assertEqual(value["release"], self.manifest["release"])
        expected = [{"name": n, "version": f["version"], "image": f["image"]}
                    for n, f in self.manifest["pieces"].items() if f.get("image")]
        self.assertEqual(value["pieces"], expected)
        names = [p["name"] for p in value["pieces"]]
        self.assertIn("api", names)
        self.assertIn("ui", names)
        # box has no image of its own, so it is not a running piece.
        self.assertIn("box", self.manifest["pieces"])
        self.assertNotIn("box", names)


if __name__ == "__main__":
    unittest.main()
