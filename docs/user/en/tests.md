# Tests

A test is a saved input with the checks its output must pass. Tests catch an agent that stopped
doing its job after a change, before anyone relies on it. Publishing needs every test to pass, or a
reason to publish anyway.

Open the agent, then the **Tests** tab.

## What you can do here

- **Try the draft** with any input and watch it work, without publishing anything.
- **Save a test** from a run you liked, or write one with **New test**.
- **Run tests** all at once and see which passed.
- **Publish anyway** with a reason, when you know why a test fails.

## Try the draft

1. In the **Tests** tab, choose **Test**.
2. Type an **Input**, or **Pick an example**.
3. Choose **Run**. The run opens so you can watch each step, and the **Output** appears when it
   ends. Nothing here is published.
4. If the output is right, choose **Save as test**.

## Write a test

1. Choose **New test**. Give it a **Name** (optional) and the **Message** to send.
2. **Add a check**, one or more:
   - **Exact fields**: a JSON object; each field of the output must have exactly this value.
   - **Contains**: the text it must contain, and **Where to look** in the output. Turn on **Match
     upper and lower case** if case matters.
   - **Matches a schema**: the output must match a JSON schema.
3. Choose **Save test**.

## Run tests

Choose **Run tests**. Each test shows **Running**, then **Passed** or **Failed**. A failed test lists,
under it, the checks that did not pass. A test shows **Not run at this revision**
when the draft changed since it last ran.

## Publish with failing tests

If a test fails when you choose **Publish**, **Publish with failing tests?** lists them. To go on,
fill in **Why publish anyway?** and choose **Publish anyway**. The reason is kept in the audit log
with the failing tests.

## Limits

- You add or change tests on a draft. Edit the agent first.
- **A reviewer agent judges** is shown but not available yet: a check of that kind fails until it is.
- Each test run is a real run of the draft: it uses your provider and counts towards spend, and it
  follows the agent's own limits (see [Agents](agents.md#limits)).
- A test whose input is not a plain message is kept as it is; you can run it but not edit the input.

## Related

- [Agents](agents.md), [Knowledge](knowledge.md).
