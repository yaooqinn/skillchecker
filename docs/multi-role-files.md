# Files read in more than one role: design

Status: design only; nothing here is implemented yet. Tracks issue #32. External pages were
fetched, and the commands below were run with skillchecker at `9cc5d33`, on 2026-12-08.

## Problem

Each file gets one kind: the first kind in the `kinds` map whose glob matches its path
([`kind_of`](../src/skillchecker/engine.py)). Rules are attached to kinds, so a file runs the
rules of that one kind and no others. Some files are read by two hosts, or by one host and a
skill, in two roles. Whichever kind wins, the rules of the other role do not run on the file.

Two public repositories show it.

**An `AGENTS.md` among subagents.** streamlit/streamlit at
[`ebfd024`](https://github.com/streamlit/streamlit/blob/ebfd024b5eadd0a0d9115affff9a248e623380ca/.claude/agents/AGENTS.md)
keeps `.claude/agents/AGENTS.md` (3,554 bytes, no frontmatter) next to its subagents. It
describes the subagent file format for agents that edit that folder.

- Claude Code scans `.claude/agents/` recursively and treats a Markdown file there without a
  `name` as documentation kept beside the agents
  ([subagents](https://code.claude.com/docs/en/sub-agents), "Choose the subagent scope" and
  "Subagent files Claude Code skips").
- Codex reads the `AGENTS.md` of each directory from the project root down to its working
  directory, so it reads this file when it starts in `.claude/agents`
  ([AGENTS.md guide](https://learn.chatgpt.com/docs/agent-configuration/agents-md), "How Codex
  discovers guidance").

With the default kinds the file is an `agent`, so the Codex `AGENTS.md` rules never run on it.
Put `agents-md` first and the Claude Code rules stop instead. A copy of the file in a new Git
folder, `variant`, padded to 40,554 bytes, shows both losses (`agents-md-first.yaml` is the
default `kinds` map with `agents-md` moved before `agent`):

```text
$ skillchecker lint variant --hosts claude-code,codex
variant/.claude/agents/AGENTS.md:1: warning host.claude-code.agent-name-required [claude-code] ...
$ skillchecker lint variant --hosts claude-code,codex --config agents-md-first.yaml
variant/.claude/agents/AGENTS.md: warning host.codex.agents-md-max-bytes [codex] ...: 40,554 bytes, limit 32,768
```

**An `AGENTS.md` inside a skill.** vercel-labs/agent-skills at
[`5a37a63`](https://github.com/vercel-labs/agent-skills/tree/5a37a6329fbad3666c3207392a6a7c0110e92efb/skills)
ships an `AGENTS.md` in 5 skill folders. In `skills/react-best-practices`, `SKILL.md` line 149
points the agent at it as the complete guide, so it is a skill resource. The Agent Skills
specification counts every file beside `SKILL.md` as part of the skill, loaded when needed
([specification](https://agentskills.io/specification), "Directory structure" and "Progressive
disclosure"). Codex also reads it as an `AGENTS.md` when it starts in that folder.

With the default kinds the file is `agents-md`, not `skill-file`, so a repository rule for
skill files skips it. `rule.yaml` holds one repository rule, `repo.skill-file-max-lines`, with
`kinds: [skill-file]` and `check: {type: max-lines, max: 1000}`. It finds one file and misses
three:

```text
$ skillchecker lint vercel --hosts codex --config rule.yaml | grep skill-file-max-lines
vercel/skills/vercel-optimize/lib/verify-claim.mjs:1001: warning repo.skill-file-max-lines [repo] skill file over 1000 lines: 1296 lines, limit 1000
```

The three missed files are the `AGENTS.md` of `react-best-practices` (3,810 lines),
`react-native-skills` (2,897) and `react-view-transitions` (1,380), counted with `wc -l`.

The README lists the first case under Limitations. The issue also names a `*.agent.md` in a
skill folder, which is an `agent` and not a `skill-file` today.

## Design at a glance

- A file gets **every** kind whose globs match, not the first one. The order of `kinds` no
  longer means anything.
- A glob that starts with `!` excludes paths from its list. The default `skill-file` kind adds
  `!**/SKILL.md`, so it keeps its meaning: the other files of a skill.
- For each of its kinds, a file runs every selected host's rules and the repository rules. A
  rule that two of its kinds share runs once, and identical findings are reported once.
- Findings, fingerprints and output formats do not change shape. A baseline entry keeps
  matching, because the fingerprint does not hash the kind
  ([`Finding.make`](../src/skillchecker/model.py)).

## Where the kinds overlap

Under the default [`kinds.yaml`](../src/skillchecker/data/kinds.yaml), these paths match more
than one kind. "Today" is the kind that wins now.

| Path | Matching kinds | Today | Rules that do not run today |
|---|---|---|---|
| `.claude/agents/AGENTS.md`, `.github/agents/AGENTS.md` | `agent`, `agents-md` | `agent` | `codex` `agents-md` rules |
| `skills/x/AGENTS.md` | `agents-md`, `skill-file` | `agents-md` | repository `skill-file` rules |
| `skills/x/y.agent.md` | `agent`, `skill-file` | `agent` | repository `skill-file` rules |
| `.claude/agents/x/SKILL.md` | `skill`, `agent` | `skill` | agent rules of `claude-code`, `copilot` and `vscode` |
| `skills/x/SKILL.md` | `skill`, `skill-file` | `skill` | none: `skill-file` means the other files |

The last row is why the order matters today: `**/skills/*/**` also matches `SKILL.md`, and only
the order keeps `SKILL.md` out of `skill-file`. Any design that drops the order must say this
exclusion some other way.

The `security` pack names all four kinds, so it already reads each of these files once. No
shipped host profile has rules for `skill-file`.

## Options

### A. Every matching kind, with `!` exclusions (recommended)

As in [Design at a glance](#design-at-a-glance).

- **Gain:** each role a path has gets its rules; the table above has no loss column left. A kind
  is defined by its own globs, not by its place in a list. No change to profiles or rule
  formats.
- **Cost:** the config contract changes. A repository `kinds` map that relies on the order to
  exclude files, such as a `docs: ["**/*.md"]` after `skill`, now also gives `SKILL.md` the
  `docs` kind. It must add `!**/SKILL.md`. This is a breaking change, listed in the changelog;
  the project is in preview. Files in two roles get the findings of both roles.

### B. Each host profile names the paths it reads

Drop the shared map for host rules: each profile kind lists its own globs, such as
`**/AGENTS.md` for Codex and `**/.claude/agents/**/*.md` for Claude Code.

- **Gain:** a host checks exactly the files it reads, in the role it reads them.
- **Cost:** repository rules and the `security` pack still need a shared kind map, so there are
  two ways to classify a file. Every profile changes. A repository `kinds` map no longer
  steers host rules. The location warnings, such as a skill outside every root, need the broad
  globs back, so the shared map returns in another form.

### C. Change the default order

Move `agents-md` before `agent`, or `skill-file` before `agents-md`.

- **Gain:** no code change.
- **Cost:** it moves the loss to the other role, as the streamlit run shows. It fixes nothing.

### D. Keep one kind and document it

- **Gain:** none; the README already lists the first case.
- **Cost:** the losses in the table stay.

## Recommendation

Option A. It is the smallest change that removes every loss in the table. It touches the
classification and the loop that builds a file's rule owners, and leaves the profile, rule
and output formats alone. Option B fixes the host side only, at the cost of two
classifications. Options C and D leave the problem in place.

No setting keeps the old first-match behaviour. No use case needs it yet: a `kinds` map gets the
same files with `!` globs.

## Tests

- A `!` glob excludes a path from a kind, and a list of only `!` globs is a config error.
- With the default kinds, `.claude/agents/AGENTS.md` gets the Claude Code agent rules and the
  Codex `AGENTS.md` rules in one run.
- `skills/x/AGENTS.md` gets a repository `skill-file` rule; `skills/x/SKILL.md` does not.
- A `security` pack rule on a file with two kinds gives one finding, not two.
- A baseline entry for a finding on such a file still hides it after the change.
- The sample tree in `tests/fixtures/repo` gains an `AGENTS.md` under `.claude/agents` and one
  in a skill folder, and `repo.expected.json` lists their findings.

## Delivery

Each step works and is tested on its own:

1. **Exclusion globs.** A glob that starts with `!` removes the paths it matches from its
   list, in every glob list (`kinds`, and the `roots`, `plugin-roots` and `skip-in-plugin`
   lists of rules and profiles). Positive globs are tried on the path from the root and from
   each directory above it; a `!` glob that matches any of those paths excludes the file. A
   list with no positive glob is a config error. The kind order is unchanged, so default runs
   give the same findings.
2. **Every matching kind.** `kind_of` returns all matching kinds; the engine runs the owners of
   each, runs a shared rule once and reports an identical finding once. The default
   `skill-file` kind gets `!**/SKILL.md`. README ("Files it checks", "Limitations"), the
   `kinds.yaml` comment, the changelog entry for the breaking change, and the sample tree.

## Out of scope

- Roles a host gives a file by its content or by a setting, such as Codex's
  `project_doc_fallback_filenames`.
- Kinds that hosts read but skillchecker does not model yet, such as `CLAUDE.md` and
  `*.instructions.md`.
- Showing a finding's kind in the output.
