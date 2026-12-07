# ADR 0009: Session mechanism across origins

> **Amended 2026-10-29 by the architecture document** ([`../README.md`](../README.md)): the contracts' amendments C12 (`oaf.mint_restore_session`: an owner of a deleted tenant signs in
> within the grace, admitted to restore and reads only), C13 (the recorded UI and API origins are M17's,
> read through `M17.get_public_origins`), C26 (point 10's first-admin exception and the operator step-up
> window) and C39 (point 4's cookie-guarded set is nine endpoints). See *Amendments (2026-10-29)* at the
> end. **Amended 2026-11-01:** point 1's value carries a non-secret tenant part (amendment 5, contracts C73).
> **Amended 2026-11-05:** point 1's `expires_at` is issue + `access_token_minutes`, 1 to 15, default 15
> (amendment 6, contracts C75).

## Status

**Accepted on approval of the architecture document (approved 2026-10-29, merged as #31)** (phase 0, 2026-10-29; revised 2026-10-29 in fix rounds 1–3). Settled without a spike; phase 1 (M1, task 2) proves it with the
cross-site test named in its plan. **Phase 1 gate:** that test also covers Safari's handling of
`Partitioned` cookies (point 3; the point 3 fallback holds either way) and of `http://localhost`
(point 11; fallback: the Vite proxy or local HTTPS).

## Question

The UI is a static build on its own origin, possibly its own host or CDN, and talks to the API over
HTTPS (design 6, "Decided: the UI and the backend are deployed separately"). How does a signed-in
browser prove who it is to the API, so that sessions are short-lived with refresh, revocable ("log out
everywhere"), bound to one tenant at a time, safe against cross-site request forgery (CSRF), and still
workable on a developer's `http://localhost`?

## Design constraints

Section 12 has no line for this question; it was added to the phase 0 list by the plan. The design
lines it must satisfy, quoted:

> Login works across origins: the API sets what the UI needs (allowed origins, cookie or token rules)
> and the setup screens record the UI's address. **Phase 0** picks the session mechanism that works
> cross-origin. (6)

> **Proposed:** sessions are short-lived with refresh, revocable from the user's settings ("log out
> everywhere"). (6.1)

> 1. **A user session** is bound to one tenant at a time. Switching tenant in the top bar asks M1 for a
>    new session token bound to the other membership; the old one stays valid for its own tenant. (6.1)

> **Proposed: the UI has no private API.** Every button calls the public API with the user's own
> permissions. (6)

And from ADR 0014: every credential is a row in `oaf.credentials` keyed by the sha256 of the bearer
value; sessions are minted only by `oaf_auth` through `oaf.mint_session`, with the tenant checked
against `oaf.memberships`; the database derives the tenant from the presented credential.

## Options considered

1. **HttpOnly session cookie, `SameSite=None; Secure`, plus a CSRF token.** The browser sends the
   session on every request. Every state-changing call then needs CSRF defence (a synchroniser or
   double-submit token, plus an `Origin` check). The real problem is that when the UI and API are on
   **different sites** (different registrable domains, e.g. a CDN host and `api.example.com`) the
   cookie is a third-party cookie. Safari blocks those by default and Firefox partitions them, so the
   whole session depends on a browser policy we do not control. It also makes the API's auth differ by
   caller: cookies for the UI, bearer tokens for SDKs and MCP, which strains "the UI has no private
   API".
2. **Bearer access token in memory, refresh token in an HttpOnly cookie** (chosen). Every API call
   carries `Authorization: Bearer <opaque token>`, exactly as an SDK does. Only the refresh and logout
   endpoints read a cookie. CSRF exposure shrinks to those two endpoints. A blocked third-party cookie
   costs persistence across a page reload, not the ability to work.
3. **Bearer tokens in `localStorage`** (what the earlier product does today: access and refresh tokens persisted
   by its auth store). Survives reloads on any topology, but any script injection reads a long-lived
   refresh token. Not carried in.
4. **A backend-for-frontend** (a small server on the UI's origin holding the session). Rejected by the
   design: the UI "has no server logic of its own".

No new library is needed for any option; the API side is FastAPI middleware and M1 code.

## Decision

**Option 2: an opaque, short-lived bearer access token held in memory, and a rotating refresh token in
an HttpOnly cookie that only the auth endpoints read.**

1. **Access token.** 256 random bits, opaque (not a JWT), sent as `Authorization: Bearer`
   (**amended 2026-11-01**, amendment 5: the value is `oafs_ten_<tenant hex>_<the 256 bits as 64 hex>`).
   Its sha256 (of the whole value) is a `session` row in `oaf.credentials` with `expires_at` = issue + **15 minutes** (an installation
   setting; **amended 2026-11-05**, amendment 6: issue + `access_token_minutes`, 1 to 15, default 15). The database derives the tenant from it on every transaction (ADR 0014), so expiry and
   revocation are enforced at the data layer, not by a signature check.
2. **Refresh token.** 256 random bits in the cookie
   `__Secure-oaf_refresh` with `HttpOnly; Secure; Path=/v1/auth`. It is **not** an `oaf.credentials`
   row: it can never act on data. Its hash lives in M1's `auth.refresh_tokens` (user, login family,
   last tenant, issued, idle expiry 7 days, absolute expiry 30 days, revoked), readable only by
   `oaf_auth`. `POST /v1/auth/refresh` (served by the authentication service) rotates it on every use
   and calls `oaf.mint_session` for the requested membership; `mint_session` refuses a tenant the user
   is not a member of. **Reuse detection:** a refresh token used after its successor was issued revokes
   the whole family, except within a **10-second grace** for the immediately previous token, which
   covers two tabs racing. **What the grace returns:** only a new access token for the family's
   current tenant. It issues **no new refresh token and sets no cookie** (the browser's cookie jar,
   shared by the tabs, already holds the successor), so a stolen previous token used inside the window
   gains at most one short-lived access token and never a refresh chain. **Every grace hit is logged**
   (family, user, client address) and counted in platform health; a second grace hit on the same
   previous token revokes the family.
   - **Authentication time and method belong to the family.** They are set at login (and at a step-up),
     copied from the family onto every access token it mints, and **never reset by a refresh**, so a
     30-day-old login does not look recent.
3. **`SameSite` follows the deployment.** The API compares its public origin with the UI origin that
   setup recorded, by registrable domain (public-suffix aware):
   - **same site** (`ui.example.com` and `api.example.com`, or two ports on one host):
     `SameSite=Strict`. This is the documented and default topology, and what `docker compose up`
     produces.
   - **cross site:** `SameSite=None; Partitioned`. The cookie is then keyed to the UI's site (CHIPS),
     which is exactly our case. Where a browser drops it, the user stays signed in for the tab's life
     and signs in again after a reload; the setup screen and platform health say so and recommend one
     site.
4. **CSRF.** Ordinary API calls carry no ambient credential, so they cannot be forged cross-site.
   **Every `/v1/auth/*` endpoint that reads or sets the cookie** — login (each method's final step,
   `/v1/auth/login/complete` for redirect methods), `refresh`, `switch`, `step-up`, `logout` and
   `logout-all` — requires **both** an `Origin` header equal to a
   configured UI origin **and** the custom header `X-OAF-Auth: 1`, and refuses otherwise. The custom
   header forces a CORS preflight, which the API answers only for configured origins. No synchroniser
   token is needed. Each of the six endpoints has its own phase 1 test for both refusals (wrong
   `Origin`; missing header).
   - **The cookie is set only by a UI-issued `POST`.** No redirect and no `GET` ever sets it. A
     redirect login (Google, Microsoft, generic OIDC) ends at the API's callback, which completes the
     exchange with the provider, stores a **one-time handoff code** (hashed, single use, valid 60 s,
     bound to the login attempt) and redirects to the recorded UI origin with the code in the URL
     **fragment** (never the query, so it stays out of server logs). The UI then calls
     `POST /v1/auth/login/complete` with the code, under the `Origin` and `X-OAF-Auth` checks; only that
     response sets the refresh cookie and returns the first access token. Password login is a UI
     `POST` already.
   - **The handoff code is bound to the browser that started the login** (PKCE-style), so an attacker
     cannot finish their own login in a victim's browser (login CSRF). At login start the UI creates a
     random 256-bit **verifier**, keeps it in `sessionStorage` (it is not a credential and is useless
     after the attempt), and sends its sha256 with the start request; the API stores that hash with the
     login attempt. `POST /v1/auth/login/complete` must carry the verifier, and is refused unless its
     hash equals the one stored for the attempt the code belongs to. The verifier is deleted from
     `sessionStorage` when the attempt completes or fails.
5. **CORS.** Allowed origins are exactly the UI origins recorded at setup (an operator setting).
   `Access-Control-Allow-Credentials: true` is sent only on `/v1/auth/*`. Allowed request headers:
   `Authorization`, `Content-Type`, `Idempotency-Key`, `If-Match`, `Last-Event-ID`, `X-OAF-Auth`,
   `traceparent`. Exposed response headers: `Deprecation`, `ETag`, `Retry-After`, `Sunset`,
   `X-Request-ID`. (Amended by thin-slice ruling S0-9: the UI writes a draft with `If-Match` from
   the `ETag` it read, and starts a run with an `Idempotency-Key`.)
6. **Live events.** `EventSource` cannot send an `Authorization` header, and a token in a query string
   ends up in logs. The UI reads the SSE stream of ADR 0015 with **`fetch` and a stream reader**,
   sending the bearer header and resuming with `Last-Event-ID` (or `?after=`), which ADR 0015 already
   accepts. When the access token expires mid-stream the reader refreshes and reconnects with its last
   id.
   - **Streams do not outlive their session.** The server closes a stream at the presenting access
     token's `expires_at`, and re-checks the token's row (revoked, expired) at a bounded interval of
     **5 seconds** while the stream is open, closing it on revocation. So "log out everywhere" cuts
     every live stream within about 5 s, not at the next request.
7. **Tabs.** Each tab holds its own access token in memory. Refreshing is serialised across tabs with
   the Web Locks API, and a new access token is shared over `BroadcastChannel`, so one refresh serves
   all tabs. The server-side grace in point 2 covers browsers without either.
8. **Tenant switch.** `POST /v1/auth/switch` with a membership id: `oaf_auth` mints a new access token
   for that membership through `mint_session` (membership checked in the database). The old access
   token stays valid for its own tenant until it expires, as 6.1 says. The refresh family records the
   last tenant so a reload lands there.
   - **Two-factor per target membership.** Both `switch` and `refresh` check the **target** tenant's
     two-factor requirement (installation operator, owner of a publisher tenant, or a tenant policy)
     against the family's recorded authentication method. If the family's login did not include the
     required second factor, the call answers `step_up_required` instead of a token; the UI asks for
     the code and sends it to `POST /v1/auth/step-up` (a cookie-reading endpoint, protected as in
     point 4); a successful step-up records the new time and method on the family.
9. **Log out and log out everywhere.** Logout revokes the family and the current access token.
   "Log out everywhere" calls an `oaf_auth`-only definer function that sets `revoked` on every
   `session` row of the user and revokes every refresh family. The next call from any device fails,
   because `oaf.current_tenant()` checks `revoked` on every transaction.
10. **Two-factor.** The access token and refresh cookie are issued only after the second factor where
    one is required (the installation operator, owners of publisher tenants). The session row records
    the time and method of authentication, so sensitive operator actions can demand a recent login.
11. **Local development.** The UI dev server (`http://localhost:5173`) and the API
    (`http://localhost:8000`) are the same site, so point 3 gives `Strict`. Chromium and Firefox treat
    `http://localhost` as a secure context and accept a `Secure` cookie there; Safari's behaviour on
    `http://localhost` I am not sure of, so the documented fallback is the Vite proxy (same origin) or
    local HTTPS. An install reached over plain `http://` on a non-loopback address cannot set a
    `Secure` cookie. **Whether to drop `Secure` is decided only from the origins the operator
    recorded at setup** (the API's public origin and the UI origins, an operator setting): if the API's
    recorded origin is `http://` on a non-loopback host, the cookie is named `oaf_refresh` (the
    `__Secure-` prefix requires `Secure`, so it is dropped) and set without `Secure`. **The request's
    scheme and `X-Forwarded-Proto` are never consulted**, so a forged header cannot downgrade an HTTPS
    install. Platform health then shows a standing "not on HTTPS" warning, because bearer tokens are in
    clear text there anyway.

## How the decision meets each constraint

| Constraint | How |
|---|---|
| Login works across origins; the API sets allowed origins and cookie rules; setup records the UI's address | Bearer tokens work on any origin; the cookie's `SameSite` and the CORS allow-list are derived from the UI address setup recorded (points 3, 5) |
| Short-lived with refresh | 15-minute access token, rotating refresh token with idle and absolute expiry (points 1, 2) |
| Revocable, "log out everywhere" | Every access token is a credential row checked on every transaction; one function revokes all rows and families; open SSE streams re-check every 5 s and close (points 6, 9) |
| Session bound to one tenant; switching mints a new token, the old one stays valid | Each access token is minted for one membership; switch mints another (point 8) |
| The UI has no private API | The UI authenticates every call exactly as an SDK does, with a bearer token; only `/v1/auth/*` reads a cookie |
| ADR 0014: tenant derived from the credential row; sessions minted only by `oaf_auth` with membership checked | Access tokens are `session` rows minted by `mint_session`; refresh tokens cannot act on data (points 1, 2) |

## What this does not settle

- The MCP OAuth flow (6.11) and generic OIDC login: they end in the same `mint_session` call, but
  their redirect and consent screens are M12's and M1's to design.
- Exact lifetimes beyond the defaults above, and whether owners can shorten them per tenant.
- The public-suffix list source used to compare sites, and how it is kept current.
- Whether `Partitioned` cookies work in Safari today; I have not checked. The fallback in point 3
  holds either way.
- TLS for a `docker compose up` install on a LAN address (a bundled reverse proxy is one answer).

## Consequences

- **M1 (`oaf-api`, authentication service):** `auth.refresh_tokens` with family and reuse detection;
  `/v1/auth/login/complete` (handoff codes), `/refresh`, `/switch`, `/step-up`, `/logout`, `/logout-all`; an `oaf_auth`-only revoke-all function
  pinned by the 0014 guard.
- **M12:** CORS from the recorded UI origins; the `Origin` and `X-OAF-Auth` check on every
  cookie-reading or cookie-setting `/v1/auth/*` endpoint; the 5-second revocation re-check on SSE
  streams (with ADR 0015's hubs).
- **M16 (`oaf-ui`):** token in memory only, never in web storage; the fetch-based SSE reader; Web
  Locks and `BroadcastChannel` refresh; a test that fails if a token is written to `localStorage`.
- **M17:** the setup screen records the UI origin and warns on a cross-site or plain-HTTP layout.
- **Phase 1 tests:** a revoked session fails on its next call; revoke → an open SSE stream closes
  within the re-check interval; the UI works cross-site; a replayed refresh token outside the grace
  revokes its family; a grace hit returns an access token, sets no cookie and is logged; each of login,
  `refresh`, `switch`, `step-up`, `logout` and `logout-all` refuses a wrong `Origin` and a missing `X-OAF-Auth`;
  `switch` into a tenant requiring two-factor from a family without it answers `step_up_required`, and
  `step-up` with a valid code then succeeds while a wrong code is refused; an OIDC callback sets no
  cookie, and a handoff code is refused on second use, after 60 s, without a verifier and with the
  wrong verifier; a
  refresh does not change the recorded authentication time; an `X-Forwarded-Proto: http` header does
  not drop `Secure` on an HTTPS install.

## Amendments (2026-10-29)

Applied by the architecture document ([`../README.md`](../README.md)), from the contracts' amendments.

1. **Point 4, the cookie-guarded set** (C39): nine endpoints, declared once in M01 and read by M12 — the
   six of point 4 plus password login, second-factor completion and `createRestoreSession`.
2. **Point 5, recorded origins** (C13): the UI and API origins are M17's, read through
   `M17.get_public_origins` (`oaf.read_public_origins()`), not M1's.
3. **Point 10, the first-admin exception** (C26): the session handed off by `create_first_admin` (and by
   `reset_operator_access`) has no second factor and is admitted only to two-factor enrolment,
   `getCurrentUser`, `logout` and `getSetupStatus` until enrolment is confirmed. `require_operator`'s
   "recent" is the **operator step-up window** (an installation setting, default 15 minutes); confirming
   enrolment records the factor on the login family.
4. **Restore sessions** (C12; ruling R16): `oaf.mint_restore_session` lets an owner of a deleted tenant
   sign in within the 30-day grace, admitted only to restore and to reads.
5. **The access token names its tenant** (2026-11-01; maintainer decision on oaf-api#12 G1; contracts C73,
   M01 section 2 *Bearer value format*). Point 1's value becomes `oafs_ten_<tenant hex>_<secret>`: the
   secret part is still the 256 random bits, as 64 lowercase hex; the tenant part is the session's tenant
   (`ten_` and 32 lowercase hex), not secret and not signed — nothing is trusted from it. The API reads
   `app.tenant_id` from it, and `app.credential_hash` is the sha256 of the **whole** value, so ADR 0014's
   check that both agree with the live row is unchanged. It stays opaque in the sense of point 1: not a
   JWT, no claim in it is believed, and expiry and revocation are still enforced at the data layer. Every
   other credential kind M1 mints has the same form with its own prefix. The refresh token of point 2 is
   unchanged: it carries no tenant part, is never an `oaf.credentials` row and never resolves as a bearer
   (its family records the last tenant, point 8).
6. **Point 1, the access-token lifetime** (2026-11-05; contracts C75; M01 section 2 *When a changed
   setting takes effect*; ruled by the coordinator on OpenAgenticFramework#150, carried by
   OpenAgenticFramework#152). `expires_at` = issue + `access_token_minutes`, the installation setting
   of M01's `installation_auth_settings`, an integer from **1 to 15**, default **15**; it can be
   shortened, never lengthened past the 15 minutes this ADR decided. The value is read at each issuance
   and never cached, and a change applies to tokens minted after it: an issued token keeps its
   `expires_at`, so nothing is revoked retroactively, and point 6's stream close is unchanged.
