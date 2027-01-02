# M16 — UI shell & design system

## Header

| | |
|---|---|
| **Module** | M16 UI shell & design system (`area:ui`) |
| **Status** | Full (phase 0, 2026-10-29) |
| **Repository** | `oaf-ui` (design system, shell, API client module, every module's screens; npm package + image) — design 8.5 |
| **Owning phase** | 1 |
| **Design sections** | 6.14; 6 (*UI and backend deployed separately*; *the UI has no private API*; live updates over the network); 6.11 ("Every UI action maps to it"); 8.1 row M16 and "Screens belong to their module"; 8.2 (strings through translation) |
| **ADRs implemented** | 0007 (whole); 0008 (the canvas component and its theming and accessibility; node and panel content belong to M8 and M9); 0009 (M16's consequences: token in memory, fetch-based SSE reader, Web Locks and `BroadcastChannel` refresh, verifier in `sessionStorage`); 0011 (point 2: the generated UI client) |
| **Database schema** | none (M16 has no backend) |
| **Rulings that bind this module** | R11, T13, T16 — the 3 of the 120 phase 0 rulings that this contract cites, in ID order. Their wording is in [`../rulings.md`](../rulings.md) and they are grouped by theme in [`../README.md`](../README.md) section 7. The list is what this file cites, not a claim that nothing else bears on the module. |

**M16 has no backend.** It is a static build that talks to the public API at an address configured at
deploy time (6). It owns no database table, no internal service operation and no public endpoint. Its
contract is therefore the **package interface** of the design system that every module's screens are
built on, plus the rules the shell guarantees. The template's "Python `Protocol`" section is replaced
by TypeScript signatures for that reason.

**Depends on** (public operations M16's shell calls; the UI uses the public API only, 8.1):

- `M01.refreshSession` — `POST /v1/auth/refresh`, with `X-OAF-Auth: 1`; serialised across tabs.
- `M01.switchTenant` — `POST /v1/auth/switch`; the top-bar workspace switch (6.1).
- `M01.stepUp` — `POST /v1/auth/step-up` when a call answers `auth.step_up_required`.
- `M01.createRestoreSession` — `POST /v1/auth/restore-session` (cookie-guarded, `X-OAF-Auth: 1`), when an
  owner picks a deleted workspace (`state: "deleted"` in `listMyMemberships`) to restore it. A workspace in
  `state: "setting_up"` (a signed-up workspace whose key is still being created, Ruling (2026-10-29) T13) is
  shown with a "setting up" label and opened read-only; the shell re-reads the list until it is `active`,
  and shows `vault.tenant_key_pending` as "still being set up, try again in a moment", never as an outage.
  `confirmEmailVerification` answers 200 with `{workspace: {membership_id, state}}` (was 204), which the
  sign-up screen uses to show the same state.
- `M01.logout`, `M01.logoutEverywhere` — `POST /v1/auth/logout`, `/logout-all`.
- `M01.completeLogin` — `POST /v1/auth/login/complete` with the handoff code from the URL fragment and the verifier.
- `M01.confirmEmailVerification` — `POST /v1/auth/email-verification` after sign-up; shows the new workspace as "setting up" until it is `active` (Ruling (2026-10-29) T13).
- `M01.getCurrentUser`, `M01.listMyMemberships` — the signed-in user with stored preferences (`theme`, `language`), and the workspace switcher's list.
- `M01.updateCurrentUser` — store `theme` and `language` per user (ADR 0007 point 3: "the choice is stored per user").
- `M02.getCurrentTenant` — whether the current workspace is a publisher (`is_publisher`), to show **Buyers** (6.14).
- `M09.streamRunEvents` — the run-event SSE stream (ADR 0015), read with `fetch` and a stream reader; served by `oaf-orchestrator` behind M12's gateway (ruling R11).
- `M12.getOpenApiDocument` — the pinned document the client is generated from (build time, not run time).

**Called by:** every module's screens in `oaf-ui` (M1–M15, M17, M18) use only M16's components,
tokens, client and shell (8.1).

---

## 1. Owns

Code and assets in `oaf-ui`; no server-side data.

- **Design tokens** as CSS variables — colour, radius, spacing, type scale, shadow, motion durations
  and easing — one light and one dark set, mapped into Tailwind 4's theme (ADR 0007 point 2). Includes
  the **status tokens** shared by the canvas and the rest of the UI: waiting (grey), running (orange),
  done (green), failed (red), skipped (dimmed), waiting for a person (blue) (6.8, ADR 0007 point 3).
- **Components**: owned copies of shadcn/ui-style components on Radix primitives
  (`class-variance-authority` variants), written against Radix primitives following the shadcn/ui pattern (ADR 0007 point 1,
  8). Includes the patterns 6.14 names: the **edit-lock banner and read-only state**, **empty states
  that teach** (say what goes there and offer the assistant), and **detail on demand** (raw JSON, ids,
  full logs one click away).
- **The canvas component** (`@xyflow/react`, `@dagrejs/dagre`) with its two modes (edit, run view),
  status rendering, outline view and theming (ADR 0008 Consequences). Node content and panels are
  M8's and M9's.
- **The shell**: layout, top bar (workspace switcher), main navigation (Home, Agents, Workflows, Runs,
  Connections, Templates, Settings; **Buyers** for publisher workspaces) (6.14), theme switch (light,
  dark, follow the system), language switch.
- **Translations**: `i18next` + `react-i18next`, English and Spanish catalogues for the shell and
  components; each module's screens add their own keys to the same catalogues (ADR 0007 point 5).
- **The API client module** `api/`: types generated by `openapi-typescript` from the document version
  pinned for the UI in `release.yaml`, calls through `openapi-fetch`, one middleware adding the bearer
  token (and `X-OAF-Auth: 1` on `/v1/auth/*`), TanStack Query for caching (ADR 0011 point 2).
- **The session holder**: access token in memory only, refresh serialised by Web Locks and shared over
  `BroadcastChannel`, the login verifier in `sessionStorage` until the attempt ends (ADR 0009 points
  4, 7).
- **The SSE reader**: `fetch` with a stream reader, bearer header, resume by `Last-Event-ID` (or
  `?after=`), refresh and reconnect on expiry (ADR 0009 point 6).
- **The UI checks**: axe-core component and screen tests, keyboard walks, the token contrast script,
  the literal-string lint, the raw-`fetch` lint, the runtime licence check (ADR 0007 point 7,
  Consequences; ADR 0011).

## 2. Internal interface (the design-system package)

Exports of `oaf-ui`'s design-system package that other modules' screens use. One line each.

```ts
// Shell and session
export function AppShell(props: { children: ReactNode }): JSX.Element;            // layout, top bar, navigation, theme and language
export function useSession(): { me: Me; tenant: CurrentTenant; switchTenant(membershipId: string): Promise<void> };
export function useApi(): ApiClient;                                                // the generated client with the middleware applied
export function useRunEvents(runId: string, opts?: { after?: string }): RunEventStream; // fetch-based SSE, resume, refresh

// Theme, motion, language
export function useTheme(): { theme: "light" | "dark" | "system"; setTheme(t: "light" | "dark" | "system"): void };
export function useReducedMotion(): boolean;                                        // honoured by every animation
export function useT(): (key: string, vars?: Record<string, unknown>) => string;    // the only way to show a string
export function ApiErrorMessage(props: { error: ApiErrorBody }): JSX.Element;       // shows `message_key` translated, request id on demand

// Patterns from 6.14
export function EmptyState(props: { titleKey: string; bodyKey: string; offerAssistant?: boolean }): JSX.Element;
export function EditLockBanner(props: { holder: string; canTakeOver: boolean; onTakeOver(): void }): JSX.Element;
export function DetailOnDemand(props: { summary: ReactNode; raw: unknown }): JSX.Element;
export function StatusBadge(props: { state: RunNodeState }): JSX.Element;           // colour + icon + text label, never colour alone

// Canvas (ADR 0008)
export function Canvas(props: CanvasProps): JSX.Element;                            // mode "edit" | "run" | "readonly"; nodes and edges are caller components
export function CanvasOutline(props: CanvasProps): JSX.Element;                     // keyboard and screen-reader path: add, connect, disconnect, remove, open panel
export type RunNodeState = "waiting" | "running" | "done" | "failed" | "skipped" | "waiting_for_person";

// Primitives: Button, Input, Select, Dialog, Popover, Menu, Tabs, Tooltip, Toast, Table, Form, ... (owned Radix-based components)
```

Guarantees each export makes (and the checks in section 7 test):

- **No literal user-facing string** in any component; every string goes through `useT` (ADR 0007 point 5).
- **Tokens only**: components never use raw colours (ADR 0007 point 2).
- **Motion honours `prefers-reduced-motion`** (ADR 0007 point 4; ADR 0008 point 2).
- **State is never colour alone**: icon plus translated text label (ADR 0008 point 2).
- **Keyboard-usable with screen-reader labels**; Radix focus management for dialogs, menus, popovers,
  tabs and selects (ADR 0007 *How the decision meets*).
- **Edit-lock viewer polls**: the read-only view re-reads the draft every 2–3 s with a conditional GET
  (`If-None-Match`) and replaces the canvas when the version changes (ADR 0008 point 3). The lock rule
  itself is in `oaf-kernel`, owned by M6 and M8 (8.1).

## 3. Public API

**None.** M16 serves a static build and calls only other modules' public operations (Depends on).
Every UI action maps to a public operation (6.11): the generated client is the only client, and a lint
rule forbids raw `fetch` to the API outside the `api/` module (ADR 0011 *How the decision meets*).

## 4. Events

**Emitted:** none (the UI writes no events).

**Consumed:** none as a module. The SSE reader delivers M9's run events to whichever screen subscribes
(`useRunEvents`); their types and payloads are M9's contract.

## 5. Errors

M16 shows API errors by their `message_key`, never by parsing `message` (ADR 0007 point 5). It adds
a few client-side codes of its own, in the UI catalogues (not the kernel's):

| Code | When | `en` | `es` |
|---|---|---|---|
| `ui.network_unreachable` | the API address cannot be reached | The service cannot be reached. Check your connection and try again. | No se puede contactar al servicio. Revisa tu conexión e inténtalo de nuevo. |
| `ui.session_expired` | a refresh failed and the user must sign in again | Your session has ended. Sign in again to continue. | Tu sesión terminó. Vuelve a iniciar sesión para continuar. |
| `ui.stream_interrupted` | the event stream dropped and is reconnecting | Live updates were interrupted. Reconnecting… | Las actualizaciones en vivo se interrumpieron. Reconectando… |
| `ui.unknown_error_key` | an API error's `message_key` has no UI translation | This could not be completed. Reference: {request_id} | No se pudo completar. Referencia: {request_id} |
| `ui.cookie_unavailable` | the refresh cookie was dropped (cross-site layout, ADR 0009 point 3) | You will need to sign in again after reloading this page. | Tendrás que volver a iniciar sesión después de recargar esta página. |

## 6. The fake

**`FakeApi`**: a fake transport for the generated `openapi-fetch` client, built from the same pinned
OpenAPI document, so a screen under test makes typed calls that return scripted responses. It records
requests (method, path, headers, body) for assertions; it answers the auth endpoints with an in-memory
session so refresh, switch and step-up flows can be driven; it streams scripted run events through the
SSE reader with ids, and can drop the stream to test resume. It can be told to answer any error shape,
in particular `auth.unauthenticated` (to drive refresh), `auth.step_up_required`, `auth.forbidden`,
`api.rate_limited` (with `Retry-After`), `platform.internal`, and a network failure
(`ui.network_unreachable`). The fake is what every module's screen tests use, so screens can be built
before their module's real API exists.

## 7. Contract tests

Run against `FakeApi` and against a real `oaf-api` (the end-to-end suite).

Session and client (ADR 0009, 0011):

- `test_access_token_never_written_to_local_or_session_storage`
- `test_verifier_kept_in_session_storage_and_deleted_after_attempt`
- `test_every_call_sends_bearer_from_memory`
- `test_auth_calls_send_x_oaf_auth_header`
- `test_refresh_serialised_across_tabs_and_token_shared`
- `test_step_up_required_prompts_for_code_then_retries`
- `test_tenant_switch_mints_new_token_and_reloads_workspace`
- `test_handoff_code_read_from_fragment_not_query`
- `test_sse_reader_sends_bearer_and_resumes_with_last_event_id`
- `test_sse_reader_refreshes_and_reconnects_on_expiry`
- `test_no_raw_fetch_outside_api_module` (lint)
- `test_client_types_match_pinned_document` (`tsc` on regeneration, ADR 0011 point 6)

Design system (ADR 0007 point 7, ADR 0008 points 5–6):

- `test_every_component_passes_axe`
- `test_every_component_keyboard_walk`
- `test_every_screen_passes_axe` (end to end, each screen as it lands)
- `test_text_token_pairs_meet_wcag_aa_in_both_themes`
- `test_non_text_pairs_meet_3_to_1_in_both_themes` (borders, all six canvas state borders, edge state colours, focus rings, against page and canvas backgrounds)
- `test_skipped_state_dims_fill_not_border`
- `test_state_shown_with_icon_and_label_not_colour_alone`
- `test_animation_off_under_prefers_reduced_motion`
- `test_theme_light_dark_system_and_stored_per_user`
- `test_no_literal_strings_in_jsx` (lint)
- `test_en_and_es_catalogues_have_same_keys`
- `test_api_error_shown_by_message_key_in_both_languages`
- `test_empty_state_offers_assistant`
- `test_edit_lock_viewer_polls_with_if_none_match_and_updates`
- `test_buyers_nav_shown_only_for_publisher_workspace`
- `test_runtime_dependency_licences_are_allowlisted` (MIT, ISC, BSD-2/3-Clause, Apache-2.0, 0BSD; 0BSD added 2026-10-31 by the owner: it is more permissive than MIT and comes in through Radix's `tslib`)
- `test_build_workflow_by_keyboard_in_outline_view` (add, connect, disconnect, remove; phase 4, with M8's editor)

Plus a **manual screen-reader pass** (NVDA on Windows, VoiceOver on macOS) over each phase's new
screens and components, recorded in the phase review (ADR 0007 point 7).

## 8. Phase

| Phase | Delivers |
|---|---|
| 1 | Tokens, components, theme, motion rules, translations, the shell and navigation, the API client and session holder, the SSE reader (tested against the fake), the accessibility and licence checks — **before screens are built on them** (6.14). Phase 1 screens on top: M1, M2, M3, M4, M13 (audit), M17 setup. |
| 2 | Run view on the canvas component in run mode (M9's screen); SSE reader used for real; Runs screen. |
| 3 | Builder split view animation (Motion core where layout animation is needed, ADR 0007 point 4); edit-lock banner in use (M6). |
| 4 | Canvas edit mode and outline view in M8's editor; the keyboard-only build test runs. |
| 5 | Buyers screen (M14), install permissions screen (ADR 0018), webhook and MCP settings (M12). |

**What each navigation entry shows before its module exists.** Phase 1 ships the shell and the whole
navigation, but most of what the navigation points at is built in phases 2–5 (question 12 of the audit's
*"How it connects"*; audit G35). An entry is never hidden and never dead: each one that has no module
yet renders the **empty state that teaches** of section 1 — what goes there, and that it is not built
yet — and nothing else. The screens themselves are phase 1 Task 31's, not this contract's.

| Entry | Phase 1 | The module that fills it |
|---|---|---|
| **Home** | the workspace landing with the empty state that teaches; Task 31 lands the operator here | M16's own, grown by each phase |
| **Agents** | empty state | M06, phase 3 |
| **Workflows** | empty state | M08, phase 4 |
| **Runs** | empty state | M09's screen, phase 2 |
| **Connections** | empty state | M05, phase 3 |
| **Templates** | empty state | M14, phase 5 |
| **Buyers** (publisher workspaces only) | empty state | M14, phase 5 |
| **Settings** | built: M01, M02, M03, M04, M13's audit and M17's setup screens | each module as it arrives |

One correction the design's own wording invites: design 6.14 says an empty state should "offer the
assistant", and M16's section 1 carries that pattern, but **the assistant is M15, phase 3**. In phase 1
and 2 these empty states therefore teach without offering it; the offer appears when M15 does. The same
holds for *detail on demand*: the pattern is M16's from phase 1, the content is each module's when it
lands.

## Handed to

- **Every module:** its own screens on M16's components (8.1). The agent profile is M6's, the canvas
  editor's node content M8's, the run view's content M9's, the setup screens M17's, the Buyers fleet
  view M14's, connection screens including the consent-screen app choice (6.14: "the right name on the
  consent screen") M5's.
- **M6 and M8:** "one editor at a time" — the lock rule, "Ana is editing", admin take-over (6.14);
  M16 supplies the banner and read-only view.
- **M15:** the meta assistant offered by empty states and on Home (6.14).
- **M1:** storing theme and language preferences (`updateCurrentUser`); sessions and refresh.

## Open questions

2. ~~Visual language~~ **Ruled 2026-10-31:** slate neutrals with an indigo accent, the system
   font stack, motion of 120 ms / 200 ms ease-out that is turned off under `prefers-reduced-motion`.
   Built in `oaf-ui#4` (PR `oaf-ui#36`, merged at 45dd1ee); `oaf-ui` SPEC section 8 holds the tokens.
3. **Data-heavy components** (virtualised tables, JSON viewer, code editor) are chosen when the first
   screen needs them (ADR 0007).
4. ~~**Canvas performance on large graphs**~~ **Resolved 2026-11-03 (P2-G30):** measured in phase 2
   Task 8 with a 500-node run-mode graph — render in under 1 s, scroll at 30 fps or more on the CI
   browser (rules.md 18, *Budgets*). If it misses, phase 4's large workflows need virtualisation.
5. **UI contract tests against kernel changes**: ADR 0021 leaves them open; the generated client is the
   UI's contract.

Owners: 2 — M16 at phase 1 start; 3 — the first screen's module, with M16; 4 — resolved at phase 2 start; 5 —
M16 with the glue repository.

**Resolved in the cross-check (2026-10-29):** where theme and language are stored (was OQ 1) — M01's
`users.theme` and `language`, through `getCurrentUser` / `updateCurrentUser`.

## Amendments

- Task 12 fix round 3: the `setting_up` workspace state and `confirmEmailVerification`'s 200 body (Rulings (2026-10-29) T13, T16).

None of its own. M16 consumes C26 (the first-admin session is admitted only to enrolment) and C39
(`createRestoreSession` is cookie-guarded) from [`README.md`](README.md).

## Phase 2 amendments (2026-11-03, Task 0h)

Written by OpenAgenticFramework#70 before the phase 2 kernel tasks; each ruling's wording is in
[`../rulings.md`](../rulings.md) *Phase 2 start*.

1. OQ 4 resolved: the canvas budget and where it is measured (P2-G30).

## Amendments (2026-12-27, oaf-ui unknown-error copy)

The `ui.unknown_error_key` row in §5 had "Something went wrong. Reference: {request_id}". The redesign's glossary
never uses "Something went wrong", and an error message should say what happened and what the person can do. The row
now has the new text. On screen the UI shows that message in three parts:

1. A title: "This could not be completed." / "No se pudo completar." (`ui.unknown_error_title`).
2. What to do, by default: "Try again. If it keeps failing, tell whoever runs OAF and give them the reference below." /
   "Vuelve a intentarlo. Si sigue fallando, avisa a quien administra OAF y pásale la referencia de abajo."
   (`ui.unknown_error_next`). When there is no `request_id`, the UI asks what the person was doing instead
   (`ui.unknown_error_next_no_reference`).
3. The `request_id` as secondary text on its own line.

The code stays `ui.unknown_error_key` and keeps its meaning, so nothing that maps an API error to it changes.
