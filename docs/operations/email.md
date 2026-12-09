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

Sign in as the installation operator and open **Server → Email**. Fill in:

| Field | Value |
|---|---|
| **Server** | The SMTP server's name or IPv4 address, such as `smtp.example.com`. |
| **Security** | **STARTTLS** (port 587 usually), **TLS** (port 465) or **None** (see below). The server's certificate must be valid for its name. |
| **Port** | Follows the security you choose; change it if your server uses another. |
| **Send from** | The address mail is sent from, such as `agents@example.com`. Your SMTP server must allow it. |
| **Username** and **Password** | The SMTP login. The password is stored in the vault and never shown again, so enter it each time you save. |

Choose **Save**. The **Status** box then says where mail goes. A refused setting says why under the
form, for example that a server with no security must be on the install's own network.

### No security

Only for a server on the install's own network, such as a mail catcher for testing or a relay on
the same LAN. The host must resolve only to private, loopback or link-local addresses, and the
server checks that again at every send. Over a plain connection **the login is never sent**, so the
server must accept mail without one. A username and password are still required in the form.

## Send a test email

On the same page, under **Send a test email**, enter an address and choose **Send test email**. If
your SMTP server accepts the message, the page says so and it arrives with the subject *Message from
your OpenAgenticFramework installation* (choose **Español** to get it in Spanish). **Status** shows
the result of the last test.

If it fails, the page says why:

| Reason shown | What to check |
|---|---|
| The server could not be reached | The host or port is wrong, or the `api` container cannot reach it (firewall, wrong network). |
| The server did not answer in time | The server is slow or the port is filtered. |
| The secure connection failed | **Security** does not match the port, the server does not offer STARTTLS, or its certificate is not valid for the host name. |
| The server refused the username or password | The login is wrong. |
| The server refused the sender or the recipient | **Send from** is not allowed, or the server wants a login and **Security** is **None**. |

The API log has the same reason: `docker compose logs api | grep 'email delivery'`.

### From a terminal

The page uses three API calls, which the operator can also make directly
([Sign in to the API from a terminal](provider-key.md#sign-in-to-the-api-from-a-terminal) gives you
the `oaf` helper and `$API`; operator calls need a sign-in less than 15 minutes old):

```bash
read -r -s -p "SMTP password: " SMTP_PASSWORD; echo
SMTP_PASSWORD="$SMTP_PASSWORD" jq -n '{host: "smtp.example.com", port: 587, tls: "starttls",
    from_address: "agents@example.com",
    credential: {username: "agents@example.com", password: env.SMTP_PASSWORD}}' \
  | oaf -X PUT "$API/v1/operator/email-delivery" -H "Content-Type: application/json" --data-binary @- | jq .
unset SMTP_PASSWORD

jq -n '{to: "you@example.com", language: "en"}' \
  | oaf -X POST "$API/v1/operator/email-delivery/test" -H "Content-Type: application/json" --data-binary @-

oaf "$API/v1/operator/email-delivery" | jq .
```

`tls` is `starttls`, `implicit` or `none`. A refused setting is `notify.email_settings_invalid` and a
failed test `notify.email_delivery_failed`; both carry the reason in `details.reason`, such as
`smtp_connect_failed` or `plaintext_needs_private_address`.

## What sends email

Once delivery is on:

| Email | Sent to | When |
|---|---|---|
| Confirm your email address | The person signing up | Sign-up, including an invited person's. Without it they cannot sign in. |
| Reset your password | The account's address | **Forgot your password?** on the sign-in page, or an admin's reset link for a member. |
| You have been invited to a workspace | The invited address | An admin invites someone. The invitation no longer shows a link and code to copy. |
| Alert: *what happened* | The workspace's owners and admins | An alert rule matches, for example a connection that needs attention. |
| An action is waiting for your answer | The people who may approve it | An agent run asks for approval. |
| One of your buyers has restored its workspace | The publisher's owners and admins | A buyer undoes its deletion. |

Each email is in the recipient's language where it is known (English or Spanish). Links work once
and expire: 24 hours for confirmation and reset, 7 days for an invitation.

## If the SMTP server is down

Emails are queued and the `api` service sends the queue every 15 seconds. A message that cannot be
sent is tried 5 times, about a minute in all, and then given up on. The person who caused it is not
told: an admin who invites someone sees the invitation as sent.

The operator is. **Server → Email** shows how many emails could not be delivered in the last 24
hours, with the kind of the most recent one (an invitation, a password reset...) and why. Each one
is also in the installation audit log as `email_delivery.failed`, with its kind and reason, and in
the `oaf_email_sent_total` metric ([dashboards](dashboards/README.md)). Neither names the address.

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

Settings: **Server** `192.0.2.10` (the host's private address), **Security** **None**, **Port**
`1025`, and any username and password. The messages are at `http://192.0.2.10:8025`.
