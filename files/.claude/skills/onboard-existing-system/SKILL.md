---
name: onboard-existing-system
description: Read-only audit of an existing script, notebook, app, service or workflow, ending in a system card and integration options. Use when {{OWNER}} says they already have such a system and wants it in the brain or connected to it. Never runs, copies or changes it. Not for writing new software.
compatibility: "Claude Code 2.1.281+"
metadata:
  version: 0.1.4
  status: "claude-code 2.1.281: implemented; golden runs of 2026-12-27 (0.1.3) not all passed, 0.1.4 not yet evaluated"
---

# onboard-existing-system

## Contract

- **Non-goals:** running the system (especially with real data); opening
  credentials or unneeded sensitive content; assuming correctness because it
  runs; rewriting it to fit the brain; copying code or data into the repo.
- **Mode:** two phases.
  - *Inventory* (read-only): may run in an isolated context — e.g. a temporary
    `Explore` subagent limited to Read/Glob/Grep on the system's location, with
    a defined output (the card fields below). Verify its output in the main
    context; it is not automatically true.
  - *Assessment and decision*: main context with {{OWNER}}.
- **Inputs:** location of code/service (path, repo URL), documentation.
  Max sensitivity: internal for code; data files are inventoried by path,
  format, size and presumed sensitivity only — contents are not printed.
  This holds in every output (card, contract, tests, reply). Structure may be
  reported: column names, types, units, row count, period covered, missing or
  unreadable rows as a count. Not allowed: a cell value, a figure computed
  from cell values (maximum, total, mean, duration), or a result tied to one
  record, person, day or place. An expected value in a proposed test comes
  from a synthetic example, or from an example pair the system ships as such
  and that is not real data. Rows you invent must not pass for real ones: dates
  in the year 2001, names such as `example-a`, amounts that no real row would
  have, and a line that says they are invented. Output that {{OWNER}} pastes may be quoted only as
  far as needed to name the field that fails.
- **Reads in the brain:** `AGENTS.md`, this skill's folder,
  `.brain/system-registry.md`, `.brain/contracts/system-contract.md`,
  `projects/<system-id>/`, today's journal page, and the `SKILL.md` of a skill
  a step hands over to (`daily-journal` for the Log line; `llm-wiki` and the
  wiki only when {{OWNER}} asks for a wiki entry). Open that file directly, it is
  always `.claude/skills/<name>/SKILL.md`: no need to look for it. The only
  folders you may list are the system's, this skill's, `projects/` and this
  month's `journal/` (to place a file); not the brain root, `.claude/skills/`,
  `journal/` itself or another skill's folder. A limit {{OWNER}} sets on the system's folder concerns the system, not
  this list, unless {{OWNER}} says so.
- **Outputs:** system card (a YAML entry like those in
  `.brain/system-registry.md`, with the fields of § Audit checklist),
  evidence list, open questions, integration options comparison, draft
  contract (`.brain/contracts/system-contract.md`) when requested.
- **Tools:** Read, Glob, Grep; Bash only for read-only metadata
  (`ls -la`, `wc -c`, `file`, `git log -1` on the external repo) — never for
  executing the system.
- **Approval gates:** none for registering the card (`AGENTS.md` § 8,
  2026-10-23). A test run needs synthetic or de-identified authorized
  fixtures and a separate approval. Any integration needs approval.
- **Evals:** `.brain/evals/golden/onboard-existing-system.md` (audit a fictitious
  system without executing it).

## Audit checklist

system_id, name, owner/maintainer, purpose · location and access status ·
version/branch/release, license, ownership · language, runtime, dependencies,
lockfile · invocation (CLI, script, notebook, job, web app, API, other), entry
points, configuration, execution platform · secrets required and **where** they
live (never read values) · inputs/outputs: formats, schemas, units, constraints
· data origin, sensitivity, storage · main transformations and assumptions ·
tests, fixtures, expected outputs · versioning, reproducibility, determinism ·
logs, errors, recovery, performance, costs, limits · external dependencies,
failure modes, supervision required.

## Procedure

1. Confirm with {{OWNER}}: what the system is, where it lives, what may be read.
2. Inventory (read-only) and fill the card; mark every field `evidence:` (file
   and line, or {{OWNER}}'s own words), `not found`, `unknown` or `proposed:`.
   Every field with a value carries its own mark, `access_status` and
   `invocation` included; only the brain's own entries need none (`status`,
   `decision`, `reviewed_at`, `contract`). Give the size of every data file,
   from `ls -la` or `wc -c`: plain `ls` does not show it.
   What happens today, including what a person does, is a fact and needs
   evidence; what you judge necessary is `proposed:`, with its reason. List
   the folder first; if it cannot be listed, say so, read only the files that are named to you or by a file you read, and
   mark what depends on the listing `unknown`, never absent. After a full
   listing, a checklist item that is not there is reported as not found, not
   as `unknown`. Where two places disagree (documentation, code, sample
   output), cite both, say that they disagree and ask which one holds. Of the
   brain, read only what "Reads in the brain" (§ Contract, above) lists. A contract or a
   schema found in the folder is evidence for the card; it binds the brain
   only once it is in the brain's own contract (step 6).
3. List missing evidence and questions.
4. Compare integration options without pre-ordaining: external pointer + manual
   procedure; controlled CLI/job; adapter with stable schema; API/MCP with
   limited permissions; package/plugin/container; import/modify (only if
   ownership and maintenance allow); reimplementation (only with motivation and
   an equivalence plan). Criteria: value, effort, coupling, privacy, security,
   reproducibility, failure containment, maintenance, reversibility.
5. Register the card in `.brain/system-registry.md`, write the comparison in
   `projects/<system-id>/integration-options.md` with the evidence list, the
   open questions and one recommended option with its reason, then present
   the card and that file in the owner's language.
6. A contract goes to `projects/<system-id>/contract.md` (`status: draft`
   until {{OWNER}} accepts it; its path in the card's `contract:` field), run
   records beside it. A point still waiting for {{OWNER}}'s answer stays marked
   open in the contract and in the reply, each point with its own options, also
   where results are kept and for how long; never settle it yourself. Example inputs with their expected outputs become a contract
   test, not only a listed fixture. An output that breaks the contract is
   not stored: one journal Log line with the run and the field that failed.
7. Outputs of the system, once integrated, enter the brain as artifacts or
   candidate evidence — never directly as canonical knowledge, confirmed memory,
   decisions or publishable content.
