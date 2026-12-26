# First sign-in

A new install has no accounts. The first one is made through a **one-time setup link** that only
someone with access to the server can read. That account becomes the **installation operator**,
the person who runs this server, and the owner of its first workspace.

## Get the setup link

`first-boot` prints the link once, as the last thing it does, and then exits:

```bash
docker compose logs --no-log-prefix first-boot
```

```text
Setup link (valid 24 hours): http://localhost:8080/setup#<token>
```

- **It is a bearer value.** Whoever opens it first creates the operator account. Treat it like a
  password: do not paste it into a chat, a ticket or a shared terminal log.
- It is valid for **24 hours** and stops working once setup is finished.
- It stays in the `first-boot` log after that. Once setup is finished,
  [remove the two logs that held a secret](install.md#keep-the-maintenance-password-now).
- It names the address in `OAF_UI_ORIGIN` ([Install, Settings](install.md#settings)). If that is not
  an address your browser can reach, fix the setting and get a new link as shown
  [below](#lost-or-expired-setup-link).

Open the link in a browser. The setup screen lists seven steps and takes you through them in order.

## Step 1: Services are running

Already marked *done*: first boot records it before printing the link.

## Step 2: Your account, and two-factor verification

**Create the first account** asks for:

| Field | Notes |
|---|---|
| Your name | |
| Your email | Nothing is sent to it: opening the setup link already proved you control the server. |
| Password | At least 12 characters. |
| Workspace name | Optional. Your name is used if you leave it empty. |
| Language | English or Spanish. |

Press **Create account and continue**.

**Add two-factor verification** follows at once. The installation operator must use it, so this
step cannot be skipped. Add the server to an authenticator app, either by typing the **Setup key**
shown on screen or with **Open in an authenticator app**, then type the six-digit **Code from the
app** and press **Confirm and continue**.

You need that app every time you sign in as the operator, so set it up on a device you keep.

## Step 3: Master key and backup

The server has created its master key, which protects every secret it stores. **If you lose the
master key and its backup, every stored secret is gone for good.** This step makes a backup and proves
it opens:

1. Choose a **Backup passphrase**. It is never stored on the server, and you need it to open the
   backup.
2. Press **Download the backup**. The browser saves an encrypted file named after the key, starting
   with `mk-`.
3. Upload that same file under **Upload the backup you saved**. The step is done only once the server
   has opened it with your passphrase.

Keep the file and the passphrase somewhere that survives the server, and not on the same disk.

## Step 4: Your AI

Connect one AI provider and pass its live test. This step cannot be skipped.

- **A hosted provider** (OpenAI, Anthropic, OpenRouter, Google Gemini, AWS Bedrock): pick it and
  paste a key. They need no allowlist entry: a host with both IPv4 and IPv6 addresses is reached
  over IPv4. Only a host with IPv6 addresses alone needs one ([Add an AI provider key](provider-key.md)).
- **An Ollama or other server you run yourself**: give its address, as the server reaches it. A
  private address (your own network) also needs an allowlist entry; see the same page.

Press **Connect and test**. If the test does not pass, the provider is not kept as working: fix the
key or the address and try again.

## Step 5: Sign-in options

Google and Microsoft sign-in cannot be set up here yet. Press **Skip for now**: password sign-in with
two-factor verification works. This is the only step you may skip.

## Step 6: Isolation check

Press **Run the check**. The runner starts a test box and proves it can reach neither the database,
this host nor another box; it takes a minute or two. **Setup cannot finish until this passes.** On a
pass the screen says *The isolation check passed* and offers the finish. If it does not pass, the
screen lists each problem; fix the host and press **Run the check again**.
[Check the runner](runner-check.md) says what the check needs and how to find what is wrong.

## Finish

Press **Finish and go to Home**. You land on Home, signed in, in the workspace you named. The setup
link is now spent.

From now on, sign in at the UI's address with your email, your password and a code from the
authenticator app.

## Lost or expired setup link

`oaf-admin setup-link` prints a new link and cancels any unused one. It runs as the `oaf_maint`
database login, so it needs the maintenance password you kept at [install](install.md#keep-the-maintenance-password-now).
Run it in the `first-boot` service's container, which has the database settings, and type the password
when asked:

```bash
docker compose run --rm --no-deps first-boot oaf-admin setup-link
```

Or hand it the login as a URL in the environment, never on the command line:

```bash
read -r -s -p "oaf_maint password: " OAF_MAINT_PASSWORD; echo
export OAF_MAINT_URL="postgresql://oaf_maint:${OAF_MAINT_PASSWORD}@postgres:5432/oaf"
unset OAF_MAINT_PASSWORD
docker compose run --rm --no-deps -e OAF_MAINT_URL first-boot oaf-admin setup-link --no-prompt
unset OAF_MAINT_URL
```

`--no-deps` keeps Compose from starting the one-shot jobs again. Without the password the command
refuses with `maintenance.credential_required`.

**After setup is finished, the link it prints is a recovery link**, and the command says so: whoever
opens it resets the installation operator's password and forces two-factor enrolment again. It
cannot create another first admin. Use it when the operator has lost their password or their
authenticator app, and treat it with the same care as the setup link.

## Next

[Add an AI provider key](provider-key.md).
