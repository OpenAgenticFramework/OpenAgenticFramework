# Add an AI provider key

Agents answer through an AI provider. A workspace admin adds one with its key, and the server tests
the key straight away. The key goes into the server's vault and nobody can read it back.

Most of the time that is all there is to it. The exception is the server's **egress allowlist**:
some providers cannot be reached until the operator admits them. This page says when, and how.

## Does your provider need an allowlist entry?

Every call the server makes to a provider leaves through the runner, and the runner checks the
address first. It refuses:

- **private addresses** (`10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16`, `fc00::/7` and
  `100.64.0.0/10`), such as an Ollama on your own network;
- **any IPv6 address**, even a public one;

unless an allowlist entry admits that target, on that port, for that workspace and that kind of
call. Loopback, link-local, cloud-metadata addresses and the platform's own networks are refused
always, and no entry can admit them.

So a provider needs an entry if it is on a private address, **or if its host name resolves to any
IPv6 address**. Hosted providers on dual-stack networks do, `api.openai.com` among them. Check a
host with:

```bash
dig +short AAAA api.openai.com
```

Any answer at all is an IPv6 address, and the host needs an entry. This asks DNS for IPv6 answers
directly, so it shows them even on a machine with no IPv6 of its own. Without `dig`, use
`getent ahostsv6 api.openai.com | grep -v '::ffff:'`: the filter drops the IPv4 addresses `getent`
rewrites into IPv6 form, and anything left is a real IPv6 answer.

Without one, adding the provider fails with **`provider.unreachable`** and nothing is saved. In
setup's step 4 that is the step refusing to finish.

## Sign in to the API from a terminal

There is no screen for the allowlist yet; it is changed through the API, as the installation
operator. Operator calls also need a second factor no older than 15 minutes, so sign in fresh just
before you change it. You need `curl` and `jq`.

```bash
API=http://localhost:8000     # the API's address (OAF_API_BASE_URL)
UI=http://localhost:8080      # the UI's address (OAF_UI_ORIGIN); sign-in calls must name it

read -r -p "Email: " OAF_EMAIL
read -r -s -p "Password: " OAF_PASSWORD; echo
ATTEMPT=$(OAF_EMAIL="$OAF_EMAIL" OAF_PASSWORD="$OAF_PASSWORD" \
  jq -n '{email: env.OAF_EMAIL, password: env.OAF_PASSWORD}' \
  | curl -sS -X POST "$API/v1/auth/login/password" \
      -H "Origin: $UI" -H "X-OAF-Auth: 1" -H "Content-Type: application/json" --data-binary @- \
  | jq -r '.attempt_id // empty')
unset OAF_PASSWORD

read -r -p "Code from the app: " CODE
OAF_AUTH_HEADER=$(mktemp)    # created mode 0600: only you can read it
ATTEMPT="$ATTEMPT" CODE="$CODE" jq -n '{attempt_id: env.ATTEMPT, code: env.CODE}' \
  | curl -sS -X POST "$API/v1/auth/login/second-factor" \
      -H "Origin: $UI" -H "X-OAF-Auth: 1" -H "Content-Type: application/json" --data-binary @- \
  | jq -r '"Authorization: Bearer " + (.access_token // empty)' > "$OAF_AUTH_HEADER"
unset ATTEMPT CODE
[ -s "$OAF_AUTH_HEADER" ] && echo "signed in" || echo "sign-in failed"

oaf() { curl -sS -H @"$OAF_AUTH_HEADER" -H "Origin: $UI" "$@"; }
```

The password and the code go to `jq` through its environment, and the access token goes from the
answer straight into a file only you can read, which `curl -H @file` reads: none of them ever appears
on a command line, where any user on the machine could see it in the process list. The token lasts 15
minutes. Delete the file when you are done:

```bash
rm -f "$OAF_AUTH_HEADER"
```

You can do this during setup, from a second terminal, once step 2 is done: the account and its
two-factor verification exist from then on.

## Add the allowlist entry

An entry names:

| Field | Value |
|---|---|
| `target` | A host name (lower case, no wildcard), or an IP address or CIDR range inside one of the private ranges above. A host name is matched exactly and covers every address it resolves to. |
| `port` | One port, `443` for an HTTPS provider. |
| `tenants` | The workspaces it applies to: a list of workspace ids, or `"all"`. An `"all"` entry admits that target for every workspace on the server, so prefer the list. |
| `route_kinds` | Which calls it admits. For a provider: `key_test` (the test when the key is added) and `provider` (the model calls agents make). |
| `reason` | Why it is there, 1 to 200 characters. |

Get your workspace's id, and save the current list:

```bash
TENANT=$(oaf "$API/v1/tenant" | jq -r .id)
oaf "$API/v1/operator/egress-allowlist" > allowlist.json
jq . allowlist.json
```

**A change replaces the whole list.** Add the new entry to what is there, then send the result back:

```bash
jq --arg t "$TENANT" '.entries += [{"target": "api.openai.com", "port": 443, "tenants": [$t],
     "route_kinds": ["key_test", "provider"], "reason": "OpenAI"}]' allowlist.json > allowlist.new.json
oaf -X PUT "$API/v1/operator/egress-allowlist" -H "Content-Type: application/json" \
  --data-binary @allowlist.new.json | jq '.entries | map(.target)'
```

The answer is the list as the server now holds it. A target it will not accept, such as a public IP
address or a cloud-metadata address, is refused with `egress.allowlist_entry_invalid` and nothing
changes. Every change is recorded in the installation's audit log.

For an Ollama on your network, the entry is its address and port instead, for example
`{"target": "192.168.1.20", "port": 11434, ...}`, with the same two route kinds.

To remove an entry, send the list without it.

## Add the provider

In the UI, either:

- in setup, at step 4, **Connect your AI**; or
- later, under **Connections**, the **AI providers** page: **Add a provider**.

Choose the provider, give it a name your team will recognise, paste the key (or, for Ollama and
other servers you run, the address), and save. The server tests it straight away:

| What you see | Error code | Meaning |
|---|---|---|
| **Key works**, and how many models were found | | Done. |
| **Key refused** | `provider.key_rejected` | The server reached the provider, and the provider refused the key. Replace the key from the provider's actions. |
| The provider is not added | `provider.unreachable` | The server could not reach it: an allowlist entry is missing or does not match ([above](#does-your-provider-need-an-allowlist-entry)), or the address is wrong. |

The same through the API, with the session from [Sign in to the API](#sign-in-to-the-api-from-a-terminal) (the key is read without echo and sent in
the request body, never on a command line):

```bash
read -r -s -p "OpenAI key: " PROVIDER_KEY; echo
PROVIDER_KEY="$PROVIDER_KEY" jq -n '{kind: "openai", name: "OpenAI", key: env.PROVIDER_KEY}' \
  | oaf -X POST "$API/v1/providers" -H "Content-Type: application/json" --data-binary @- \
  | jq '{id, status, test: .test.error_code}'
unset PROVIDER_KEY
```

The provider kinds are `anthropic`, `openai`, `openrouter`, `bedrock`, `gemini`, `ollama` and
`openai_compatible`.

## Next

[Check the runner](runner-check.md).
