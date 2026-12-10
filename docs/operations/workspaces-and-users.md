# See every workspace and user

The operator (the first admin, created at setup) can see every workspace and every account on the
server. Each workspace's own admins only see their own workspace; these two pages are for the person
who runs the server.

Both are under **Server** in the side menu, which only the operator sees:

- **Workspaces**: each workspace's name, state (active, suspended or deleted), how many people are
  in it, who owns it, and when it was created.
- **Users**: each account's name and email, its state (active, email not confirmed, or disabled),
  whether two-factor is on, the last sign-in on record, and every workspace the
  person is in with their role there.

Type in the search box to filter by name (or, on **Users**, by email). The search runs on the server,
so it finds rows past the first page. **Show more** loads the next page.

Both pages are read only: nothing on them changes a workspace or an account.

## What they do not show

No workspace content: no agents, workflows, runs, connections, secrets or files. No password, code,
token or other credential. "Last sign-in" comes from the server's sign-in records; an account that
has never signed in shows "Not on record".

## Who can open them

Only the operator, with a recent two-factor check, the same as the other **Server** pages. Anyone
else, including a workspace owner or admin, is refused, and the API key of any workspace is refused
too. The server checks this twice: once when the request arrives, and again in the database, which
returns no rows to anyone who is not the operator.

## From a terminal

The same lists are in the API, with the operator's signed-in session (see
[Add an AI provider key](provider-key.md) for signing in from a terminal):

```
GET /v1/operator/directory/workspaces?search=acme&limit=50
GET /v1/operator/directory/users?search=example.com&limit=50
```

Each answers `{items, next_cursor}`. Pass `next_cursor` back as `cursor` for the next page; the last
page has `next_cursor: null`.
