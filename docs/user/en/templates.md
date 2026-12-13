# Templates

A template is a ready-made agent or workflow with blanks. You fill in a short form and get your own copy to
check, test and change. Nothing is built from scratch.

Choose **Templates** in the main navigation.

## What you can do here

- **Pick a template** and choose **Use this**. You need to be able to edit agents and workflows.
- **Fill in the form.** A value that cannot be used is explained under its field.
- **Check what it made.** You get a workflow, often with an agent that it uses, as drafts. Nothing
  runs until you publish them.
- **Publish the agent right there.** A workflow works only once its agent is published. Choose
  **Publish the agent and open the workflow**, then test it.

If you already have the same agent, made from the same template with the same values, it is used again
instead of making another. The page says so, and whether it is published. An agent made for other web
addresses is not the same one, because an agent may open only the sites it was made for.

Every template needs a default model in **Settings**.

## Newsletter

Once a day it reads your RSS feeds, keeps the stories that are new, groups them by topic and emails an
issue. The first issue has your five latest stories, however old they are. After that each issue has
only what is new since the last one that was sent.

Before you start you need an email account in **Connections**: Gmail, an account with IMAP and SMTP,
or a service that only sends, such as SendGrid. See [Connections](connections.md#email).

1. Choose **Use this** and fill in the feeds, the topics, the time of day, who gets it and the email
   account. Then choose **Create**.
2. Choose **Publish the agent and open the workflow**.
3. Choose **Test run**. It reads the feeds and writes an issue.
4. Under **Runs**, **Pending actions**, open the question. It shows the whole issue. Choose
   **Approve** and it is sent.
5. Go back to the workflow and publish it. From then on it runs by itself every day.

Each issue waits for your approval. One that nobody answers within 23 hours is not sent. Turn on
**Send without asking me** if you would rather it went out by itself, and keep in mind that the text
comes from outside websites.

An issue you refuse, or that could not be sent, is not lost: its stories come back in the next one.
When there is nothing new, the steps after reading are skipped and no email is sent. To test again with
the same stories, open the workflow and choose **Clear all** under **What it remembers**.

## Website to CSV

Reads the pages you list and saves what they show as one table.

1. Fill in the pages and the columns you want, such as product, price and in stock.
2. Choose **Publish the agent and open the workflow**.
3. Choose **Test run**. Open the run, and under **Files** choose **Download**.
4. Publish the workflow. From then on **Run now** reads the pages again and makes a new file.

It reads only the pages you list, not the ones they link to. A row that repeats is kept once. The last
column says which page a row came from, and a page that could not be read gets a row that says so.

## Market research

Searches Google for a market you name and emails a short report: who sells, what they offer, prices and
what is changing. Every fact comes with its link.

You need an email account in **Connections**, as for the newsletter, and your own SerpApi key:

1. Choose **Use this**. Next to the key, choose **Get a key from SerpApi**, make an account there and
   copy the key.
2. Back in the form, paste the key and choose **Save key**. Next time you only pick it.
3. Fill in the market, such as "dog food delivered to homes", and the country or city. Say who gets
   the email and choose **Create**.
4. Open the workflow and choose **Test run**. It takes one or two minutes.
5. Publish the workflow. From then on **Run now** makes a new report.

Each report waits for your approval, unless you turn on **Send without asking me**. A report uses up to
8 of your SerpApi searches.

The facts come from what Google shows of each page, not from the whole page. A fact with no source, or
with a number its source does not show, is left out. Open the link before you decide on one.

## Lead research

Reads each company's website, scores how well it fits what you sell and drafts a first email. You get
one table, best fit first. It sends nothing.

Fill in the company websites, what you sell in one sentence, and what makes a good customer. Then
follow the same steps as Website to CSV. The score comes from what the site says, and can change by a
few points from one run to the next: use it to decide whom to read about first. Check each email before
you send it.

## Lead finder

Finds businesses of one kind in up to five cities and saves them as one table, with phone, email and
website when they are known. The businesses come from OpenStreetMap, through a service called Geoapify.

You need your own Geoapify key. It is free to get:

1. Choose **Use this**. Next to the key, choose **Get a key from Geoapify**.
2. Make a free account there, create a project and copy its API key.
3. Back in the form, paste the key and choose **Save key**. It is stored encrypted and is yours: next
   time you only pick it.

Then fill in the kind of business, such as dentists, and the cities. Write each city with its country:
"Austin, Texas, USA". Open the workflow and choose **Test run**. The table is in the run, under
**Files**.

It finds at most 250 businesses in one run, shared between the cities. Some places have few phones or
websites in OpenStreetMap, above all outside the United States and Europe. Geoapify sets how much a
free key can search in a day. Keep the **Source** column when you share the table: OpenStreetMap asks
to be named.

## Competitor watch

Reads the web pages you pick once a day and emails you only when something on them changed: a price, a
plan or product, an offer, a piece of news, or a place that opened or closed.

You need an email account in **Connections**, as for the newsletter.

1. Fill in the pages, the time of day, who gets the email and the email account. Use the exact page,
   such as their prices page: it does not follow links.
2. Choose **Publish the agent and open the workflow**.
3. Choose **Test run**. The first run has nothing to compare with, so its email
   only says which pages it watches.
4. Publish the workflow. From then on it runs by itself every day.

Each email waits for your approval, unless you turn on **Send without asking me**. An email you refuse,
or that could not be sent, is not lost: the same changes come back in the next one.

You are told once when a page cannot be read, and again when it can. When no page can be read, the
workflow tells you by email once, and after that its runs may show as failed.

An AI model compares the pages, so it can miss a small change. Look at the page before you act on one.

### What it remembers

A workflow can keep text from one run to the next. This one keeps the facts of each page, to compare
them the next day. On the workflow's page, **What it remembers** shows what is kept. **Clear** removes
one page's notes, and **Clear all** removes everything: the next run starts as if it were the first.

## SEO check

Reads up to five of your pages and writes a report: what hurts each page in search, and the text to use
instead.

1. Fill in the pages and choose **Create**. Then choose **Publish the agent**.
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

- Website to CSV and Lead research take up to 20 pages, and SEO check up to 5. Competitor watch takes up to 10.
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
