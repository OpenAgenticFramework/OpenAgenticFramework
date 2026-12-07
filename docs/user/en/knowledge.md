# Knowledge, notes and conversations

Knowledge is what an agent knows before it starts: text you type, files you upload and web pages it
reads. Notes are what it writes down for itself while it works. Both let an agent answer from your
own material instead of guessing.

## What you can do here

- **Add knowledge** to an agent from text, a file or a web page.
- **See how the agent uses it** and whether it is ready.
- **Read and delete the notes** an agent keeps.
- **Read your conversations** with an agent and the notes from each.

## Add knowledge

1. Open the agent, then **Configuration → Knowledge**. If it is published, **Stop** it or **Copy**
   it first; you change a draft.
2. Choose **Add knowledge**. Under **Add from**, pick **Text**, **File** or **Web page**.
   - **Text**: type or paste it.
   - **File**: a PDF, Word document or spreadsheet.
   - **Web page**: an address starting with http:// or https://.
3. Pick the **Language** its words are searched in (**English**, **Spanish**, or **Other or
   mixed**). Optionally give it a **Name**.
4. Choose **Add**. Each source shows **Processing**, then **Ready** or **Failed**.

**Status** for the whole set is **Processing**, **Ready** or **Failed**. If it failed, **Why it
failed** says what happened; change a source to try again.

## How the agent uses it

**How the agent uses it** shows one of two ways:

- **Goes into the prompt**: the agent reads all of it on every run. This is used when the knowledge
  is small enough.
- **Searched when needed**: the agent looks up the parts it needs. This is used when it is larger.

**Search** says whether searches match meaning as well as words. If your workspace has no embedding
model, searches match words only.

## Notes

**Memory → Notes** lists what the agent wrote down. The notes are kept for the whole agent, per
conversation, or not at all, as the agent's setting says. You see the notes kept for the whole
agent and the notes from your own conversations. **Delete** a note and the agent's later runs won't
see it.

## Conversations

**Memory → Conversations** lists your own conversations with the agent, including those your API
keys started. Admins see everyone's. Choose **Notes** on a row to see the notes from that
conversation.

## Limits

- A published agent's knowledge is fixed. Stop it or make a copy to change it.
- Knowledge goes into the prompt only up to 20,000 tokens, or a quarter of the smallest context
  window of the agent's models, whichever is less. Beyond that it is searched.
- A search returns at most 8 passages and about 4,000 tokens by default.
- Files must be a PDF, a Word document or a spreadsheet.
- Deleting a note cannot be undone.

## Related

- [Agents](agents.md), [Tests](tests.md).
