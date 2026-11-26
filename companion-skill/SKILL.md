---
name: hermes-membrane
description: Share durable, non-sensitive notes with local Hermes agents through a synced folder, and read what they learned. Use after a meaningful decision, system change or research finding, or when catching up on local agent activity.
---

# Hermes Membrane (companion skill for cloud assistants)

A synced folder connects you to the user's local Hermes agents. You write
short notes into it; a local bridge screens them and shares them with every
local agent. The agents' recent memories come back to you as a read-only
digest.

Default folder: `~/Shared-Memory` (the user may have chosen another path;
use theirs).

## Write a note

When something durable happens, such as a decision, a system or configuration change,
a finished piece of research or a new preference that is safe to share, write
**one** Markdown file to `~/Shared-Memory/inbox/`:

- File name: `YYYY-MM-DD-short-topic.md` (lowercase, no spaces).
- Keep it short: a few sentences of plain facts. Say what changed, when, and
  why. No chatter.
- Optional frontmatter:

```markdown
---
author: <your assistant name>
as_of: <ISO 8601 timestamp with offset>
sensitivity: P0        # P0 = shareable, P1 = internal but fine to share locally
---

<the facts>
```

## Never write

The bridge rejects these (fail closed), but do not try:

- Passwords, API keys, tokens, private keys, connection strings.
- Health, medical, fitness-body, financial or account details.
- Email addresses, phone numbers, street addresses, birth dates.
- Job-search activity.
- Unpublished drafts, embargoed or confidential material.
- Anything the user asked you to keep private.

## Read the digest

To catch up on what the local agents know, read
`~/Shared-Memory/hermes-digest/latest.md`. It is generated automatically, may
be a few minutes old (check its `generated:` line), and is read-only.

## Never echo

Never copy `latest.md`, or any line from it, into `inbox/`. The bridge
rejects echoes, and they would only loop the same facts around.

## If a note was rejected

Rejected notes are moved to `~/Shared-Memory/rejected/` with a
`<name>.reason.txt` file naming the rule that blocked it. Rewrite the note
without the sensitive part and write a new file. Do not edit files in
`rejected/` or `processed/`.
