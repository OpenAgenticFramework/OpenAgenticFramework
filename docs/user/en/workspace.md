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

## Create a workspace

Open **Workspace** in the top bar and choose **Create workspace…**. Give it a name. You become its
owner and you are switched to it. Your other workspaces stay as they are. A new workspace may show
**(setting up)** for a moment.

If you do not see **Create workspace…**, the person who runs the server has kept it to themselves
(**Server → Sign-up → Who can create workspaces**: **Anyone signed in** or **Only the server
operator**).

## Invite people

Admins and owners share a workspace by inviting people: **Admin → People** and its invite form,
or **Invite people** on **Workspace settings**. Type their email and pick a role. If the server sends email, they
get a link. If it cannot, you see the link and a one-time code: pass both on yourself.

## Join a workspace you were invited to

- **You are new here.** Open the invite link and create your account there. You join the workspace
  that invited you. No extra empty workspace is made for you.
- **You already have an account.** Sign in, open the invite link and choose **Join workspace**. It
  is added to **Workspace** in the top bar, next to the ones you already have.

## Your password

- **Change it.** In the account menu at the top right, choose **Your account**, then
  **Change password**. Type your current
  password and the new one twice (at least 12 characters). If you use two-factor, add the
  code from your app. You stay signed in here; every other device is signed out.
- **Forgot it?** Use **Forgot your password?** on the sign-in screen. If this server cannot send
  email, ask an admin of your workspace to reset it for you.

## Reset a member's password

Admins and owners can reset the password of a member with a lower role: **People → Members →
Reset password**. If the server sends email, the member gets a link. If it cannot, you see the link
once: pass it to the member yourself. It works once, for 24 hours, and opens a screen where they
choose a new password. Their old password works until then.

A reset is refused for a member who uses two-factor, who also belongs to another workspace, or who
runs the server. They keep their two-factor either way.

## States you may see

- **(setting up)** after the name: the workspace is still being prepared. You can look around;
  changes open once it is ready.
- **Suspended**: you can still sign in, read and export. Nothing can be changed or run until it is
  active again.
- **Deleted**: everything has stopped. An owner can undo the deletion until the date shown.

## Limits

- A workspace name cannot be changed from the screen yet.
- An invite works once, for the email it was sent to. Ask for a new one if it has expired.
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
