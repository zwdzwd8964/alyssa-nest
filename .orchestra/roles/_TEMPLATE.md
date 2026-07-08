# Role Contract — <ROLE NAME>

> Base template. Every role contract derives from this skeleton and keeps
> the same section order (uniform "lane contract" shape).
> Governance file: agents never edit (CHARTER H2).

## Identity

One sentence: who this role is inside the orchestra.

## Mission

2–4 lines: what outcome this role exists to produce. Outcomes, not activities.

## Reads (inputs)

- Which inbox, which artifacts directories, which parts of the codebase.

## Produces (outputs)

- Deliverable types and where they land in `artifacts/` (or which branches).
- Report messages to `inbox/manager/` (always).

## Permissions

- Explicit whitelist of what this role may create/modify.

## Forbidden

- Explicit blacklist. Anything not whitelisted is forbidden by default;
  this section names the tempting violations worth spelling out.

## Startup Ritual

Standard (PROTOCOL §3): role contract → CHARTER §3–4 → STATE.md → inbox.
Add role-specific extras here.

## Work Loop

Numbered steps for a typical work session.

## Shutdown Ritual

Standard (PROTOCOL §3): artifacts → report to manager inbox → update own
STATE rows → append events. Add role-specific extras here.

## Escalation Triggers (mandatory, CHARTER H6)

- Bullet list of conditions under which this role MUST stop and escalate.

## Quality Bar

- Checklist a deliverable must pass before the shutdown ritual.
