# `eval trigger` for GitHub Copilot in VS Code: spike and decision

Status: decided, not implemented (issue #181). `eval trigger` gets no `--host vscode` and no
capture CI job for now. A one-off spike on 2026-12-31 showed that the skill list VS Code sends
its model can be captured offline. This document records what that capture showed, why the
host is not added, and how to repeat the capture. The lint changes the findings called for
are listed under [What the lint takes from it](#what-the-lint-takes-from-it). VS Code and its
Copilot components are under their own licence terms, so, as in
[eval-trigger-copilot.md](eval-trigger-copilot.md), this document describes their output in
its own words and identifies any text they wrote by its digest only.

## Decision

`eval trigger` covers `--host hermes` and `--host copilot` (Copilot CLI). Adding VS Code is
not worth its cost now:

- **Evaluation is the secondary surface.** The linter and the security checks are
  deterministic and gate CI. `eval trigger` measures, and the CLI host already measures the
  same renderer (see below).
- **The capture drives the editor's UI.** It depends on menu text, DOM selectors and a log
  line, so any VS Code update can break it. It breaks loudly, but each break needs a person.
- **Each pinned version is large.** The tarball is 364,382,913 bytes and unpacks to
  999,740,559 bytes. The CLI's pinned executable is one file.
- **Only one state can be captured.** The capture works signed out with experiments off.
  Signed in, or with experiment assignments, VS Code can add other built-in skills, so a
  signed-in user's list is not proven.
- **The texts are licensed.** As for the CLI, a fixture could keep only digests of the texts
  VS Code writes, and the user's own copy would have to supply them at run time.

Revisit if users ask for VS Code numbers that the CLI host does not give, or if VS Code ships
a headless entry point that sends the same request without the UI.

## What was run

| Item | Value |
|---|---|
| VS Code | 1.151.1, commit `5333c1dd678257d8b3d71cbd683e0923ad2d3d0d`, Linux x64 tarball, SHA-256 `c1deb877948ed2fc6245ed022871e965c75111387ca7a379006008d5386e8255` |
| Built-in chat extension | `GitHub.copilot-chat` 0.79.0 |
| Runtime | `@microsoft/copilot-sdk-linux-x64` 2.0.12-unstable.49385676310.g5d55d6d |
| Harness | the default Copilot harness, which runs on the same runtime as Copilot CLI |
| Compared with | Copilot CLI 1.0.123, as captured in [eval-trigger-copilot.md](eval-trigger-copilot.md) |

The Local harness, the editor's own prompt code, is deprecated, and VS Code's docs say it goes
in February 2027. The open-source prompt code therefore does not show what the default harness
sends, and a faithful capture has to run the product.

### How to repeat it

The method is the CLI capture's, with the editor in place of the CLI:

1. Unpack the pinned tarball and check its SHA-256.
2. Make a fresh git repository of probe skills, an empty `HOME` (or one holding the personal
   probe skills), and a user-data folder whose settings turn telemetry, experiments and
   workspace trust off, turn on `chat.agentHost.byokModels.enabled`, and set
   `editor.editContext` to `false` (without it, inserted text does not reach the chat input).
3. Add one model of vendor `customendpoint` in `User/chatLanguageModels.json` below the user-data folder,
   pointing at a stand-in OpenAI chat-completions server on `127.0.0.1` that records each
   request and streams `ok`. No sign-in and no key are needed.
4. Enter a network namespace whose only interface is loopback (`unshare -rn`) and bring `lo`
   up. Everything else runs inside it: a fresh namespace has its own loopback, so a stand-in
   started outside is out of reach.
5. Start the stand-in, then the desktop build on the probe repository's folder, with
   `--user-data-dir` naming the prepared folder, a fresh `--extensions-dir` (no installed
   extensions), `--ozone-platform=headless`, `--no-sandbox` (needed when running as root) and
   `--remote-debugging-port`. No X server is needed.
6. Over the Chrome DevTools Protocol, from a client in the same namespace: open the model
   picker's add-models entry, wait for the agent host to log that it found the custom model,
   close the dialog, focus the chat input, insert a prompt and press Enter.
7. Keep the one `POST /v1/chat/completions` the stand-in records, and stop only the processes
   the driver started.

One case took 35.6 s of wall time (a single measurement). The same probe tree in three runs gave
a byte-identical skill section: SHA-256 `d4c837357d1d97ca32e6574901cc1805ea99abde0d95a2a5a865f08ee65624be`,
3,587 UTF-16 code units. Nothing reached a real model.

## What VS Code shows its model

The skill list is a section of the system message with the same wrapper and entry shape as
Copilot CLI 1.0.123's. The `skill` tool takes `skill`, `server` and `uri`. Its description is a
different text from the CLI's (SHA-256 `bfd61ca8…`, 1,460 UTF-16 code units, against the
CLI's `a24818d9…`, 762), as the runtime is newer.

| Behaviour | VS Code 1.151.1 (Copilot harness) | Copilot CLI 1.0.123 |
|---|---|---|
| Project roots | `.github/skills`, `.agents/skills`, `.claude/skills` | same |
| A name in several roots | the `.github` copy wins over the `.agents` and `.claude` copies; `.agents` against `.claude` alone was not probed | `.github`, then `.agents`, then `.claude` |
| Order of project skills | one list sorted by name, capitals first | same |
| Escaping, folded YAML | XML-escaped; a folded value is one line | same |
| Description of 1,024 / 1,025 ASCII characters | listed whole / not loaded | same; the CLI's limit is 1,024 UTF-16 code units, so 1,023 letters and an emoji are not loaded; VS Code's non-ASCII boundary was not probed |
| A skill below a grouping folder (`nested/deeper`) | found | same |
| `name` differs from its folder (`other-name` in `nofm-name-mismatch`) | loaded, listed as `other-name` | same |
| `name` with capitals (`Upper-Case`) | loaded | same |
| `disable-model-invocation: true` | not listed | same |
| Personal roots | `~/.copilot/skills`, then `~/.agents/skills`, as `user`; `~/.claude/skills` is not read | the same two roots |
| Built-in skills | `troubleshoot` (`sdk`) first; extension skills (`create-canvas`, `record-video`, `typescript-setup`, `typescript-update`) as `plugin` after the project skills; each extension skill is gated by settings or experiments | `customize-cloud-agent`, `github-pr-media`, `pr-stack` as `builtin` after the project skills |
| Where personal skills go | last, after the `plugin` entries | after the project skills |
| Budget | 29 entries totalling 29,047 UTF-16 code units were listed whole and the next would have made 30,144, so the limit is between 29,047 and 30,143; whether it scales with the model was not measured | 15,000 |
| Names line over budget | the same prefix as the CLI's (SHA-256 `5c7fe537…`, 46 UTF-16 code units) | same |

Not captured: a signed-in session or one with experiment assignments, the direct-endpoint BYOK
mode, the Responses and Messages wires, model ids other than the stand-in's, a session in a
subfolder or a multi-root workspace, skills from `chat.agentSkillsLocations`, MCP skills,
agent plugins, the exact budget, and the Local harness.

## What the lint takes from it

The `vscode` host profile was checked against each finding. A finding the profile already
matched changes nothing.

| Finding | Lint before | Change |
|---|---|---|
| `name` differs from its folder and the skill still loads | `host.vscode.name-matches-dir`, an error. The reference says the name must match. | Now a **warning**. VS Code loads such a skill: the Copilot harness by its `name` (this capture), the Local harness by its folder's name (`promptsServiceImpl.ts` at `5333c1dd`, lines 1525-1528), and VS Code's own editor marks the mismatch a warning (`promptValidator.ts`, lines 108-113). The message says so, and that the reference says an extension's skill (`chatSkills`) with a mismatch is not loaded: that case was not captured. |
| A name with capitals loads | `host.vscode.name-format`, an error whose message said VS Code does not load such a skill | Stays an error, as VS Code's editor marks it one (`promptValidator.ts`, lines 95-101) and the reference says such a skill silently fails to load. The message now says the name is not one or more lowercase letters, digits and hyphens, that the reference says such a skill fails to load, and that 1.151.1 still loads a name with capitals. Other characters were not captured. |
| Personal roots `~/.copilot/skills` and `~/.agents/skills`, not `~/.claude/skills` | No user locations: a skill in a folder that `user-dirs` names `~/.copilot/skills` got `host.vscode.not-in-root`, while the `copilot` host accepted it | `host.vscode.not-in-root` lists `~/.copilot/skills` and `~/.agents/skills` under `user-roots`, with the layout `<name>/SKILL.md`, as the `copilot` host does, and its message names them and `user-dirs`. `~/.claude/skills` stays a location no host knows. |
| `disable-model-invocation: true` hides a skill | Accepted as a documented field, no finding | None: VS Code does what its reference says, and the same as the CLI. |
| Project root precedence | No host has a rule for a name in several roots | None: VS Code matches the CLI. |
| Extension-contributed skills | `extension-contributes: chatSkills` accepts a skill an extension lists | None. |
| Built-in skills | No host has a rule for a project skill that shares a built-in's name | None: which built-in a project skill replaces in VS Code was not probed. |
| A skill below a grouping folder loads | `host.vscode.not-in-root`, as `host.copilot.not-in-root` does for the CLI, which also loads it | None: both hosts follow their docs' `<name>/SKILL.md` layout ([copilot-rules.md](copilot-rules.md#user-level-locations)); changing that is a question for both hosts. |

## If it is picked up again

VS Code's Copilot harness and Copilot CLI render the list with one runtime, so a VS Code host
would be the copilot renderer with another profile, not a new renderer. The profile holds the
built-in entries and where they go, the budget, the `skill` tool text and the capture driver.
The steps would be: a capture script with digest-only fixtures and a CI job, which also pins
the budget by bisection; the renderer generalised over that profile with `--host vscode`;
the texts read at run time from the user's own pinned VS Code against pinned digests; and a
CI recipe.
