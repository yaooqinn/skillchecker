# skillchecker

A linter for agent skill files (`SKILL.md`) and agent context files. It checks each file
against the open [Agent Skills specification](https://agentskills.io/specification) and against
the rules of the hosts you target, such as Claude Code, GitHub Copilot and Codex. You can add
rules for your own repository.

All rules are data. Every rule has an id, a severity, a message and a `source` that links to
the document or code line it comes from. `lint` does not read your home directory or any
environment variable, so the same tree gives the same findings on every machine. (File kinds
and location rules also look at the names of the directories above the lint root, up to the
nearest one that holds `.git`, and whether one holds a `SKILL.md`, but read no file there.)

It runs on your machine, as a GitHub Action, and in Azure Pipelines.

Status: preview. Install with `pip install skillchecker` or use the GitHub Action.

## Install

```bash
pip install git+https://github.com/yaooqinn/skillchecker
```

It needs Python 3.10 or later on Linux, macOS or Windows. It depends on PyYAML and jsonschema.

## Command line

```bash
skillchecker lint . --hosts spec,claude-code
skillchecker lint plugins/a plugins/b --format json
```

Each `PATH` is a root. Files are found under it, and its own `.skillchecker.yaml` applies.
Finding paths start with the `PATH` you gave, so they point at the right file in CI. Roots
must not overlap: the same directory twice, or one root inside another, exits with code `2`,
whatever names reach it (a link, or `pkg` and `PKG` on a case-insensitive volume).

| Option | Meaning |
|---|---|
| `--hosts` | Comma-separated host profiles. Default: `hosts` in the config. |
| `--format` | `text` (default), `json`, `sarif` (SARIF 2.1.0), `github` (workflow commands), `azure` (Azure Pipelines logging commands). |
| `--config` | A config file to use for every `PATH`. Default: `PATH/.skillchecker.yaml` if it exists. |
| `--fail-on` | `error` (default), `warning`, `info` or `never`. |

Exit codes: `0` no finding at or above `--fail-on`; `1` at least one; `2` bad input, such as
an unknown host, a malformed config or a path that is not a directory.

`skillchecker --version` prints the installed version, such as `skillchecker 0.10.1`, and exits
`0`. `skillchecker baseline write` writes a baseline that hides every current finding
([Write a baseline](#write-a-baseline)).

A JSON finding looks like this (source shortened):

```json
{
 "id": "spec.unknown-key",
 "path": ".agents/skills/a/SKILL.md",
 "line": 4,
 "host": "spec",
 "severity": "error",
 "source": "https://github.com/agentskills/agentskills/blob/83021e2.../docs/specification.mdx#L25-L32 (field table); ...",
 "message": "key not in the specification field table: '***' (9 characters)",
 "fingerprint": "7a5bbaa4d6afe22f-1"
}
```

`line` is `null` when the finding is about the file as a whole, such as a skill in a
directory the host does not load.

`text`, `github` and `azure` output end with one summary line, also when there is no finding:

```text
skillchecker: 19 files checked (14 skill, 1 skill-file, 2 agents-md, 2 agent); hosts: spec, claude-code, copilot, hermes; rule packs: none; 36 findings, 0 accepted by the baseline
```

It counts, over every `PATH`, the files that a selected rule or schema checked and, in
parentheses, how many of them it checked as each kind (a kind with none is left out; a file of
two kinds counts under each, and once in the total), the hosts and rule packs that ran, the
findings printed, and the findings a baseline hid. `0 files checked` usually means a wrong
`PATH`, `exclude`, `kinds` or `--hosts`. In `github` and `azure` output it is a plain log line,
not an annotation or a logging command.
`json` output has the counts per kind in a `summary` object next to `findings`, with every kind
of the config; `sarif` has them in the run's `properties`. For the line above:

```json
{
 "files": {"skill": 14, "skill-file": 1, "agents-md": 2, "agent": 2},
 "hosts": ["spec", "claude-code", "copilot", "hermes"],
 "packs": [],
 "findings": 36,
 "accepted": 0
}
```

File names and frontmatter text come from the checkout, so text output keeps each finding on
one line: unprintable characters, such as a newline, print as escapes, and so does a
CI runner command marker (`##[`, `##vso[`, or `::` at the start of a line). With
`--format github` or `azure`, a config error is printed as an error command with its text
escaped.

## Evaluate skill routing (preview)

`skillchecker eval trigger` asks router models which skills they would load for each request
in a request file, with the skill index Hermes Agent shows for a baseline skills directory and
for a candidate one, and compares the two with a paired sign test. It and `security --judge`
are the only commands that call a model; `lint`, the GitHub Action and the Azure Pipelines
template never do.

```bash
skillchecker eval trigger --host hermes \
  --hermes-src ../hermes-agent --hermes-python ../hermes-agent/.venv/bin/python \
  --trusted-root . --baseline base/.agents/skills --candidate pr/.agents/skills \
  --requests base/eval/requests.jsonl --router openai:gpt-example \
  --max-requests 400 --out ../trigger-run
```

It reads the key of each router's endpoint from an environment variable (`OPENAI_API_KEY`,
`ANTHROPIC_API_KEY`, or the one `--endpoint` names), runs git on the `--hermes-src` repository
and Hermes's own quarantine scan under `--hermes-python`, and sends each request with the
rendered index to the router's endpoint. It writes the run directory and the `--log` file, both
outside `--trusted-root`. Exit codes: `0` pass, no visible change, or inconclusive; `1`
regression, or inconclusive with `--fail-on-inconclusive`; `2` error. The options, the threat
model, the scoring and a CI recipe are in [docs/llm-layer.md](docs/llm-layer.md).

The report also has a per-pair confusion table, per router and arm: for each expected skill,
the other skills the router returned on the calls that missed it (substitutes) and on the
calls that hit it (co-loads), and the calls that returned no skill but always-on ones
(zero-load); and, for no-skill requests, the skills returned. Always-on skills have no row;
names the index does not list count together, as `null` in JSON. The table is a report: the
verdict does not use it. See [Confusion table](docs/llm-layer.md#confusion-table).

### Evaluate routing for GitHub Copilot CLI

`--host copilot` renders the skill list that GitHub Copilot CLI 1.0.123 gives its model, for a
session started at the root of a repository: the skills of `.github/skills`, `.agents/skills`
and `.claude/skills`, then the CLI's built-in skills. Each arm is a repository root.

```bash
npm pack @github/copilot-linux-x64@1.0.123   # writes github-copilot-linux-x64-1.0.123.tgz
tar -xzf github-copilot-linux-x64-1.0.123.tgz package/copilot
skillchecker eval trigger --host copilot --copilot package/copilot \
  --trusted-root . --baseline base --candidate pr \
  --requests base/eval/requests.jsonl --router openai:gpt-example \
  --max-requests 400 --out ../trigger-run
```

The list and the system text hold text that the CLI writes: the `skill` tool's instructions,
the built-in skills' descriptions and the line that names skills past the list's budget.
GitHub Copilot CLI is under its own license, and skillchecker ships none of that text. Each run
reads it from your own copy of the CLI: `--copilot` names the `package/copilot` executable of
the npm package `@github/copilot-linux-x64@1.0.123` (there is no default and no search of
`PATH`), and the run exits `2` for any other file. When no valid cache holds the texts, it runs
that executable on two small trees of its own, offline, in a network namespace that holds only
loopback (Linux, with `unshare`, `ip` and `git`), with a stand-in model server that keeps the
request in memory, and checks each text against a pinned SHA-256. The checked texts are cached,
readable by you alone, at `$XDG_CACHE_HOME/skillchecker/copilot/` (or
`~/.cache/skillchecker/copilot/`), outside `--trusted-root` and `--out`. Besides that cache,
only the requests sent to the routers hold them: the report, the run directory, `--log`,
`--dry-run` and error messages show `<cli-text id="..."/>` in their
place, and the manifest and the report give their digests. The one exception is a router's
reply, which the run directory keeps as received, so a reply that quotes its prompt holds them.
A skill the baseline lists that
fails to load in the candidate, which Copilot would stop listing, is a regression before
any call; input the list cannot be rendered from exactly, such as a skill without a
`description` key, exits `2`. The decision order, what the run refuses and the report's fields
are in [docs/eval-trigger-copilot.md](docs/eval-trigger-copilot.md).

### Run eval trigger in CI

Copy [docs/examples/eval-trigger.yml](docs/examples/eval-trigger.yml) to `.github/workflows/`.
It needs skillchecker 0.6.0 or later: 0.6.0 is the first release with `eval trigger`. It runs on
`pull_request_target` for pull requests into the default branch, so the workflow and its flags
come from that branch, and reads the pull request's skills as data only. Its header lists what
to set up first: an environment with required reviewers that holds the key, a hash-pinned
requirements file and a request file. Each rule it follows, and why, is in the
[CI recipe](docs/llm-layer.md#ci-recipe).

### Run eval trigger for Copilot CLI in CI

For `--host copilot`, copy
[docs/examples/eval-trigger-copilot.yml](docs/examples/eval-trigger-copilot.yml) instead. It
needs skillchecker 0.8.0 or later: 0.8.0 is the first release with `eval trigger --host copilot`.
It follows the same rules and takes the same setup, and needs no Hermes Agent: it fetches the
Copilot CLI that the installed skillchecker pins from npm, checks the tarball against the pinned
integrity before it unpacks it, and passes its `package/copilot` as `--copilot`. The run reads
the CLI's texts by running it offline in a network namespace that holds only loopback; the hosted
`ubuntu-latest` runner blocks the unprivileged user namespace this needs, so a step lifts the
block with `sudo` when it is on. A router's reply is kept as received in the run directory and
can quote the CLI's texts, so the workflow uploads `trigger.json` alone: never upload the run
directory, its `calls/`, a `--log` file or the cache. See
[CI recipe](docs/eval-trigger-copilot.md#ci-recipe).

## Judge skills with a model (preview)

`skillchecker security --judge` asks one model whether each `SKILL.md` under one directory is
malicious or benign. It is a preview, and a verdict is a hint for a reviewer, not a result: on
MaliciousSkillBench's held-out test split its measured configuration missed the bar, with recall
82.5% but a false-positive rate of 19.8%, above the 15.4% allowed
([test result](docs/security-judge.md#test-result)). It judges `SKILL.md` only, up to 64 KiB, and
the report counts the other files of each skill as not judged. It exits `0` whatever the verdicts are and
`2` on an error, so a verdict never fails a build; an `unknown` is not a pass.

```bash
skillchecker security --judge ollama:llama3:8b --trusted-root . --out ../judge-run skills
```

Every judged `SKILL.md` is sent whole to the judge's endpoint, and the provider's terms decide
what it keeps. An endpoint whose host is not loopback needs `--allow-remote`. A loopback URL
means local transport, not local inference: a local server can pass the text on to a hosted
model. For skills that must not leave the machine, run a server you control that runs the
model itself. The directory must be below `--trusted-root` and hold no link, nor sit below one;
`--out` and `--log` must be outside it, and a `SKILL.md` that holds a loaded key stops the run before any call.
`security-judge.json` in `--out` holds paths, digests, verdicts and counts, and no model text;
the run directory and the `--log` file hold replies and skill text. Without `--judge`, the
command exits `2`: the deterministic rules run under `lint` (see
[Security rule pack](#security-rule-pack)). The options, the trust rules and the
measurement are in [docs/security-judge.md](docs/security-judge.md).

## GitHub Action

```yaml
- uses: actions/checkout@v7
- uses: yaooqinn/skillchecker@v0.10.1
  with:
    paths: .
    hosts: spec,claude-code,copilot
```

Pin a release tag or, for a stronger guarantee, the commit SHA of one.

Findings show as annotations on the pull request. The step fails when a finding reaches
`fail-on`. The action runs on Linux, macOS and Windows runners.

| Input | Default | Meaning |
|---|---|---|
| `paths` | `.` | Directories to lint, separated by spaces or newlines. A name with a space cannot be given. |
| `hosts` | empty | Comma-separated host profiles. Empty means the hosts in the config. |
| `format` | `github` | Any `--format` value. `github` prints annotations. |
| `config` | empty | A config file for every path. |
| `fail-on` | `error` | `error`, `warning`, `info` or `never`. |
| `setup-python` | `true` | Run `actions/setup-python` first. Set `false` if the job already has Python 3.10 or later as `python` or `python3`. |
| `python-version` | `3.13` | The version `actions/setup-python` installs. |

With a format other than `github`, the action stops workflow commands while the output prints
(`::stop-commands::` with a random token), so no line of a JSON or SARIF report runs as a
command.

The step output `exit-code` holds the command line's exit code (`0`, `1` or `2`), or `2` if
setting up Python or installation fails, so a later step can tell findings from errors.

The action installs itself into a fresh private virtual environment, so it does not change the
job's Python packages. It runs Python in isolated mode, so modules in your checkout cannot
replace the ones it imports.

## Azure Pipelines

`templates/azure-pipelines.yml` is a step template. It installs skillchecker from PyPI into a
private virtual environment and runs it with `--format azure`, so findings show on the run as
errors and warnings with their file and line. Reference this repository as a resource, then use
the template:

```yaml
resources:
  repositories:
    - repository: skillchecker
      type: github
      name: yaooqinn/skillchecker
      ref: refs/tags/v0.10.1
      endpoint: github  # a GitHub service connection in your project

steps:
  - checkout: self
  - template: templates/azure-pipelines.yml@skillchecker
    parameters:
      paths: .
      hosts: spec,claude-code,copilot
```

| Parameter | Default | Meaning |
|---|---|---|
| `paths` | `.` | Directories to lint, separated by spaces or new lines. |
| `hosts` | empty | Comma-separated host profiles; empty means the hosts in the config. |
| `config` | empty | Config file used for every path. |
| `failOn` | `error` | Fail the step at this severity or higher: `error`, `warning`, `info` or `never`. |
| `version` | `0.10.1` | The skillchecker version installed from PyPI. |
| `pythonVersion` | `3.13` | The Python version `UsePythonVersion@0` selects. |

Each error or warning finding is a `task.logissue` command with the file, line, column and
rule id, which the run shows as `path(line,column): type id: [host] message`. Azure shows a part
that is not given as empty text, as in `path(,)`, so a finding without a line, such as a
location warning, points at line 1, column 1; the `github` format gives such a finding the file
and no line. A finding with a line points at column 1 of it. Info findings are plain log lines,
as `task.logissue` takes only errors and warnings.

Without a service connection, copy the template's two steps into your pipeline and replace each
`${{ parameters.<name> }}` with its value. The template is for Linux and macOS agents. Its
script is tested on Linux and macOS with bash; Windows agents are untested. The 0.6.0 template
ran on an Azure Pipelines Microsoft-hosted `ubuntu-latest` agent: it installed skillchecker from
PyPI and printed its findings as logging commands, which the run showed as errors and warnings.

### Publish SARIF to Advanced Security

With GitHub Advanced Security for Azure DevOps on the repository,
[`AdvancedSecurity-Publish@1`](https://learn.microsoft.com/en-us/azure/devops/pipelines/tasks/reference/advanced-security-publish-v1)
publishes SARIF, so findings show as code scanning alerts on their file and line. Add two steps
after the template; `succeededOrFailed()` runs them when the lint step fails too, and
`--fail-on never` keeps the SARIF step from failing on findings. The SARIF is written to a
temporary file and moved into the published folder only when skillchecker exits 0, and the
publish step runs only then: a run that stops early (a config error) leaves no empty SARIF, so
its own error stays the one the build shows:

```yaml
  - bash: |
      set -e
      venv=$(mktemp -d "$AGENT_TEMPDIRECTORY/skillchecker-sarif.XXXXXX")
      python -I -m venv "$venv"
      "$venv/bin/python" -I -m pip install --quiet "skillchecker==0.10.1"
      mkdir -p "$AGENT_TEMPDIRECTORY/sarif"
      sarif=$(mktemp "$AGENT_TEMPDIRECTORY/skillchecker.sarif.XXXXXX")
      "$venv/bin/python" -I -m skillchecker lint --format sarif --fail-on never -- . > "$sarif"
      mv "$sarif" "$AGENT_TEMPDIRECTORY/sarif/skillchecker.sarif"
      echo "##vso[task.setvariable variable=SKILLCHECKER_SARIF_READY]true"
    displayName: Write skillchecker SARIF
    condition: succeededOrFailed()
  - task: AdvancedSecurity-Publish@1
    condition: and(succeededOrFailed(), eq(variables['SKILLCHECKER_SARIF_READY'], 'true'))
    inputs:
      SarifsInputDirectory: $(Agent.TempDirectory)/sarif
      Category: skillchecker
```

With the 0.6.0 template on a Microsoft-hosted `ubuntu-latest` agent, steps like these showed
each finding as a code scanning alert on its line, with the file path resolved from `%SRCROOT%`.

## Hosts

| Host id | Checks against |
|---|---|
| `spec` | The [Agent Skills specification](https://agentskills.io/specification) at agentskills/agentskills@83021e2: required fields, field types and lengths, name format, name equal to the directory, known fields only, under 500 lines. Like the reference parser (strictyaml), it reads every YAML scalar as a string and rejects flow style, anchors, aliases, tags, sibling mappings indented differently and a BOM before the frontmatter. |
| `claude-code` | The [Claude Code skills docs](https://code.claude.com/docs/en/skills): the `.claude/skills` root, plugin skills and the frontmatter reference. The [subagents docs](https://code.claude.com/docs/en/sub-agents): the `.claude/agents` root and its subfolders, the subagent files Claude Code skips (no name or description, a bad name, frontmatter that is not closed or does not parse), and the frontmatter fields and values. The [plugin components docs](https://code.claude.com/docs/en/plugins/components#agents): the subagents a plugin loads (its `agents/` folder, or the files its manifest's `agents` key lists), with the fields a plugin subagent ignores, unknown fields, a name over 256 characters or with `:`, and frontmatter that is not closed or does not parse. |
| `copilot` | [GitHub Copilot CLI](https://docs.github.com/en/copilot/how-tos/copilot-cli/customize-copilot/add-skills) 1.0.121: skill roots, and custom agent roots and fields. |
| `vscode` | GitHub Copilot in VS Code: the [Agent Skills reference](https://code.visualstudio.com/docs/agents/reference/agent-skills-reference) (skill roots and skills an extension lists in `chatSkills`, required non-empty string `name` and `description`, name format and length, name equal to the directory, description length) and the [custom agent file reference](https://code.visualstudio.com/docs/agents/reference/custom-agent-file-reference) (agent roots, field types and values, the `github` toolsets array and permissions map, the server definitions in `mcp-servers` for `target: github-copilot`, the action arrays in `hooks` by target, `description` for `target: github-copilot` (info without a `target`), the deprecated `infer`, fields an explicit `target` does not accept; in `.claude/agents`, the Claude agent format: its required `name` and `description` and its own fields) and the [custom instructions reference](https://code.visualstudio.com/docs/agents/reference/custom-instructions-reference) (`*.instructions.md` locations and fields). |
| `codex` | OpenAI Codex CLI 0.166.0, as recorded in the [NVIDIA SkillEvaluator](https://github.com/NVIDIA/SkillEvaluator) v1.3.1 Codex profile: roots, BOM, repeated keys, description rules, ignored fields. For `AGENTS.md`, the Codex 0.174.0 source and the [AGENTS.md guide](https://learn.chatgpt.com/docs/agent-configuration/agents-md): the 32 KiB default size budget, empty files, and an `AGENTS.override.md` in the same folder. |
| `hermes` | [Hermes Agent](https://github.com/NousResearch/hermes-agent) at caafe5389a: roots, the write-path validator and the advisory linter. |

Read the `source` of a finding to see where its rule comes from. The rule files are in
[`src/skillchecker/data/hosts`](src/skillchecker/data/hosts).

A file that fails a host's `in-root` rule (its location warning, such as
`host.hermes.not-in-root`) gets that finding and no other from that host: the host's other
rules describe how it reads a file it does not load. To have a host's rules check such a
folder, declare it under `host-roots`.

## Files it checks

Each file gets every kind whose globs match its path from the root or, as for location rules,
from a directory above the root. So linting `.github/agents` itself finds its plain `*.md`
agents. Some files are read in two roles: Claude Code reads `.claude/agents/AGENTS.md` as a
file of its subagents folder and Codex as an `AGENTS.md`, and a `*.agent.md` in a skill folder
is an agent and a file of the skill. Such a file runs, for each of its kinds, each selected
host's rules for that kind and the repository rules that name it; a rule that two of its kinds
share runs once. The order of the kinds does not matter (#32). The defaults:

| Kind | Glob |
|---|---|
| `skill` | `**/SKILL.md` (any `SKILL.md`; each host's location rule says whether it loads from there) |
| `agent` | `**/*.agent.md`, and any `*.md` under `.github/agents` or `.claude/agents` |
| `agents-md` | `**/AGENTS.md` |
| `skill-file` | `**/skills/*/**` (the other files in a skill directory), but not a `SKILL.md`, nor a `*.instructions.md` under `.github/instructions` |
| `instructions` | `**/*.instructions.md` (VS Code custom instructions files), but not under `.claude/rules` |
| `plugin-agent` | `{claude-plugin: agents}`: any file a Claude Code plugin loads as a subagent |

A non-empty `kinds` map in the config replaces this list, and its files get every kind of it
that matches them too: a map that once relied on its order to keep a file out of a later kind,
such as `docs: ["**/*.md"]` after `skill`, needs that kind to exclude it (`docs: {globs:
["**/*.md"], exclude: ["**/SKILL.md"]}`). `**/` matches any number of directories,
`**` matches anything, and `*` matches within one path segment.
A kind can also exclude paths: `{globs: [...], exclude: [...]}` in place of its list of globs. A
file has the kind when its path, from the root or from a directory above it, matches one of
`globs`, and none of those paths matches one of `exclude`. For example,
`docs: {globs: ["**/*.md"], exclude: ["vendor/**"]}` gives every Markdown file outside `vendor`
the kind `docs`. Other glob lists, such as the `roots` of an `in-root` check, have no
`exclude`.

A top-level `exclude` in the config leaves paths out of every kind, the default kinds
included, so a repository need not copy the `kinds` map to add one: `exclude:
["features/*/spike/**", ".venv/**"]`. Its globs are written and matched as a kind's `exclude`.
A glob that is absolute, names a drive or has a `..` name is a config error, as in `host-roots`.
The walk does not enter a folder that a glob ending in `/**` leaves out whole, such as `.venv`
for `.venv/**` or `a/node_modules` for `**/node_modules/**`, so a link there whose target
leaves the root is not reported, unless a kind matches its name, nor one it cannot read; a lint
root inside such a folder, at any depth, is not walked either. It still enters a folder that
other globs leave out only in part, such as `docs` for `docs/*`. A kind's own `exclude` never
stops the walk, since a file it leaves out can still get another kind.

`{claude-plugin: agents}` in a kind's list is not a glob. It stands for the files that a Claude
Code plugin inside the lint root loads as subagents. A plugin is a directory of the lint root that
holds `.claude-plugin/plugin.json` as a regular file inside the root. Its manifest is read, up to
1 MiB and once per run. The plugin's subagents are the paths its `agents` key lists, which must
start with `./`. A path that resolves outside the plugin, a link included, is dropped, as is one
whose link leaves the lint root; one the OS cannot resolve, such as a dangling link, is kept, and
reported as not checked. Without the key, they are every `*.md` under its `agents/` folder. A
manifest that Claude Code does not install loads no subagent: one that is not a JSON object, has
no string `name`, or has an `agents` value that is not a path or a list of such paths.

A file is opened only if a selected host or repository rule applies to its kind. Only regular
files inside the root are read, up to 1 MiB. Before a file is read, its path is resolved one
name at a time from the root's real path, so the read looks up no name outside the root. A
link is followed only while its target stays inside: a `..` above the root leaves it, even
when the target comes back in, and an absolute target counts as inside only when it names the
root by its real path, in the same case. The walk resolves each link it meets the same way.
Directory links inside the root are followed, as hosts follow them. A link whose target leaves
the root is reported as `repo.not-checked` (an error), `symlink to a path outside the lint
root`, whatever it leads to: a folder, a file or nothing cannot be told apart without a lookup
outside the root. Anything else is reported as `repo.not-checked` and not read: a broken link,
a path through more than 40 links (skillchecker's limit, which is Linux's; macOS follows fewer,
Windows more), a special file such as a FIFO, a file over 1 MiB, or a directory that cannot be
listed.

A file that is not UTF-8 text, or holds a NUL byte, is treated as binary: text rules skip it,
and a file whose frontmatter rules apply gets a parse error.

## Frontmatter that does not parse

When a file's frontmatter is not closed or is not a YAML mapping, the schema checks of every
host cannot run. A host rule reports this where the host has one, such as
`spec.frontmatter-yaml` or `host.hermes.unclosed-frontmatter`. Each host reads the file with
its own YAML parser, and two parsers can fail differently. For each parse error that no
selected host's rule reports and that stops a check that reads the frontmatter, such as a
schema, `repo.frontmatter-unchecked` (an error) reports it and names the hosts whose checks did
not run (`repo` for repository rules), so the file cannot pass unchecked: once for the file,
unless the hosts' parsers fail differently. Only the hosts whose `in-root` rules accept the
file count here: one whose location warning the file gets is not named, and its rule for the
error does not report it. For a file of two kinds this holds for each kind.

YAML reads some keys as another type than a string, such as `1`, `true` or `null`. A schema
pattern (`patternProperties`) cannot be matched against such a key, so a schema check that meets
one reports only `repo.schema-unchecked` (an error), once for the file, however many schemas
stop. It names no key and keeps no other finding of that check, since which key a schema meets
first, and what it finds before, can change from run to run. Quote such keys to have them
checked.

Like the reference parser, the frontmatter ends at the first later line that is `---`, even
when that line was meant as a thematic break in the body.

## Frontmatter text in findings

Frontmatter can hold a credential, and reports leave the repository, so a finding masks the
frontmatter text it quotes: a value (a `name` that differs from its directory or fails a
pattern), a repeated key, and a key the schema does not name at that depth (an unknown key, a
key of a map such as `metadata` or an agent's `mcp-servers`, `env`, `headers` or `hooks`, even
one spelled like a named key). It shows them as
`redact: true` shows a match, such as `'skc_***' (31 characters)`; the line number points to
the text. A YAML error is shown only when its message is one that holds no text of the file
but a single character or one of PyYAML's names, such as `found character '\t' that cannot
start any token` or `expected ',' or ']', but got '<stream end>'`. Any other, such as an
undefined alias, an unknown tag or a value Python cannot convert, shows only where it is, such
as `YAML error at line 4, column 10`. A finding's fingerprint hashes its text as masked
([Baseline](#baseline)).

A schema finding does not quote the value it rejects: it names the field and the keyword, such
as `license (enum)`, or a key masked as above. A link finding (`links-exist`,
`repo.link-outside-root`) quotes the link's target up to its query or fragment only when that
text, as written and as the lookup reads it, is a plain path: printable, without `@ : = ; &`
or a `%` outside `%XX` (a drive such as `c:` may start it), and with no two slashes or
backslashes at the start or after the drive, as in an address on another machine (also
`C://x` or `C:\\x` is hidden). Any other link, such as `//user:password@host/hook/secret`,
shows only its place, `link 2 on its line (target not shown)`, since its user part, host, URL
path or a character reference may spell a credential.
Names are shown as they are, since they say what to fix: each finding's path, a plain link path
and the directory name `name-matches-dir` compares with. A `text-absent` rule without `redact`
quotes its match on any line, frontmatter included; its author chose the pattern, so set
`redact: true` when a match can be a credential.

Findings on one line that are equal in every field are reported once, compared with the text
before masking, so that two identical links on one line give one finding and two masked keys
of one length give two. So the number of findings can show whether two hidden texts on one
line are equal, such as two link targets that differ only after `?`, but not what either is
([design](docs/fingerprints.md#fingerprint-v2), De-duplication).

## Configure a repository

Put `.skillchecker.yaml` at the root you lint. Every key except `version` is optional.

```yaml
version: 1
hosts: [spec, claude-code, copilot]
exclude: [".venv/**"]    # paths no kind includes, see "Files it checks"
allowed-keys:            # extra keys the hosts' unknown-key rules accept
  skill: [owner]
host-roots:              # more roots the hosts' in-root rules accept, see below
  copilot: [".copilot/skills/*/SKILL.md"]
host-dirs: [lint/hosts]  # more host profiles, see "Add a host"
baseline: lint/baseline.yaml
rule-packs: [security]   # shipped rule packs, see "Security rule pack"
rules: []                # repository rules, see below
```

`allowed-keys` only silences unknown-key findings (a host schema's `propertyNames`). It does
not silence a rule about a known key, such as a host ignoring `allowed-tools`; use the baseline
for that.

`host-roots` maps a host to more roots for its `in-root` rules (the location warnings, such as
`host.copilot.not-in-root`): globs written and matched as an `in-root` check's `roots`. Use it
for a folder that no host loads in the repository but that a setup step installs where a host
loads files for the user. For example, the
[Copilot CLI skills docs](https://docs.github.com/en/copilot/how-tos/copilot-cli/customize-copilot/add-skills)
say: "For personal skills, shared across projects, create a `~/.copilot/skills` or
`~/.agents/skills` directory in your local home directory." A repository that keeps its skills
in `.copilot/skills/<name>/SKILL.md` and copies that folder to `~/.copilot/skills` declares
`copilot: [".copilot/skills/*/SKILL.md"]`. Then the `copilot` in-root rules accept those skills,
and the other `copilot` rules check them.
The globs match the path from the lint root and from each directory above it up to the Git
root, as `in-root` roots do, not the path from the config's directory. Other hosts' findings
do not change, and a file that matches no root gets the same finding as without the key,
fingerprint included. A host that is not a known profile, or a glob that is absolute, names a
drive or has a `..` name, is a config error.

## Add a repository rule

Add an entry to `rules`. The id starts with `repo.` and is not the id of a finding
skillchecker reports itself, such as `repo.not-checked`: such an id is a config error that
lists those ids. Two rules with one id, here, in a rule pack or in a host profile, must name
the same kinds: a file of two kinds runs both (#32). Each rule names the kinds it applies
to, a severity (`error`, `warning` or `info`), a message, a source and a check. The source
starts with what it cites: an `http://` or `https://` URL, or the relative path, from the
config's directory, of a file in the repository, such as `docs/skills.md#L12`. Any text may
follow. The path is written as a relative URL: `/` separates names and a space is `%20`, as in
`docs/Team%20Guide.md`. Before what it cites, in it and just after it, the only control
characters (U+0000 to U+001F) allowed are tab, LF and CR. When the config is in the lint root,
the file must be too, and no name on the way to it may be a link; this is decided from the
path's text before the file is looked up. The error names the rule, not the source.

```yaml
rules:
  - id: repo.description-trigger
    kinds: [skill]
    severity: warning
    message: description has no 'Use when' trigger
    source: https://example.com/our-skill-guide#descriptions
    check:
      type: schema
      schema: {properties: {description: {type: string, pattern: "Use when"}}}
  - id: repo.no-home-path
    kinds: [skill, skill-file, agents-md]
    severity: warning
    message: home directory path in the text
    source: https://example.com/our-skill-guide#paths
    check: {type: text-absent, pattern: "/(home|Users)/[^/\\s]+/"}
```

Check types:

| Type | Finds |
|---|---|
| `schema` | Frontmatter that fails an inline JSON Schema (draft 2020-12). |
| `text-absent` | Lines that match a regular expression. With `redact: true`, a finding shows only `***` and the match length, plus the first 4 characters when the match has 12 or more, such as `'skc_***' (30 characters)`: use it when a match can hold a credential. Other checks mask the frontmatter text they quote this way ([Frontmatter text in findings](#frontmatter-text-in-findings)). |
| `max-lines` | Files longer than `max` lines. |
| `in-root` | Files whose path matches none of the `roots` globs. The globs are matched against the path from the root and from each directory above it, up to the nearest directory that holds `.git` (the root included), so linting `.agents/skills` or a single skill directory keeps the location, and a checkout inside another tree's folder does not count as inside it. An optional `plugin-roots` also accepts a file at one of those globs below a directory of the lint root that holds a Claude Code plugin manifest, `.claude-plugin/plugin.json`, as a regular file inside the root (of any size: it is not read). An optional `extension-contributes: chatSkills` also accepts a file that a VS Code extension lists (below). With `plugin-skills: true`, it also accepts a `SKILL.md` that such a plugin's manifest loads (see below). An optional `skip-dirs` lists folder names, as globs (`.*` for every hidden folder), that the host's scan skips: a file below such a folder between the start of a root, the folders before the glob's first wildcard, and the file is not loaded from that root. A glob with no folder before its first wildcard, such as `**/SKILL.md`, may match from several of these directories; inside a Git checkout it is then judged from the outermost, so linting a folder keeps the skipped folders above it. An optional `support-dirs` lists folders the scan skips only directly inside a folder that holds a `SKILL.md` (any entry of that name but a folder, also one above the lint root). Both apply to `host-roots` too. |
| `name-matches-dir` | A `field` (default `name`) not equal to the parent directory (the root's name for a file at the root). An empty value is skipped. |
| `field-pattern` | A `field` that does not match `pattern` (a Python regular expression, searched). |
| `field-max-length` | A `field` longer than `max` characters. |
| `field-true` | A `field` that is `true` or the string `true`, unless the YAML file `unless.file` next to the file holds `unless.equals` at `unless.path`. `unless.file` is a path from the file's folder with names joined by `/`, such as `agents/openai.yaml`: not rooted, and with no `\` or `:`. |
| `frontmatter-present` | A file whose first line is not `---`. With `allow-bom: false`, also a UTF-8 BOM before the `---`. |
| `frontmatter-closed` | Frontmatter with no closing `---`. |
| `frontmatter-parses` | Frontmatter that is not a valid YAML mapping. With `redact: true`, the finding leaves out the parser's message, which can quote a field value. |
| `duplicate-keys` | A frontmatter key that appears twice in one mapping. |
| `links-exist` | Relative Markdown links in the body, outside fenced code and inline code, whose target inside the lint root does not exist. Inline links (`[text](target)`) and reference links (`[text][label]`, `[label][]`, `[label]`) count, and images too; a reference link takes the target of the first link reference definition (`[label]: target`) with its label anywhere in the body, labels compared as CommonMark 0.31.2 compares them (case-folded, runs of spaces as one), and is reported at the line of the `]` that closes its text. A target outside the root is not looked up and gets one `repo.link-outside-root` finding (info) per link: one that leaves the root by `..` or through a link in the root, or that is rooted on Linux, macOS or Windows (`/x`, `\x`, `c:x`, `\\server\share`), even once decoded. |
| `bom` | A file that starts with a UTF-8 byte order mark. |
| `symlink` | A file that is itself a symbolic link (a linked folder on its path does not count). |
| `body-present` | Closed frontmatter with nothing but whitespace after it. |
| `text-present` | A file that is empty or holds only whitespace: Unicode White_Space, as Rust's `str::trim()` strips it (not a BOM). An optional `budget`, with the `max`, `names` and `markers` of `chain-max-bytes`, leaves out a file that the host loads because the budget left before it cuts it inside a character, whose part decodes to U+FFFD. |
| `max-bytes` | A file larger than `max` bytes. |
| `chain-max-bytes` | A file that a host reads after others, one per folder from a project root down to the file's folder, and cuts or skips because they leave less than its size of a budget of `max` bytes. In each folder the host reads the first of `names` that is a regular file; the project root is the nearest folder at or above the file's that holds one of `markers` (any entry, links followed; in the lint root, a link whose target leaves it counts, as where it leads is not looked up), and without one only the file's folder is read. A file is cut to the bytes left and loaded, using them, only when the text it keeps is not blank (Rust's `str::trim()`); once nothing is left, the next files are skipped unread. The finding shows the whole bytes of the files loaded on the way, its own included. A file over `max` alone, a blank one, or one that another of `names` in its folder replaces, is not reported; a blank file of at most `max` bytes that is cut inside one of its characters is, as the part kept decodes to U+FFFD and is loaded. Folders above the lint root are not read: a marker there starts the count at the root. |
| `sibling-absent` | A file with a regular file named `file` next to it (it is not read). `file` is a file name, not a path. |

With `extension-contributes: chatSkills`, `in-root` also accepts a file that an entry of
`contributes.chatSkills` names in a `package.json` in a directory of the lint root at or above
the file. As in VS Code, the entry's `path` is joined to that directory (a leading `/` stays
inside it), normalized and compared with the file's path without following links; a path
that resolves outside the directory names no file below it. A `package.json` counts as none
when it is not a regular file inside the root, is over 1 MiB, is not JSON (`NaN` included), or
has no string `engines.vscode`, without which VS Code does not load the extension. An entry
whose `when` is `false` is never enabled; any other `when` counts as possibly true. Each
`package.json` is read once per run.

With `plugin-skills: true`, `in-root` reads the plugin manifest, up to 1 MiB and once per run,
and accepts a `SKILL.md`:

- in a folder that the manifest's `skills` key lists, or one folder below it. A listed path
  starts with `./`, or is `.` for the plugin root; one that resolves outside the plugin, a link
  included, or whose link leaves the lint root, is dropped;
- at the plugin root, when the plugin has no `skills/` folder and the manifest no `skills` key.
  A `skills` link whose target leaves the lint root counts as a folder, as where it leads is
  not looked up.

A manifest that Claude Code does not install adds no skill: one that is not a JSON object,
has no string `name`, or has a `skills` value that is not a path or a list of such paths.

`text-present` and `max-bytes` take an optional `unless-sibling`, a file name: a file with a
regular file of that name next to it is not reported, as when the host reads that file instead.
A file name in a check holds no `/`, `\`, `:` or NUL and is not `.` or `..`, so it is one name
in the checked file's folder, not a path or a drive; any other value is a config error.

The sibling is followed if it is a link, as hosts follow it; a directory counts as no file. It
is looked up as a file is read, so no name outside the root is looked up. A link whose target
leaves the root, whatever it leads to, or a sibling that cannot be looked up for a reason other
than a missing target (such as more than 40 links), is reported as `repo.not-checked`, and the
checks that depend on it do not report the file.

The `name-matches-dir` and `field-*` checks take an optional `coerce`, which reads the field the
way a host's Python code does: `none` (default; a non-string value is skipped), `str`
(`str(value)`), `str-strip` (`str(value).strip()`), `str-strip-quotes` (also strips quotes) or
`strip-nfkc` (a string stripped, then NFKC-normalized, as the Agent Skills reference validator
reads a name; a non-string value is skipped). With `strip-nfkc`, `name-matches-dir` also
NFKC-normalizes the directory name.

The config is checked before any file is read. A rule whose source cites neither a URL nor a
file, or with an unknown kind or check type, stops the run with exit code 2.

A new check type is code: one function in `CHECKS` in
[`engine.py`](src/skillchecker/engine.py) and its shape in
[`meta.schema.json`](src/skillchecker/data/meta.schema.json). A new file kind is data: a
glob in `kinds` and rules that name the kind.

## Security rule pack

`rule-packs: [security]` in the config adds three shipped rules to the repository rules. They
are off unless the config names the pack, read every `skill`, `skill-file`, `agents-md` and
`agent` file whatever hosts are selected, and report with the host `repo`.

| Rule | Severity | Reports |
|---|---|---|
| `security.invisible-unicode` | error | Unicode tag characters outside the three standard subdivision flags, bidirectional controls, a zero-width space outside Thai, Lao, Tibetan, Myanmar and Khmer text, a zero-width joiner or non-joiner outside emoji and the scripts that use them, a byte order mark after the start of a line |
| `security.download-and-run` | warning | `curl` or `wget` of a URL piped, in the same command, to a shell or Python that reads its program from the pipe; `bash <(curl <URL>)`, `eval "$(curl <URL>)"`; `iwr <URL> \| iex` |
| `security.decode-and-run` | warning | Base64 text decoded and piped, in the same command, to a shell or interpreter that reads its program from the pipe, or passed to `eval`, `sh -c`, `exec()` |

`download-and-run` and `decode-and-run` set `redact: true`, so their findings never print the
matched text, such as a header on the same line. Other selected rules can still quote file text
([Frontmatter text in findings](#frontmatter-text-in-findings)), so a report is not safe to
publish because the pack is on.

On five public skill collections (531 `SKILL.md` files), the pack reports 18 lines, each a
vendor installer piped to a shell: 16 are commands to run and 2 are commented out. On the test
split of the labelled MaliciousSkillBench, the pack flags 16 of 839 malicious skills (1.9%) and
14 of 545 benign ones (2.6%, all vendor installers). That split was read while the rules were
written, so it is not an independent estimate. Corpora, method and every rule's pattern are in
[docs/security-rules.md](docs/security-rules.md).

The pack is a lint for risky patterns that a reviewer should see, not a malware detector: a
pattern split across lines or encoded is not seen, and most malicious skills of that test split
(728 of 839) are harmful requests in prose. To detect malicious skills, use a scanner built for
it, such as
[Cisco skill-scanner](https://github.com/cisco-ai-defense/skill-scanner) with its LLM judge
(`--use-llm`). Put a vendor installer you trust in the baseline, with a reason; each copy of the
line in the same file gets its own fingerprint and needs its own entry.

A pack's rule ids start with the pack name (`security.`), and a repository rule's id starts
with `repo.`, so a repository rule cannot take a pack rule's id.

## Add a host

A host is a directory named after the host id. It holds `profile.yaml` and the JSON Schema,
if any, of each entry under `kinds`. Put it in a directory listed in `host-dirs`, or under
`src/skillchecker/data/hosts` to ship it with the tool.

```yaml
# lint/hosts/acme/profile.yaml
host: acme
title: Acme agent 2.0
kinds:
  skill:
    schema: skill.schema.json
    rules:
      - id: host.acme.no-license
        severity: error
        message: license is not supported
        source: https://acme.example/docs/skills#fields
      - id: host.acme.not-in-root
        severity: warning
        message: Acme does not load a skill outside .acme/skills
        source: https://acme.example/docs/skills#locations
        check: {type: in-root, roots: [".acme/skills/*/SKILL.md"]}
```

```json
{"properties": {"license": {"not": {}, "x-rule": "host.acme.no-license"}}}
```

A kind's optional `skip-in-plugin` lists globs, from the root of a Claude Code plugin (a
folder that holds `.claude-plugin/plugin.json`), of files the kind's rules do not check, as
for files a plugin loads under rules of its own.

A host that reads one kind of file in two formats, by location, gives each format an entry
under `kinds`. An entry checks the files of its `kind` (by default, the entry's own name) that
match its `paths` (by default, all of them); `paths` are globs matched as `in-root` roots are.
Each file gets, for each of its kinds, the first entry that checks it, so list an entry with
`paths` before the entry it narrows:

```yaml
kinds:
  claude-agent:
    kind: agent
    paths: ["**/.claude/agents/**"]
    schema: claude-agent.schema.json
    rules: [...]
  agent:
    schema: agent.schema.json
    rules: [...]
```

A profile's `yaml` names the YAML parser the host uses. The default, `pyyaml`, builds YAML 1.1
values as PyYAML's `safe_load` does. `strictyaml` keeps every scalar a string and rejects flow
style, anchors, aliases, tags and sibling mappings indented differently (the values of one
mapping that are mappings must start in the same column), as a schema-less strictyaml 1.7.3
load does. Like strictyaml, it reads a plain `<<` key as a merge key, whose value must be a
mapping or a list of mappings. In the top-level mapping it merges nothing: neither the key nor
what it merges is in the value. In any other mapping it merges: the mapping's own keys win, then
those of the first mapping merged. A plain `<<` that is not a key is not a string either:
strictyaml builds it as a tagged scalar. An empty frontmatter, or one that holds only comments,
is not a mapping: strictyaml reads it as a string. A second document end marker (`...`) starts
another document, which is an error, and a `:` where a key should be has an empty key, unless
the frontmatter declares `%YAML 1.1`. `text` keeps every scalar's text as a string and ignores
tags. A kind's own `yaml` overrides the profile's for that kind.

Rule ids start with `host.<host>.`. A rule's source cites a URL, or a file by its path from the
profile's directory, as a repository rule's does. A rule with a `check` runs that check. A rule
without one is raised by the schema: the `x-rule` next to a schema keyword names the rule it
raises. Use a string for one rule, or a map from keyword to rule id, such as
`{"type": "host.acme.name-type", "maxLength": "host.acme.name-length"}`.

The profile does not load if the `x-rule` ids in the schema differ from the rules without a
check, or if a keyword that can fail, such as `type` or `required`, has no `x-rule`. So every
schema error has an id, a severity and a source, and no rule is dead. A host schema or a
repository `schema` rule, inline or in a file, cannot use `$ref` or `$dynamicRef`: each schema
is self-contained, so a lint run never fetches a file or a URL. Schemas use JSON Schema draft
2020-12; a `$schema` anywhere in a schema, `$defs` included, that names another dialect is a
config error. A `false` subschema is a config error too; write `{"not": {}}` instead. So is a
`patternProperties` name that YAML reads as another type than a string; quote it. So is a
`multipleOf` of `.inf` or `.nan`, numbers JSON does not have.

Data files (config, baseline, profiles, schemas) are read as UTF-8 on every platform; one that
is not UTF-8 stops the run with exit code 2.

Then select the host with `--hosts acme` or `hosts: [acme]`.

## Baseline

A baseline hides findings you have reviewed. Each entry needs a reason.

```yaml
# lint/baseline.yaml
entries:
  - fingerprint: 7a5bbaa4d6afe22f-1
    reason: the legacy skill keeps this key until the next release
```

An entry may also hold `id` and `path` as notes for readers; only the fingerprint is matched
(and a `size`, below), and it already covers the rule id and the path.

The config's `baseline:` is a path from the config's directory. In the lint root's own
`.skillchecker.yaml` (not a config named with `--config`) it must name a file in the root,
decided from its names on every OS before the file is read or written: it may not be rooted or
name a drive (`/x`, `\x`, `c:x`), no name may hold a `:`, no `..` may go above the root, even to
come back into it, no name may have a trailing dot or space on Windows, and no link on the way
may leave the root. Otherwise `lint` and the `baseline` commands exit `2`.

Take the fingerprint from the JSON or SARIF output. It is 16 hex digits of a SHA-256 over the
rule id, the path, the host and the finding's detail as the message shows it, such as the
missing key, then `-N`: the finding is the `N`th in its lint root with those 16 digits, counted
by line and, on one line, in the order the checks find them. It hashes no file text the report
does not show (a masked key or value is hashed as masked), and not the line number. So it
tells a reader nothing the report does not, an entry still matches after edits above it, and
it does not hide a finding with another detail on the same line. A line or byte limit hashes
no detail, since its count moves, so it survives edits to the file. A location warning (an
`in-root` rule) hashes no roots, and a `field-max-length` finding hashes the field's length but
not the limit, since they are the rule's data, which a release may correct for a host, so it
survives such a change. `repo.frontmatter-unchecked` hashes neither the parse error nor the
hosts it names, so `--hosts` in another order or a host's new roots leave its 16 hex digits the
same, and its entry accepts the file's frontmatter not parsing, whatever the error. Two on one
line, from parsers that fail differently, are numbered by the error as shown and then by
parser; a host that new roots make read the file can add such a second finding, which, as any
new lookalike, can take the number of the first.

The entry binds to what the report shows. It still hides its finding when hidden text changes
but the shown detail does not, such as an unknown key renamed to another of the same length. A
finding that shows the same detail added above a reviewed one takes the number 1: the entry
then hides the new finding, and the reviewed one is reported with the number 2. Two copies of a
line give two numbers, so each needs its own entry. With `--config` and several roots, an entry
also hides the finding with the same rule, path, host, detail and number in another root.

An entry without a reason is an error (`repo.baseline-reason`) and hides nothing.

The findings about the baseline itself (`repo.baseline-reason` and the two below) hash its
path from the directory of the config that names it, not from the lint root, and the entry's
fingerprint, not its line; they are numbered once per baseline. So with `--config` and several
roots, their fingerprints do not depend on the roots or their order. Entries with one value on
one line, such as an anchor and its alias in a flow sequence, each get their report, told apart
by their position in the message, such as `0123456789abcdef-1 (entry 2)`; the position is not
hashed.

A line or byte limit finding (`max-lines`, `max-bytes`) keeps its fingerprint as the file
grows, so give its entry the size it accepts: the count in the finding's message, without
thousands separators.

```yaml
  - fingerprint: 8d1f0c3b5a7e9d21-1
    reason: the guide is split in the next release
    size: 648
```

The entry then hides the finding while the file has at most 648 lines (or bytes, for a byte
limit). Past that, the finding is reported again, with `(baseline size 648)` in its message.
An entry for such a finding without a `size` still hides it at any size, and is reported as
`repo.baseline-size` (info) at its line, with the size to add: the largest the finding has, in
any root. Of several entries for one finding, one without a `size` hides it at any size, and
otherwise the largest size counts, so give the existing entry a size rather than adding one. An
entry with a `size` hides no finding that is not a size limit.

An entry with a reason that matches no finding in the run, because the file was fixed, moved or
deleted, is reported as `repo.baseline-unused` (info) at its line in the baseline file; its fingerprint
hashes the entry's fingerprint, not the line, so editing the reason keeps it. A default run
still passes; `--fail-on info` makes a stale entry fail it. With `--config` and several
roots, an entry is unused only if it matches a finding in none of them. A run with `--hosts`
reports the entries for the hosts it leaves out as unused too.

### Write a baseline

`skillchecker baseline write` writes the baseline the config names, with one entry for each
finding that `lint` with the same roots, config and hosts reports without a baseline. Add
`baseline:` to the config first (`lint` fails with exit `2` until the file exists), then:

```bash
skillchecker baseline write . --hosts spec,claude-code --reason "accepted when adopting skillchecker"
```

```yaml
entries:
- fingerprint: b9030964f42aa30b-1
  reason: accepted when adopting skillchecker
  id: host.claude-code.not-in-root
  path: .agents/skills/clean-skill/SKILL.md
```

Each entry holds the finding's fingerprint, the `--reason`, the `size` of a line or byte limit
finding (the largest it has, in any root), and its rule id and path as notes. `--reason` is
required and must not be blank, since a placeholder would hide every finding without saying
why. Give each entry its own reason where one applies; editing a reason does not change what
the entry hides.

It refuses, with exit `2`, a baseline file that exists and holds other text, unless `--force`
is given; `--force` replaces the whole file, so entries and reasons that are not rewritten are
lost. A file that already holds the same text is left as it is, so a second run with the same
arguments changes nothing and exits `0`. With `--config` and several roots, a shared baseline
gets the findings of every root. It refuses a config that names no baseline, a baseline whose
directory does not exist or that is not a regular file, one over 1 MiB, and, for a config in
the lint root, one outside the root.

After writing, it runs `lint` again with the same arguments, `repo.baseline-*` and every
severity included. When that run fails or reports any finding, such as when a linted file, a
link or the config itself reads the new file, it puts every file back as it was and exits `2`;
a file that changed since it wrote it, or that it cannot put back, is kept and named.
Like `lint`, it assumes the checkout does not change while it runs.

### Fingerprints of 0.8.0 and before

Up to 0.8.0 a fingerprint was 16 hex digits without `-N`, and it hashed the text of the
finding's line and the detail before masking. Anyone with such a fingerprint could find a
short value on that line, such as a 6-digit PIN, by trying values when the rest of the line
could be guessed ([design](docs/fingerprints.md)). No output prints one, SARIF included: its
`partialFingerprints` key is `skillchecker/v2`.

An entry with such a value is an error: `lint` exits `2` and names the entry's place in the
baseline, never its value. 0.9.0 to 0.9.2 still matched such entries, and their `skillchecker
baseline migrate` rewrote them; this release has no `baseline migrate`. To keep the reviewed
entries of a baseline that still holds old values, get every consumer of the baseline onto
0.9.x, install skillchecker 0.9.2 and run `skillchecker baseline migrate` with the roots, config
and hosts that CI's `lint` uses. Keep the entries it reports `rewritten as`. It exits `1` while
an entry is `not rewritten`: do what that line says (delete the entry, review the findings it
would also hide, or write the shown value by hand), and run it again until it exits `0`; then
commit the baseline and upgrade. To accept every current finding again instead, run
`skillchecker baseline write` with each root whose config names that baseline, the config and
hosts CI uses, a `--reason` and `--force`, which replaces the whole file and its reasons.
Either way, rotate any secret that a baselined line ever held: the history of the baseline
keeps the old values.

## Limitations

- Azure Pipelines output is tested for format only. Azure has no info issue type, so info
  findings print as plain log lines.
- Each host profile covers one version of the host.
- Outside a Git checkout (no `.git` at or above the lint root), kinds and location rules match
  the directory names above the lint root up to the file system root.
- The `strictyaml` parser mode accepts a comment followed by a block scalar whose header ends at
  NEL, U+2028 or U+2029, such as `a: #c` then `  |` and U+2028. strictyaml 1.7.3 fails on it
  while it keeps the comment for round trips ("overlap in comment"). The mode also rejects a few
  blocks with a tab that strictyaml accepts, most of them next to NEL, U+2028 or U+2029.
- A Claude Code plugin is recognised by its `.claude-plugin/plugin.json`, at or below the lint
  root. Skills of a plugin without one get a location warning, and so do skills that a
  marketplace entry adds. Of the manifest schema, only `name` and `skills` are checked, so a
  manifest that fails it on another field still loads its skills.
- `links-exist` skips fenced code, also in block quotes and list items, and code spans, but
  still reads indented code blocks as text (but reads no link reference definition in one, nor
  in a paragraph right after one), and HTML and autolinks too. It decodes no entity or numeric
  character reference in a target (`&amp;`), so such a target is looked up as written. It ends
  a block quote or list item at a line without its marker or indent (CommonMark continues a
  paragraph on such a lazy line, where a link reference definition cannot start), reads block
  quotes and list items nested more than 32 deep as text, and expands a tab only at the start
  of a paragraph, to tell a link reference definition from indented code.
- `links-exist` resolves a link one name at a time from the lint root, as Linux and macOS do on
  every OS: `..` goes to the parent of the folder reached so far, which a link in the root may
  have moved, and a name after a file fails. A target that goes above the root and back in
  gets the info finding, as does a name that is not one entry of a folder on that OS (with a
  NUL; on Windows with `\`, a drive or a trailing dot or space). A link in the root is followed
  as the OS follows it: on Windows `.` and `..` in its target are folded by name first, and a
  `/` in a relative target names no file. A link to an absolute path is inside only if that
  path starts with the root's real path, in the same case on every OS (a Windows drive or share
  in any case); another spelling of it, such as on a case-insensitive volume, gets the info
  finding. A Windows reparse point that stands for another name but is neither a symlink nor
  a junction, such as a WSL symlink, gets the info finding too.
  The check assumes the checkout does not change while it runs: a link swapped in during the
  run can send a lookup outside the root.
- Hermes keeps a legacy description over 60 characters when an edit leaves it unchanged. The
  linter cannot tell a legacy description from a new one, so it reports both; put a legacy
  one in the baseline.
- A rule's source URL is not fetched, so a dead link is not found.
- When a SARIF file is uploaded with GitHub's `upload-sarif` action, the action adds its own
  `primaryLocationLineHash` to each result: a hash of the first 100 characters of the file
  from the start of the finding's line, not counting spaces and tabs, which can run into the
  lines below. GitHub tracks alerts by it, and skillchecker cannot stop the action from
  computing it. Like the fingerprints of 0.8.0, it can confirm a guess of a short value on
  those lines ([design](docs/fingerprints.md#a-channel-outside-skillchecker)).
- On Windows, a baseline on another drive than the lint root has no path relative to the root,
  so its findings carry its absolute path. The tests of FIFOs and unreadable directories, and
  of links through a missing directory, are skipped on Windows; the other symlink tests are
  skipped only where creating a link needs a privilege the user lacks (no developer mode).
- `host.codex.agents-md-combined-max-bytes` counts the `AGENTS.md` files from the project root
  to each folder that holds one, inside the lint root only: when the Git root is above the lint
  root, the files between them are not counted, so a file they would cut is missed, and a file
  can be reported that fits once one of them leaves the next file only blank text to keep. It
  assumes a trusted project and Codex's defaults: `.git` as the only project root marker, no
  `project_doc_fallback_filenames`, and one selected environment.
- Of a Claude Code plugin manifest's schema, only `name` and `agents` are checked.
- A `*.instructions.md` in a skill folder outside `.github/instructions` is a `skill-file` and
  an `instructions` file, so the `vscode` host warns that it is not where VS Code loads
  instructions, as for one in any other folder. A kind's `exclude` cannot take it out of
  `instructions` without also taking out one in a `skills/<name>/` folder under
  `.github/instructions`, which VS Code loads.
- The `vscode` host checks `.claude/agents` files against VS Code's Claude agent format table,
  which gives no type to `skills`, `disallowedTools` or `mcpServers`, so their values are not
  checked. `model`, `permissionMode` and `memory` must be strings, but their values are not
  limited to the table's choices, since the Claude harness also takes others. A key that
  Claude Code documents but that table does not list gets an info finding.
- Without `target`, VS Code validates an agent with the schema of the selected harness, which
  a lint run cannot see, so the `vscode` host reports no field as unsupported. With an
  explicit `target`, it reports the VS Code format fields that target's schema does not
  accept. The reference names only some of them; the full per-target lists come from the VS
  Code source (microsoft/vscode at a0a27bd).
- The `vscode` host checks an agent's `mcp-servers` entries only with `target: github-copilot`,
  as VS Code does: the Local schema does not accept the field, and without `target` the
  selected harness decides. A server's values are read as YAML 1.1 values, so the spelling of
  its `timeout` (`0x1E` or `+30` for 30) is not checked.
- In `hooks`, each event must hold an array of action objects. With `target: github-copilot`,
  an action's `timeout` and `timeoutSec` are numbers above 0, and an `http` action needs an
  HTTP or HTTPS `url` with a host (HTTPS when it sets `allowedEnvVars`). Otherwise, as in
  Local, a timeout is a finite number or a string, and the commands in a matcher group
  (`{matcher, hooks: [...]}`) are checked one group deep. Event names, matcher patterns, the
  actions each event allows, and whether a Local timeout string holds a number are not checked.
- The `vscode` host does not model skill, agent or instructions locations added by settings
  (`chat.agentSkillsLocations`, `chat.agentFilesLocations`, `chat.instructionsFilesLocations`),
  by agent plugins or by extensions (`chatInstructions`); files there get a location warning
  that says how VS Code can still load them, and no other `vscode` finding unless `host-roots`
  declares their folder. It reads skills an extension contributes
  (`chatSkills`) only from a `package.json` inside the lint root, and does not check that a
  listed `SKILL.md` exists.
- The `vscode` host does not check Claude rules, the `.md` files under `.claude/rules`, which
  VS Code reads in the Claude rules format, or personal instructions in
  `~/.copilot/instructions`.
- The `text` parser, which the `vscode` host uses for instructions files, accepts anchors,
  aliases and tags; VS Code's own YAML parser does not support them.
- Not covered yet: Copilot in the cloud agent, Copilot rules for `SKILL.md` fields,
  `AGENTS.md` and `*.instructions.md` files, and skills in user home directories.

## Development

```bash
python -m venv .venv
.venv/bin/pip install -e ".[test]"
.venv/bin/python -m pytest -q
```

`tests/fixtures/repo` is a sample tree. `tests/fixtures/repo.expected.json` lists every
finding it must produce, and nothing else; `tests/fixtures/repo.output.<format>` holds the
output of each format with every host.

## License

Apache License 2.0. See [LICENSE](LICENSE).
