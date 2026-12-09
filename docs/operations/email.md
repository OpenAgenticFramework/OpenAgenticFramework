# Send email

The server can send email: sign-up confirmations, password resets, invitations, alerts and
approval requests. It is off after install. Until you turn it on, nothing is sent and people get
copyable links and codes instead (see [Without email](#without-email)).

You need an SMTP server the install can reach, and an account on it.

## Before you start

- **The links in every email use the UI's address** that setup recorded, which is `OAF_UI_ORIGIN`
  ([Settings](install.md#settings)). If people would get `http://localhost:8080` links, fix that
  first.
- **Mail leaves from the `api` container, straight to your SMTP server.** It does not go through the
  runner, so it needs **no egress allowlist entry**, even for a server on your own network. The
  container must be able to reach the server's address and port; check from the host with:

  ```bash
  docker compose exec api python -c "import socket; print(socket.create_connection(('smtp.example.com', 587), 5).recv(100))"
  ```

  A line starting with `220` means the server answered.

## Set it up

There is no screen for this yet; it is set through the API as the installation operator. Sign in
from a terminal first, as in [Sign in to the API from a terminal](provider-key.md#sign-in-to-the-api-from-a-terminal),
which gives you the `oaf` helper and `$API`. Operator calls need a sign-in less than 15 minutes old.

The settings:

| Field | Value |
|---|---|
| `host` | The SMTP server's name or IPv4 address. |
| `port` | Usually `587` for `starttls` and `465` for `implicit`. |
| `tls` | `starttls` (upgrade a plain connection), `implicit` (TLS from the start) or `none` (see below). The server's certificate must be valid for its name. |
| `from_address` | The address mail is sent from, such as `agents@example.com`. Your SMTP server must allow it. |
| `credential` | `{"username": ..., "password": ...}` for the SMTP login. Stored in the vault and never shown again. |

Send them (the password is read without echo and never appears on a command line):

```bash
read -r -s -p "SMTP password: " SMTP_PASSWORD; echo
SMTP_PASSWORD="$SMTP_PASSWORD" jq -n '{host: "smtp.example.com", port: 587, tls: "starttls",
    from_address: "agents@example.com",
    credential: {username: "agents@example.com", password: env.SMTP_PASSWORD}}' \
  | oaf -X PUT "$API/v1/operator/email-delivery" -H "Content-Type: application/json" --data-binary @- | jq .
unset SMTP_PASSWORD
```

The answer shows the settings with `"configured": true` and never the password. Sending the call
again replaces the settings.

`notify.email_settings_invalid` means a field is missing or not accepted: a host with a scheme or a
port in it, a bad address, or `tls: none` for a server that is not on your own network.

### Plain SMTP (`tls: none`)

Only for a server on the install's own network, such as a mail catcher for testing or a relay on
the same LAN. The host must resolve only to private, loopback or link-local addresses, and the
server checks that again at every send. Over a plain connection **the login is never sent**, so the
server must accept mail without one. A `credential` is still required in the settings.

## Send a test email

```bash
jq -n '{to: "you@example.com", language: "en"}' \
  | oaf -X POST "$API/v1/operator/email-delivery/test" -H "Content-Type: application/json" --data-binary @-
```

`{"ok": true}` means your SMTP server accepted the message. It arrives with the subject
*Message from your OpenAgenticFramework installation* (`"language": "es"` sends it in Spanish).

If it fails, the answer is `502` with `notify.email_delivery_failed`. The reason is in the API's log:

```bash
docker compose logs api | grep 'email delivery'
```

| Reason in the log | What to check |
|---|---|
| `SmtpConnectFailed` | The host or port is wrong, or the `api` container cannot reach it (firewall, wrong network). |
| `SmtpTimeout` | The server did not answer in time. |
| `SmtpTlsFailed` | `tls` does not match the port, the server does not offer STARTTLS, or its certificate is not valid for the host name. |
| `SmtpAuthRefused` | The username or password is wrong. |
| `SmtpRefused` | The server refused the sender or the recipient: check that `from_address` is allowed, or that the server accepts mail without a login when `tls` is `none`. |

`GET $API/v1/operator/email-delivery` shows the settings and `last_test_ok`, the result of the last
test.

## Known problems in v2026.12.5

- **The invitation email's link has no address**, only `/auth/invitation#token=...`. Put the UI's
  address in front of it (`http://192.0.2.10:8080/auth/invitation#token=...`) to open it.
- **The confirmation and reset links open the sign-in page.** Remove `/auth` from the link
  (`.../verify-email#token=...`, `.../reset-password#token=...`) and it works.

A later release fixes both.

## What sends email

Once delivery is on:

| Email | Sent to | When |
|---|---|---|
| Confirm your email address | The person signing up | Sign-up, including an invited person's. Without it they cannot sign in. |
| Reset your password | The account's address | **Forgot your password?** on the sign-in page, or an admin's reset link for a member. |
| You have been invited to a workspace | The invited address | An admin invites someone. The invitation no longer shows a link and code to copy. |
| Alert: *what happened* | The workspace's owners and admins | An alert rule matches, for example a connection that needs attention. |
| An action is waiting for your answer | The people who may approve it | An agent run asks for approval. |
| Someone has asked for support access | The workspace's owners and admins | Support access to the workspace is requested. |
| One of your buyers has restored its workspace | The publisher's owners and admins | A buyer undoes its deletion. |

Each email is in the recipient's language where it is known (English or Spanish). Links work once
and expire: 24 hours for confirmation and reset, 7 days for an invitation.

## If the SMTP server is down

Emails are queued and the `api` service sends the queue every 15 seconds. A message that cannot be
sent is tried 5 times, about a minute in all, and then dropped. The person who caused it is not
told: an admin who invites someone sees the invitation as sent. A dropped message shows only as
`email delivery failed (...), attempt 5` in the API log and in the `oaf_email_sent_total` metric
([dashboards](dashboards/README.md)).

After an outage, send again what was lost: revoke and re-send an invitation, or ask the person to
use **Forgot your password?** again.

## Turn it off

There is no off switch yet. To stop sending, point the settings at a mail catcher, or leave them
and stop the SMTP account at the server.

## Without email

With delivery off, which is the default:

- Inviting someone gives the admin a link and a one-time code to pass on.
- An admin's reset link for a member is shown to copy instead of sent.
- **Sign-up** cannot confirm an address, so keep sign-up invite-only.
- **Forgot your password?** sends nothing. The operator can recover their own access with the
  maintenance password ([Lost or expired setup link](first-run.md#lost-or-expired-setup-link)).

## Test with a mail catcher

To see the emails without a real mail server, run [Mailpit](https://mailpit.axllent.org/) on the
host and point the install at the host's own address:

```bash
docker run -d --name mailpit -p 192.0.2.10:1025:1025 -p 192.0.2.10:8025:8025 axllent/mailpit
```

Settings: `host` `192.0.2.10` (the host's private address), `port` `1025`, `tls` `none`, and any
`credential`. The messages are at `http://192.0.2.10:8025`.
