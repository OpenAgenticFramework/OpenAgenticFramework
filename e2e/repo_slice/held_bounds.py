# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""Bounds for work done inside a **held** model call, and a refusal to measure a dead run.

Both come out of glue#76. They live here, beside `box_probe`, rather than in the exit suite itself
because the exit suite imports `pytest` and the repository's unit gate is
`python3 -I -m unittest discover -s tests`, where pytest is not installed -- so a control that
imported the suite would break that job for every test in it. A bound and a liveness check are pure
logic and reusable; the suites import them.
"""

from __future__ import annotations

import math
import re
import time
from collections.abc import Callable

#: **What a box waits for a held model call before abandoning it.**
#:
#: Measured 21 Nov 2026 in `oaf-smoke-p3-exit2`: two runs in the same stack died at **exactly 181 s**
#: after `engine.started`, and the `POST /stub/release` meant to unblock them arrived 2m17s later.
#: The box reports that abandonment as `engine.llm_error` / `llm.provider_unavailable`, which reads
#: like the live provider being down -- and in those runs the engine was the stub.
HELD_CALL_BOUND_S = 180.0
#: Kept clear of the bound, so a probe that runs long still leaves the hold usable. (An earlier
#: comment here claimed `subprocess.run(timeout=0)` disables the timeout: it does not -- `None`
#: does, and 0 expires at once. The hazard this margin guards is the opposite one: a probe given
#: everything that is left finishes exactly when the box gives up.)
HELD_MARGIN_S = 30.0


class HoldSpent(AssertionError):
    """Raised when work is attempted inside a hold that has nothing left.

    An `AssertionError` on purpose: in a suite, a probe begun after its hold is spent produces a
    measurement about a run the box has already abandoned, and that is a failure to report rather
    than a condition to work around.
    """


class Hold:
    """The budget left in a held model call, so every probe inside it is bounded by what remains.

    **Bounds have to decrease inward and these did not.** The exit suite's `box_calls` waited up to
    240 s for a box and then gave its `docker exec` 300 s -- up to 540 s of work inside a hold the
    box abandons at 180. The hold therefore outlived the run it was holding: the release arrived
    after the run had already failed, and a check that depended on the run's own tool blamed its
    echo count for a run that was dead.

    **The clock starts when the hold does**, which is why the suite builds one as it starts the held
    run rather than later: time spent getting to the first probe is time the box has already spent
    waiting, and excluding it is how a budget silently exceeds its bound.
    """

    #: Below this there is no point starting a probe: it would expire before doing anything useful,
    #: and a probe that cannot finish is noise rather than a measurement.
    FLOOR_S = 5.0

    def __init__(self, bound_s: float = HELD_CALL_BOUND_S) -> None:
        # **A bound must be a finite number.** `Hold(float("inf")).left()` handed back infinity and
        # a NaN bound handed back NaN, because `NaN < FLOOR_S` is false -- so the refusal was
        # bypassed and a probe got an unusable deadline, which is the fault this class exists to
        # prevent wearing a different hat.
        if not math.isfinite(bound_s) or bound_s <= 0.0:
            raise ValueError(f"a hold's bound must be a finite positive number of seconds, not {bound_s!r}")
        self.started = time.monotonic()
        self.bound_s = float(bound_s)

    def left(self) -> float:
        """Seconds a probe may take now: what remains, less the margin.

        **Raises `HoldSpent` when there is not enough left to be worth starting.** An earlier form
        returned a 5 s floor instead -- which handed out five fresh seconds on *every* call, so a
        spent hold granted time indefinitely and the total was unbounded again. A floor is only
        safe as a refusal, never as a grant.
        """
        remaining = self.bound_s - (time.monotonic() - self.started) - HELD_MARGIN_S
        if remaining < self.FLOOR_S:
            raise HoldSpent(
                f"the hold has {max(0.0, remaining):.1f} s left of its {self.bound_s:.0f} s bound "
                f"({self.spent():.0f} s spent): the box has abandoned, or is about to abandon, the "
                f"call this work sits inside, so anything measured after it is about a dead run")
        return remaining

    def spent(self) -> float:
        return time.monotonic() - self.started


def dead_run_message(run_id: str, status: str, before_what: str, explanation: str) -> str:
    """What to say when a run has died before the thing being measured could happen.

    `echoed == 1` blamed the echo when the truth was a run that never reached its pull-request tool,
    four layers down. A check whose subject has died must name the death, not the count.
    """
    return (f"run {run_id} is {status!r} before {before_what}, so nothing downstream of it can be "
            f"measured and its absence means nothing. {explanation}")


#: The statuses from which nothing further can be produced.
DEAD = ("failed", "cancelled", "expired", "timed_out")


#: How often the model stub's `holding` count is read while waiting for a run to reach its hold.
HELD_POLL_S = 1.0


def wait_until_held(read_holding: Callable[[], int], before: int, hold: Hold,
                    sleep: Callable[[float], None] = time.sleep) -> int:
    """Wait until the model stub holds one more step than it did before the run started.

    **A box that is up is not a box whose model call is held.** The exit suite probed the box and
    then released, but the box clones and boots its engine before its first model call reaches the
    stub. A release that arrives first frees nothing (`release()` sets the event only while a step
    is held), so the run's call is held afterwards until the stub's gate, the box abandons it at
    `HELD_CALL_BOUND_S`, and the run ends `engine.llm_error` -- which both held checks then
    reported as something about the run rather than about the release.

    `before` is the count read before the run started, so a step another run left held is not
    taken for this one. Bounded by the hold: when it is spent, the failure says the run never
    reached its held call, not that a probe ran long. Answers the count that satisfied it.
    """
    while True:
        holding = read_holding()
        if holding > before:
            return holding
        try:
            hold.left()
        except HoldSpent as exc:
            raise AssertionError(
                f"the model stub never held this run's step: holding {holding}, {before} before the "
                f"run started, {hold.spent():.0f} s into a {hold.bound_s:.0f} s hold. A release now "
                f"would free nothing and the box would abandon the call; {exc}") from None
        sleep(HELD_POLL_S)


def check_released(answer: object) -> int:
    """The number of held steps `POST /stub/release` freed, refusing zero.

    The suite discarded this answer, so a release that freed nothing looked exactly like one that
    worked, and the failure surfaced minutes later as a run that died of its own abandoned call.
    """
    released = answer.get("released") if isinstance(answer, dict) else None
    if not isinstance(released, int) or isinstance(released, bool) or released < 1:
        raise AssertionError(f"the release freed no held step ({answer!r}): the run's model call was "
                             f"not held when the release arrived, so the box will abandon it rather "
                             f"than continue")
    return released


#: The longest an access token can live: `access_token_minutes` is 1 to 15 and defaults to 15
#: (ADR 0009 amendment 6). Used only as a floor for "this run must have renewed by now", so the
#: maximum is the conservative direction -- a shorter setting renews sooner, never later.
ACCESS_TOKEN_MAX_MIN = 15


#: What the assistant exit child prints when it renewed the shared session (`_hand_back` in
#: tests/exit/assistant/run_assistant_exit.py).
CHILD_RENEWED = re.compile(r"assistant exit: renewed the session (\d+) time\(s\)")


def child_renewals(output: str | None) -> int:
    """How many times the assistant exit child renewed the suite's session, from its output.

    The child holds the same refresh chain as the suite and hands the token back, but its renewals
    happened in another process, so `p.refreshes` never saw them: a 60-minute run whose only renewal
    was the child's reported "renewed the session 0 time(s)" and failed `renewal_verdict` (#76).
    """
    return sum(int(n) for n in CHILD_RENEWED.findall(output or ""))


def renewal_verdict(refreshes: int, ran_for_s: float,
                    max_min: int = ACCESS_TOKEN_MAX_MIN) -> str | None:
    """Why a run's session-renewal count is wrong, or `None` when it says nothing.

    **An outcome, not a mechanism.** A renewal *count* cannot be asserted: it pins a suite to how
    long it happened to take, which is why it was made a print. But zero renewals on a run that
    **outlived its access token** is an outcome -- it means the renewal never fired and something
    else kept the session alive, so the path is dead code and the next slow run fails as before.

    Below the token's longest possible life this returns `None`: a short run must assert nothing,
    which is the half the original assertion got wrong.
    """
    if ran_for_s <= (max_min + 1) * 60:
        return None
    if refreshes >= 1:
        return None
    return (f"the suite ran {ran_for_s / 60:.0f} min -- longer than the longest access token can "
            f"live ({max_min} min, ADR 0009 amendment 6) -- and renewed the session {refreshes} "
            f"time(s). Either the renewal never fired and something else kept this session alive, "
            f"in which case this path is dead code and the next slow run fails as before, or the "
            f"token's lifetime is no longer what this check believes.")
