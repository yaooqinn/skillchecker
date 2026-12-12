# Files read in more than one role: design

Status: implemented. Step 1 of [Delivery](#delivery), exclusions in kinds, shipped in 0.7.0;
step 2, every matching kind, is in 0.11.0, with the questions this design left open settled in
[Step 2 decisions](#step-2-decisions).
Tracks issue #32. External pages were fetched, and the commands below were run with
skillchecker at `9cc5d33` (the runs in [Baselines](#baselines) at `1594c16`), on 2026-12-08.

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
- For Codex the file is a candidate `AGENTS.md`: Codex walks from the project root down to its
  working directory and takes at most one file per directory, so this one is eligible when it
  starts in `.claude/agents`. An `AGENTS.override.md` in the same directory takes its place,
  and Codex stops adding files at its combined byte limit
  ([AGENTS.md guide](https://learn.chatgpt.com/docs/agent-configuration/agents-md), "How Codex
  discovers guidance"). The Codex `AGENTS.md` rules check for both.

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
ships an `AGENTS.md` in 5 skill folders. In `skills/react-best-practices`,
[`SKILL.md`](https://github.com/vercel-labs/agent-skills/blob/5a37a6329fbad3666c3207392a6a7c0110e92efb/skills/react-best-practices/SKILL.md#L149)
points the agent at it as the complete guide, so it is a skill resource. The Agent Skills
specification counts every file beside `SKILL.md` as part of the skill, loaded when needed
([specification](https://agentskills.io/specification), "Directory structure" and "Progressive
disclosure"). It is also a candidate `AGENTS.md` for Codex, as above.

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

Before step 2, the README listed the first case under Limitations. The issue also names a
`*.agent.md` in a skill folder, which was an `agent` and not a `skill-file`.

## Design at a glance

- A file gets **every** kind whose globs match, not the first one. The order of `kinds` no
  longer means anything.
- A kind may also list globs to exclude: `{globs: [...], exclude: [...]}` in place of a list
  of globs. The default `skill-file` kind excludes `**/SKILL.md`, so it keeps its meaning: the
  other files of a skill. Only `kinds` gets exclusions ([Other glob lists](#other-glob-lists)).
- For each of its kinds, a file runs every selected host's rules and the repository rules. A
  rule that two of its kinds share runs once on the file. Its findings are not merged: one
  check that hits two lines still gives two findings.
- Findings, fingerprints and output formats do not change shape. A baseline entry keeps
  matching, because the fingerprint does not hash the kind
  ([`Finding.make`](../src/skillchecker/model.py)), with one exception
  ([Baselines](#baselines)).

## Where the kinds overlap

Under the default [`kinds.yaml`](../src/skillchecker/data/kinds.yaml), these paths match more
than one kind. "Today" is the kind that won before step 2. The last three rows were found when
step 2 was built; they were not in the first version of this table.

| Path | Matching kinds | Today | Rules that do not run today |
|---|---|---|---|
| `.claude/agents/AGENTS.md`, `.github/agents/AGENTS.md` | `agent`, `agents-md` | `agent` | `codex` `agents-md` rules |
| `skills/x/AGENTS.md` | `agents-md`, `skill-file` | `agents-md` | repository `skill-file` rules |
| `skills/x/y.agent.md` | `agent`, `skill-file` | `agent` | repository `skill-file` rules |
| `.claude/agents/x/SKILL.md`, `.github/agents/x/SKILL.md` | `skill`, `agent` | `skill` | agent rules of `claude-code`, `copilot` and `vscode` |
| `skills/x/SKILL.md` | `skill`, `skill-file` | `skill` | none: `skill-file` means the other files |
| `skills/x/y.instructions.md` outside `.github/instructions` | `skill-file`, `instructions` | `skill-file` | `vscode` instructions rules |
| `.github/agents/y.instructions.md`, `.claude/agents/y.instructions.md` | `agent`, `instructions` | `agent` | `vscode` instructions rules |
| a file a Claude Code plugin loads as a subagent, such as `p/agents/y.agent.md` | `plugin-agent` and another | the other | `claude-code` plugin subagent rules |

The `skills/x/SKILL.md` row is why the order mattered: `**/skills/*/**` also matches
`SKILL.md`, and only the order kept `SKILL.md` out of `skill-file`. Any design that drops the
order must say this
exclusion some other way.

The `security` pack names all four kinds, so it already reads each of these files once. No
shipped host profile has rules for `skill-file`.

## Other glob lists

The `roots` and `plugin-roots` of an `in-root` check and a profile's `skip-in-plugin` do not
change and get no exclusions; #32 does not need them. `plugin-roots` and `skip-in-plugin` match
from the directory that holds the plugin manifest, `.claude-plugin/plugin.json`, not from the
lint root: Claude Code's `plugin-roots: ["skills/*/SKILL.md"]` accepts
`plugins/p/skills/a/SKILL.md` when `plugins/p` holds the manifest
([plugin components](https://code.claude.com/docs/en/plugins/components#skills)). That stays so.

Exclusions get their own field, not a `!` prefix on a glob, because a glob that starts with `!`
already has a meaning: `kinds: {docs: ["!guide.md"]}` gives the file `!guide.md` the `docs`
kind today.

## Baselines

`repo.frontmatter-unchecked` names, in its detail, the owners whose checks could not run, and
the fingerprint hashed the detail. So the fingerprint changed when the owners changed: for
`.claude/agents/x/SKILL.md` with `description: [unclosed`, `--hosts codex` gave
`79521dc7b446046e` and `--hosts codex,claude-code` gave `3c22b2909e812556`, for the same
parse error. A file that gains a kind can gain owners the same way, so a baseline entry of
this rule on it would stop matching once. This design first kept hashing the owners, since
dropping them changes every existing entry of this rule, not only those on files that gain a
kind.

That choice is reversed for 0.10.0 (#260): the fingerprint hashes the fixed text `frontmatter
not checked`, and the message still names the owners. For this rule the owner list is
incidental: the finding is that the file's frontmatter does not parse, whoever lost their
checks, and the list depends on things outside the file: the order of `--hosts` (`--hosts
codex,vscode` and `--hosts vscode,codex` gave one finding two fingerprints) and the profiles'
roots, which decide which hosts load the file and which a release corrects. A location
finding's roots are hashed as a fixed text for the same reason
([fingerprints](fingerprints.md#fingerprint-v2)), and 0.10.0 already changes fingerprints once.
So when a file gains a kind and an owner, a finding of this rule that is still reported keeps
its 16 hex digits. The new owner can still remove it, with a rule of its own that reports the
error, or add a second one, when its parser fails differently, which can take its number.

## Options

### A. Every matching kind, with exclusions (recommended)

As in [Design at a glance](#design-at-a-glance).

- **Gain:** each role a path has gets its rules; the table above has no loss column left. A kind
  is defined by its own globs, not by its place in a list. No change to profiles or rule
  formats.
- **Cost:** the config contract changes. A repository `kinds` map that relies on the order to
  exclude files, such as a `docs: ["**/*.md"]` after `skill`, now also gives `SKILL.md` the
  `docs` kind and must exclude `**/SKILL.md`. This is a breaking change, listed in the
  changelog; the project is in preview. Files in two roles get the findings of both roles.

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
- **Cost:** it moves the loss to the other role, as the streamlit run shows.

### D. Keep one kind and document it

- **Gain:** none; the README already lists the first case.
- **Cost:** the losses in the table stay.

## Recommendation

Option A: it removes every loss in the table and changes only the classification and the loop
that builds a file's rule owners. No setting keeps the old first-match behaviour; no use case
needs it, since a `kinds` map gets the same files with `exclude`.

## Tests

Each test uses the default kinds unless it says otherwise, and names its hosts.

- A kind's `exclude` takes a path out of the kind, also when the lint root is inside the
  excluded folder. A glob that starts with `!` still matches a file of that name.
- `.claude/agents/AGENTS.md` with no frontmatter and over 32 KiB, with
  `--hosts claude-code,codex`: the findings on that path hold both
  `host.claude-code.agent-name-required` and `host.codex.agents-md-max-bytes`.
- `skills/x/AGENTS.md` and `skills/x/SKILL.md`, both over 1,000 lines, with one repository rule
  of `kinds: [skill-file]` and `max-lines: 1000`: it reports the `AGENTS.md` and not the
  `SKILL.md`.
- A repository rule that names both kinds of `skills/x/AGENTS.md`, with a `text-absent` check,
  on a file with two matching lines: two findings, one per line, from one run of the check.
- A baseline entry for a finding on `skills/x/AGENTS.md` still hides it after the change, and
  from 0.10.0 a `repo.frontmatter-unchecked` finding on a file that gains an owner keeps its 16
  hex digits while it is reported ([Baselines](#baselines)).

## Delivery

Each step works and is tested on its own:

1. **Exclusions in kinds.** A kind may be `{globs, exclude}`. A file has the kind when its path
   from the root or from a directory above it matches one of `globs`, and none of those paths
   matches one of `exclude`. The other glob lists do not change. Paths come from the
   checkout, so matching a glob takes time linear in the length of the path. The kind order
   is unchanged, so default runs give the same findings.
2. **Every matching kind.** `kinds_of` (before, `kind_of`) returns all matching kinds; the
   engine runs the owners of each and runs a rule that two of them share once. The default
   `skill-file` kind excludes `**/SKILL.md`. README ("Files it checks", "Limitations"), the
   `kinds.yaml` comment, the changelog entry for the breaking change, and the tests above.

## Step 2 decisions

The design above left these questions open. Each is settled by its principles: each role a
path has gets its rules, the order of `kinds` means nothing, and findings, fingerprints and
output formats keep their shape.

- **Location rules are per role.** A host's `in-root` rule for one kind decides only that
  kind's rules. A host that does not load a file in one role gets that role's location finding
  and none of that role's other rules, as before; its rules for another role in which it does
  load the file still run. `.github/agents/x/SKILL.md` with `--hosts claude-code` gets
  `host.claude-code.not-in-root` for the skill role and `host.claude-code.agent-not-in-root`
  for the agent role.
- **What runs once.** A repository rule, or a rule pack's, that names two kinds of a file runs
  once on it. A host rule belongs to one entry of its profile, and an entry checks one kind, so
  no host rule is shared; for each kind, a host gives the file its first entry that checks that
  kind, as before.
- **Schemas and `allowed-keys`.** Each role's schema validates the frontmatter with the
  `allowed-keys` of its own kind.
- **`repo.frontmatter-unchecked`.** One finding per parse error, over every role of the file,
  as over every host before. It names one host or `repo` for each owner whose checks did not
  run, as before, when a host named twice in `--hosts` is named twice; so a host that lost
  checks in two roles is named twice. With the shipped profiles that takes a host folder
  nested in another, such as `.github/agents/.github/skills/a/SKILL.md` with `vscode`
  (`claude-code` reports a parse error in its agent role itself). Its fingerprint hashes the
  fixed text, so a file that gains a role keeps the finding's 16 hex digits
  ([Baselines](#baselines)).
- **Fingerprints and `-N`.** The fingerprint hashes no kind, so a finding that 0.10.1 reports
  keeps it. The owners of a file's kinds run in the order of `kinds`, so those of the kind
  that won before run first, and the repository rules last, as before. The new findings come
  from rules the file did not run before, and a shared rule runs once, so no new finding shares
  16 hex digits with an old one and no old finding is renumbered. Two rules with one id would
  break this, so they must check the same kinds: in a host profile, and among a config's rules
  and rule packs, two that do not are a config error. The check does not ask whether the kinds
  can overlap: a host profile meets every repository's `kinds` map, and an id is cheap to
  change. Two exceptions remain, both of
  `repo.frontmatter-unchecked`: the one in [Baselines](#baselines), a second finding from a new
  role's parser that fails differently, which can take the first one's number; and a new role
  with a rule of its own for the parse error, such as the plugin subagent rules of
  `claude-code`, whose finding replaces this one.
- **The summary.** A file counts under each kind it was checked as, and once in `N files
  checked`. The `json` and `sarif` counts by kind keep their shape and get no total, so they can
  add up to more than the files checked.
- **Instructions files in a skill folder.** `kinds.yaml` kept a `*.instructions.md` in a skill
  folder out of `instructions` by listing `skill-file` first: VS Code does not load it as
  instructions. An `exclude` cannot say that: `**/skills/*/**` would also take out a
  `skills/<name>/` folder under `.github/instructions`, which VS Code loads, and which a test
  pins. Dropping a role VS Code reads is a loss this design removes; an extra role gives only a
  location warning. So `instructions` keeps its globs, and such a file is a `skill-file` and an
  `instructions` file: the `vscode` host warns that it is not where VS Code loads instructions,
  as for one in any other folder. A `*.instructions.md` among agents gets the same warning. The
  [Recommendation](#recommendation)'s "a `kinds` map gets the same files with `exclude`" does
  not hold for this one case.
- **Plugin subagents.** `plugin-agent` was last so that another kind kept a file it claimed.
  Now a file a plugin loads as a subagent gets the plugin subagent rules whatever its other
  kinds. The `claude-code` agent entry's `skip-in-plugin: [agents/**]` keeps it from checking a
  file in a plugin's `agents/` folder twice, in two formats. A plugin's manifest is read once
  per run for its skills and its subagents.

## Out of scope

- Roles a host gives a file by its content or by a setting, such as Codex's
  `project_doc_fallback_filenames`.
- Kinds that hosts read but skillchecker does not model yet, such as `CLAUDE.md`.
- Showing a finding's kind in the output.
