# The assistant

The assistant is a helper on **Home** that sets things up with you. Tell it what you want in plain
words, and it builds agents and explains what they do. It never publishes, runs a test or connects
an account without your approval, and you can change anything it did by hand.

## What you can do here

- **Get started** with a few quick questions about how you work.
- **Build an agent** by describing it, and watch it being built.
- **Approve or reject** what the assistant asks to do.
- **Undo** a change the assistant made.
- **Explain** an agent, or why a run failed.

## Before you start

The assistant talks through an AI provider you choose. The first time, Home asks you to **Give the
assistant an AI provider**: pick one and paste its key, or point at a local Ollama. Then pick the
model it should use. Only models that can use tools are listed, because a model that can't use tools
can't build for you.

How to choose: for the assistant, pick a model marked **Recommended for building**, such as
`anthropic/claude-sonnet-5.5`. Building workflows needs a larger model, and Home warns when you pick
one that looks too small. The agents it builds can use any model, including cheaper ones: set **The
model for new agents** in **Settings**; until you do, new agents use the assistant's model.

If you are not an admin, ask a workspace admin to add the provider and choose the model.

## Get started

**Let's get you started** asks a few quick questions so the assistant can set things up the way you
work. Then **What would you like to build?** offers **Build an agent** or **Build a workflow**.
**Skip for now** skips the questions and opens Agents; you can talk to the assistant later.

## Build an agent with the assistant

1. Open **Agents** and choose **Build with the assistant**.
2. Optionally pick a **Specialisation** as a starting point.
3. Under **What should the agent do?**, describe the job, then choose **Start building**.

The agent builder shows three panes side by side:

- **Conversation with the assistant**: keep talking to it, even after the build ("make it more
  formal").
- **What the assistant did**: one line for each step it took, with **Changes you can undo** below.
- **The agent**: the agent's own profile, filled in as the assistant works. Every field stays yours
  to edit.

When it is done, **Next steps** offers **Test**, **Run** and **Publish**.

### When it needs a connection

If the agent needs a service you have not connected, **The build is paused: it needs a connection**
and the right pane shows the connection set-up. Connect the service there (see
[Connections](connections.md#connect-a-service)), or choose **I already have this connection**. Then
approve the request to go on.

## Approve or reject

When the assistant wants to run a test, publish or use a new connection, it asks first: the step
shows **Waiting for you to approve or reject**, with **The change** it will make. Choose **Approve**
or **Reject**.

If the agent changed after the assistant asked, the request can't be approved as it is. Choose **Ask
again** for the version you see now.

## Undo

Under **Changes you can undo**, choose **Undo** next to a change to reverse it.

If somebody edited the same thing after the assistant did, it shows **Changed since — can't undo**,
and nothing is written, so their edit stands. Choose **Ask the assistant to change it**: a message
is put in the box for you to read and send. It is never sent for you.

## Explain

- On an agent's page, choose **Explain** to ask what the agent does and how it is set up.
- On a run that failed, choose **Explain** to ask why it failed and what you can do about it.

The assistant reads and explains; it changes nothing from there.

## Limits

- The assistant needs a provider with a model that can use tools.
- Getting started asks at most five questions.
- It never answers an approval for you, and a request nobody answers is never taken as a yes.
- Some changes can't be undone, and one that somebody edited since can only be changed again, not
  undone.
- Building needs a role that can build agents. If yours can't, ask an admin.
- You can read somebody else's conversation with the assistant, but only they can write in it.

## Related

- [Agents](agents.md), [Tests](tests.md), [Connections](connections.md).
