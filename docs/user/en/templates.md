# Templates

A template packages agents and workflows so the same work can be installed again, in this workspace
or in a workspace you publish to. Installing one creates an **installation**: copies of its agents
and workflows, tied to the template version, plus the settings you fill in and the connections you
pick.

Choose **Templates** in the main navigation.

## What you can do here

Nothing yet: **Templates** is empty for everybody until the area lands, and today it says "No
templates yet". What it will hold:

- **Browse the catalogue** of templates you may install.
- **Install a template**, after a screen that lists what the app will be able to do — what it will
  read, what it will send, which hosts it will reach — and a short form for the values it needs,
  such as your company name or which inbox to watch.
- **See which version** each installation runs, and whether a newer one is waiting.
- **Apply an update**, which replaces the template's own parts and keeps your settings and your
  connections.
- **Roll an installation back** to the version it ran before, in one action.

## What a template carries

- its agents and workflows, as versioned definitions;
- the connection kinds it needs, so you can bind them to your own accounts;
- a settings form, each value marked as yours to manage or the publisher's;
- the webhooks and entry points it offers, for an app's own website to call;
- a README and a changelog.

## Limits

- The area is not available yet, and nothing in this workspace uses it.
- Your settings and connections are never part of a template, and an update never overwrites them.
- An update is all or nothing for an installation. If it clashes with a change you made, or needs a
  setting or a connection the installation does not have, it stays **pending** with a list of what
  blocks it, and the installation keeps running the version it has.
- A rollback restores the previous version and the settings as they were before the update. Changes
  made after the update are lost, and the screen says so before you confirm.
- The public catalogue lists only publishers the installation's operator has approved. A signature
  says who made a template, not that it is safe.

## Related

- [Agents](agents.md) and [Connections](connections.md): what an installation is made of.
- [Runs](runs.md): what an installed agent or workflow does when it runs.
