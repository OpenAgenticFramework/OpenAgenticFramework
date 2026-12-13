# Agents

An agent does one job for you: it reads its instructions, uses the tools you give it, and answers
through the AI provider and model you pick. Build it once, publish it, and start it from a chat, a
webhook, a schedule or your own code.

Open **Agents** in the main menu.

## What you can do here

- **Create an agent** yourself, or let the assistant build it.
- **Set it up**: instructions, model, tools, knowledge and limits.
- **Test it** before anyone relies on it (see [Tests](tests.md)).
- **Publish** it, then chat with it, start it from a webhook or a schedule, or call it from code.
- **Stop**, **Copy** or **Delete** it.
- **Explain**: ask the assistant what an agent does and how it is set up.

## Create an agent

- **New agent** asks only for a name and creates a draft. You fill in everything else on its
  profile.
- **Build with the assistant** opens the agent builder: say what the agent should do and watch it
  being built (see [The assistant](assistant.md#build-an-agent-with-the-assistant)).
- **Try an agent** publishes a one-question agent in a few clicks, to check a provider and model
  answer.

## Set it up

An agent's page has these tabs: **Configuration**, **AI & Tools**, **Chat**, **Runs**, **Memory**,
**Versions**, **Triggers & API** and **Tests**.

- **Configuration**: **Instructions** (what the agent does and how; it reads this before every run),
  **Guidelines** (rules it always follows), and its **Knowledge** (see [Knowledge](knowledge.md)).
- **AI & Tools**: the **Model**, a model to use **If the model fails**, the **Tools** it may use,
  **Agents it uses as tools**, its **Limits**, and **Where and how it runs**, including the **Sites
  it may reach**.
- **Memory**: whether it should **Remember earlier turns of a conversation**, the notes it keeps,
  and the conversations you had with it.

Choose **Save changes** as you go.

### Tools and approval

Each tool that changes something has **Ask before running** turned on by default: the run stops and waits until
a person approves. A request that nobody answers is never taken as a yes.

When an agent reads something from outside, such as an email or a web page, a tool that changes
something asks first even if you turned asking off, unless that tool is marked **Safe after
untrusted input**. That setting is recorded in the audit log and shown to everyone who can see the
agent.

### Remember between runs

Give an agent the tools **memory.read** and **memory.save** and it can keep text from one run to the
next, under a name it chooses. Say in its instructions what to keep. It reaches only its own text. A
step in a workflow can use the same tools, and then the text belongs to the workflow. It holds up to
200 names, with 100,000 characters in each. Never have it keep passwords or keys.

## Publish and run

Choose **Publish**. Each publish makes a new, fixed version, listed under **Versions**. Everything
the agent uses (its tools, its knowledge, other agents) is pinned to the version it had at that
moment.

Once published, you can start it from:

- **Chat**: start a **New chat** and ask something. **Open the run** shows each step it took.
- **Triggers & API → Webhooks**: **Add a webhook**, copy its address and its secret (the secret is
  shown only once), and send it a **Test** message.
- **Triggers & API → Schedules**: **Add a schedule** to run every few minutes, every day at a time,
  or on a cron expression, in the time zone you choose.
- **Triggers & API → Run it from code**: copy the example request and send it with an API key of
  this workspace.

Every run appears under the agent's **Runs** tab and in **Runs** in the main menu.

## Change a published agent

A published agent is read-only.

- **Stop** turns it back into a draft and turns its triggers off. Runs in progress finish unless you
  also cancel them. Workflows that use a published version keep working.
- **Copy** makes a new draft of yours. The original stays as it is.
- **Delete** removes the agent and its versions. It cannot be undone, and it is refused while
  something that can run still uses one of its versions (**Used by** lists them).

When another agent it uses publishes a newer version, **Newer versions are available** tells you.
Nothing changes until you publish this agent again.

Only one person edits a draft at a time. Others see it read-only until that person leaves; choose
**Edit** when nobody is editing.

## Limits

Under **AI & Tools → Limits**:

- **Most steps per run**: 50 by default. A run that reaches it stops.
- **Longest run**: 15 minutes by default for a one-off run, 24 hours for a long-lived one. Leave it
  empty to use the installation's limit. A long-lived run that sits idle for 10 minutes is paused.
- **Most spend per run**: no limit of its own by default.

Also:

- An agent answers only through a provider with a working key (see
  [Connections](connections.md#add-an-ai-provider)).
- You must publish an agent before you can chat with it or start it from a trigger. Its triggers
  stay off while it is a draft.
- A conversation that belongs to another member can be read, not added to.
- An agent reaches only the sites listed for it and the services it has connections for.

## Related

- [Knowledge](knowledge.md), [Tests](tests.md), [The assistant](assistant.md).
