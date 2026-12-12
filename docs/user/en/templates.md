# Templates

A template is a ready-made workflow with blanks. You fill in a short form and get your own copy to
check, test and change. Nothing is built from scratch.

Choose **Templates** in the main navigation.

## What you can do here

- **Pick a template** and choose **Use this**. You need to be able to edit agents and workflows.
- **Fill in the form.** A value that cannot be used is explained under its field.
- **Check what it made.** You get a workflow and the agent it uses, both as drafts. Nothing runs
  until you publish them.

## Newsletter

Once a day it reads your RSS feeds, keeps the stories from the last day, groups them by topic and
emails an issue.

Before you start you need a default model in **Settings** and an email account in **Connections**:
Gmail, an account with IMAP and SMTP, or a service that only sends, such as SendGrid. See
[Connections](connections.md#email).

1. Choose **Use this** and fill in the feeds, the topics, the time of day, who gets it and the email
   account. Then choose **Create**.
2. Open the agent and publish it.
3. Open the workflow and choose **Test run**. It reads the feeds and writes an issue.
4. Under **Runs**, **Pending actions**, open the question. It shows the whole issue. Choose
   **Approve** and it is sent.
5. Go back to the workflow and publish it. From then on it runs by itself every day.

Each issue waits for your approval. One that nobody answers within 23 hours is not sent. Turn on
**Send without asking me** if you would rather it went out by itself, and keep in mind that the text
comes from outside websites.

## Limits

- A newsletter takes up to 10 feeds, 10 topics and 50 addresses. Everyone on the list can see the
  other addresses.
- A day with no new stories sends no email.
- A feed that cannot be read is left out and the issue says so. If none can be read, the run fails.
- What you make from a template is yours. A later change to the template does not change it.
- You cannot publish your own templates yet, or install one in a workspace you publish to.

## Related

- [Agents](agents.md) and [Connections](connections.md): what a template's workflow uses.
- [Runs](runs.md): what happened each day, and what is waiting for your approval.
