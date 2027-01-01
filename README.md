# skillchecker

A linter for agent skill files (`SKILL.md`) and agent context files. It checks each file
against the open [Agent Skills specification](https://agentskills.io/specification) and against
the rules of the hosts you target, such as Claude Code, GitHub Copilot and Codex. You can add
rules for your own repository.

All rules are data. Every rule has an id, a severity, a message and a `source` that links to
the document or code line it comes from. `lint` does not read your home directory or any
environment variable, so the same tree gives the same findings on every machine. (File kinds
and location rules also look at the names of the directories above the lint root, up to the
nearest one that holds `.git`, and whether one holds a `SKILL.md`, but read no file there.
Outside a Git checkout they look at none.)

It runs on your machine, as a GitHub Action, and in Azure Pipelines.

Status: preview. Install with `pip install skillchecker` or use the GitHub Action.

## Install

```bash
pip install git+https://github.com/yaooqinn/skillchecker
```

It needs Python 3.10 or later on Linux, macOS or Windows. It depends on PyYAML and jsonschema,
and on Python 3.10 on Tomli, to read TOML.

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

`skillchecker --version` prints the installed version, such as `skillchecker 0.28.0`, and exits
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
skillchecker: 19 files checked (14 skill, 1 skill-file, 2 agents-md, 2 agent); hosts: spec, claude-code, copilot, hermes; rule packs: none; 38 findings, 0 accepted by the baseline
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
 "findings": 38,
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

## Judge skills with a model

`skillchecker security --judge` asks one model whether each `SKILL.md` under one directory is
malicious or benign. A verdict is a hint for a reviewer, not a result. It exits `0` whatever the
verdicts are and `2` on an error, so a verdict never fails a build; an `unknown` is not a pass.

It is generally available from 0.23.0, on these measurements and within these limits
([General availability](docs/security-judge.md#general-availability)):

- **What was measured:** one configuration, the freeze at `6986667`: `copilot:gpt-6.2-astra`
  through the GitHub Copilot API, its frozen rubric, and `--judge-files all`. On the public
  skill-security benchmarks the project's protocol admits, it met the stated bar (recall of at
  least 66.7%, a charged false-positive rate of at most 15.4%, each `unknown` counted against the
  judge) on 14 of the 15 classes large enough to score. Pooled over the benchmarks not designated
  development data, overlapping folders included, recall was 1,143/1,231 (92.9%) and the charged
  false-positive rate 46/822 (5.6%)
  ([results](docs/security-judge.md#the-rerun-at-the-freeze-6986667)).
- **What it does not mean:** no result is held out; three of the benchmarks were used in
  development, and many folders of the others overlap the development data; each is one run of a
  hosted model whose weights are not pinned; part of one benchmark's gain was tuned for. The one
  miss: 18 of agent-skill-poisoning's 106 benign skills charged, above the 16 allowed (16 judged
  malicious, 2 `unknown`), all among the 26 whose URLs the dataset rewrote to a host named as an
  exfiltration canary. Encoded or obfuscated attacks are measured only where a
  benchmark labels them so, and a payload outside the judged text, such as a binary or content
  fetched when the skill runs, is never seen. Another model, and the default `--judge-files
  skill-md`, were not measured on these benchmarks.

By default it judges `SKILL.md` only, up to
64 KiB, and the report lists the other files of each skill as not judged. With `--judge-files
all`, the measured mode, it judges each `SKILL.md` with the other text files of its folder, at
most 64 KiB in all, and lists each file not judged with its reason (not text, not a regular file,
over the budget, or its `SKILL.md` not judged); no file is cut. The default stays `skill-md` so
that an upgrade does not send more of your files to a provider without your action.

With `--jury ENDPOINT:MODEL,ENDPOINT:MODEL`, opt-in, two juror models vote with the judge: each
is sent every text the judge is, with the same rubric, files and options, so a run makes three
times the calls, and a skill's verdict is the one at least two of the three give, else
`unknown` (an `unknown` vote counts for neither). The report records each vote. Measured with
`grok-4.7` and `mai-code-2` as jurors beside the judge above, the jury was right where the judge
alone was wrong on 25 of 433 folders and wrong where it was right on 2 (exact McNemar p =
5.6e-6); weighted to the benchmarks not designated development data, recall rose from 92.6% to
94.2% and the charged false-positive rate fell from 5.9% to 4.8%, with overlapping intervals
([Jury](docs/security-judge.md#jury)). A juror whose endpoint's host is not loopback needs
`--allow-remote`, as the judge does, and its provider is sent what the judge's is.

```bash
skillchecker security --judge ollama:llama3:8b --trusted-root . --out ../judge-run skills
```

Every judged `SKILL.md` is sent whole to the judge's endpoint, and with `--judge-files all` so
are the other text files of its folder that fit, such as scripts and configs, which can hold
more of your data than a `SKILL.md`, and the names of the files not shown; the provider's terms
decide what it keeps. An endpoint whose host
is not loopback needs `--allow-remote`. A loopback URL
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
- uses: yaooqinn/skillchecker@v0.28.0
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
      ref: refs/tags/v0.28.0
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
| `version` | `0.28.0` | The skillchecker version installed from PyPI. |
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
      "$venv/bin/python" -I -m pip install --quiet "skillchecker==0.28.0"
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
| `spec` | The [Agent Skills specification](https://agentskills.io/specification) at agentskills/agentskills@83021e2: required fields, field types and lengths, name format, name equal to the directory, known fields only, under 500 lines, no second frontmatter block at the top of the body. Like the reference parser (strictyaml), it reads every YAML scalar as a string and rejects flow style, anchors, aliases, tags, sibling mappings indented differently and a BOM before the frontmatter. |
| `claude-code` | The [Claude Code skills docs](https://code.claude.com/docs/en/skills): the `.claude/skills` root, plugin skills and the frontmatter reference. The [subagents docs](https://code.claude.com/docs/en/sub-agents): the `.claude/agents` root and its subfolders, the subagent files Claude Code skips (no name or description, a bad name, frontmatter that is not closed or does not parse), and the frontmatter fields and values. The [plugin components docs](https://code.claude.com/docs/en/plugins/components#agents): the subagents a plugin loads (its `agents/` folder, or the files its manifest's `agents` key lists), with the fields a plugin subagent ignores, unknown fields, a name over 256 characters or with `:`, and frontmatter that is not closed or does not parse. |
| `copilot` | [GitHub Copilot CLI](https://docs.github.com/en/copilot/how-tos/copilot-cli/customize-copilot/add-skills) 1.0.121: skill roots, custom agent roots and fields, and the user-level locations of skills, agents and instructions files that the config names (`user-dirs`). The [CLI plugin reference](https://docs.github.com/en/copilot/reference/copilot-cli-reference/cli-plugin-reference): the skills and agents a plugin loads, and the fields of the manifest it reads ([design](docs/copilot-plugins.md)). The [CLI command reference](https://docs.github.com/en/copilot/reference/copilot-cli-reference/cli-command-reference#skill-frontmatter-fields): required string `name` and `description`, name format and length, description length, the types of the other skill fields. The [custom instructions docs](https://docs.github.com/en/copilot/how-tos/copilot-cli/customize-copilot/add-custom-instructions): `*.instructions.md` locations, a required `applyTo` and the `excludeAgent` values ([sources](docs/copilot-rules.md)). The [MCP server pages](https://docs.github.com/en/copilot/how-tos/copilot-cli/customize-copilot/add-mcp-servers): in the `.mcp.json`, `.github/mcp.json` and `.copilot/mcp-config.json` files it reads, and the file a legacy plugin manifest's or a marketplace entry's `mcpServers` names (under `mcpServers` or in the bare format), and in a legacy plugin manifest's or a marketplace entry's inline `mcpServers`, a server whose `tools` list holds `"*"` (info), and a file that is not a JSON object ([design](docs/mcp-config.md)). |
| `vscode` | GitHub Copilot in VS Code: the [Agent Skills reference](https://code.visualstudio.com/docs/agents/reference/agent-skills-reference) (skill roots and skills an extension lists in `chatSkills`, the personal skill folders that the config names (`user-dirs`), required non-empty string `name` and `description`, name format and length, name equal to the directory (a warning: VS Code 1.151.1 loads such a skill from a skill folder), description length) and the [custom agent file reference](https://code.visualstudio.com/docs/agents/reference/custom-agent-file-reference) (agent roots, field types and values, the `github` toolsets array and permissions map, the server definitions in `mcp-servers` for `target: github-copilot`, the event names and action arrays in `hooks` by target, `description` for `target: github-copilot` (info without a `target`), the deprecated `infer`, fields an explicit `target` does not accept; in `.claude/agents`, the Claude agent format: its required `name` and `description` and its own fields) and the [custom instructions reference](https://code.visualstudio.com/docs/agents/reference/custom-instructions-reference) (`*.instructions.md` locations and fields, and the anchors, aliases and tags that VS Code's YAML parser reads as text). |
| `codex` | OpenAI Codex CLI 0.166.0, as recorded in the [NVIDIA SkillEvaluator](https://github.com/NVIDIA/SkillEvaluator) v1.3.1 Codex profile: roots, BOM, repeated keys, description rules, ignored fields. The [Codex skills docs](https://learn.chatgpt.com/docs/build-skills#where-codex-loads-local-skills) and the Codex 0.166.0 source: the roots in any folder of the tree, a `SKILL.md` directly in a root, and the hidden folders the scan skips. OpenAI's [plugin packaging docs](https://developers.openai.com/plugins/build/plugins): the skills a Codex plugin loads ([design](docs/codex-plugins.md)), and the [manifest field tables](https://developers.openai.com/plugins/deploy/submission#manifest-fields): the fields of the manifest it reads. For `AGENTS.md`, the Codex 0.174.0 source and the [AGENTS.md guide](https://learn.chatgpt.com/docs/agent-configuration/agents-md): the 32 KiB default size budget, empty files, and an `AGENTS.override.md` in the same folder. |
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
share runs once, or once for each way they read it where a `.json` file is of a Markdown kind
and of another kind (below). The order of the kinds does not matter (#32).
The defaults:

| Kind | Glob |
|---|---|
| `skill` | `**/SKILL.md` (any `SKILL.md`; each host's location rule says whether it loads from there) |
| `agent` | `**/*.agent.md`, and any `*.md` under `.github/agents` or `.claude/agents` |
| `agents-md` | `**/AGENTS.md` |
| `skill-file` | `**/skills/*/**`, and `{skill-folder: files}`: any file in or below a folder of the lint root that holds a `SKILL.md` (the other files of a skill), but not a `SKILL.md`, nor a `*.instructions.md` under `.github/instructions` |
| `instructions` | `**/*.instructions.md` (VS Code and Copilot custom instructions files), but not under `.claude/rules` |
| `plugin-agent` | `{claude-plugin: agents}`: any file a Claude Code plugin loads as a subagent |
| `plugin-manifest` | `{copilot-plugin: manifest}`: the `plugin.json` Copilot CLI reads as the manifest of a plugin |
| `codex-plugin-manifest` | `{codex-plugin: manifest}`: the `plugin.json` Codex reads as the manifest of a plugin |
| `claude-plugin-manifest` | `{claude-plugin: manifest}`: each `.claude-plugin/plugin.json`, the manifest Claude Code reads for a plugin |
| `claude-plugin-marketplace` | `**/.claude-plugin/marketplace.json`: the marketplace file Claude Code reads in a folder |
| `plugin-marketplace` | `{copilot-plugin: marketplace}`: the marketplace file Copilot CLI reads in a folder |
| `mcp-config` | `**/.mcp.json`, `**/mcp.json`, `**/mcp-config.json`, `**/.codex/config.toml`, `{copilot-plugin: manifest}`, `{claude-plugin: manifest}` and `{copilot-plugin: marketplace}`, `**/.claude-plugin/marketplace.json`, and `{copilot-plugin: mcp-servers}`, `{claude-plugin: mcp-servers}` and `{codex-plugin: mcp-servers}`: the files that declare MCP servers ([design](docs/mcp-config.md)) |

A non-empty `kinds` map in the config replaces this list, and its files get every kind of it
that matches them too: a map that once relied on its order to keep a file out of a later kind,
such as `docs: ["**/*.md"]` after `skill`, needs that kind to exclude it (`docs: {globs:
["**/*.md"], exclude: ["**/SKILL.md"]}`). `**/` matches any number of directories,
`**` matches anything, and `*` matches within one path segment.
A kind can also exclude paths: `{globs: [...], exclude: [...]}` in place of its list of globs. A
file has the kind when its path, from the root or from a directory above it up to the Git root
(as for `in-root` roots, under [Add a repository rule](#add-a-repository-rule)), matches one of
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
other globs leave out only in part, such as `docs` for `docs/*`. Nor does it enter a folder,
or report such a link unless a kind matches its name, when no kind could match a path below
it, such as `.venv` when each kind's own `exclude` has `.venv/**`. A kind's globs could match
below a folder unless the folders they start with lie elsewhere (`docs/**/*.md` cannot match
below `.venv`); `**/SKILL.md` matches below any folder, and so may a plugin's subagents and the
files of a skill folder. So with the default kinds, only a top-level `exclude` keeps the walk
out of `.venv` or `node_modules`.

`{claude-plugin: agents}` in a kind's list is not a glob. It stands for the files that a Claude
Code plugin inside the lint root loads as subagents. A plugin is a directory of the lint root that
holds `.claude-plugin/plugin.json` as a regular file inside the root, or that a marketplace entry
adds (below). Its manifest is read, up to
1 MiB and once per run (a `claude-plugin-manifest` file is read once more to be checked). The
plugin's subagents are the paths its `agents` key lists, which must
start with `./`. A path that resolves outside the plugin, a link included, is dropped, as is one
whose link leaves the lint root; one the OS cannot resolve, such as a dangling link, is kept, and
reported as not checked. Without the key, they are every `*.md` under its `agents/` folder. A
manifest that Claude Code does not install loads no subagent: one that is not a JSON object, has
no `name` that keeps the name rules (below), or has an `agents` value that is not a path or a
list of such paths. Nor does
one that repeats a key, whose subagents skillchecker does not load, though no page says what
Claude Code does with it (below).

`{skill-folder: files}` in a kind's list is not a glob either. It stands for every file in or
below a folder of the lint root, the root itself included, that holds a `SKILL.md`, as the
[Agent Skills specification](https://agentskills.io/specification) counts every file beside
`SKILL.md` as part of the skill ("Directory structure"). A folder holds a `SKILL.md` when a walk
of it lists one among its files, a dangling link included. Folders above the lint root are not
looked at, so a folder of skills linted as the root, such as a copy of `~/.copilot/skills`,
gets the same `skill-file` files inside a Git checkout and outside one.

`{copilot-plugin: manifest}` is not a glob either. It stands for the one `plugin.json` that
Copilot CLI reads as the manifest of each Copilot CLI plugin inside the lint root, installed or
not: the root `plugin.json` when it targets Agent Plugins or cannot be read as JSON, else the
first of the four manifest locations it checks (see `plugin-skills: copilot` below). A
`plugin.json` that an earlier location shadows, or an Agent Plugins manifest outside the plugin
root, which Copilot CLI does not read as one, is none. `{codex-plugin: manifest}` stands for the
one that Codex reads, in the same way: the root `plugin.json` when it targets Agent Plugins or
cannot be read as JSON, else `.codex-plugin/plugin.json` (see `plugin-skills: codex` below).
`{claude-plugin: manifest}` stands for each `.claude-plugin/plugin.json`, the manifest Claude Code
reads. `{copilot-plugin: marketplace}` stands for the marketplace file Copilot CLI reads in each
folder of the lint root: the first of `marketplace.json`, `.plugin/marketplace.json`,
`.github/plugin/marketplace.json` and `.claude-plugin/marketplace.json` that is a regular file
inside the root; the folders `.plugin`, `.github/plugin` and `.claude-plugin` belong to the folder
above them. `{copilot-plugin: mcp-servers}`, `{claude-plugin: mcp-servers}` and
`{codex-plugin: mcp-servers}` stand for the files that the `mcpServers` of a manifest the host
installs a plugin by names, by a path that ends in `.json`, by that host's path rules, each
file at each path ending in `.json` that the walk lists it at below the plugin, or for a
Copilot CLI marketplace entry below the marketplace's folder, after the links of the path are
followed, as the hosts follow them, though never out of the lint root, and for such an entry
only where the file resolves inside the plugin
([design](docs/mcp-config.md#links-in-a-named-path)): for Copilot CLI, a legacy manifest's string path, with or without
`./`, with no `..` name and no backslash, and not absolute, or such a path of an entry of that
marketplace file, from the folder its `source` names, below the marketplace's
`metadata.pluginRoot` if it has one, for a source folder that holds a legacy
plugin, or no manifest, and no MCP configuration of its own; for Claude Code, a path, alone or
in a list, that starts with `./` and has no `..` name, not a bundle (`.mcpb`, `.dxt`) nor a URL;
for Codex, a compatibility manifest's string path that starts with `./` and has no `..` name (see
[design](docs/mcp-config.md#files-in-scope)). A file whose name ends in `.json` is read
as one JSON value rather than as Markdown with YAML frontmatter: its object is what a schema
checks, a key repeated in one object keeps its last value and is what a `duplicate-keys` rule
reports, and JSON that is not an object is a parse error, which a `frontmatter-parses` rule
reports. A file of the kind `skill`, `agent`, `agents-md`, `instructions` or `plugin-agent` is
not: the hosts read such a file as Markdown whatever its name (#339). A `.json` file of one of
these kinds and of another kind, such as a plugin manifest that a config also makes an `agent`,
is read both ways, as each kind's reader reads it: the checks of the Markdown kind read the
Markdown, the checks of the other kind, a host's manifest checks included, read the JSON value,
and a repository rule of both kinds runs on each (#391, #394). A file of a kind that a
plugin check gives is read to decide its kind only when no `exclude` of that kind leaves it out.

A file of the kind `mcp-config` is read as JSON with comments (`//` and `/* */`) and trailing
commas, whatever its name, which Copilot CLI accepts in its workspace MCP files and VS Code in
its configuration files; the comments keep their lines. A plugin manifest is read as strict
JSON, as the hosts read it; a `plugin.json` that a manifest or a marketplace entry names in
`mcpServers` is also a file a manifest names, and the `mcp-config` kind reads it as one, with
comments ([design](docs/mcp-config.md#a-named-file-called-pluginjson)). A file's MCP servers are the members of the object under `mcpServers`,
else under `servers` (VS Code's editor-managed format, which Copilot CLI does not read), else,
in a `.mcp.json`, a `.github/mcp.json` or a file a plugin's manifest names, of the file's own
object: the bare format, in which each key is a server. A plugin manifest declares servers only
under `mcpServers`, a Claude Code manifest also as a list of paths and server maps, and an Agent
Plugins manifest none. The `mcp-unpinned-package` check leaves a server out only where Claude
Code replaces it with a later definition of its name in each installation that loads it, and
no other host loads its file ([design](docs/mcp-config.md#claude-codes-merge-of-a-plugins-sources)).
A file named `marketplace.json` also declares the servers of its
entries: the members of each `mcpServers` object in its `plugins` list, which the `security`
pack reads in every entry, also in a list of paths and server maps, and the `copilot` host's
`plugin-marketplace` rule in an entry Copilot CLI uses, that of an object source, such as a
GitHub repository, or of a source folder holding a legacy plugin, or no manifest, that ships no
MCP configuration of its own; each `.claude-plugin/marketplace.json`, which Claude Code reads,
is also of the `mcp-config` kind
([design](docs/mcp-config.md#a-marketplace-entrys-servers)). A file of the kind whose name ends in `.toml`, such as Codex's
`.codex/config.toml`, is read as TOML instead, with Python's `tomllib` (Tomli on Python
3.10), and its servers are the tables under `mcp_servers`; of the shipped rules, only
`security.mcp-unpinned-package` and `security.mcp-literal-credential` read them
([design](docs/mcp-config.md#codexs-configtoml)).

To decide what a plugin loads, a plugin manifest that repeats a name in an object, at any
depth, such as `{"name": "p", "skills": "./a", "skills": "./b"}`, is read as one that cannot be
read as JSON, for every plugin format. JSON leaves it to each reader: "When the names within an
object are not unique, the behavior of software that receives such an object is unpredictable.
Many implementations report the last name/value pair only. Other implementations report an
error or fail to parse the object" ([RFC 8259](https://www.rfc-editor.org/rfc/rfc8259#section-4),
section 4), and no host's docs say what its reader does (#358). So which files a plugin loads
does not depend on which value counts: it loads what it would with a manifest that is not
JSON. That is skillchecker's choice, not a host's documented behaviour. Each host's manifest
kind reports the repeat in a manifest that is a JSON object as its
`plugin-manifest-duplicate-key` warning; one that is not an object gets its `plugin-manifest-json`
finding only. Two names count as one once their escapes are read, as `"a"` and `"\u0061"`. As
with a manifest that is not JSON, one that repeats a key is the manifest of its plugin even
where it targets Agent Plugins outside the plugin root, such as a `.codex-plugin/plugin.json`
with an Agent Plugins `$schema`, which is otherwise none: no part of it is read, `$schema`
included. A
Claude Code marketplace file that repeats a key adds no plugin, as a manifest that repeats one
installs none (below); the `security` pack still reads the servers its entries declare inline,
with the last value of a repeated key, as it reads every file of the `mcp-config` kind, and
replaces none of them. Of the
marketplace file Copilot CLI reads, one that repeats a key names no MCP file, as a manifest
that repeats one loads none; the servers its entries declare inline are read with the last
value ([design](docs/mcp-config.md#a-marketplace-entrys-servers)).

A `.claude-plugin/marketplace.json` that is a regular file inside the lint root makes its folder
a marketplace root, and is read up to 1 MiB, once per run (a file of the
`claude-plugin-marketplace` kind is read once more to be checked). Each entry of its `plugins`
list adds
a plugin when the entry has a `name` and a relative-path `source`: `.` or a path that starts with
`./`, or a bare name (no `/`) under `metadata.pluginRoot`, resolved from the marketplace root. A
source with a `..` name, a backslash, or a link that leaves the marketplace root adds none, nor
does an object source (`github`, `url`, `npm` and the like), whose files are not in the tree.
Names must be ones Claude Code can install: letters, digits, `.`, `_` and `-`, starting with a
letter or digit. A file that is not JSON, that repeats a key, or that is not an object with such
a `name` (without `..`, not
a JavaScript object member such as `constructor`, not a name Claude Code keeps for plugins from
no marketplace (`inline`, `builtin`, `skills-dir`, `synced`) or `claude-plugin-test`, and not
starting with `claudeai-`), an `owner` with a non-empty `name`, and a `plugins` list, adds no
plugin; nor does an entry whose `strict` is not a boolean or whose `skills` or `agents` is not a
`./` path without a `..` name (or `.` for `skills`) or a list of them. Without
its own `plugin.json`, the plugin's manifest is the entry.
With one, the entry adds nothing when Claude Code installs no plugin by `plugin.json`: it does
not stand in for a `plugin.json` that is there. Otherwise the entry's `skills` and `agents` are
added to those of `plugin.json`, unless the entry
sets `"strict": false`: then an entry that also sets `commands`, `agents`, `skills`, `hooks`,
`outputStyles` or `themes` conflicts with `plugin.json` and adds nothing, while `plugin.json`
alone still loads its own. An entry whose source is the marketplace root and that lists
`skills`, for a plugin without `plugin.json`, loads only those: the plugin's `skills/` folder is
not scanned. A plugin's skills and subagents are those of any of its manifests. See
the [marketplace reference](https://code.claude.com/docs/en/plugins/marketplace-reference).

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

A file that is not UTF-8 text is treated as binary: text rules skip it, and a file whose
frontmatter rules apply gets a parse error at its first byte that is not UTF-8. A NUL byte is
UTF-8 text, and hosts read a file that holds one: it is a character of its line to every rule,
such as the [security rule pack](#security-rule-pack)'s, and only a parser that reads it stops
at it. YAML allows no NUL, so one in the frontmatter is a parse error where a host's parser
reads it (not on a directive line that the `text` parser skips: [Add a host](#add-a-host)); one
in the body stops no frontmatter check, as in the reference parser of the `spec` host, which
parses only the frontmatter.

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
error does not report it. For a file of two kinds this holds for each kind. A `.json` file of a
Markdown kind and another kind is read with a YAML parser for the one and as JSON for the other
([Files it checks](#files-it-checks)), so one host, or the repository rules, can meet two
errors there, and a rule that reports one of them does not report the other; an error that
comes before either parser, such as a byte that is not UTF-8, is one error to both.

YAML reads some keys as another type than a string, such as `1`, `true` or `null`. A schema
pattern (`patternProperties`) cannot be matched against such a key, so a schema check that meets
one reports only `repo.schema-unchecked` (an error), once for the file, however many schemas
stop. It names no key and keeps no other finding of that check, since which key a schema meets
first, and what it finds before, can change from run to run. Quote such keys to have them
checked. A schema check that recurses past Python's recursion limit on a deeply nested value,
such as `const` comparing a value nested hundreds deep, stops too: it reports
`repo.not-checked` (an error) for the file in place of that check's other findings.

Like the reference parser, the frontmatter ends at the first later line that is `---`, even
when that line was meant as a thematic break in the body. So a second frontmatter block, such
as an upstream `SKILL.md` appended after a short header, is body text: the specification calls
what follows the frontmatter the Markdown body, and its reference parser keeps it as such
([`parser.py`](https://github.com/agentskills/agentskills/blob/83021e2be457a9b6679148719c1f6074f0ad975e/skills-ref/src/skills_ref/parser.py#L45-L50)).
`spec.second-frontmatter` (a warning) reports a body that opens with one, after blank lines:
a `---` line, lines that read as a YAML mapping with a key, and a `---` line. If its keys are
meant as fields, merge them into the first block. A thematic break followed by plain prose,
such as `Read this first.`, is a string, not a mapping, and is not reported; `Note: read this
first.` is a mapping to YAML and is. Such a block further down the body is not reported. Its
fingerprint hashes a fixed text, and a file gets at most one.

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
as `YAML error at line 4, column 10`; a `frontmatter-parses` repository rule with
`redact: true` shows neither. A finding's fingerprint hashes its text as masked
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
  hermes: ["staged/*/SKILL.md"]
user-dirs:               # folders that are a host's user locations, see below
  "~/.copilot/skills": [".copilot/skills"]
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
loads files for the user, when `user-dirs` has no key for that place. Then the host's in-root
rules accept the files there, and its other rules check them.
The globs match the path from the lint root and from each directory above it up to the Git
root, as `in-root` roots do, not the path from the config's directory. Other hosts' findings
do not change, and a file that matches no root gets the same finding as without the key,
fingerprint included. A host that is not a known profile, or a glob that is absolute, names a
drive or has a `..` name, is a config error.

`user-dirs` says which folders of the lint root are user locations: folders outside any
repository where a host loads files for the user, named as the host's docs name them.
skillchecker does not read your home folder or environment variables, so the config states
this. Each key is a location, and its value lists the folders that are that location, as globs
that match a whole folder path below the lint root (`.` is the root itself). A repository that
keeps its skills in `.copilot/skills/<name>/SKILL.md` and copies that folder to
`~/.copilot/skills` declares `"~/.copilot/skills": [".copilot/skills"]`; a CI job that lints a
copy of `~/.copilot/skills` as the root declares `"~/.copilot/skills": ["."]`, and one that
lints a home folder that a setup script filled declares `"~": ["."]`. Then each `in-root` rule
that lists the location under `user-roots` accepts the files of its layout there, matched from
the lint root only, and the host's other rules check them. The keys only add locations: the
project roots still match in any folder. The `copilot` host lists these
([sources](docs/copilot-rules.md#user-level-locations)):

| Key | Files Copilot CLI loads there |
|---|---|
| `~/.copilot/skills`, `~/.agents/skills`, `$COPILOT_SKILLS_DIRS` (a folder of that list) | `<name>/SKILL.md` |
| `~/.copilot/agents` | any agent file, at any depth |
| `~/.copilot/instructions`, `$COPILOT_CUSTOM_INSTRUCTIONS_DIRS` (a folder of that list) | `*.instructions.md`, at any depth |

The `vscode` host lists `~/.copilot/skills` and `~/.agents/skills`, with `<name>/SKILL.md` in
each: the personal skill folders that the Copilot harness of VS Code 1.151.1 reads
([capture](docs/eval-trigger-vscode.md)). It lists no `~/.claude/skills`, which that harness
does not read.

A key may also be a folder above these: `~` for a home folder, and `~/.copilot` for that
folder or the one `COPILOT_HOME` names. A key that is none of these for any loaded host profile
or repository rule, or a folder that is absolute, names a drive or has a `..`, `.` or empty name
(but `.` alone), is a config error. The findings of a host that lists no location at or below a
key the config names do not change.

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
| `text-absent` | Lines that match a regular expression. With `redact: true`, a finding shows only `***` and the match length, plus the first 4 characters when the match has 12 or more, such as `'skc_***' (30 characters)`: use it when a match can hold a credential. Other checks mask the frontmatter text they quote this way ([Frontmatter text in findings](#frontmatter-text-in-findings)). An optional `prefilter`, a regular expression, limits the search to the lines it matches: it loses no finding when it matches every line `pattern` matches, such as text that each match holds, and can save time when it costs less than `pattern` and leaves out most lines. A line that `pattern` matches and `prefilter` does not is not reported. |
| `max-lines` | Files longer than `max` lines. |
| `in-root` | Files whose path matches none of the `roots` globs. The globs are matched against the path from the root and from each directory above it, up to the nearest directory that holds `.git` (the root included), so linting `.agents/skills` or a single skill directory keeps the location, and a checkout inside another tree's folder does not count as inside it. Outside a Git checkout (no `.git` at or above the root, nor above the folder a linked root leads to), only the path from the root counts, as a host outside a repository reads only its working directory, so a tree such as a `git archive` export is judged by its own folders wherever it sits. An optional `plugin-roots` also accepts a file at one of those globs below a Claude Code plugin of the lint root: a directory that holds a plugin manifest, `.claude-plugin/plugin.json`, as a regular file inside the root (of any size: it is not read), or that a marketplace entry adds (see `{claude-plugin: agents}` above), unless Claude Code scans no `skills/` folder of that plugin. An optional `extension-contributes: chatSkills` also accepts a file that a VS Code extension lists (below). An optional `settings`, the name of a VS Code setting, also accepts a file in a location that setting adds in workspace settings (below). With `plugin-skills` or `plugin-agents` set to a plugin format, `claude-code`, `copilot` or `codex` (skills only), it also accepts a `SKILL.md` or an agent that such a plugin loads (see below); `plugin-skills: true` means `claude-code`. An optional `skip-dirs` lists folder names, as globs (`.*` for every hidden folder), that the host's scan skips: a file below such a folder between the start of a root, the folders before the glob's first wildcard, and the file is not loaded from that root; for a glob that starts with `**/` and folders, such as `**/.agents/skills/*/SKILL.md`, in `roots`, `host-roots` or `user-roots`, a root starts at those folders at each place the path holds them with the rest of the glob matching below. A glob with no folder before its first wildcard, such as `**/SKILL.md`, may match from several of these directories; when the root's own path is inside a Git checkout, it is then judged from the outermost, so linting a folder keeps the skipped folders above it. An optional `support-dirs` lists folders the scan skips only directly inside a folder that holds a `SKILL.md` (any entry of that name but a folder, also one above the lint root). Both apply to `host-roots` too. An optional `user-roots` maps a user location, `~/...` or `$NAME`, to globs from it: it also accepts a file at one of those globs in a folder that the config's `user-dirs` names that location or a folder above it, matched from the lint root only (see [Configure a repository](#configure-a-repository)). |
| `name-matches-dir` | A `field` (default `name`) not equal to the parent directory (the root's name for a file at the root). An empty value is skipped. |
| `field-pattern` | A `field` that does not match `pattern` (a Python regular expression, searched). |
| `field-max-length` | A `field` longer than `max` characters. |
| `field-true` | A `field` that is `true` or the string `true`, unless the YAML file `unless.file` next to the file holds `unless.equals` at `unless.path`. `unless.file` is a path from the file's folder with names joined by `/`, such as `agents/openai.yaml`: not rooted, and with no `\` or `:`. |
| `frontmatter-present` | A file whose first line is not `---`. With `allow-bom: false`, also a UTF-8 BOM before the `---`. |
| `frontmatter-closed` | Frontmatter with no closing `---`. |
| `frontmatter-parses` | Frontmatter that is not a valid YAML mapping. The finding adds the parser's message or the error's line and column to its message, masked as [Frontmatter text in findings](#frontmatter-text-in-findings) says, or for a file that is not text, the byte that stops it, such as `not UTF-8: byte 0xff`; with `redact: true`, it adds none of these, and only its line number tells where the error is. |
| `duplicate-keys` | A frontmatter key that appears twice in one mapping. |
| `anchors-aliases-tags` | Each anchor (`&a`), alias (`*a`) and tag (`!t`, `!!str`) in the frontmatter, at its own line, for a host whose YAML parser has none of them: each that PyYAML's scanner reads where VS Code's scanner ([yaml.ts](https://github.com/microsoft/vscode/blob/a0a27bd31de88356f7d2987455c630a646d66462/src/vs/base/common/yaml.ts#L216-L945)) reads text of a key or a value, not a comment, a quoted or block scalar, a directive line or what follows a second `---`. Where PyYAML's scanner stops, at an error or past 100 levels of nesting, it goes on from the next line. |
| `links-exist` | Relative Markdown links in the body, outside code blocks (fenced or indented) and code spans, whose target inside the lint root does not exist. It reads the blocks of the body as CommonMark 0.31.2 does, lazy continuation lines and tab stops included, with the exceptions under [Limitations](#limitations), and decodes a target's backslash escapes and entity and numeric character references (`&amp;`, `&#35;`) before the lookup. Inline links (`[text](target)`) and reference links (`[text][label]`, `[label][]`, `[label]`) count, and images too. A reference link takes the target of the first link reference definition (`[label]: target`) with its label anywhere in the body, labels compared as CommonMark 0.31.2 compares them (case-folded, runs of spaces as one). It is reported at the line of the `]` that closes its text. A target outside the root is not looked up and gets one `repo.link-outside-root` finding (info) per link: one that leaves the root by `..` or through a link in the root, or that is rooted on Linux, macOS or Windows (`/x`, `\x`, `c:x`, `\\server\share`), even once decoded. |
| `bom` | A file that starts with a UTF-8 byte order mark. |
| `symlink` | A file that is itself a symbolic link (a linked folder on its path does not count). |
| `body-present` | Closed frontmatter with nothing but whitespace after it. |
| `second-frontmatter` | A body that opens, after blank lines, with a `---` line, lines that PyYAML reads as a mapping with at least one key, and a `---` line: a second frontmatter block, whose keys are body text. A thematic break followed by plain prose is not a mapping; prose with a colon, such as `Note: x`, is. |
| `text-present` | A file that is empty or holds only whitespace: Unicode White_Space, as Rust's `str::trim()` strips it (not a BOM). An optional `budget`, with the `max`, `names` and `markers` of `chain-max-bytes`, leaves out a file that the host loads because the budget left before it cuts it inside a character, whose part decodes to U+FFFD. |
| `max-bytes` | A file larger than `max` bytes. |
| `chain-max-bytes` | A file that a host reads after others, one per folder from a project root down to the file's folder, and cuts or skips because they leave less than its size of a budget of `max` bytes. In each folder the host reads the first of `names` that is a regular file; the project root is the nearest folder at or above the file's that holds one of `markers` (any entry, links followed; in the lint root, a link whose target leaves it counts, as where it leads is not looked up), and without one only the file's folder is read. A file is cut to the bytes left and loaded, using them, only when the text it keeps is not blank (Rust's `str::trim()`); once nothing is left, the next files are skipped unread. The finding shows the whole bytes of the files loaded on the way, its own included. A file over `max` alone, a blank one, or one that another of `names` in its folder replaces, is not reported; a blank file of at most `max` bytes that is cut inside one of its characters is, as the part kept decodes to U+FFFD and is loaded. Folders above the lint root are not read: a marker there starts the count at the root. |
| `sibling-absent` | A file with a regular file named `file` next to it (it is not read). `file` is a file name, not a path. |
| `mcp-unpinned-package` | In a file that declares MCP servers (`mcp-config`, [read so](#files-it-checks)), a server that starts `npx`, `npm exec`, `bunx`, `pnpm dlx`, `yarn dlx`, `uvx`, `uv tool run`, `pipx run` or `dnx` on a package spec with no exact version, or on a Git source with no ref, or `docker run` or `podman run` on an image with no digest, also inside a POSIX shell's `-c` string or after `cmd /c` when that string is one simple command; a string in another form that names a launcher is reported as `repo.not-checked` ([design](docs/mcp-config.md#how-a-launcher-is-read)). Servers under `mcpServers`, else `servers`, else the bare format; in a TOML file, under `mcp_servers`; in a file named `marketplace.json`, also those each entry of its `plugins` list declares inline, also in an entry's list of paths and server maps; not a server Claude Code replaces with a later definition of its name in each installation that loads it, unless another host loads its file ([design](docs/mcp-config.md#claude-codes-merge-of-a-plugins-sources)). |
| `mcp-all-tools` | In such a file, a server with a `command` or a `url` whose `tools` list holds `"*"`, as Copilot CLI reads it: under `mcpServers` or in the bare format, not under `servers`; in a file named `marketplace.json` read as JSON, as the `plugin-marketplace` kind reads it, only the servers of an entry Copilot CLI uses; read as JSON with comments, as the `mcp-config` kind reads it, not its entries' servers. |
| `mcp-literal-credential` | In such a file, a value of a server's `env`, `headers` or `http_headers` (Codex's name for headers) that holds a credential as written ([design](docs/mcp-config.md#a-credential-in-env-or-headers)), in each server the file writes: under `mcpServers` and `servers`, else the bare format, in a manifest's list, in each entry of a file named `marketplace.json`, and in TOML under `mcp_servers`, also one a host would replace or leave out. The detail names the field and the credential's shape, never the server, the key or the value. |

With `extension-contributes: chatSkills`, `in-root` also accepts a file that an entry of
`contributes.chatSkills` names in a `package.json` in a directory of the lint root at or above
the file. As in VS Code, the entry's `path` is joined to that directory (a leading `/` stays
inside it), normalized and compared with the file's path without following links; a path
that resolves outside the directory names no file below it. A `package.json` counts as none
when it is not a regular file inside the root, is over 1 MiB, is not JSON (`NaN` included), or
has no string `engines.vscode`, without which VS Code does not load the extension. An entry
whose `when` is `false` is never enabled; any other `when` counts as possibly true. Each
`package.json` is read once per run.

With `plugin-skills: claude-code` (or `true`), `in-root` reads the plugin's manifests (its
`plugin.json` and the marketplace entries that add it, as for `{claude-plugin: agents}`), each up
to 1 MiB and once per run (a `claude-plugin-manifest` file is read once more to be checked), and
accepts a `SKILL.md` that any of them loads:

- in a folder that the manifest's `skills` key lists, or one folder below it. A listed path
  starts with `./`, or is `.` for the plugin root; one that resolves outside the plugin, a link
  included, or whose link leaves the lint root, is dropped;
- at the plugin root, when the plugin has no `skills/` folder and the manifest no `skills` key.
  A `skills` link whose target leaves the lint root counts as a folder, as where it leads is
  not looked up.

A manifest that Claude Code does not install adds no skill: one that is not a JSON object, has no
`name` that keeps the [name rules](https://code.claude.com/docs/en/plugins/manifest-reference#name),
or has a `skills` value that is not a path or a list of such paths. A name keeps them when it is
a non-empty string with no space (U+0020), control character (U+0000 to U+001F, U+007F to
U+009F) or bidirectional-formatting character (U+200E, U+200F, U+202A to U+202E, U+2066 to
U+2069), the rules that Claude Code 2.1.357 held both when it installed a plugin from a
marketplace and with `--plugin-dir`. Nor does one
that repeats a key, whose listed skills and plugin-root `SKILL.md` skillchecker does not load,
though no page says what Claude Code does with it. The skills in the folders of the plugin's
`skills/` folder (`skills/*/SKILL.md`), which the plugin's presence decides, load in either
case, unless Claude Code scans no `skills/` folder of the plugin (see `plugin-roots` above).
The `claude-code` host accepts them through its check's `plugin-roots`, not `plugin-skills`, so
a rule with `plugin-skills` alone accepts them only where the manifest lists them. A `SKILL.md`
directly in `skills/` loads from the plugin only where its `skills` key lists it.

With `plugin-skills: copilot` or `plugin-agents: copilot`, `in-root` accepts a file that a
Copilot CLI plugin inside the lint root loads, as the
[CLI plugin reference](https://docs.github.com/en/copilot/reference/copilot-cli-reference/cli-plugin-reference)
documents it ([design](docs/copilot-plugins.md)). A folder is such a plugin when it holds one of
`.plugin/plugin.json`, `plugin.json`, `.github/plugin/plugin.json` or
`.claude-plugin/plugin.json` as a regular file inside the root, and Copilot CLI installs it by
its manifest, read up to 1 MiB and once per run for both plugin formats (a `plugin-manifest`
file is read once more to be checked):

- a root `plugin.json` whose `$schema` is the Agent Plugins 1.0.0 or 1.1.0 identifier comes
  first. It is the manifest if it passes the specification's rules: a name of 1 to 64 of `a-z`,
  `0-9`, `-` and `.`, starting and ending with a letter or digit, without `--` or `..`;
  strings for the metadata fields; an `author` with only string `name`, `email` and `url`; an
  array of strings for `keywords`; an object of objects for `extensions` (1.0.0 ignores one
  that is not an object). An unknown field is ignored. A manifest that fails these rules, or
  any other Agent Plugins `$schema`, rejects the plugin: none of its files load;
- otherwise the first of the four files, in that order, decides: a legacy manifest, a JSON
  object without an Agent Plugins `$schema` whose `name` is lowercase kebab-case (runs of `a-z`
  and `0-9` joined by single hyphens), 1 to 64 long. A later file does not stand in for a
  first one that fails, nor for a root `plugin.json` that cannot be read as JSON, a link that
  leaves the lint root included, as it might target Agent Plugins.

A manifest that resolves outside its plugin, through a link to elsewhere in the lint root,
rejects the plugin. The folder of a manifest location, such as `.plugin/`, is part of the
plugin above it, not a plugin of its own. An Agent Plugins plugin loads the `SKILL.md` one
folder below `skills/`, and, for 1.0.0, the `*.agent.md` files in `com.github.copilot/agents/`;
the docs give no agent location for 1.1.0. A legacy plugin loads the `SKILL.md` one folder
below each folder its `skills` key lists, else below `skills/`; with neither the key nor a
`skills/` folder, the `SKILL.md` at its root. It loads the `*.agent.md` files directly in each
folder its `agents` key lists, else in `agents/`. A listed path is a string from the plugin
root, with or without `./`; one that is absolute or starts with a drive, has a `..` name or a
backslash, or resolves outside the plugin, is dropped, and a value that is not a string or a
list lists nothing. A skill or agent whose path leaves its plugin through a link, even one that
leads back in, does not load. Marketplace files are not read for skills and agents: how an
entry adds them to a Copilot CLI plugin is not documented. The MCP servers an entry declares
are read ([design](docs/mcp-config.md#a-marketplace-entrys-servers)).

The `copilot` host checks the manifest that Copilot CLI reads for each plugin, of the
`plugin-manifest` kind, against the same
[schema](src/skillchecker/data/hosts/copilot/plugin-manifest.schema.json) whose rules decide
above whether it installs the plugin:

- `host.copilot.plugin-manifest-rejected` (error): an Agent Plugins 1.0.0 or 1.1.0 manifest that
  breaks one of the specification's rules above, or a `$schema` that names another version,
  such as `https://agent-plugins.org/schemas/2.0.0/plugin.schema.json`, so Copilot CLI rejects
  the plugin;
- `host.copilot.plugin-manifest-schema` (warning): a `$schema` under
  `https://agent-plugins.org/schemas/` that names no version. The docs do not say whether Copilot
  CLI rejects such a plugin, so it is a warning, but its plugin loads no file here;
- `host.copilot.plugin-manifest-ignored-field` (warning): a top-level field of an Agent Plugins
  manifest outside its version's fields, or, in 1.0.0, an `extensions` that is not an object,
  which Copilot CLI reports and ignores;
- `host.copilot.plugin-manifest-name` (warning): a legacy manifest without a `name` as above.
  The reference gives no load behaviour for one, so it is a warning, but its plugin loads no
  file here;
- `host.copilot.plugin-manifest-field-value` (warning): a legacy field of another type than the
  reference's field tables give, an `author` without a `name`, a `description` over 1,024
  characters, or a `version` that is not a [semantic version](https://semver.org/spec/v2.0.0.html).
  A field outside the tables is not reported, as the reference does not say they are closed,
  nor the type of an author's `name`, `email` or `url`, which they do not give;
- `host.copilot.plugin-manifest-json` (warning): a manifest that is not a JSON object;
- `host.copilot.plugin-manifest-duplicate-key` (warning): a manifest that repeats a key (see
  [Files it checks](#files-it-checks)). The docs do not say which value Copilot CLI reads, so it
  is a warning, but its plugin loads no file here.

Of the marketplace file Copilot CLI reads in a folder, of the `plugin-marketplace` kind, the
`copilot` host reports `host.copilot.plugin-marketplace-json` (warning) on one that is not a
JSON object, such as a `marketplace.json` of other data or one with a comment, and
`host.copilot.plugin-marketplace-duplicate-key` (warning) on one that repeats a key, whose
entries name no MCP file here; and `host.copilot.plugin-marketplace-all-tools` (info) on an
entry's inline server whose `tools` holds `"*"`, in an entry whose source is an object, such as
a GitHub repository, or a path to a plugin Copilot CLI uses the entry's servers for
([design](docs/mcp-config.md#a-marketplace-entrys-servers)).

The `claude-code` host checks each `.claude-plugin/plugin.json`, of the
`claude-plugin-manifest` kind, only as far as reading it and its name:
`host.claude-code.plugin-manifest-json`
(error) on one that is not a JSON object, as the
[troubleshooting page](https://code.claude.com/docs/en/plugins/troubleshooting) says Claude
Code cannot install a plugin whose manifest "isn't valid JSON" or "parses but fails the
schema", `host.claude-code.plugin-manifest-name` (warning) on one without a `name` that keeps
the name rules (see `plugin-skills: claude-code` above), by which Claude Code installs no
plugin, and
`host.claude-code.plugin-manifest-duplicate-key` (warning) on one that repeats a
key, which is read here as one that cannot be read as JSON: its subagents do not load, and of
its skills only those in the folders of its `skills/` folder (`skills/*/SKILL.md`) do. A
`.claude-plugin/plugin.json` that
Copilot CLI reads, as the only manifest of its folder, also gets the `copilot` findings above.
Of each `.claude-plugin/marketplace.json`, of the `claude-plugin-marketplace` kind, it reports
`host.claude-code.plugin-marketplace-json` (warning) on one that is not a JSON object, such as
one with a comment, as the
[marketplace reference](https://code.claude.com/docs/en/plugins/marketplace-reference#top-level-fields)
gives its fields, and `host.claude-code.plugin-marketplace-duplicate-key` (warning) on one that
repeats a key; neither adds a plugin here.

With `plugin-skills: codex`, `in-root` accepts a `SKILL.md` that a Codex plugin inside the lint
root loads, as OpenAI's
[plugin packaging docs](https://developers.openai.com/plugins/build/plugins) document it
([design](docs/codex-plugins.md)). A folder is such a plugin when it holds `plugin.json` or
`.codex-plugin/plugin.json` as a regular file inside the root, and Codex installs it by its
manifest, read up to 1 MiB and once per run for all plugin formats (a `codex-plugin-manifest`
file is read once more to be checked):

- a root `plugin.json` whose `$schema` targets Agent Plugins comes first. It is the manifest if
  its `$schema` is the 1.0.0 identifier and it passes the specification's rules, as for Copilot
  CLI above; the plugin then loads the `SKILL.md` one folder below `skills/`, and a `skills`
  key, in either manifest, adds nothing. Any other Agent Plugins `$schema`, a manifest that
  fails the rules, or a root `plugin.json` that cannot be read as JSON, loads no skill, and
  `.codex-plugin/plugin.json` does not stand in for it;
- otherwise, when the root `plugin.json` is missing or does not target Agent Plugins,
  `.codex-plugin/plugin.json` is the manifest if it is a JSON object without `$schema`, which
  the docs say to omit, with a string `name` of 1 to 64 characters: one that breaks neither the
  `schema` nor the `name` rule below. Its listing and review metadata, such as `version`,
  `author` or `interface`, does not decide it, missing or not
  ([docs/codex-plugins.md](docs/codex-plugins.md), question 4). The plugin loads the
  `SKILL.md` one folder below each folder its `skills` key lists:
  a string or a list of strings, each a path that starts with `./` and names a folder below the
  plugin root. A path that is `./` itself, starts with `.//`, has a `..` name or a backslash,
  names a drive after `./`, such as `./C:skills`, or resolves outside the plugin, is dropped,
  and any other value, a list with a non-string item included, lists nothing. Without a
  `skills` key it loads no skill.

A skill in a folder whose name starts with `.` does not load, nor one that resolves outside its
plugin or below a folder of it that does, nor one whose manifest resolves outside the plugin. The
folder `.codex-plugin/` is part of the plugin above it. Marketplace files are not read.

The `codex` host checks the manifest that Codex reads for each plugin, of the
`codex-plugin-manifest` kind, against the
[schema](src/skillchecker/data/hosts/codex/plugin-manifest.schema.json) whose `schema` and `name`
rules decide above whether a `.codex-plugin/plugin.json` installs the plugin. Its rules come
from the field tables of OpenAI's
[submission page](https://developers.openai.com/plugins/deploy/submission#manifest-fields), as
they give them for the Codex format. No page says what Codex does with a manifest that breaks
them, so all are warnings:

- `host.codex.plugin-manifest-schema`: a compatibility manifest with `$schema`, which the table
  says to omit; its plugin loads no skill here;
- `host.codex.plugin-manifest-name`: a compatibility manifest without a `name` as above; its
  plugin loads no skill here;
- `host.codex.plugin-manifest-required-field`: a field that the tables require in the Codex
  format is missing: `version`, `description`, `author` and its `name`, `interface` and, in
  it, `displayName`, `shortDescription`, `longDescription`, `developerName`, `category`,
  `capabilities`, `composerIcon` and `logo`, or a review test case's `description` or `prompt`;
- `host.codex.plugin-manifest-field-value`: a value of another type, form or length than the
  tables give, such as a `description` over 4,000 characters, a `homepage` or listing URL that
  is not HTTPS, a `brandColor` that is not `#RRGGBB`, a translated subtitle over 30
  characters, or a path, such as `skills` or `logo`, that does not start with `./`;
- `host.codex.plugin-manifest-json`: a manifest that is not a JSON object;
- `host.codex.plugin-manifest-duplicate-key`: a manifest that repeats a key (see
  [Files it checks](#files-it-checks)), whose plugin loads no skill here. The Codex source reads
  a compatibility manifest into a struct, whose derived serde reader refuses a repeated field
  of the struct, but ignores a key it does not read, repeated or not, and keeps one value of a
  key repeated inside `extensions`; there skillchecker loads no skill either, though the
  source may load them.

The field rules check a `.codex-plugin/plugin.json`; a root `plugin.json` of the kind gets the
`json` and `duplicate-key` rules only. A `.codex-plugin/plugin.json` whose `$schema` targets
Agent Plugins is no manifest of its plugin, as for Copilot CLI, so it gets no finding, unless it
repeats a key (see [Files it checks](#files-it-checks)). A path and an HTTPS URL are checked by
their start, `./` and `https://`, and an `onboardingSkill` by its `SKILL.md` end too.
The limits that the page
gives for submission or review only, such as a `displayName` of at most 30 characters or at
most 25 keywords, are not checked, nor is a field outside the tables, nor a portable
manifest's `extensions.com.openai`
([docs/codex-plugins.md](docs/codex-plugins.md#manifest-checks) lists each).

With `settings: chat.agentSkillsLocations`, `chat.agentFilesLocations` or
`chat.instructionsFilesLocations`, `in-root` also accepts a file in a location that the setting
adds in a `.vscode/settings.json` inside the lint root, in a folder at or above a checked file.
The file is read once per run, up to 1 MiB, as JSON with comments: `//` and `/* */` comments
and trailing commas are allowed ([JSON with Comments](https://code.visualstudio.com/docs/languages/json#_json-with-comments)).
As the settings' descriptions in VS Code say (microsoft/vscode at a0a27bd, chat.shared.contribution.ts:
[instructions](https://github.com/microsoft/vscode/blob/a0a27bd31de88356f7d2987455c630a646d66462/src/vs/workbench/contrib/chat/browser/chat.shared.contribution.ts#L2093-L2125),
[agents](https://github.com/microsoft/vscode/blob/a0a27bd31de88356f7d2987455c630a646d66462/src/vs/workbench/contrib/chat/browser/chat.shared.contribution.ts#L2192-L2228),
[skills](https://github.com/microsoft/vscode/blob/a0a27bd31de88356f7d2987455c630a646d66462/src/vs/workbench/contrib/chat/browser/chat.shared.contribution.ts#L2304-L2335)):

- each setting maps a path to a boolean; a path set to `true` adds a location. As VS Code
  reads it ([config.ts](https://github.com/microsoft/vscode/blob/a0a27bd31de88356f7d2987455c630a646d66462/src/vs/workbench/contrib/chat/common/promptSyntax/config/config.ts#L150-L166)),
  the path is trimmed, and a later boolean entry for the same path wins;
- "Relative paths are resolved from the root folder(s) of your workspace": the path is joined
  to the folder that holds `.vscode`, and `..` may lead to another folder of the lint root.
  It is joined by the system's rules, as VS Code joins it on Windows with `win32.join`
  ([uri.ts](https://github.com/microsoft/vscode/blob/a0a27bd31de88356f7d2987455c630a646d66462/src/vs/base/common/uri.ts#L360-L371)):
  there `..` stops at a drive or the top of a share. Its names match the lint root's, and
  those of a checked file, as the system's file names match: without case on Windows; on
  macOS with Unicode's full case folding, as its default volume, case-insensitive APFS, matches
  them ([HFS+ and APFS handle case-insensitivity differently](https://eclecticlight.co/2026/12/07/hfs-and-apfs-handle-case-insensitivity-differentlly)):
  `MY-SKILLS` and `my-skills`, also `STRASSE` and `straße`. The same holds on a volume
  formatted case-sensitive, where such a location can name another folder. On macOS names
  also match in either canonical normal form, NFC or NFD, as APFS, case-sensitive or not,
  finds a name by its canonical decomposition, NFD
  ([APFS FAQ](https://developer.apple.com/library/archive/documentation/FileManagement/Conceptual/APFS_Guide/FAQ/FAQ.html):
  "a filename can be found with any of its normalization variants"): `Café` with `é` written
  as `e` and U+0301 (NFD) or as U+00E9 (NFC), but not `x²` and `x2`, which only NFKC and NFKD
  join. Which names are canonically equivalent follows the Unicode tables of the Python that
  runs skillchecker. HFS+ does not decompose U+2000 to U+2FFF and U+F900 to U+FAFF
  ([TN1150](https://developer.apple.com/library/archive/technotes/tn/tn1150.html)), so on an
  HFS+ volume a name with one of those, such as U+2126 OHM SIGN, can name another folder than
  its NFD form. Elsewhere names
  match as written. These are the rules of the system that runs skillchecker, not of the one
  where the workspace is opened. A name that ends in `.` or a space is compared as written on
  Windows too, although Windows trims those from a path it normalises
  ([File path formats on Windows systems](https://learn.microsoft.com/en-us/dotnet/standard/io/file-path-formats#trim-characters)):
  VS Code reads through Node.js, which hands each path to Windows with a `\\?\` prefix
  ([toNamespacedPath](https://github.com/nodejs/node/blob/v20.0.0/lib/path.js#L622-L651), as
  [`fs.promises.readdir`](https://github.com/nodejs/node/blob/v20.0.0/lib/internal/fs/promises.js#L776)
  and [`lstat`](https://github.com/nodejs/node/blob/v20.0.0/lib/internal/fs/promises.js#L818)
  call it), and Windows normalises no such path
  ([Skip normalization](https://learn.microsoft.com/en-us/dotnet/standard/io/file-path-formats#skip-normalization));
- a skills location holds skill folders, each with a `SKILL.md` ("add `my-skills` if you have
  `my-skills/skillA/SKILL.md`"); an agents location holds `*.agent.md` files; an instructions
  location holds `*.instructions.md` files, also in its subfolders, as
  [instruction directories are searched recursively](https://code.visualstudio.com/docs/agents/reference/custom-instructions-reference#_additional-search-locations):
  up to 5 folders down, and not below a location that is the workspace folder itself
  ([promptFilesLocator.ts](https://github.com/microsoft/vscode/blob/a0a27bd31de88356f7d2987455c630a646d66462/src/vs/workbench/contrib/chat/common/promptSyntax/utils/promptFilesLocator.ts#L641-L676)),
  which VS Code tells with case
  ([resources.ts](https://github.com/microsoft/vscode/blob/a0a27bd31de88356f7d2987455c630a646d66462/src/vs/base/common/resources.ts#L341-L374)),
  and with a trailing `/`, which its join keeps: `./` is searched below, `.` is not.

"Paths must be relative or start with '~/'. Absolute paths and '\\' separators are not
supported", and for instructions "Glob patterns are deprecated": a path in the home folder
(`~/`), an absolute path, a path with a `\` or a glob, and a path that resolves outside the
lint root are not read here, and each gets a `repo.settings-location-ignored` finding (info) on
the settings file, one for each setting and reason, as does a settings file that is not JSON
with comments or that is not read (over 1 MiB, or not a regular file inside the root).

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

`rule-packs: [security]` in the config adds five shipped rules to the repository rules. They
are off unless the config names the pack, and report with the host `repo`, whatever hosts are
selected. The first three read every `skill`, `skill-file`, `agents-md` and `agent` file;
`security.mcp-unpinned-package` and `security.mcp-literal-credential` read every `mcp-config`
file.

| Rule | Severity | Reports |
|---|---|---|
| `security.invisible-unicode` | error | Unicode tag characters outside the three standard subdivision flags, bidirectional controls, a zero-width space outside Thai, Lao, Tibetan, Myanmar and Khmer text, a zero-width joiner or non-joiner outside emoji and the scripts that use them, a byte order mark after the start of a line |
| `security.download-and-run` | warning | `curl` or `wget` of a URL piped, in the same command, to a shell or Python that reads its program from the pipe; `bash <(curl <URL>)`, `eval "$(curl <URL>)"`; `iwr <URL> \| iex` |
| `security.decode-and-run` | warning | Base64 text decoded and piped, in the same command, to a shell or interpreter that reads its program from the pipe, or passed to `eval`, `sh -c`, `exec()` |
| `security.mcp-unpinned-package` | warning | An MCP server whose `command` starts a package launcher, `npx`, `npm exec`, `bunx`, `pnpm dlx`, `yarn dlx`, `uvx`, `uv tool run`, `pipx run` or `dnx`, on a package spec with no exact version, such as `some-mcp`, `some-mcp@latest`, `some-mcp@^1.2`, `some-mcp>=1.0` (also in `--with`) or `Some.Mcp@2.*`, or on a Git source with no ref; or `docker run` or `podman run` on an image with no digest, a version tag too (`owner/some-mcp:1.2.3`), as a tag can be moved; also inside a shell's command string (`bash -lc "uvx ..."`, `cmd /c npx ...`) |
| `security.mcp-literal-credential` | warning | A value of an MCP server's `env`, `headers` or `http_headers` (Codex's name for headers) that holds a credential as written, not a variable reference: a GitHub token, an AWS access key ID, a Slack token, an `sk-` API key, a Supabase access token or a Context7 API key by its documented prefix, or an `Authorization` header's credentials (also an `env` value after `Bearer` or `Basic`); a placeholder, with no run of 8 or more letters and digits that holds both, is not reported (Basic credentials are base64 of a user-id, `:` and a password instead). Each server the file writes is read, also one a host replaces or leaves out; of a key a JSON object repeats, the last value. The detail names the field and the credential's shape, never the server, the key or the value ([design](docs/mcp-config.md#a-credential-in-env-or-headers)) |

`security.mcp-unpinned-package` reads a launcher's arguments as its docs describe them: the
options of each launcher that take a value, the `--package`, `--spec` and `--from` values,
each requirement of a `--with` list, `uvx python`, which is no package; `npx`, `bunx`,
`pnpm dlx`, `yarn dlx`, `pipx run`, `docker run` and `podman run` read their options up to the
package or image, `npm exec` (and `npm x`) and `dnx` up to `--`. A POSIX shell's `-c` string
(`sh`, `bash`, `zsh`, `dash`) and the command after `cmd /c` are read as a server's command
when they are one simple command, split with POSIX `shlex` rules or at cmd's spaces, with
nothing for the shell to expand; a string in another form that names a launcher, such as
`cd /srv && npx -y some-mcp`, is reported as `repo.not-checked` (an error), as the check
could not read it. Where it may differ: after an option a launcher's lists do not have, which
may take the next argument as its value, it reads no positional argument as a package; a uv
option that takes a value and is not in its list is read as a flag; a spec with a `$`
substitution is not read; a Git ref may name a branch; other forms where its reading differs
from the launcher's own parser can be reported or missed (#434).
The design, the sources and the measurements are in [docs/mcp-config.md](docs/mcp-config.md).

`download-and-run` and `decode-and-run` set `redact: true`, so their findings never print the
matched text, such as a header on the same line. Other selected rules can still quote file text
([Frontmatter text in findings](#frontmatter-text-in-findings)), so a report is not safe to
publish because the pack is on.

On five public skill collections (531 `SKILL.md` files), the three text rules report 18 lines,
each a vendor installer piped to a shell: 16 are commands to run and 2 are commented out. On the
test split of the labelled MaliciousSkillBench, they flag 16 of 839 malicious skills (1.9%) and
14 of 545 benign ones (2.6%, all vendor installers). That split was read while the rules were
written, so it is not an independent estimate. Corpora, method and every rule's pattern are in
[docs/security-rules.md](docs/security-rules.md). On the 32 public repositories of the release
trials, with 524 MCP server entries, `security.mcp-unpinned-package` reports 46 servers, each a
package with no exact version or a Git source with no ref
([measurements](docs/mcp-config.md#corpus-findings)); on 176 public Codex
`.codex/config.toml` files, with 302 servers, it reports 81, each of the same patterns
([measurements](docs/mcp-config.md#measured-on-codexs-configtoml-files)). The launchers added
for #431 add 4 servers and 1 `repo.not-checked` in the 32 repositories, and 156 servers and 8
`repo.not-checked` in 2,110 public `.mcp.json`, `.vscode/mcp.json` and `.codex/config.toml`
files, each the pattern it names
([measurements](docs/mcp-config.md#more-launchers)).
`security.mcp-literal-credential` reports none in the 32 repositories, and 25 in 2,090 public
`.codex/config.toml`, `.mcp.json` and `.vscode/mcp.json` files, each a credential written in
the file, measured before the Supabase prefixes `sbp_oauth_` and `sbp_v0_` were added
([measurements](docs/mcp-config.md#measured-on-literal-credentials)).
`security.mcp-unpinned-package` also reads the servers of a Copilot CLI marketplace entry: they
add 146 servers in 453 public marketplace files and none in the 32 repositories, each of
the same patterns ([measurements](docs/mcp-config.md#measured-on-marketplace-files)).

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
folder that holds `.claude-plugin/plugin.json`, or that a marketplace entry adds), of files the
kind's rules do not check, as for files a plugin loads under rules of its own.

A host that reads one kind of file in two formats, by location, gives each format an entry
under `kinds`. An entry checks the files of its `kind` (by default, the entry's own name) that
match its `paths` (by default, all of them); `paths` are globs and items matched as a kind's
are, without `exclude`.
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
tags; where YAML cannot load a frontmatter, it loads it once more without the directive lines
(`%`) that VS Code's parser skips anywhere outside a quoted or block scalar
([yaml.ts](https://github.com/microsoft/vscode/blob/a0a27bd31de88356f7d2987455c630a646d66462/src/vs/base/common/yaml.ts#L308-L315)).
A kind's own `yaml` overrides the profile's for that kind.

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
For example, with `codex` selected, a root `plugin.json` baseline that 0.16.0 wrote gets
`host.codex.plugin-manifest-json`, so `--force` writes an entry for that warning too, and the
write stands where the warning keeps its fingerprint and `lint` reports nothing else; creating
that file is put back, as the first `lint` saw no `plugin.json` and wrote no entry for the
warning. Name another file instead.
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
- The `codex` host takes `.agents/skills` and `.codex/skills` in any folder of the tree for
  project skill roots. Codex scans them in each folder from its working directory up to the
  project root: the nearest folder at or above it that holds a project root marker, `.git`
  unless the user's `project_root_markers` setting names others, or only the working directory
  where none does
  ([Codex docs](https://learn.chatgpt.com/docs/build-skills#where-codex-loads-local-skills) for
  `.agents/skills`; the Codex 0.166.0 source for `.codex/skills`). The working directory can be
  any folder, so a skill in a subfolder's root, which Codex loads only when started in that
  subfolder or below it, gets no location finding, as long as it is within the rule's six
  folders below that root and in no hidden folder below it.
- A lint root reached through a link into a Git checkout, from a path with no `.git` above it,
  is matched by the names of the link's path up to the file system root, not from the
  checkout's Git root, where a host started in the link would work; a glob with no folder
  before its first wildcard then counts from any of those folders, so a `skip-dirs` folder
  above the root may not apply.
- The `strictyaml` parser mode accepts a comment followed by a block scalar whose header ends at
  NEL, U+2028 or U+2029, such as `a: #c` then `  |` and U+2028. strictyaml 1.7.3 fails on it
  while it keeps the comment for round trips ("overlap in comment"). The mode also rejects a few
  blocks with a tab that strictyaml accepts, most of them next to NEL, U+2028 or U+2029.
- A Claude Code plugin is recognised by its `.claude-plugin/plugin.json`, or by an entry of a
  `.claude-plugin/marketplace.json`, at or below the lint root. Skills of a plugin without
  either get a location warning, and so do those that a marketplace above the lint root, or one
  kept elsewhere and declared in `extraKnownMarketplaces`, adds. Of the manifest schema, only
  `name`, `skills` and `agents` are checked, so a manifest that fails it on another field still
  loads its skills and subagents, and the `claude-code` host reports only a manifest that is not
  a JSON object, has no `name` that keeps the name rules, or repeats a key. A plugin whose
  manifest repeats a key still loads the skills
  in the folders of its `skills/` folder (`skills/*/SKILL.md`), which the plugin's presence
  decides, as with a manifest that is not JSON. A `.claude-plugin/marketplace.json` that
  repeats a key adds no plugin, though Claude Code 2.1.357 was observed to read the last value
  of each repeated key, in a marketplace file and in a manifest. A manifest `name` that holds
  `@`, `:`, `/`, `\` or a space other than U+0020, which the manifest reference does not allow,
  still installs its plugin: Claude Code 2.1.357 installed such a plugin from a marketplace,
  though it loaded none with `--plugin-dir`, which also refused a zero-width or other
  formatting character, such as U+200B, U+061C or U+FEFF, and U+2028 or U+2029.
  Of the marketplace schema, only `name`, `owner.name`,
  `metadata.pluginRoot`, `plugins` and each entry's `name`, `source`, `strict`, `skills` and
  `agents` are checked. The
  reserved official and community marketplace names, and names that imitate them, are not:
  whether one is refused depends on where the marketplace is hosted. Nor are two entries with
  one `name`, which `claude plugin validate` reports and the docs give no load behaviour for:
  each still adds its plugin.
- A Copilot CLI plugin is recognised by its own manifest at or below the lint root, and taken as
  installed. Where the docs leave Copilot CLI's behaviour open, its skills and agents keep the
  location warning ([open questions](docs/copilot-plugins.md#open-questions)): those that only
  a marketplace entry lists; a `SKILL.md` directly in a listed skills folder; a root
  `SKILL.md` of a plugin whose manifest has a `skills` key; agents below a subfolder of the
  agents folder; plugins whose first manifest fails while a later location holds a valid one;
  legacy names that are not lowercase kebab-case; and the agents of an Agent Plugins 1.1.0
  plugin. Plugins outside the lint root, such as those in `~/.copilot/installed-plugins` while
  a project is linted, are not looked at. Of a manifest, only the one Copilot CLI reads gets
  findings, by the field tables of the reference and the Agent Plugins specification: not a
  shadowed `plugin.json` nor an Agent Plugins manifest outside the plugin root that does not
  repeat a key (see [Files it checks](#files-it-checks)). No finding says
  that a manifest which resolves outside its plugin through a link rejects the plugin, that a
  legacy component path leaves the plugin, what an inline `hooks`, `mcpServers` or
  `lspServers` object or a legacy `extensions` object holds, or that an `extensions` key is no
  reverse-domain namespace. The reference gives no load behaviour for a legacy manifest that
  fails its tables, so those findings are warnings.
- A Codex plugin is recognised by its own manifest at or below the lint root, `plugin.json` that
  targets Agent Plugins 1.0.0 or `.codex-plugin/plugin.json`, and taken as installed. Where
  OpenAI's docs leave Codex's behaviour open, its skills keep the location warning
  ([open questions](docs/codex-plugins.md#open-questions)), though the Codex source may load
  some of them: those of a `.codex-plugin/plugin.json` without a `skills` key; those more than
  one folder below a listed path, unless a project root holds them, such as a listed
  `./.agents/skills/` in a subfolder; those that only a marketplace entry, such as one in
  `.agents/plugins/marketplace.json`, lists; those of a `.claude-plugin/plugin.json` alone;
  those of a compatibility manifest with a `$schema`, or without a `name` of 1 to 64
  characters; and those of a plugin whose root `plugin.json` targets another Agent Plugins
  version or cannot be read. One open case goes the other way: a compatibility manifest loads
  its skills whatever its listing and review metadata, missing or against the docs' field
  tables, such as one without the `version`, `description`, `author` or `interface` they call
  required for Codex. The Codex source loads one with such a field missing; some fields of
  another JSON type, such as a number `version`, stop it from reading the manifest, so loading
  that one is skillchecker's choice. Of a manifest, only the one Codex reads gets findings, by
  the field tables of OpenAI's submission page for the Codex format: not a compatibility
  manifest beside a portable one, whose settings OpenAI reads when the portable one has no
  `extensions.com.openai`, nor that object itself. The page gives no load behaviour for a
  manifest that fails its tables, so those findings are warnings. Plugins outside the lint
  root, such as those in `~/.codex/plugins`, are not looked at, nor whether a plugin is enabled.
- `links-exist` reads raw HTML, in an HTML block or inline, and autolinks as text: a Markdown
  link in them counts, and an `href` or `src` in raw HTML is not checked, as CommonMark links
  only Markdown syntax and passes raw HTML through. It reads block quotes and list items nested
  more than 32 deep as text.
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
- `lint` does not fetch a rule's source URL. A weekly workflow runs
  `scripts/check_sources.py`, which requests the source URLs of the shipped rules and fails on a
  dead one; a page behind a bot wall or a rate limit (401, 403 or 429) is reported as unverified,
  and whether a cited anchor or line still says what the rule claims is not checked.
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
- A `*.instructions.md` in a skill folder outside `.github/instructions` is a `skill-file` and
  an `instructions` file, so the `vscode` and `copilot` hosts warn that it is not where they
  load instructions, as for one in any other folder. A kind's `exclude` cannot take it out of
  `instructions` without also taking out one in a `skills/<name>/` folder under
  `.github/instructions`, which both load.
- A lint root below a skill folder, such as its `scripts` folder, does not see the `SKILL.md`
  above it: its files are `skill-file` files only by the `**/skills/*/**` glob, which inside a
  Git checkout also matches by the names of the folders above the root.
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
  (`{matcher, hooks: [...]}`) are checked one group deep. An event name must be one VS Code's
  validator takes for the `target`; without one, any harness's name counts, so a name only
  the Copilot harness takes, such as `preToolUse`, passes. Matcher patterns, the actions each
  event allows, and whether a Local timeout string holds a number are not checked, nor the
  event names of `.claude/agents` files, since the Claude harness takes more than VS Code's
  list.
- The `vscode` host reads the locations that settings add (`chat.agentSkillsLocations`,
  `chat.agentFilesLocations`, `chat.instructionsFilesLocations`) only from a
  `.vscode/settings.json` inside the lint root, in a folder at or above a checked file, and
  only relative ones that stay inside the lint root; not from user, remote or `.code-workspace`
  settings, nor an instructions glob, which VS Code still reads though deprecated, and a
  location set to `false` does not remove a default one. It does not model
  locations added by agent plugins or by extensions (`chatInstructions`); files there get a
  location warning that says how VS Code can still load them, and no other `vscode` finding
  unless `host-roots` declares their folder. It reads skills an extension contributes
  (`chatSkills`) only from a `package.json` inside the lint root, and does not check that a
  listed `SKILL.md` exists.
- The `vscode` host does not check Claude rules, the `.md` files under `.claude/rules`, which
  VS Code reads in the Claude rules format, or personal instructions in
  `~/.copilot/instructions`.
- In an instructions header, the `vscode` host reports each anchor, alias and tag, but checks
  the values as YAML builds them, not as the text VS Code reads: `applyTo: &a` then an
  indented list is a list for the checks, and the string `&a - ...` for VS Code.
- Not covered yet: Copilot in the cloud agent and in code review. The `copilot` host checks
  files in Copilot CLI's user-level locations only where `user-dirs` names their folder, and
  only in the layouts the docs give: a `SKILL.md` directly in a `COPILOT_SKILLS_DIRS` folder, or
  more than one folder below it, keeps the location warning. It does not model
  `~/.claude/skills` as a user location (in a copy of a home folder, its skills match the
  project root `.claude/skills` all the same), a plain `*.md` agent in `~/.copilot/agents`, or
  folders added with `copilot skill add <directory>` or the `skillDirectories` setting
  ([sources](docs/copilot-rules.md#user-level-locations)).
- The `copilot` host checks only what GitHub's docs state ([sources](docs/copilot-rules.md)).
  It has no rule for `AGENTS.md`, whose `@` imports are not checked, nor for
  `.github/copilot-instructions.md`, `CLAUDE.md`, `GEMINI.md` or `.claude/rules`. It does not
  report a skill or instructions field outside the documented ones, or the type of `applyTo`.
  An `excludeAgent` list such as `code-review, cloud-agent` gets the value warning, though the
  CLI changelog says the CLI reads one. It reads an instructions header with the parser the
  `vscode` host uses; which YAML parser Copilot uses is not documented.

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
