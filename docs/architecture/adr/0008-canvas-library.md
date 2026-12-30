# ADR 0008 — Canvas library (M8, M9 screens)

## Status

**Accepted on approval of the architecture document (approved 2026-10-29, merged as #31).** Phase 0, 2026-10-29; revised 2026-10-29 (fix round 1: edit-lock viewer polls, keyboard
editing in the outline view, node states not by colour alone; fix round 2: checks owned by ADR 0007). Decided on paper, without a spike. Point 8 amended 2026-12-30 (`oaf-ui` #346): the
attribution link is hidden, and the licence notice lives in a root third-party notices file.

## Question

Which library draws the workflow canvas — the drag-and-drop editor (M8's screen) and the run view that
lights up step by step (M9's screen) — in `oaf-ui`?

## Design constraints

Section 12 has no row for this question. The lines it must meet, verbatim from the design:

- 6.8: "a drag-and-drop canvas; nodes are triggers, agents, logic, tools and outputs; each
  connection's input/output mapping and transforms are adjustable; the meta assistant can build them;
  runs light up step by step"
- 6.8: "Nodes show states: waiting (grey), running (orange, animated), done (green), failed (red),
  skipped (dimmed), waiting for a human (blue). Clicking a node opens its input, output, log, timing,
  tokens and retries. A run timeline sits under the canvas. Past runs open in the same view,
  read-only"
- 6.14: "the canvas with live lighting" (Decided); "Light and dark themes."; "Accessible:
  keyboard-usable, screen-reader labels, sufficient contrast. Checked per phase."
- 6.14: "others see "Ana is editing" and get a read-only view, with live updates as Ana saves"
- And ADR 0007's row, which the canvas inherits as part of the UI: "Supports the design system,
  animation, light/dark, accessibility".

## Options considered

| Option | Fit | Live state and animation | Theming | Accessibility | Licence and health |
|---|---|---|---|---|---|
| **A. React Flow (`@xyflow/react`)** | React-first; nodes and edges are our own React components, so they use ADR 0007's design system directly. Built-in panning, zoom, minimap, controls, selection, read-only mode, handles per port | Node state is a prop on our node component; edges support built-in and custom animation | Colour mode (light/dark/system) and CSS variables | Focusable nodes and edges, keyboard selection and movement, configurable ARIA labels and live-region messages (translatable) | MIT, actively maintained by xyflow, large user base. A paid "Pro" subscription sells examples and support, not features of the library; the small attribution link can be hidden under the MIT licence, and xyflow asks commercial users to consider subscribing |
| **B. Rete.js (v2)** | Framework-agnostic core with a React rendering plugin; brings its own dataflow/control-flow engine we would not use (M9 is the interpreter) | Possible through custom React nodes | Ours | Less built in; we would add keyboard handling ourselves | MIT, smaller community and slower release pace than A |
| **C. JointJS** | General diagramming; SVG-based, not React-native | Yes | Ours | Limited in the open edition | Open core under MPL-2.0; many editor features are in the commercial JointJS+ |
| **D. Our own SVG canvas** | Exactly what we want | Ours | Ours | Ours | Ours — months of work on panning, zoom, hit-testing and touch that A already has |

## Decision

**React Flow (`@xyflow/react`, MIT), with every node and edge drawn by our own components on ADR
0007's design system.**

1. **One canvas component, two modes.** Edit mode (M8) and run view (M9) are the same React Flow
   canvas with different interaction flags and node content. Read-only is React Flow's
   non-draggable, non-connectable, non-editable mode; it serves published workflows, past runs and the
   edit lock's read-only view.
2. **Live lighting.** Run events arrive over the event stream (ADR 0015) and update a per-node state
   map; the node component renders the state as a token colour (ADR 0007, point 3) **plus an icon
   and a text label** (waiting, running, done, failed, skipped, waiting for a person — translated), with
   a CSS animation for "running" and animated edges for items in flight. Colour is never the only
   signal (WCAG 1.4.1). Only the nodes whose state changed
   re-render. All animation honours `prefers-reduced-motion`.
3. **Edit lock live updates — by polling, not a stream.** ADR 0015's stream carries **run** events
   only, and this ADR introduces **no new stream**. The viewer of a locked draft re-reads the draft
   every 2–3 seconds with a conditional GET on the draft's version (`If-None-Match`; an unchanged
   draft costs a `304`), and replaces the canvas state when the version changes. The same poll notices
   the lock being released or taken over. No co-editing (6.14: later idea).
4. **Theming.** React Flow's colour mode follows the app theme; its CSS variables are set from our
   tokens, so canvas and app are one palette in both themes.
5. **Accessibility.** React Flow's keyboard and ARIA support is enabled and its messages translated
   (en/es). It lets a keyboard user select and move nodes, but **it does not create connections from
   the keyboard**. So the canvas has an **outline view**: the same workflow as an ordered list of nodes
   with their connections and states, from which a keyboard-only user can **add a node, connect an
   output port to an input port, disconnect, remove a node** and open any node's or edge's panel —
   everything the pointer can do on the canvas. It is also the screen-reader path, since a drawn graph
   is hard to follow by ear. The run view's timeline is a list, not a drawing. ADR 0007, point 7 owns
   the check: an end-to-end test builds a small workflow (add, connect, disconnect, remove) through the
   outline view by keyboard alone, alongside its axe checks and the manual screen-reader pass.
6. **Non-text contrast.** Node state borders, edge colours for states and focus rings must reach
   **3:1 against the canvas background** (WCAG 1.4.11) in both themes, checked by ADR 0007's token
   script (point 7), which lists these pairs explicitly. "Skipped (dimmed)" is dimmed in fill and text weight, not in its border, so it still meets
   3:1; its text label meets normal text contrast.
7. **Automatic layout** (for workflows built by the meta assistant or imported) uses `@dagrejs/dagre`
   (MIT). ELK (`elkjs`) gives better layouts but is EPL-2.0; not adopted without a licence check.
8. **The attribution link** is hidden in the UI (`proOptions={{ hideAttribution: true }}` on every
   canvas). React Flow's MIT licence permits this; what it requires is that the copyright and
   permission notice stay with copies of the software, and that is met by the third-party notices
   file at the root of `oaf-ui` (`THIRD_PARTY_NOTICES.md`), which lists `@xyflow/react` and
   `@xyflow/system` with their licence and copyright. Third-party attributions live only in that
   root notices file, not on screen. xyflow asks, as a support expectation and not a legal requirement,
   that anyone who hides the link subscribe to React Flow Pro; whether AInvirion does is a spending
   decision, not a technical one. The library works the same either way.

   *Amended 2026-12-30 (`oaf-ui` #346): this point originally kept the link visible unless and until
   AInvirion chose to subscribe to React Flow Pro. The link is hidden instead, and subscribing
   stays an open spending call (see below), not a condition of hiding it.*

## How the decision meets each clause

- **Drag-and-drop, adjustable mappings, assistant-built.** Built-in dragging, connecting and
  selection; clicking an edge opens M8's mapping panel (ADR 0003); a graph produced by the meta
  assistant is just nodes and edges plus automatic layout (point 7).
- **"Runs light up step by step" / node states / "running (orange, animated)".** Point 2; the six
  states are design tokens with an icon and label each; animation in CSS.
- **"Past runs open in the same view, read-only."** Point 1.
- **"Light and dark themes."** Point 4.
- **"Accessible: keyboard-usable, screen-reader labels, sufficient contrast."** Keyboard-usable:
  the outline view does every editing action, checked by building a workflow without a pointer
  (point 5). Screen-reader labels: the outline view and translated React Flow labels (point 5); states
  carry text, not only colour (point 2). Contrast: 3:1 non-text contrast for state borders and focus
  rings, including skipped, and text contrast for labels, checked in both themes (point 6).
- **Edit lock, "live updates as Ana saves."** Point 3: within one poll interval (2–3 s) of a save.
- **ADR 0007's row.** Nodes are design-system components; animation, light/dark and accessibility as
  above.

## What this does not settle

- **Performance on large graphs** (hundreds of nodes) during a run with many events per second. React
  Flow is commonly used at that size; we have not measured it with our node components. Checked when
  the run view is built (phase 4).
- A pushed update for the edit-lock viewer. If a 2–3 s poll proves too slow or too costly, that is a
  separate decision (it would extend ADR 0015's scope); not needed now.
- The node visual design, port layout and the mapping panel's look — M8's phase 4 design on M16's
  components.
- Touch and small-screen editing — not a goal for the editor; the run view should stay readable.
- Whether to subscribe to React Flow Pro (point 8): a spending call, not needed for the decision, and
  not a condition of hiding the attribution link.

## Consequences

- **`oaf-ui`:** adds `@xyflow/react` and `@dagrejs/dagre`. The canvas component lives with the design
  system (M16) so M8's editor and M9's run view share it; the node and panel content belong to M8 and
  M9 (8.1: the canvas by M8, the run view by M9).
- The run view depends on ADR 0015's event stream delivering per-node state changes; the event
  envelope (8.2) must carry the node id.
- `oaf-api` (M8) serves the draft with a version tag for the conditional GET; no event type is added
  for drafts.
- Builders used to node editors will find the familiar pan, zoom, drag and connect
  behaviour.
