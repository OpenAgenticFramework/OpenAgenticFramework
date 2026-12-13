# Templates

A template is a ready-made agent or workflow with blanks. You fill in a short form and get your own copy to
check, test and change. Nothing is built from scratch.

Choose **Templates** in the main navigation.

## What you can do here

- **Pick a template** and choose **Use this**. You need to be able to edit agents and workflows.
- **Fill in the form.** A value that cannot be used is explained under its field.
- **Check what it made.** You get an agent, and often a workflow that uses it, as drafts. Nothing
  runs until you publish them. Publish the agent first.

Every template needs a default model in **Settings**.

## Newsletter

Once a day it reads your RSS feeds, keeps the stories from the last day, groups them by topic and
emails an issue.

Before you start you need an email account in **Connections**: Gmail, an account with IMAP and SMTP,
or a service that only sends, such as SendGrid. See [Connections](connections.md#email).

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

## Website to CSV

Reads the pages you list and saves what they show as one table.

1. Fill in the pages and the columns you want, such as product, price and in stock.
2. Open the agent and publish it.
3. Open the workflow and choose **Test run**. Open the run, and under **Files** choose **Download**.
4. Publish the workflow. From then on **Run now** reads the pages again and makes a new file.

It reads only the pages you list, not the ones they link to. A row that repeats is kept once. The last
column says which page a row came from, and a page that could not be read gets a row that says so.

## Lead research

Reads each company's website, scores how well it fits what you sell and drafts a first email. You get
one table, best fit first. It sends nothing.

Fill in the company websites, what you sell in one sentence, and what makes a good customer. Then
follow the same steps as Website to CSV. The score comes from what the site says, and can change by a
few points from one run to the next: use it to decide whom to read about first. Check each email before
you send it.

## SEO check

Reads up to five of your pages and writes a report: what hurts each page in search, and the text to use
instead.

1. Fill in the pages. Then open the agent and publish it.
2. Under **Chat**, start a **New chat** and say "Start".
3. Choose **Open the run**. The report is under **Files**. You can also ask about it in the same chat.

It reads the page's code. It cannot see your position in search results, how many people search for a
word, or how fast the page loads.

## Answers from my documents

Answers questions from the files you give it and says which one it used. When the answer is not there,
it says so.

1. Say what the documents are about. Then open the agent.
2. Choose **Edit**, add your files under **Knowledge** and wait until they are ready.
3. Publish the agent. Under **Chat**, start a **New chat** and ask something.

See [Knowledge](knowledge.md) for the kinds of file it takes.

## Limits

- Website to CSV and Lead research take up to 20 pages, and SEO check up to 5.
- A page that shows its text only after running code in the browser may come back empty. So may a site
  that blocks automatic readers.

- A newsletter takes up to 10 feeds, 10 topics and 50 addresses. Everyone on the list can see the
  other addresses.
- A day with no new stories sends no email.
- A feed that cannot be read is left out and the issue says so. If none can be read, the run fails.
- What you make from a template is yours. A later change to the template does not change it.
- You cannot publish your own templates yet, or install one in a workspace you publish to.

## Related

- [Agents](agents.md) and [Connections](connections.md): what a template's workflow uses.
- [Runs](runs.md): what happened each day, and what is waiting for your approval.
