# Your workspace

A workspace holds everything your team builds: agents, connections, runs and settings. What you
make in one workspace is not visible from another. Use it to keep one team's work, keys and costs
together and apart from everyone else's.

## What you can do here

- **Switch workspace.** If you belong to more than one, pick it from **Workspace** in the top bar.
- **See what this workspace is.** **Settings** opens **Workspace settings**, with **Name**,
  **Workspace id**, **State** and **Kind**.
- **Choose how long runs are kept.** **Settings → Run settings → Keep ended runs for (days)**.
- **Get warned about spend.** **Settings → Usage** shows usage by provider, agent and day, and lets
  an admin set **Soft spend limits** per day or per month.
- **Set up alerts and notifications.** **Settings → Alerts** and **Settings → Notifications**, for
  admins.
- **Change the language and theme.** **Language** (English or Español) and **Theme** are in the top
  bar. Your choice applies only to you.
- **Delete the workspace.** An owner can choose **Delete workspace** under **Delete this
  workspace**, and type the workspace name to confirm.

## States you may see

- **(setting up)** after the name: the workspace is still being prepared. You can look around;
  changes open once it is ready.
- **Suspended**: you can still sign in, read and export. Nothing can be changed or run until it is
  active again.
- **Deleted**: everything has stopped. An owner can undo the deletion until the date shown.

## Limits

- A workspace name cannot be changed from the screen yet.
- Ended runs are kept for **1 to 365 days** (30 by default). After that, a run and its files are
  deleted, unless a file is pinned. Shortening the time deletes older runs, and they cannot be
  brought back.
- A soft spend limit only **warns**. It never stops a run. Amounts are estimated, in US dollars,
  per UTC day or month. To stop one agent spending too much, set its own limits (see
  [Agents](agents.md#limits)).
- Deleting a workspace destroys connection keys and stored files **at once**, even if the deletion
  is undone later.

## Related

- [Connections](connections.md): the AI providers and services this workspace can use.
- [The assistant](assistant.md): where it lives and what it needs.
