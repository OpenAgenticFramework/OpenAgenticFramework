# ADR 0007 — UI component base (M16)

## Status

**Accepted on approval of the architecture document (approved 2026-10-29, merged as #31).** Phase 0, 2026-10-29; revised 2026-10-29 (fix round 1: licence list, component stack inventory,
manual screen-reader pass; fix round 2: the checks ADR 0008 relies on). Decided on paper, without a
spike. Points 1 and 8 corrected 2026-12-05 (#816) to record what was built rather than what was
planned. Point 6 amended 2026-12-22 (#193): one exception to the icon set.

## Question

Which component base does `oaf-ui` build its design system on — the components, colours, type and
motion rules that phase 1 builds before any screen (6.14) — given React 19, TypeScript, Vite and
Tailwind (section 11: "Stack: same as the earlier assistant product")?

Context from the design (6.14): good-looking and easy is a requirement; the agent builder has an
animated split view and the canvas lights up live; light and dark themes; English and Spanish from
the start with every string translatable; accessible — "keyboard-usable, screen-reader labels,
sufficient contrast. Checked per phase." The design names a Tailwind + Radix stack as the starting
candidate.

**The stack this names**, which the team has shipped before: **shadcn/ui** conventions (CSS
variables, lucide icons) over components built on the `radix-ui` package and `@radix-ui/react-slot`,
plus `class-variance-authority`, `tailwind-merge`, `clsx`, `tw-animate-css`, Tailwind 4 via
`@tailwindcss/vite`, `i18next` with `react-i18next` and `i18next-browser-languagedetector`, `sonner`,
`cmdk`, `lucide-react`, TanStack Query and zustand. So "Tailwind + Radix" and "Tailwind + shadcn/ui"
name the same stack here.

## Must satisfy

From design section 12, verbatim:

> Supports the design system, animation, light/dark, accessibility

## Options considered

| Option | Design system | Animation | Light/dark | Accessibility | Licence and health |
|---|---|---|---|---|---|
| **A. Tailwind + Radix primitives, components written from scratch** | Full control; every component written by us | Any | CSS variables | Radix primitives handle focus, ARIA and keyboard | Radix: MIT, maintained by WorkOS. Community reports in 2025 of slower Radix maintenance; we have not measured it |
| **B. Tailwind + shadcn/ui (copy-in components on Radix)** — the stack proven in earlier work | Components are copied into our repository and owned there; the token scheme (CSS variables) is the design system's skeleton | `tw-animate-css` for enter/exit; anything else alongside | Built in (CSS variables per theme) | As A, plus sensible defaults | shadcn/ui: MIT, very active. No runtime dependency on shadcn itself — it is a generator; we depend on Radix |
| **C. Mantine** | Complete library with its own theming | Built-in transitions | Built in | Good | MIT, active, no paid tier we know of. Uses its own styling (CSS modules), not Tailwind — two styling systems or dropping Tailwind against section 11; carries nothing over from earlier work |
| **D. React Aria Components (Adobe) + Tailwind** | Unstyled, we style | Any | Ours | Strongest of the set, including internationalised date/number handling | Apache-2.0, active. Not the stack used before; every component would be rewritten |

A and B differ only in whether we start from shadcn's generated code; B is A with a head start, and it
is the stack already proven in earlier work. C fights the decided stack. D is the strongest accessibility choice
but discards working code for a gain Radix mostly already gives.

## Decision

**Tailwind 4 + shadcn/ui-style components on Radix primitives (option B), taking that setup as the
starting point.**

1. **Components are owned code in `oaf-ui`.** They are written in that repository against Radix
   primitives, following the shadcn/ui pattern, then changed freely. There is no upstream to track;
   Radix is the only component runtime dependency.

   *Recorded 2026-12-05 (#816): this clause originally offered two routes — carry the earlier UI
   work's components in after review, or generate fresh from shadcn/ui. **The second is what
   happened.** Measured at `oaf-ui` `d86630c`: `src/ds/components/` holds 12 components, added across
   16 commits between 2026-10-31 and 2026-11-29, each on its own feature ticket, with no carried-in
   code and no attribution header in any file.*
2. **Design tokens are CSS variables** (colour, radius, spacing, type scale, shadow, motion durations
   and easing) defined once, mapped into Tailwind's theme, with a light and a dark set. Components use
   tokens, never raw colours. This is the "components, colours, type and motion rules" of 6.14.
3. **Themes:** light, dark and "follow the system", switched by a class on the root element; the
   choice is stored per user. Status colours used by the canvas (6.8: grey, orange, green, red,
   dimmed, blue) are tokens with a value per theme, so the run view and the rest share one palette.
4. **Motion:** CSS transitions and `tw-animate-css` (MIT) for component enter/exit; for the builder's
   animated split view and canvas lighting, CSS keyframes first and the **Motion** library (formerly
   Framer Motion; MIT core) only where layout animation is needed. Motion's paid add-on tier is not
   used. All motion honours `prefers-reduced-motion`.
5. **Translation:** `i18next` + `react-i18next`, as in the earlier UI work; English and Spanish catalogues; a
   lint rule rejects literal user-facing strings in JSX (8.2: strings shown to users go through
   translation). Error messages use the API's translation keys (8.2).
6. **Icons:** `lucide-react` (ISC).

   *Amended 2026-12-22 (#193): one exception. The input, process and output header on workflow
   cards (M08's amendment of 2026-12-22, OpenAgenticFramework#193) draws its symbols from its own
   small SVG sprite, written in `oaf-ui`, with no new dependency. `lucide-react` stays the icon set
   everywhere else, and a new screen uses it unless an amendment here says otherwise.*
7. **Accessibility checks, per phase as 6.14 requires:** every design-system component has a test
   that runs `axe-core` (MPL-2.0, used as a test dependency, not shipped) and a keyboard walk;
   end-to-end tests run axe on each screen. **The token script** checks, in both themes: every
   text/background token pair against WCAG 2.2 AA text contrast (1.4.3); and every **non-text** pair
   against **3:1** (1.4.11) — UI component borders, the **canvas node-state borders** (all six states,
   including skipped/dimmed), **edge colours used for states**, and **focus rings**, each against the
   surfaces it is drawn on (page and canvas background). **The keyboard checks** include, besides each
   component's walk, an end-to-end test that **builds a small workflow by keyboard alone through the
   canvas outline view** — add a node, connect an output to an input, disconnect, remove a node — and
   fails if any step needs a pointer (ADR 0008, point 5). Automated checks catch only part of WCAG, so each
   phase also includes a **manual screen-reader pass** (NVDA on Windows and VoiceOver on macOS) over
   that phase's new screens and components, recorded in the phase review.
8. **Not applicable — nothing was carried in.** This point required that earlier UI work copied
   into the repository be reviewed before it is made public (section 10, "Repository visibility").
   **No such code exists.** Measured at `oaf-ui` `d86630c`, every component in `src/ds/components/`
   was written in that repository (point 1). Closed out 2026-12-05 (#816): this is **not** an
   outstanding item before going public, and is no longer listed as one.

## How the decision meets each clause

- **"Supports the design system."** The design system is our own code in `oaf-ui` (points 1–2): tokens
  as CSS variables, components that use only tokens, variants via `class-variance-authority`. Owning
  the code means no library's look is imposed and nothing upstream can change it under us.
- **"Animation."** Point 4: CSS and `tw-animate-css` for components, Motion's MIT core where layout
  animation needs it, reduced-motion respected. Radix exposes open/closed state as data attributes,
  which is what the CSS animations key on.
- **"Light/dark."** Point 3: two token sets, a root class, system preference followed by default; the
  canvas states are tokens too. ADR 0008's canvas library takes the same variables.
- **"Accessibility."** Radix primitives provide focus management, ARIA roles and keyboard behaviour
  for dialogs, menus, popovers, tabs and selects; point 7 checks components, screens, text and
  non-text contrast (including the canvas states and focus rings) and keyboard-only workflow building
  in CI, and adds a manual screen-reader pass each phase, so the claim is tested rather than inherited.

## What this does not settle

- **Radix's long-term maintenance.** If it stalls, the copy-in model lets us move a component at a
  time to another primitive set (React Aria Components or Base UI are the candidates) without
  changing screens. We have not verified current claims about Radix's pace or about shadcn/ui
  offering other primitive sets; checked again at phase 1 start.
- The visual language itself (palette, type, motion rules) — phase 1 design work.
- The edit-lock banner, empty states and other patterns — built as components in phase 1.
- Data-heavy components (tables with virtualisation, JSON viewers, code editors) — chosen when the
  first screen needs them.

## Consequences

- **`oaf-ui` (M16):** holds the tokens, components, theme switch, translation set-up and the
  accessibility checks. Every module's screens use only these components (8.1: screens belong to
  their module, all on M16's components).
- **Licences of runtime dependencies** are MIT, ISC or Apache-2.0: MIT for Radix, Tailwind,
  `tw-animate-css`, Motion core, `tailwind-merge`, `clsx` and i18next; ISC for lucide; Apache-2.0 for
  `class-variance-authority`. `axe-core` (MPL-2.0) is test-only. A CI licence check allows exactly
  MIT, ISC, BSD-2/3-Clause and Apache-2.0 for runtime dependencies.
- **ADR 0008** (canvas) must theme through the same CSS variables, and its state, edge and focus
  colours are inputs to the token script.
- Contributors who know shadcn/ui will recognise the layout; contributors who know Mantine will not.
