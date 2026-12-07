# Runs

A run is one execution of an agent or a workflow: what it was asked, what it did step by step, and
what came back. Every run in this workspace is listed here, newest first, whatever started it — a
person, a test, a schedule, an API key or another run.

Choose **Runs** in the main navigation.

## What you can do here

- **Narrow the list** by **Status**, or by when a run **Started** (the last hour, 24 hours, 7 days
  or 30 days).
- **Open a run** to read its status, **What happened** step by step and its **Answer**.
- **Download what a run produced**, under **Files**.
- **Stop a run** that has not ended, with **Cancel run**.
- **Answer what is waiting on somebody**, under **Pending actions**.
- **Choose how long ended runs are kept**: **Settings → Run settings**.

## Statuses

- **Queued**, **Starting**: accepted, waiting for its sealed box.
- **Running**: working now.
- **Waiting**: stopped for something it needs — an approval, a timer or an event — and carries on by
  itself when that arrives.
- **Succeeded**: it finished and its answer is on the run.
- **Failed**: it stopped on an error, which the run names.
- **Cancelled**: somebody or something stopped it.
- **Timed out**: it hit a limit, and the run says which.

## Open a run

The run page shows, from the top:

- the **Status**, and the agent it ran, as a link to that agent;
- **What happened**: one line per thing the run did — the model answered, a tool ran, a step
  finished, an approval was asked for. While the run is going, new lines appear by themselves.
- the **Answer** it produced, or "This run ended without an answer.";
- **About this run**: **Ran** (what it ran and which version), **Started by**, **Attempt**,
  **Started**, **Ended**, **Took**, and **Test run** when it was a test of a draft;
- **Files**: everything the run saved, each with a **Download**.

A run that has not ended offers **Cancel run**. It asks first: the run stops, its sealed box is
removed, and a cancelled run cannot be resumed.

## Pending actions

**Pending actions** lists what runs and people are waiting on somebody to approve or reject. Choose
**Show** to see only the **Open** ones or **All** of them.

Open one to read **What is asked** and **The change** it would make, then choose **Approve** or
**Reject**. You can add a **Comment (optional)**. Approving lets the run it was holding go ahead;
rejecting stops it. An answer cannot be changed.

An action with a **Deadline** says what happens when the deadline passes: it is rejected, approved,
or the run fails.

## Limits

- The list filters by status and by start time. Filters for workflows and triggers arrive with the
  phases that add them.
- The list names the agent a run ran. A run of another kind says only its kind there, and the
  run page names exactly what it ran. If the agent cannot be read — it was deleted, or it is
  not yours to see — the row shows its id instead of a name.
- Ended runs are kept for **30 days** by default, **1 to 365**. After that a run and its files are
  deleted, unless a file is pinned — see [Your workspace](workspace.md#limits).
- A run set to keep a summary only shows no input, output or error details, and says so.
- You cannot answer a pending action you created: somebody else in this workspace has to.
- A pending action that is a **Form** is answered on its own screen, which is not available yet.
- The steps canvas for workflow runs arrives with workflows.

## Related

- [Agents](agents.md): where agent runs come from.
- [Tests](tests.md): every test run is a real run and appears here.
- [Your workspace](workspace.md): how long runs are kept, and spend.
