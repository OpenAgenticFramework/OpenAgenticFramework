# Node kinds

Every kind of step you can put on a workflow canvas, what it puts out, and where it runs. Thirty
kinds, all at version 1.

Open a workflow, choose **Add a step**, and the palette lists them by group. Open a step and its
panel is titled **{name} ({kind})**.

## Where a step runs

**On the platform.** Triggers, agents, logic, the two people steps and **Respond to webhook** run
inside the platform itself. They never touch your data with anything but the expression library.

**In the box.** Data steps, **Call a tool**, **Code** and the other outputs run in a sealed
container started for that run and thrown away when it ends. Nothing in it is kept, it has no access
to the host, and its way out is an allowlist. A **Code** step goes further: it runs in a second
container of the same box with no network at all (see [The code node](code-node.md)).

That split is why a **Code** step cannot call a web service but **Send a webhook** can: the first
has no network, the second is the box's own, allowlisted way out.

## How it runs

Every step panel has **How it runs**:

- **Runs**: **Once per item** or **Once for all items**. Some kinds offer both and some only one;
  the table below says which. A step that runs once per item is given `item`; one that runs once for
  all items is given `items`.
- **If it fails**: **Stop the run**, **Continue with the next step**, or **Follow its error
  connection**. The last one gives the step an extra output port, `error`.
- **Retries**, **First wait, in seconds**, **Wait between retries** (**The same each time** or
  **Longer each time**) and **Longest wait, in seconds**.
- **Always run, even when an earlier step failed**.

**A step with no items is skipped,** and so is everything after it, unless **Always run** is on. A
skipped step shows dimmed in the run view.

## Ports

A port is where a connection starts or ends. Most kinds have one input, `main`, and one output,
`main`. The branching kinds have more, and two kinds grow their ports from their settings:

- **Switch** has one output per case — `case_1`, `case_2`, … — plus `default`.
- **Merge** has one input per incoming branch — `in_1` … `in_n` — set by **Number of inputs**
  (2 to 10). It waits until every incoming branch has delivered or been skipped.
- **Loop over items** takes `main` and `loop_back`, and puts out `body` and `done`. Its inner
  section runs once per item, and the results come back in the order the items went in.

Any step set to **Follow its error connection** also has an `error` output.

## What flows between steps

A list of JSON objects. Files travel as references, never as content inside an item, and a step
output over 10 MB — the workspace's setting, 10 by default and 100 at the most — is stored away and
passed as a reference too, so nothing in a run holds an unbounded list in memory.

A connection may carry a mapping that reshapes each item on the way through — that is what
[Expressions](expressions.md) is about. With no mapping, items pass to the next step unchanged.

## The kinds

A setting marked \* is required. **Settings** names the fields as the panel labels them; the
expression ones are listed again in [Expressions](expressions.md#where-you-write-them).

### Triggers (trigger)

| Step | Kind | Runs in | Mode | Out ports | Settings |
|---|---|---|---|---|---|
| **Manual start** | `trigger.manual` | platform | all items | `main` | **Input format** |
| **Webhook** | `trigger.webhook` | platform | all items | `main` | **How callers prove who they are**, **When to answer**, **Time limit, in seconds** |
| **Schedule** | `trigger.schedule` | platform | all items | `main` | **Time zone**\*, **If a run was missed**, **Cron schedule**, **Every so many minutes**, **Every day at** |
| **Watcher** | `trigger.watcher` | platform | all items | `main` | **Source**\*, **Address (URL)**, **Connection**, **Check every, in seconds** |
| **Inbound email** | `trigger.email` | platform | all items | `main` | **Allowed senders** |
| **API call** | `trigger.api` | platform | all items | `main` | **Input format** |
| **Called by a workflow** | `trigger.workflow` | platform | all items | `main` | **Input format** |

### Agents (agent)

| Step | Kind | Runs in | Mode | Out ports | Settings |
|---|---|---|---|---|---|
| **Agent** | `agent.published` | platform | per item or all items (default: per item) | `main` | **Agent**\*, **Conversation key**, **Keep the original item** |
| **Quick agent** | `agent.quick` | platform | per item or all items (default: per item) | `main` | **Quick agent**\*, **Keep the original item** |

### Logic (logic)

| Step | Kind | Runs in | Mode | Out ports | Settings |
|---|---|---|---|---|---|
| **If** | `logic.if` | platform | per item | `true`, `false` | **Condition**\* |
| **Switch** | `logic.switch` | platform | per item | `case_<n>`, `default` | **Cases**\* |
| **Loop over items** | `logic.loop` | platform | all items | `body`, `done` | none |
| **Merge** | `logic.merge` | platform | all items | `main` | **Number of inputs**\* |
| **Wait** | `logic.wait` | platform | all items | `main` | **Wait until**, **Wait, in seconds**, **Event key** |
| **Run a workflow** | `logic.subworkflow` | platform | all items | `main` | **Workflow**\*, **Wait for it to finish** |
| **Stop with an error** | `logic.stop_error` | platform | all items | none | **Message**\* |

### Data (data)

| Step | Kind | Runs in | Mode | Out ports | Settings |
|---|---|---|---|---|---|
| **Set fields** | `data.set` | the box | per item | `main` | **Fields**\* |
| **Map fields** | `data.map` | the box | per item | `main` | **Fields**\* |
| **Filter** | `data.filter` | the box | per item | `main` | **Keep items where**\* |
| **Sort** | `data.sort` | the box | all items | `main` | **Sort by**\*, **Order** |
| **Aggregate** | `data.aggregate` | the box | all items | `main` | **Operation**\*, **Value**, **Group by** |
| **Code** | `data.code` | the box | per item or all items (default: per item) | `main` | **Source**\*, **Time limit, in seconds** |

### Tools (tool)

| Step | Kind | Runs in | Mode | Out ports | Settings |
|---|---|---|---|---|---|
| **Call a tool** | `tool.call` | the box | per item or all items (default: per item) | `main` | **Tool**\*, **Connection**, **Arguments**\*, **Run without asking for approval**, **Safe after untrusted input** |

### People (human)

| Step | Kind | Runs in | Mode | Out ports | Settings |
|---|---|---|---|---|---|
| **Approval** | `human.approval` | platform | per item or all items (default: all items) | `approved`, `rejected` | **Subject**\*, **Description**, **Who approves**, **Deadline, in seconds**, **Deadline**, **When the deadline passes** |
| **Form** | `human.form` | platform | per item or all items (default: all items) | `submitted`, `rejected` | **Subject**\*, **Description**, **Who approves**, **Deadline, in seconds**, **Deadline**, **When the deadline passes**, **Form fields**\* |

### Outputs (output)

| Step | Kind | Runs in | Mode | Out ports | Settings |
|---|---|---|---|---|---|
| **Respond to webhook** | `output.respond_webhook` | platform | all items | `main` | **Status code**, **Headers**, **Body** |
| **Send a webhook** | `output.webhook` | the box | per item or all items (default: per item) | `main` | **Connection**\*, **Path under the connection's address**\*, **Body**, **Run without asking for approval**, **Safe after untrusted input** |
| **Write a file** | `output.write_file` | the box | per item or all items (default: per item) | `main` | **Name**\*, **Content type**\*, **Content**\* |
| **Save an artifact** | `output.artifact` | the box | per item or all items (default: per item) | `main` | **Name**\*, **Content type**\*, **Content**\* |
| **Send a message** | `output.message` | the box | per item or all items (default: per item) | `main` | **Tool**\*, **Connection**, **To**\*, **Subject**\*, **Body**\* |

**A retried save keeps one file.** If a **Write a file** or **Save an artifact** step is attempted
again — the machine running it stopped, or you turned retries on — the run saves **one file** for that
item, not one per attempt. Two items that write the same
name are still two files.

## An agent step's output

An **Agent** or **Quick agent** step puts out exactly one item per answer:
`{answer, data, files, run}`. `run` says which definition answered — for a quick agent, this
workflow and version and the step's own name.

The answer does not say which item it came from. To keep that, turn on **Keep the original item**: each
answer then also has `source`, the item as it reached the step, before the connection's mapping. An item
that failed has no `source`. It is off unless you turn it on.

Use it when one run holds many items, for example a step that puts out one item per feed entry, then an
**Agent** that classifies each one, then a step that builds one digest. If the agent's output format has a
`topic` field, the last step reads the topic as `item.data.topic` and the link as `item.source.link`. A
**Quick agent** has no output format: its reply is `item.answer`.

A feed **Watcher** starts one run for each entry, so it cannot feed one digest of many entries. In such a
run the entry's link is `item.source.item.link`.

## What publishing refuses

**While you are editing, a problem does not stop you.** The draft is still saved and the editor
shows what is wrong, so you can leave a half-built graph and come back to it. **Publishing is what
refuses.**

These are the graph problems, with the message the editor shows. Most name the step they are about,
so you can open it from the outline; "needs a trigger" is about the whole workflow and names no
step.

| What is wrong | What it says |
|---|---|
| no trigger | The workflow needs a trigger to start it. |
| two steps with one name | Two steps have the same name. |
| a kind that is not installed here | This step's kind is not installed. |
| settings missing or wrong | This step's settings are not complete or not valid. |
| an expression that does not check out | An expression in this step has a problem. |
| a connection into a trigger | A trigger cannot receive a connection. |
| a connection to a step or port that is not there | This connection points to a step or port that does not exist. |
| a ring of steps outside a loop | Steps can only repeat inside a loop. |
| two **Respond to webhook** steps on one path | Two "respond to webhook" steps are on the same path. |
| a deadline set to approve | When the deadline passes, a request can only be rejected or fail the run. |

Two of those are worth a word more.

**A deadline that passes is never a yes.** An **Approval** or **Form** step may set **When the
deadline passes** to **Reject** or **Fail the run**, and nothing else. A request nobody answered is
not an approval.

**A ring of steps is only allowed inside a loop.** Anywhere else it would be a run with no end. The
editor marks it as you draw it, and publishing refuses it — before it can fail at three in the
morning.

Publishing then checks what a graph alone cannot say, and refuses:

| What is wrong | What it answers |
|---|---|
| a step's kind or version is not installed | Unknown node kind or version. |
| an agent, sub-workflow or error workflow that is not published | `workflow.reference_not_published` |
| a **Quick agent** whose model or engine cannot do what its settings ask | `workflow.quick_agent_invalid` |
| a tool version that no longer exists | `tool.version_not_found` |
| a connection you may not use | You are not allowed to use this connection. |
| a connection that would enter the box on a remote runner | `connection.enters_box_on_remote_runner` |
| an allowed host that is private, loopback, link-local, a metadata address, carrier-grade NAT or platform-internal | `workflow.allowed_host_invalid` |
| the workflow's tests did not pass | The workflow's tests did not pass, so it was not published. |

A refusal writes nothing at all — no version, no trigger change — so fixing the problem and
publishing again works, with the same approval if one was needed. The codes above are the ones with
no message of their own yet; the editor shows the code.

## Versions

A kind has a version, and a published workflow records the version of every kind it uses, along with
the agent versions, tool pins, the expression language version and the workflow image. An upgrade
that ships a version 2 of a kind leaves version 1 in place, so a published workflow keeps running
exactly as it did. You are offered the newer version; nothing is changed under you.

## See also

- [Expressions](expressions.md) — the language the settings above take.
- [The code node](code-node.md) — the **Code** step in full.
- [M08 workflows](../architecture/contracts/M08-workflows.md) — the contract this page describes.
