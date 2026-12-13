# Connections

Connections let agents reach the services you use, such as Gmail or GitHub, without anybody
pasting a key into an agent. A key is pasted once, kept in the vault, and nobody can read it back,
not even you.

Open **Connections** in the main menu. It has five sections: **AI providers**, **Services**,
**MCP servers**, **OAuth apps** and **Extensions**.

## What you can do here

- **Add an AI provider** so agents and the assistant can answer.
- **Connect a service** with a key or by signing in.
- **Test** a connection or a provider key, and **Replace the key** when it changes.
- **Choose where a key may be sent.**
- **Add an MCP server** to give agents its tools.
- **Add an OAuth app** so people can sign in to Google or GitHub for a connection.
- **See which extensions** the installation has.

## Add an AI provider

An agent answers through an AI provider, so this is usually the first thing to set up.

1. Open **Connections → AI providers** and choose **Add a provider**.
2. Pick the **Provider**: Anthropic, OpenAI, OpenRouter, Google (Gemini), Ollama, Any
   OpenAI-compatible server, or AWS Bedrock.
3. Give it a **Name** your team will recognise. For Ollama or an OpenAI-compatible server, fill in
   the **Address**.
4. Paste the **API key** and choose **Add provider**. The key is tested straight away, and the
   models it offers are listed.

The **Key** column shows **Key works**, **Key refused**, **Not tested** or **No key needed**. From a
provider's actions you can **Test the key**, **Replace the key**, **Edit** or **Remove** it.

## Connect a service

1. Open **Connections → Services** and choose **Add a connection**.
2. Pick the **Service**, for example GitHub (token), Web API (API key), Gmail, Google Calendar,
   GitHub (sign in), Email (IMAP and SMTP),
   SerpApi (Google search) or yt2txt (YouTube transcripts).
3. Then, depending on the service:
   - **With a key:** paste it (it is never shown again) and choose **Save and continue**, then
     **Test**. A test makes one small call to the service.
   - **By signing in:** choose **Sign in**. A new window opens for the service's sign-in, and the
     screen updates by itself when you finish. If your browser blocks the window, use **Open the
     sign-in window**.
4. When it works, the screen says it is connected. Choose **Done**.

A connection's **Status** is **Working**, **Needs attention** or **Not tested**. If it needs
attention, open it and choose **Reconnect** or **Replace the key**.

### Email

**Email (IMAP and SMTP)** needs the mail servers of your provider, a user name and a password. Mail
is sent on port 465.

Some services only send, such as SendGrid. For those, turn on **Only send email**, and no IMAP
server is asked for. If the user name is not an email address, fill in **Send from** with an address the
service lets you use. For SendGrid that is:

- **SMTP server:** `smtp.sendgrid.net`
- **Send from:** the sender you verified in SendGrid
- **User name:** `apikey`
- **Password:** your SendGrid API key

An email account cannot be tested here. The first message it sends shows whether it works.

### Google search and YouTube videos

Both need only your own key. The form has a link to the page where you get it.

- **SerpApi (Google search)** lets an agent search the web and the news. Give the agent the tool
  `serpapi.search`. Each search counts against your SerpApi plan.
- **yt2txt (YouTube transcripts)** lets an agent read what is said in a YouTube video. Give the agent
  `yt2txt.transcribe`, and `yt2txt.get_transcript` for long videos. yt2txt charges your account for a
  new video; one you transcribed recently is used again.

## Choose where a key may be sent

Open a connection. **Where its key may be sent** lists the only addresses that key is ever sent to.
Add or remove addresses and choose **Save the addresses**. Only the person who created the
connection or an admin can change them.

**How the key is used** says whether the key is **Added on the way out; it never enters the box**
(the usual case) or **Handed to the box**.

**Enters the box** is for the rare service where nothing else works: the password is put inside the
box where the agent runs, so the agent's code can read it until the run ends. Leave it off unless
you have no other way.

## Add an MCP server

1. Open **Connections → MCP servers** and choose **Add an MCP server**.
2. Give it a **Name** and an **Address** (https).
3. Optionally pick a **Key from a connection**. Its key is sent only if this address is one of the
   connection's allowed addresses.
4. Under **Tools that only read**, list the tools (one per line) that only read. Every other tool
   asks a person for approval before it runs.
5. Choose **Add and import**.

Tools are imported once and pinned. **Refresh** adds new versions and never changes a pinned one.

## Add an OAuth app

Signing in to Google or GitHub goes through your workspace's own app. Add one before connecting a
Gmail, Google Calendar or GitHub account.

1. Create the app in the provider's own console first.
2. Open **Connections → OAuth apps**, choose **Add an OAuth app**, pick the **Provider**, paste the
   **Client id** and **Client secret**, and choose **Save the app**.

Without one, nobody in the workspace can sign in to Google or GitHub for a connection.

## Extensions

Extensions add tools to the platform. The installation's operator installs them; here you can see
what is installed, its version and who signed it. The built-in tools are always available.

## Limits

- A key is write-only. To change it, replace it; you can never read it back.
- A connection that only sends cannot read mail. A step that reads mail through it fails.
- A provider's kind cannot be changed. Add another one instead.
- Removing a connection or a provider destroys its stored key, and agents and workflows that use it
  stop working.
- Google and GitHub sign-in need your workspace's own OAuth app.
- A connection that enters the box cannot run on a remote runner.
- Installing extensions is up to the installation's operator, not the workspace.

## Related

- [Agents](agents.md): give an agent tools that use these connections.
- [The assistant](assistant.md): it can ask you to set up a connection while it builds.
