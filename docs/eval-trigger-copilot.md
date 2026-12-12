# `eval trigger` for GitHub Copilot CLI: design

Status: implemented (issue #119): the [renderer](#renderer) and its golden test
(`src/skillchecker/llm/copilot_index.py`, `tests/test_copilot_index.py`), the
[per-pair confusion table](#report-the-per-pair-confusion-table), the `copilot-capture` CI job,
which regenerates the captures and checks the `render` cases' `section_digest` with the real
texts, the [run-time capture of the CLI's texts](#cli-text-at-run-time)
(`src/skillchecker/llm/copilot_cli.py`), and `eval trigger --host copilot`
(`src/skillchecker/llm/trigger.py`, `tests/test_eval_trigger_copilot.py`), and the
[CI recipe](#ci-recipe) (`docs/examples/eval-trigger-copilot.yml`, `tests/test_ci_recipe.py`):
all seven steps of [Delivery](#delivery) are delivered; the [Later](#later) items are not.
It extends [llm-layer.md](llm-layer.md), which stays
the contract for the call layer, the trust rules, the request file, the run directory and the
gate. The captures below were recorded on 2026-12-09 with GitHub Copilot CLI 1.0.123. The CLI is
under its own license, and skillchecker does not redistribute its text: this document describes
the CLI's output in its own words, and the fixtures and the package identify each text the CLI
writes by its digest only.

## Problem

`skillchecker eval trigger` renders only the index Hermes Agent shows (`--host hermes`). That
index is not what GitHub Copilot CLI shows: the Hermes walk skips `.github` folders and cuts each
description to 60 characters, and Copilot CLI reads three project roots, keeps descriptions whole
and adds its own built-in skills. A repository whose skills target Copilot needs the list Copilot
CLI gives its model, at a pinned CLI version, proven the way the Hermes index is proven: by
golden output of the real host.

## Design at a glance

- `--host copilot` renders the skill list that Copilot CLI 1.0.123 sends its model for a session
  started at the root of a repository, with no personal, plugin or added skills, and with the
  CLI's built-in skills. An arm is a repository root, not a skills directory.
- The renderer is written from captured requests of the pinned CLI: the CLI is not open source,
  so it cannot be called the way the Hermes code is. The captures are golden files in this
  repository that keep the probe trees' text and the structure around it, and the digest of each
  text the CLI wrote; a CI job will regenerate them with the pinned CLI and compare them byte for
  byte.
- The texts the CLI writes into the list and the `skill` tool (the instructions, the built-in
  entries, the names line's prefix) are not shipped: each run reads them from the user's own
  copy of the pinned CLI, through the same offline capture, and checks them against pinned
  digests ([CLI text at run time](#cli-text-at-run-time)).
- The router call is the existing one: one tool-free call, a JSON answer. The system text holds
  the rendered skill section and the CLI's skill instructions, as read at run time.
- `eval trigger` gains a per-pair confusion table, for both hosts: for each expected skill and
  each other skill a router returned, how often it was returned without the expected skill and
  how often next to it, and how often the router returned no skill but always-on ones.

## What Copilot CLI shows its model

### How it was captured

Copilot CLI takes a custom model provider from the environment (`copilot help environment`):
`COPILOT_PROVIDER_BASE_URL` points its model requests at another endpoint, with no GitHub
sign-in, and `COPILOT_OFFLINE` keeps it off the network except for that endpoint.

[`tests/copilot_golden.py`](../tests/copilot_golden.py) runs each tree of
[`tests/copilot_cases.py`](../tests/copilot_cases.py) as follows:

- The executable is `package/copilot` from the npm package `@github/copilot-linux-x64@1.0.123`
  (tarball integrity `sha512-kbSksDyF...`, as the npm registry lists it and as computed over the
  downloaded tarball); the script refuses any file whose SHA-256 is not that executable's. The
  CLI installed on the capture machine had the same SHA-256.
- Each case gets a fresh base directory: a git repository, an empty `HOME` unless the case puts
  personal skills there, and `copilot -p "Say hello."` started in the case's directory. The git
  repository is made with no user or system git configuration and no hooks.
- The provider is a stand-in OpenAI chat completions server on `127.0.0.1` that records every
  request and streams the answer `ok`. The CLI runs with `COPILOT_OFFLINE=true`, inside a
  network namespace whose only interface is loopback (`unshare -rn`), so no request could reach
  a model provider or GitHub. Each run sent exactly one request, a whole `POST` to
  `/v1/chat/completions`; the script fails on any other request, of any method, and checks that
  the section and the `skill` tool are present or absent as the case expects.
- The script keeps only the skill-related parts of the request: the `<skill>` section of the system
  prompt, the `skill` tool, the names of the other tools, where the section sits, and the skill load
  errors and warnings the CLI logged. Of these it keeps the text the probe trees wrote and the
  structure around it. Each text the CLI wrote is replaced by its digest, the SHA-256 of its UTF-8
  bytes and its length in UTF-16 code units: in the section, each built-in entry's description and
  the names line's prefix become a `<cli-text id="..."/>` placeholder, with the digest in
  `cli_text`; in the `skill` tool, each description becomes its digest; a load message becomes the
  path it names and a digest (of the text after the path for an error, of the whole message for a
  warning). `section_digest` is the digest of the section as sent. `CLI_TEXT` in
  `skillchecker.llm.copilot_cli`, which `tests/copilot_cases.py` imports, pins the digests of the six texts with ids (two in the tool, three
  built-in descriptions, the prefix). The script stops when a captured text differs from its pin,
  when the section holds anything other than the wrapper, entries and one names line of names, when
  the tool has any other field or value, or when a load message names no `SKILL.md` of the case, so
  no other CLI text can reach a fixture.

Two more runs of all cases, each into an empty directory, gave the same files (`diff -r` against
`tests/fixtures/copilot-index/`, no output). One probe tree outside the cases (skills
in all three roots, in a subfolder and in personal roots) gave a byte-identical skill section in
six runs: twice as above, once over the `responses` wire (`COPILOT_PROVIDER_WIRE_API=responses`),
once each with `COPILOT_PROVIDER_MODEL_ID` set to `claude-sonnet-5.5` and to `gpt-6.2-sol`, and
once with `--dynamic-retrieval skills=on`. The system prompt around it differed by model id
(23,620 characters with the unknown stand-in model, 26,727 and 30,288 with the two ids) and held
the session's paths.

### Where the list sits

The list is a section of the system message, named after the tool it belongs to. From
[`project-roots.json`](../tests/fixtures/copilot-index/project-roots.json):

```text
<skill>
<available_skills>
<skill>
  <name>Upper-Case</name>
  <description>Name has capitals.</description>
  <location>project</location>
</skill>
<skill>
  <name>agents-vs-claude</name>
  <description>from .agents/skills.</description>
  <location>project</location>
</skill>
...
<skill>
  <name>special</name>
  <description>Escapes &lt;b&gt;bold&lt;/b&gt; &amp; "quotes" &lt;/available_skills&gt; {braces}.</description>
  <location>project</location>
</skill>
...
<skill>
  <name>customize-cloud-agent</name>
  <description><cli-text id="builtin/customize-cloud-agent/description"/></description>
  <location>builtin</location>
</skill>
...
</available_skills>
</skill>
```

(The placeholder stands where the CLI sent its own description of the built-in skill.)

The model loads a skill by calling the `skill` tool, one of 19 tools in the request. Its
description, 762 UTF-16 code units in 1.0.123, is a one-line summary followed by a
`<skills_instructions>` element: the CLI's instructions on when and how to call the tool. Its only
parameter is `skill`, a string: the skill's name.

### Rules the captures show

Each rule is shown by a case in `tests/copilot_cases.py`; the case's file in
`tests/fixtures/copilot-index/` holds the output.

| Rule | Case |
|---|---|
| Project roots are `.github/skills`, `.agents/skills` and `.claude/skills`. A name in more than one wins in that order: `shared` in all three is listed once, from `.github`; `agents-vs-claude` from `.agents`. | `project-roots` |
| With the session at the repository root, the project skills form one list sorted by name, capitals first (`Upper-Case` before `agents-vs-claude`), whatever their root. | `project-roots`, `top-skill` |
| Descriptions are not cut. One of 1,024 characters is listed whole; one over 1,024 UTF-16 code units is not loaded (a description of 1,023 `a` and one emoji, 1,024 code points, fails; 1,023 `b` and one `é` loads). | `project-roots` |
| A description is the YAML value as parsed, escaped as XML text: `&`, `<` and `>` become entities, quotes stay. Nothing is trimmed or joined: tabs, runs of spaces, leading and trailing spaces, and line breaks inside the value (a literal block, a quoted `\n`) stay; a folded value is one line, as YAML folds it; an empty string is listed as empty. | `project-roots` |
| The YAML text is what lies between the `---` lines, without the line break that ends its last line: a block value keeps a final line break only when another line follows it or its chomping keeps it (`literal`, `literal-blank`, `folded-keep`, and `fold-first`, whose folded description comes before `name`). Given this text, PyYAML returns every description of the rendered cases as the CLI shows it. CRLF line ends load. A byte order mark before the first `---`, and spaces or a tab after either `---`, are allowed; a blank line before the first, no closing `---`, or a fence of four dashes makes the skill not loaded. Anchors, aliases and `!!str` tags resolve. | `project-roots` |
| The name is the `name` field, trimmed of whitespace (spaces, tabs, a line break and U+00A0 are captured: `"  padded  "` lists as `padded`), or the folder's name when there is none; it may differ from the folder. Names that do not load: empty after trimming, over 64 characters, a first character that is not an ASCII letter or digit (`-dash-first`, `_under`, and a folder `_bad-folder` with no `name`), a YAML number. `.`, `:` and `_` inside a name load. | `project-roots` |
| `disable-model-invocation: true` hides a skill from the list; `false` shows it. `user-invocable: false` does not hide it. Type errors are load errors: `disable-model-invocation` or `user-invocable` that is not a boolean (the string `"true"`), `allowed-tools` that is not a string or a list of strings (`42`, `[123]`), `argument-hint` that is neither a string nor null (`42`, `[arg]`), and a key given twice. These loaded: an unknown key `foo`, `metadata` with non-string values, `license: 42`, `tags: [a, b]`, a 600-character `compatibility`. | `project-roots` |
| A hidden skill still takes its name: a copy in a later root, or a built-in skill of that name, is not listed either. A skill that fails to load takes nothing, even with `disable-model-invocation: true`: the later copy, or the built-in, is listed. | `shadow` |
| A skill below grouping folders (`group/sub/deeper`) is found. A `SKILL.md` inside a skill's folder (`outer/inner`, `refs/references/ref-skill`) is not a skill. A directory link to another folder of the repository is followed. A folder whose name starts with `.` is not walked (`.dot/k`); `node_modules` and `references` outside a skill's folder are (`node-dir`, `ref-dir`). | `project-roots` |
| A `SKILL.md` at the top of a root makes the root one skill, and nothing below it is a skill; the CLI logs a warning. Without a `name`, it is named after the root folder: `skills`. | `top-skill` |
| A skill that fails to load is left out of the list, with a line in the CLI's log and nothing in the prompt: a description that is not a string (a number, null), a missing frontmatter, the type errors above. A probe's `copilot -p` output (stdout and stderr) showed no error either. | `project-roots` |
| YAML the CLI cannot parse (`description: Plain value: with a colon and a space.`) is a load error. | `parse-error` |
| The CLI reads `yes` and `on` as strings, as YAML 1.2 does: `disable-model-invocation: yes` and `user-invocable: yes` are load errors; `name: on` and `description: yes` are text. PyYAML reads them as booleans. Other YAML 1.1 and 1.2 differences were not captured. | `yaml-1.2` |
| A lone surrogate escape (`"a\uD800b"`) is a YAML parse error in the CLI; PyYAML reads it. A merge key (`<<: {description: ...}`) is not applied: the skill is listed with a description from the body, where PyYAML would merge. | `parse-error` |
| Three built-in skills follow the project skills, with `<location>builtin</location>`: `customize-cloud-agent`, `github-pr-media`, `pr-stack`. The package holds a fourth, `discover-resources`, which no capture lists (`ls builtin-skills` in the unpacked package gives `customize-cloud-agent`, `discover-resources`, `github-pr-media`, `pr-stack`; an inspection, not a capture). A project skill with a built-in's name replaces it. | `top-skill`, `project-roots` |
| With no skill to list, the request has neither the section nor the `skill` tool (18 tools instead of 19). | `empty` |
| The entries are kept while their total length, counted in UTF-16 code units after escaping, is at most 15,000: 13 entries of 1,098 and one of 726 fit, one of 727 does not; an `&` that escaping lengthens to 15,004 does not; an `é` fits where an emoji does not. From the first entry that does not fit, every later skill, built-ins included, is named on one line: the CLI's prefix (46 UTF-16 code units in 1.0.123), then the names joined by `, ` (`s014, s015, customize-cloud-agent, ...`). `SKILL_CHAR_BUDGET` changes the limit. | `budget-*` |
| Started in a subfolder: a folder nearer the session wins within one kind of root (`near-vs-far` from `sub/.github`), and an earlier kind wins over a nearer folder of a later kind (`kind-vs-near` from the root's `.github`, not from `sub/.agents`). Folders above the repository root are not read. Personal skills (`~/.copilot/skills`, then `~/.agents/skills`, each sorted by name) follow the project ones as `<location>user</location>`, and a project skill replaces a personal one of the same name. | `levels` |
| Without a `description` field, the description comes from the body: in the captured cases, headings are dropped, lines are joined with single spaces, and the text is cut at 1,024 characters. Frontmatter that is a YAML list or scalar counts as no fields: the skill is listed under its folder's name with a description from the body. | `body-description` |

Started in a subfolder, the list is not one sorted list: in `levels` it is `near-vs-far` (the
subfolder's `.github`), `kind-vs-near` and `m1` (the root's `.github`), `q2` (the subfolder's
`.agents`), then `a1` and `b1` (the root's `.agents` and `.claude`). Two probes outside the
cases also showed that a name with a space (`has space`) is listed as `has-space`, and that a body
with a fenced code block followed by text kept the fence lines and dropped the text after it, so
the body rule above is not complete. The renderer covers none of these.

### What the binary says

The strings of the list are in native code, not in the package's JavaScript, as far as an
inspection of the package shows: the executable unpacks its package into its cache directory,
the package holds a Node add-on, `prebuilds/linux-x64/runtime.node`, which holds those strings,
and the load errors in the log come from the target `rust:copilot_runtime::shared_api::skills`.
The JavaScript bundle (`cli-main.js`) holds none of the strings of the list (`available_skills`,
`SKILL_CHAR_BUDGET`, the names line's prefix); it calls the add-on, for example
`cliStartupDynamicRetrieval` for the `--dynamic-retrieval` flag. String literals in
`runtime.node` explain parts of the capture; they are evidence of what the code can do, not of
what a session does:

- The budget: a warning that the skill list went over its budget and that `SKILL_CHAR_BUDGET`
  sets it, and the names line's prefix.
- A second presentation: another `skill` tool text that points the model to a separate
  `<skills>` message holding the list, and the header of such a message.
- Embeddings retrieval, behind a flag (`DYNAMIC_INSTRUCTIONS_RETRIEVAL`) and a credential:
  messages for skipping it when either is missing.

### What the docs say

`copilot help skills` (1.0.123) documents the same three project roots, searched up to the
repository root, the two personal roots, and a precedence by kind of root first and nearness to
the start folder second.

The captures agree with these statements for the project roots, the personal roots under
`HOME` and the order; no capture set `COPILOT_HOME`. The help does not mention the budget, the
1,024-character limit, the built-in skills, or that a skill that fails to load is left out with
no error in the prompt or the output.

### What the captures do not show

- **A signed-in session.** Every capture is offline with a custom provider. The binary holds
  strings for embeddings retrieval and for a second presentation (above). Whether a session
  signed in to GitHub uses them, and what the list then looks like, is not known.
- **Interactive sessions.** Every capture is `copilot -p`. The skill section of an interactive
  session was not captured.
- **`discover-resources`.** When the CLI lists it is not known.
- **Other platforms.** Only the Linux x64 build was run.
- **MCP and plugin skills, `--add-dir`, `COPILOT_SKILLS_DIRS`.** Not captured.

## What differs from the hermes host

| | `hermes` | `copilot` |
|---|---|---|
| An arm | one skills directory | a repository root; its `.github/skills`, `.agents/skills` and `.claude/skills` |
| Walk | every `SKILL.md`; excluded and support directories pruned | every `SKILL.md` outside folders whose name starts with `.`; nothing below a skill's folder |
| One name in two places | exit `2` | the first root in order wins, even when that copy is hidden; the others are reported as shadowed |
| Description | cut to 60 characters | whole; over 1,024 UTF-16 code units, not loaded |
| Shape | categories, `[project] ` prefix | flat XML entries with `<location>` |
| Size | no limit | 15,000-unit budget, then names only |
| Other skills | none | three built-in skills, after the project ones |
| Hidden skills | quarantined by Hermes's scanner | `disable-model-invocation: true`; load errors |
| YAML | ruamel.yaml, with a line-split fallback | a strict parser; a parse error drops the skill |
| Proof | Hermes's own functions at a pinned commit | captures of the pinned CLI |
| Host text in the list | none | read from the user's pinned CLI on each run |

Both hosts render no personal skills: they differ by machine, and the eval measures the
repository's skills.

## Renderer

`skillchecker.llm.copilot_index` renders the `<skill>` section of a session started at an arm's
root, written from the captures; no CLI code is copied, and the CLI runs only to capture its
own text ([CLI text at run time](#cli-text-at-run-time)). The steps:

1. **Roots.** `<arm>/.github/skills`, `<arm>/.agents/skills`, `<arm>/.claude/skills`, in that
   order. A missing root is empty. The arm-root checks of [Inputs and
   trust](llm-layer.md#inputs-and-trust) apply unchanged: each arm root resolves inside the
   trusted root with no link on its path, and the arms do not overlap; a link the walk meets
   stays inside the arm. There is no private copy: the hermes host copies an arm because its
   scan and its renderer read it apart, and here the run reads each `SKILL.md` once, so the
   section, the rows and the report all come from that one read.
2. **Walk.** In each root, a folder that holds `SKILL.md` is a skill, and the walk does not go
   below it; a folder whose name starts with `.` is skipped. A `SKILL.md` at the top of a root
   makes the root one skill.
3. **Read.** The frontmatter opens with a first line that is `---`, after an optional byte order
   mark, and closes with the next line that is `---`; either may end in spaces or tabs. A file
   whose first line is not such a line, or with no closing line, has no frontmatter. The YAML
   text is the lines between, without the line break that ends the last of them (LF or CRLF);
   PyYAML reads it with a loader that reports a key given twice. The description is the parsed
   value, untouched. The name is the `name` value with whitespace trimmed from both ends
   (`str.strip`), or, with no `name` key, the folder's name (for a root skill, the root
   folder's). The checks run in this order:
   1. The run exits `2`, for input it cannot render exactly: frontmatter that is not a mapping,
      or no `description` key (the CLI then takes the description from the body, which is not
      ported); a merge key (`<<`), which the CLI does not apply; a space inside the trimmed name
      (the CLI lists `has space` as `has-space`); YAML that PyYAML cannot read (the CLI's parser
      need not fail on the same input), or a string the CLI's parser rejects and PyYAML reads (a
      lone surrogate escape); in the value of a key the CLI checks, at any depth, a plain scalar
      whose implicit tag under PyYAML's resolver differs from its tag under the YAML 1.2 core
      schema (YAML 1.2.2, section 10.3.2), such as `yes` and `on` (captured), `off`, `0o17`,
      `1_000` or `1:20` (not `y`, a string to both), or an explicit tag other than `!!str`,
      which that comparison cannot cover, on the key itself too; anywhere, a core-schema tag on
      a spelling that schema does not give that type (`!!bool yes`), and a `%YAML` or `%TAG`
      directive; a name with a control character other than a tab or a line break (Python's and
      the CLI's trimming may differ there); a file that is not UTF-8; U+0085, U+2028 or U+2029
      in the YAML text, line breaks to PyYAML (YAML 1.1) and text to YAML 1.2; two skills that
      load with one name in one root; a key that PyYAML reads as given twice and YAML 1.2,
      comparing keys by type and value, does not, or the other way round (`1` and `true`, `yes`
      and `true`, `"on"` and `on`); a `:` after a plain scalar in a flow collection that a flow
      indicator follows (`{tags:[release]}`, not `{"tags":[release]}`), which PyYAML reads as a
      key and libyaml rejects. A link the walk meets that leads out of the arm, to a folder that
      holds it or to nothing, a folder it cannot list, a path it cannot look up (such as one too
      long for the OS), and a `SKILL.md` that is not a regular file, exit `2` too.
   2. *Not loaded*, for the reasons the captures pin: no frontmatter; a key given twice; a name
      that is empty, over 64 characters or outside `[A-Za-z0-9][A-Za-z0-9._: -]*`; a name or
      description that is not a string; a description over 1,024 UTF-16 code units;
      `disable-model-invocation` or `user-invocable` that is not a boolean; `allowed-tools` that
      is not a string or a list of strings; `argument-hint` that is neither a string nor null.
      A skill with `disable-model-invocation: true` that fails a check is not loaded.
   3. *Hidden*: `disable-model-invocation: true`.
   4. *Listed*: every other skill.

   A key the CLI checks that no capture covers would be listed here and dropped by the CLI.
   Only a new case shows it; the regeneration in CI does not.
4. **Precedence.** A listed or hidden skill takes its name: copies in later roots are shadowed.
   A skill that is not loaded takes nothing.
5. **Built-ins.** The three built-in skills of 1.0.123 follow, except those whose name a listed
   or hidden project skill took. Their descriptions are the texts read at run time, inserted as
   captured (already escaped), not escaped again.
6. **Order.** Project skills by name, in code point order; then the built-ins in the captured
   order.
7. **Entries.** Each is `<skill>\n  <name>N</name>\n  <description>D</description>\n  <location>L</location>\n</skill>\n`,
   with `&`, `<` and `>` in a project skill's `D` escaped (a built-in's `D` is inserted as
   captured).
8. **Budget.** Entries are kept while their running total, in UTF-16 code units, is at most
   15,000. From the first that does not fit, the names go on one line: the names line's prefix,
   read at run time, then the names joined by `, `, then `\n`.
   `SKILL_CHAR_BUDGET` is not read: the eval renders the default.
9. **Section.** `<skill>\n<available_skills>\n`, the entries, the names line if any,
   `</available_skills>\n</skill>`. With no skill to list, the CLI sends no section and no
   `skill` tool; the next section says what the run then does.

### Skills across the arms

Pairing is by *name*, the name the list shows. In each arm, a name is *shown* when its winning copy
(renderer step 4) is listed, in an entry or on the names line, *hidden* when that copy is hidden,
and *absent* otherwise; built-in names count as names. Folders are not paired: a copy that is
shadowed, added or removed, and the folder a name comes from, are reported, not compared.

Each name's *row* is what the list shows for it: its entry (description and location), its name
on the names line, or nothing (hidden or absent). A row changed when it differs between the
arms.

The run decides in this order, and stops at the first that applies:

1. **CLI text.** The run reads the CLI's texts ([CLI text at run time](#cli-text-at-run-time)):
   exit `2` on any failure, before either arm is read.
2. **Refusals.** Either arm holds input that renderer step 3 refuses: exit `2`.
3. **Names that come or go.** A name shown in one arm and absent in the other is allowed only
   when the arm where it is absent holds, in the folder that the other arm's winning copy came
   from, a skill that fails to load; any other such name exits `2`, as the arms do not hold the
   same skills. A name hidden in one arm and absent in the other has no row in either; it is
   reported only.
4. **Requests.** The request file is checked as for Hermes, against the names below: exit `2`
   on a bad row.
5. **Regression without calls** (a fresh run only). A name shown in the baseline is absent in
   the candidate because its skill fails to load there: Copilot would silently stop listing a
   skill it lists today. The verdict is `regression` with no call; the report names the skill,
   its folder and the load error. This applies even when the candidate then lists nothing.
6. **An empty list.** An arm with no skill to list exits `2`: the CLI then sends no section
   and no `skill` tool, so no request could load a skill.
7. **No visible change** (a fresh run only). Byte-identical sections, as for Hermes.
8. **Resume.** A resumed run takes neither shortcut: its manifest is compared first, as for
   Hermes ([Run directory, manifest and
   resume](llm-layer.md#run-directory-manifest-and-resume)), and a mismatch exits `2`.
9. **Calls.** Every name shown in both arms, or shown in one and hidden in the other, is
   scored, and counts as changed only if its row changed. A name absent in the baseline and
   shown in the candidate because its skill now loads is scored as changed.

A request may expect a name that at least one arm shows and that is not always-on; any other
expected name exits `2`. A hit is the expected name in the reply, as for Hermes: the skill
instructions let the model name an unlisted skill the user asks for.

### Fidelity

- **Golden test.** Each case says what the renderer does with it (`renderer` in the fixture).
  The renderer takes the CLI's texts as input. The test job has no CLI, so it passes, for each
  id in `CLI_TEXT`, a stand-in of the pinned length made of one private-use character per id
  (`U+E000` and up), which escaping leaves alone and no probe text holds; the budget then sees
  the CLI's lengths. The test turns each stand-in back into its placeholder. For `render`, that
  section equals the captured `section` byte for byte, so every part the probe trees decide is
  checked exactly, and its
  not-loaded skills are the paths of the captured `load_errors`, and a root skill gives the
  captured `load_warnings` entry. For `refuse`, each path in the case's `refusals` is rendered
  alone, with the case's files that are not refused, and the renderer exits `2` naming that path
  and its reason; `.` is the arm as a whole. `outside` cases (a session in a subfolder, personal
  skills, a budget setting) are only regenerated. The decisions that need two arms (the order
  above) are tested with the command (`tests/test_eval_trigger_copilot.py`).
- **CI job `copilot-capture`.** `tests/copilot_fetch.py` reads the npm registry's record of
  the pinned package and fails unless it lists the pinned tarball and `sha512` integrity,
  downloads the tarball and checks its integrity, and writes its `package/copilot`, nothing else,
  after checking its SHA-256. A download that fails or runs past 180 seconds is begun again, up
  to three times: the registry usually serves the tarball in seconds, but one run took 19
  minutes. `tests/copilot_golden.py --copilot PATH --out DIR --check-render`
  then regenerates every case into an empty directory, with its temporary files under the
  runner's temporary directory, and renders each `render` case with the texts the CLI wrote, in
  memory, failing unless the result's digest is the `section_digest` the CLI just sent; the job
  fails unless that directory and `tests/fixtures/copilot-index/` hold the same files, names
  included (`diff -qr`, which names files and prints no content). The log shows digests, a
  failed run shows the output of the CLI and of the stand-in provider by digest, and the job
  uploads nothing. The script needs `unshare -rn`, which the hosted
  `ubuntu-latest` runner blocks (image `ubuntu-26.04`, 2026-12-09: `write failed
  /proc/self/uid_map: Operation not permitted`) through the AppArmor setting
  `kernel.apparmor_restrict_unprivileged_userns`; the job sets it to `0` with `sudo` when
  `unshare -rn true` fails, and the namespace then holds only `lo`. Before the regeneration, the
  job runs `tests/test_copilot_cli.py` with the fetched CLI (`SKILLCHECKER_COPILOT`): it reads the
  texts at run time, as `eval trigger` does, from the CLI and then from the cache, renders each
  `render` case with them and checks its `section_digest`, and fails if its output, or any
  tracked file, holds a run of 32 characters of a text. It also runs
  `tests/test_eval_trigger_copilot.py`, whose last test runs `eval trigger --host copilot` with
  the fetched CLI against a local router and fails if the output, the run directory or the
  `--log` file holds a run of 24 characters of a text. The job runs on pull
  requests, on `main` and nightly, like the `hermes-scan` job that also fetches a pinned
  dependency.
- **A new CLI version** is a pull request that changes the four pinned values and `CLI_TEXT` in
  `skillchecker.llm.copilot_cli` (the script prints the new digest of each text that changed,
  never the text), regenerates the captures and shows the diff. The renderer, the built-in
  names, the runtime pins and the report's CLI version change with it.
- The manifest and the report name the CLI version the renderer follows.

## CLI text at run time

The rendered list and the system text need texts that the CLI writes, not the repository: the
`skill` tool's description, whose `<skills_instructions>` element the system text holds, the
three built-in skills' descriptions, and the names line's prefix. GitHub Copilot CLI is under
its own license, and skillchecker does not redistribute its text. So skillchecker ships none of
these texts, only their pins (`CLI_TEXT`: by id, the SHA-256 of the UTF-8 bytes and the length
in UTF-16 code units), and each `eval trigger --host copilot` run reads them from the user's own
copy of the pinned CLI:

1. **The executable.** `--copilot PATH` names it; there is no default and no search of `PATH`
   (a relative path is taken from the current directory).
   The run exits `2` when the file is missing, not a regular file, or its SHA-256 is not
   `CLI_SHA256`, the `package/copilot` executable of `@github/copilot-linux-x64@1.0.123`; the
   message names that package and version, so the user can fetch it from npm, and the SHA-256
   found. A capture runs a private copy, checked again as it is copied, so the bytes run are the
   bytes checked.
2. **The capture.** Two probe trees of skillchecker's own text, shipped in the package and kept
   as capture cases so the CI job regenerates them, run as in [How it was
   captured](#how-it-was-captured): one skill, so the list holds the three built-in entries, and
   the `budget-over` tree, so it holds the names line. Each runs once, in a fresh private
   temporary base directory, removed on exit, with an empty `HOME`, `--no-auto-update`,
   `COPILOT_OFFLINE=true`, a stand-in provider on `127.0.0.1` that hands the request back in
   memory, and a network namespace whose only interface is loopback, so no request can leave
   the machine (`unshare --user --map-root-user --net --pid --fork --kill-child`). There is no
   capture without those namespaces: when `unshare`, `ip` or `git` is missing, or user
   namespaces are blocked, the run exits `2`; inside them, the capture stops unless the network
   namespace is a new one and loopback its only interface. The CLI's environment holds nothing
   of the caller's but `PATH`, and the PID namespace ends with the capture, killing every
   process the CLI started. The isolation is of the network: the CLI, the pinned binary, runs as
   the user and can read what the user can. The arms are never shown to the CLI, and the CLI's
   output is not read; a failed capture is reported by its probe, its stage and the CLI's exit
   status. The probes are `one-skill` and `budget-over` in `skillchecker.llm.copilot_cli`
   (`PROBES`).
3. **The check.** The texts are taken from each request by structure, by the code
   `tests/copilot_golden.py` uses. The run exits `2` when a run sends other than one whole
   request, when any of the six pinned ids is not found in the two requests, when a text's
   SHA-256 or length is not its pin, when the CLI wrote a text no pin names (such as another
   built-in skill's description), when a built-in skill is listed twice or its name is not a
   skill name, or when the tool's description does not hold exactly one
   `<skills_instructions>` element; the message names the id and the digest found, never the
   text.
4. **The cache.** The checked texts are written to
   `$XDG_CACHE_HOME/skillchecker/copilot/<CLI_SHA256>.json`, or below `~/.cache` when
   `XDG_CACHE_HOME` is unset or not absolute (with `HOME` empty, the run exits `2`). The path
   must resolve outside the trusted root and `--out`, must not be the `--log` file, and must
   have no symbolic link on it, or the run
   exits `2`. Where the OS can open a folder relative to another without following a link
   (Linux, macOS), the cache's folders are then opened one at a time from the top, each without
   following a link and checked not to be the trusted root or `--out`, and the file is read,
   written and renamed in the folder so opened, so a folder on the path that is swapped for a
   link after the check does not move it. The file is written to a temporary name with mode
   `0600` and renamed; a write failure exits `2`. A later run with the same executable reads it
   there, where its privacy can be checked, and checks each text against its pin again; a file
   that is missing, unreadable, malformed, larger than 1 MiB, not a regular file, not this
   user's, readable by others, or off its pins is captured anew. Other systems, Windows
   included, neither read nor write it. `--dry-run` reads the cache or captures, but writes no
   cache.
5. **Outputs.** Besides the cache, only the requests sent to the routers, and the replies a
   router sends back if it quotes them, hold the texts. Everything skillchecker writes or prints
   from its own inputs shows the placeholder `<cli-text id="..."/>` in place of a text: the
   manifest, the report and the run directory's other records, the request bodies in
   `--log`, the prompt `--dry-run` prints, and error messages; a built-in skill's row in the
   manifest and the report holds its id and digest. The manifest also records the CLI version
   and the executable's SHA-256, so a resume with another CLI exits `2`. A router's reply is
   stored as received, as for every host, and kept for audit, unless it holds a loaded key,
   when only its outcome and a reason are stored: a router that quotes its system
   text puts the CLI's texts in the run directory (the reply in `calls/`, and a quoted text
   returned as a skill name), which is private, mode `0700` with files of mode `0600`. The
   report and the messages hold no reply's text, and the [CI recipe](#ci-recipe) uploads
   `trigger.json` alone.

## The command and its report

```bash
skillchecker eval trigger --host copilot --copilot package/copilot \
	--trusted-root "$GITHUB_WORKSPACE" --baseline base --candidate pr \
	--requests base/eval/requests.jsonl --router openai:gpt-example \
	--repeats 3 --max-requests 2400 --deadline 3000 --out "$RUNNER_TEMP/trigger"
```

`--copilot` is required with `--host copilot`, and `--hermes-src` and `--hermes-python` are
refused with it; `--host hermes` needs those two and refuses `--copilot`. Every other option is
the hermes host's ([Shape](llm-layer.md#shape)).

A name's state in an arm is `listed` (in an entry or on the names line, a built-in skill's
with `"location": "builtin"`), `hidden`, `not loaded` (the folder the other arm's winning copy
came from holds a skill that fails to load here, with its load error) or `absent`.
`trigger.json` holds, besides the fields of [Outputs and exit
codes](llm-layer.md#outputs-and-exit-codes):

- `copilot_cli`: the package, the version and the executable's SHA-256, where the hermes host
  writes `hermes_commit`;
- `copies`, per arm: each hidden winning copy (`skill`, `folder`), each skill that is not loaded
  (`folder`, `error`) and each shadowed copy (`skill`, `folder`, and `by`, the winner's folder);
- `name_changes`: each name whose state differs between the arms, with its state in each.

Its `manifest` holds, where the hermes host's holds the Hermes commit, the scanner version and
the index digests: `copilot_cli`; `section_sha256`, per arm, the SHA-256 of the section as sent;
and `skills`, per name either arm lists, its row in each arm and whether that row changed. A
row is `{"state": "entry", "location", "folder", "description"}` for a project skill's entry,
`{"state": "entry", "location": "builtin", "description": {"cli_text", "sha256",
"utf16_len"}}` for a built-in skill's, `{"state": "names line", ...}` without a description
for a name on the names line, or the name's state where the list shows nothing. A resume with
another executable, or another row, exits `2`. The text report opens with `Copilot CLI:`, the
package, version and SHA-256, then a line per copy and per name change.

The run exits `2` with a message, cut to 300 characters like every error, that names the
option, then the reason, then a path:

| Cause | Message (start) |
|---|---|
| no `--copilot` with `--host copilot` | `--host copilot needs --copilot, ...` |
| `--hermes-src` or `--hermes-python` with `--host copilot` | `--hermes-src is for --host hermes` (or `--hermes-python`) |
| `--copilot` is missing, a folder or unreadable | `--copilot: the Copilot CLI is ... of @github/copilot-linux-x64@1.0.123; this ...`, with the reason |
| `--copilot` is not the pinned executable | the same start, then the SHA-256 found |
| no namespace, a missing tool, a failed probe, a text off its pin | `--copilot: ...`, by probe, stage, exit status, id and digest |
| a cache path inside `--trusted-root` or `--out`, that is the `--log` file, or with a link on it | `--copilot: the cache path ...` |
| input the renderer refuses ([Renderer](#renderer), step 3) | `--baseline: <reason>: <path below the arm>` |
| a name listed in one arm and absent in the other | `the arms do not list the same skills: ...` |
| a request that expects a name neither arm lists | `--requests line N: expected '...' is not a skill either arm lists` |
| an arm whose list is empty | `--candidate: no skill to list: .` |

## CI recipe

[`docs/examples/eval-trigger-copilot.yml`](examples/eval-trigger-copilot.yml) follows every rule
of the [CI recipe](llm-layer.md#ci-recipe) for the hermes host: `pull_request_target` into the
default branch, an environment with required reviewers, the same hash-pinned, wheel-only install
of skillchecker before the pull-request checkout, the key in the eval step alone, `--out` under
`$RUNNER_TEMP`, a request ceiling, a deadline and a longer job timeout. It differs in these:

1. **Paths.** It runs for a pull request that changes a file below any of the three project
   roots, or the entry of a root, or of `.agents` or `.claude`, that is a link. A root or a
   skill that links to another folder of the repository needs that folder in `paths` too.
2. **No Hermes.** No Hermes fetch, lock or interpreter. In their place, before the pull-request
   checkout, a step reads `CLI_TARBALL` and `CLI_INTEGRITY` from the installed skillchecker
   (`skillchecker.llm.copilot_cli`), downloads the tarball, exits unless its SHA-512 is that
   integrity (`|| exit 1`, whatever the shell's options), and only then unpacks
   `package/copilot` into `$RUNNER_TEMP`, which the run gets as `--copilot`. The run checks the
   executable's SHA-256 against `CLI_SHA256` before it runs it
   ([CLI text at run time](#cli-text-at-run-time)).
3. **The namespaces.** The capture needs unprivileged user namespaces, which the hosted
   `ubuntu-latest` runner blocks through `kernel.apparmor_restrict_unprivileged_userns`; a step
   sets it to `0` with `sudo` when `unshare -rn true` fails, as the `copilot-capture` job does.
4. **The arms** are the two checkouts' roots: `--baseline base --candidate pr`.
5. **The upload** is `trigger.json` alone, after the run, with `if: always()`, and the workflow
   stores no other file: it runs no action but checkout, setup-python and upload-artifact (no
   local action), none of them with a cache, has one upload of one path, and writes nothing to
   the job summary. The run directory and its `calls/` hold each reply as received (item 5 of
   [CLI text at run time](#cli-text-at-run-time)), and the cache, under
   `~/.cache/skillchecker` on the runner, holds the CLI's texts; a `--log` file stays on the
   runner too.

`tests/test_ci_recipe.py` checks each rule on both examples, that a copy that breaks rules fails
exactly the rules it breaks, and that each way of uploading more than `trigger.json` (the run
directory, `calls/`, the report with `calls/`, a glob, a second upload of the log or the cache,
`actions/cache`, a cache of setup-python, another action, a local action, the job summary, an
upload before the run) breaks the recipe. The `eval-trigger-copilot-recipe` job in CI runs the
example's commands as written, with the CLI fetched from npm, against the stand-in router on
`127.0.0.1` with a dummy key, and fails unless the run exits `0` with the verdict `pass`; it
uploads nothing. The `eval-trigger-copilot-log` job then downloads that job's log through the
GitHub API, reads the CLI's texts the way the run does, and fails if the log holds a run of 24
characters of one, as written or as a JSON string, or does not show the run's report
(`tests/copilot_log_check.py`).

## Routing call

The call layer, the request file, the run directory and the gate are those of
[llm-layer.md](llm-layer.md). Only the system text changes:

```text
<skills_instructions>
...the skill tool's instructions, as read at run time...
</skills_instructions>

<skill>
<available_skills>
...the rendered list...
</available_skills>
</skill>

No tool can be called here. List the skills you would invoke with the skill tool before
replying to the user's message. Do not answer the message. Reply with JSON only:
{"skills": ["<skill-name>", ...]}, or {"skills": []} when no skill applies.
```

The user text is the request, verbatim. No tools are offered. The instruction after the list is
one line, wrapped here. Outputs that show the system text (`--log`, `--dry-run`) show
`<cli-text id="skill/description/skills_instructions"/>` in place of the element, and the
section with the placeholders of [CLI text at run time](#cli-text-at-run-time).

The `<skills_instructions>` element is the one in the `skill` tool's description, taken from it by
its tags. In Copilot the model picks a skill by calling the `skill` tool, and the rest of its system
prompt (23,620 to 30,288 characters in the probes, by model id) is around the list. The eval sends
neither: the layer does not send tools ([Skill text](llm-layer.md#skill-text)), and the rest of the
system prompt is not needed to compare two lists. Both arms get the same framing, so the paired
comparison measures the change in the list; the absolute rates are a proxy, as they are for the
hermes host. A mode that offers Copilot's `skill` tool and reads the tool calls as the answer,
without running anything, is [later](#later).

## Report: the per-pair confusion table

A hit rate says that a skill lost requests, not what the router returned instead. Counts of the
other skills returned mix a skill returned next to the expected one with a skill returned
without it; the table counts the two apart. It is implemented for the hermes host, and defined in
[Confusion table](llm-layer.md#confusion-table): per router and arm, over answered calls, for
each expected skill `E`, `calls`, `hits`, `zero_load`, and, for each other name `S`, `substitute`
(returned without `E`) and `co_load` (returned with `E`); for no-skill requests, the calls that
returned each name; always-on skills have no row. Names the arm does not list count in one
bucket, `null` in JSON and a `names not in the list` row in text; each name, and the bucket,
counts once per call.

The copilot host keeps the same table and fields. Only what the arm lists changes: a name in an
entry or on the names line, built-in skills included, counts under its name; a hidden or
not-loaded skill, like an unknown name, counts in the bucket.

The table is a report, not a gate: the verdict and the exit code do not change.

## Limits

- The renderer follows one CLI version, on the captures' platform, offline, in `-p` mode, with no
  personal, plugin, MCP or added skills, and with the session at the repository root. A user's
  session can show more skills, fewer (budget), or a different presentation (signed-in features,
  see [What the captures do not show](#what-the-captures-do-not-show)).
- The eval measures the list, not the session: no tool, no conversation, one routing call per
  request.
- A description that the CLI derives from the body, and a monorepo whose sessions start in
  subfolders, exit `2` or are out of scope.
- VS Code is not covered: it is a different host, and needs its own capture.
- A run needs the pinned CLI's Linux x64 executable on the machine, and a capture needs
  unprivileged user, network and PID namespaces (`unshare`). Any other build or version exits
  `2`, and so does a capture where the namespaces cannot be made; a run that finds a valid
  cache does not capture.

## Delivery

Each step works and is tested on its own:

1. This design, the case trees, the capture script and the captures, with each text the CLI
   wrote kept as a digest.
2. The per-pair confusion table in `eval trigger`, for the hermes host: scoring, JSON, text, and
   tests with the fake adapter.
3. The `copilot-capture` CI job: fetch the pinned CLI by integrity and regenerate the captures.
4. The renderer and its golden test against the captures, in the test job (no CLI needed, the
   CLI's texts replaced by stand-ins of the pinned lengths): the `render` cases byte for byte and
   the `refuse` cases by their exit `2`; and renderer-only tests for the refusals no capture
   holds (a space inside a name, a control character, a file that is not UTF-8, two skills with
   one name in one root, each YAML 1.1 spelling and tag). The CI job then also checks the
   `render` cases' `section_digest` with the real texts.
5. The run-time capture of the CLI's texts: the pins and the probe trees move into the package
   (`tests/copilot_cases.py` imports them), the one-skill probe case, the executable check, the
   capture, the checks against `CLI_TEXT`, the cache, each exit `2` tested with a stub
   executable and stub requests; the real CLI runs in the `copilot-capture` job.
6. `--host copilot` in `eval trigger`: `--copilot`, arm roots, the decision order across the
   arms, the system text, the manifest and report fields, end-to-end tests against the local
   server; README.
7. A CI recipe for `--host copilot`: the example workflow and its test. It fetches the pinned
   CLI by integrity and passes it as `--copilot`; it needs no Hermes checkout. It uploads
   `trigger.json` alone, which a test enforces; a CI job runs its commands against a local
   router, and another checks that job's log for the CLI's texts.

## Later

- **Tool-call routing**: offer the `skill` tool captured at run time, read the reply's tool calls as
  the answer, run nothing. It changes the call layer's rule that no request sends tools, on three
  wires, and needs its own design.
- **A signed-in capture**, to learn whether retrieval or the state note changes the list.
- **Sessions in a subfolder**, personal skills, and the body-derived description.
- **VS Code**: a capture of what it sends, then its own renderer if the format differs.
