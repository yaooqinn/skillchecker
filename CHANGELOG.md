# Changelog

All notable changes to this project are listed here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Fixed

- **An HTTP 403 that says the model's provider refused the text is a refusal, not a run
  error.** The GitHub Copilot API answered one text sent to a `--jury` juror with HTTP 403 in
  each of three invocations, so a `security --judge --jury` run stopped there and each
  `--resume` stopped on it again (#535); one more request for that text got the JSON body
  `{"error": {"code": "forbidden", "message": "The model provider refused this request: ..."}}`.
  Such a 403, on any wire, is now the call's
  `no answer: refusal`, stored by status and not sent again, as an HTTP 422 `cyber_policy`
  already is: in `security --judge` that model's vote is `unknown` and, with `--jury`, the other
  two votes decide. The body is read only to find that code and the message's opening words,
  and nothing of it is kept. Any other HTTP 403, as for a refused key or account, still stops
  the run at once and exits `2`; it is never retried.

## [0.28.0] - 2027-01-01

### Added

- `security --judge ... --jury ENDPOINT:MODEL,ENDPOINT:MODEL`, opt-in, adds two juror models to
  the judge, as measured in [security-judge-jury.md](docs/security-judge-jury.md) (#531, #532).
  Each juror is sent every text the judge is, with the same rubric, files and options, so a run
  makes three times the calls. A skill's verdict is the one at least two of the three votes
  give, else `unknown` as `no majority`: an `unknown` vote counts for neither verdict, and a
  text not sent, such as one over 64 KiB, stays `unknown` with its reason. The rule is the
  measurement's, one function that `bench/judge/jury.py` now imports from the package. No two of
  the three may be the same model at the same URL, under one endpoint name or two. Each
  report row records every model's vote (`votes`), the manifest names the jurors (`jurors`), so
  a `--resume` with other jurors, in another order or without them exits `2`, and the
  accounting has a row per juror. Every juror whose host is not loopback needs
  `--allow-remote`, as the judge does, checked before any key is loaded; `--max-requests`
  counts every model's calls; the preflight counts the calls to each host; and a juror whose
  every call, two or more, got HTTP 400 exits `2`, as the judge does. The default stays the
  judge alone, and a run without `--jury` writes the same report as before. The command stays
  advisory, and `lint`, the GitHub Action and the Azure Pipelines template do not run it.

## [0.27.0] - 2026-12-31

### Upgrading from 0.26.0

- **`host.vscode.name-matches-dir` is a warning (#181):** a skill whose `name` is not its
  folder's name got this finding as an error; it is now a warning. VS Code 1.151.1 still loads
  such a skill from a skill folder, by its `name` in the Copilot harness and by its folder's
  name in Local, and its own editor marks the mismatch a warning
  ([findings](docs/eval-trigger-vscode.md)). The message now says so, and that the reference
  says an extension's skill (`chatSkills`) with a mismatch is not loaded, a case the capture
  did not cover. So a run with the default `--fail-on error` that 0.26.0 failed only for
  this finding can pass, and the SARIF `level` of the finding is `warning`. The finding keeps
  its fingerprint, so a baseline entry for it still matches. On the release trials' 32 public
  repositories no such finding is reported; the one in this repository's fixtures (in three
  of the trials' trees) changed severity and message, and none came or went.
- **Personal skill folders for `vscode` (#181):** `host.vscode.not-in-root` now accepts a
  `<name>/SKILL.md` in a folder that the config's `user-dirs` names `~/.copilot/skills` or
  `~/.agents/skills`, or below a folder it names `~` or `~/.copilot`, as
  `host.copilot.not-in-root` does: VS Code's Copilot harness reads these two personal folders,
  and not `~/.claude/skills`. Such a file loses its `host.vscode.not-in-root` (warning) and
  gets the host's other checks, so findings can come, such as `host.vscode.name-format`
  (error), and a run that 0.26.0 passed can fail. A config without `user-dirs` sees no change;
  no tree of the release trials has one.

### Changed

- **`vscode` skill rule texts (#181):** the message of `host.vscode.name-format` no longer says
  that VS Code does not load such a skill: it says the name is not one or more lowercase
  letters, digits and hyphens, that the VS Code reference says such a skill fails to load, and
  that VS Code 1.151.1 still loads a name with capitals. Its severity, error, is unchanged, as
  VS Code's editor marks such a name an error. The message of `host.vscode.not-in-root` also
  names the personal folders `~/.copilot/skills` and `~/.agents/skills` and `user-dirs`. The
  `source` of `host.vscode.not-in-root`, `host.vscode.name-format` and
  `host.vscode.name-matches-dir` cites the VS Code 1.151.1 source and the capture. Each finding
  keeps its fingerprint. On the release trials, 21,975 `host.vscode.not-in-root` findings differ
  in message and `source` (21,951 in the 32 public repositories, 24 in this repository's trees),
  and no `host.vscode.name-format` finding is reported.
- **Judge server identity (`bench/judge`, not part of the package; #106):** `llama.py` records
  in the server's identity the backend libraries its binary loads (`backends`), the devices it
  lists (`devices`) and the features each backend reports in llama.cpp's `system_info` line
  (`backend_features`), and starts the server with `--device none`, so it runs on CPU whatever
  the build: a GPU, BLAS or other CPU-variant build of one llama.cpp commit had the identity of
  its CPU-only build. So a server record that 0.26.0's `llama.py start` wrote lacks these
  fields, and `llama.py check` refuses it, as does `measure.py` on track A: stop that server
  (`llama.py stop` with its record) and start it again. A track A run started under such a
  server cannot continue under the new one. A track A acceptance freeze whose identity lacks one
  of these fields is refused by `measure.py`, which names the field and asks for a new freeze;
  track B's identity records none of them.

## [0.26.0] - 2026-12-31

### Upgrading from 0.25.0

- **VS Code settings locations on macOS (#353, #514):** on macOS, a location that a
  `.vscode/settings.json` inside the lint root adds (`chat.agentSkillsLocations`,
  `chat.agentFilesLocations`, `chat.instructionsFilesLocations`), as the `in-root` checks with
  `settings:` read it (the `vscode` host's, and those of a host profile from `host-dirs` or a
  repository rule), now matches the lint root's names and a checked file's without case, by
  Unicode's full case folding, and in either canonical normal form (NFC or NFD), as macOS's
  default volume does. So such a location can hold files that 0.25.0 did not find in it:
  - One that leaves the lint root and comes back with the root's name in another case, such
    as `../repo/skills` in a root named `Repo`, is now read. Its
    `repo.settings-location-ignored` (info) "outside the lint root" goes, unless another
    location of that setting in that file is outside the lint root too.
  - One inside the root in another case than its folder, such as `My-Skills` for a folder
    `my-skills`, or `STRASSE` for `straße`, now holds that folder's files.
  - One whose names are in another Unicode normal form than the lint root's or a folder's,
    such as `Café` written with `e` and a combining acute accent (NFD) for a folder whose `é`
    is one code point (NFC), is read and holds that folder's files in the same way.
    Compatibility normalization is not applied: `x²` does not match `x2`. On an HFS+ volume,
    which does not decompose U+2000 to U+2FFF and U+F900 to U+FAFF, a name with one of those,
    such as U+2126 OHM SIGN, can name another folder than its NFD form.

  A file in such a location that no other location holds loses the finding of each such check
  (`host.vscode.not-in-root`, `host.vscode.agent-not-in-root` or
  `host.vscode.instructions-not-in-root` for `vscode`) and can get the other checks of the
  host that loads it, so their findings can come, such as `host.vscode.name-matches-dir`
  (error). So a run can pass where 0.25.0 failed, or fail where it passed. A finding of each
  check keeps its 16 hex digits; its `-N` changes where one before it with the same 16 hex
  digits comes or goes, and a baseline entry for a finding that goes, or for an old `-N`, can
  be reported unused (`repo.baseline-unused`) or match another finding. On a volume
  formatted case-sensitive such a location can name another folder, which VS Code reads
  instead. On Linux nothing changes.
- **An instructions location that names its workspace folder in another case or normal form
  (#353, #514):** on macOS and Windows, a `chat.instructionsFilesLocations` location that
  names the folder that holds `.vscode` in another case, such as `../work` from a folder
  `Work`, or `../repo` from a lint root `Repo`, and on macOS one that names it in another
  Unicode normal form, such as `../Café` written with `e` and a combining acute accent (NFD)
  from a folder whose `é` is one code point (NFC), is now searched up to 5 folders down, as
  VS Code searches it: it searches only the top of a location that is the workspace folder
  itself, which it tells by its names as written, with case and normal form. 0.25.0 searched
  only the top on Windows, and on macOS found no file in such a location (see above). A
  `*.instructions.md` file in a subfolder there that no other location holds loses its
  `host.vscode.instructions-not-in-root` and gets the host's other checks, so findings go and
  come, with the same effects on a run, the `-N` and a baseline as above.
- **An instructions location that ends in `/` (#353):** on every system, a
  `chat.instructionsFilesLocations` location that ends in `/` and names the folder that holds
  `.vscode`, such as `./`, is now searched up to 5 folders down, as VS Code searches it: it
  keeps the `/` when it joins the location, so the location is not the workspace folder
  itself to it. 0.25.0 searched only its top. A file in a subfolder there loses its finding and
  gets the host's other checks as above. A location without the `/`, such as `.`, is still
  searched only at its top.

### Fixed

- On macOS, a VS Code settings location that names the lint root or a folder in it in another
  case is read, as VS Code reads it on the default, case-insensitive volume; it was reported
  outside the lint root, or matched no file (#353).
- On macOS, a VS Code settings location whose names are in another Unicode normal form than
  the lint root's or a folder's in it, such as `Café` in NFD for a folder named in NFC, is
  read, as APFS finds a name in either canonical normal form; it was reported outside the lint
  root, or matched no file (#514).
- On Windows, a VS Code instructions location that names its workspace folder in another case
  is searched in its subfolders, as VS Code searches it; only its top was searched (#353).
- A VS Code instructions location that ends in `/` and names its workspace folder, such as
  `./`, is searched in its subfolders, as VS Code searches it; only its top was searched
  (#353).
- The judge measurement's `measure.py` (`bench/judge`, not part of the package) no longer makes
  a finished run unscoreable when the judge refuses to resume it (#141). Run again on a run in
  `--out`, it wrote a `resume` check, ran `skillchecker security --judge --resume`, and wrote
  an `after` check with the exit code even when the judge refused before any call, as it does
  when the run's judge manifest records another skillchecker version or report format, or a
  lock is left in the run directory; then `score.py` refused the run, as its last invocation
  did not finish. Before each invocation after the first, it now looks for the lock and runs
  the invocation as a dry run, which sends no call; on a refusal it stops with the judge's
  message and writes no check line, so a run that finished scores as before. A run the judge
  would not resume is still not continued. One invocation now holds the run from reading its
  checks to writing its last, with `measure.lock` in `--out`, so a second started meanwhile is
  refused before it reads them and writes no check line. An invocation whose judge exits
  non-zero names its own first call not stored, where it could stop with a `KeyError` when
  another invocation had written a check since. A `skillchecker` started by hand on the run
  directory, or a run directory the judge cannot lock while `checks.jsonl` stays writable, can
  still leave a finished run unscoreable (`bench/judge/README.md`).

## [0.25.0] - 2026-12-30

### Upgrading from 0.24.0

- **`security.mcp-unpinned-package` reads more launchers and shell strings (#431):** with
  `rule-packs: [security]`, the rule now also reads servers that start `bunx` (or `bun x`),
  `pnpm dlx` (or `pnpx`, `pnx`), `yarn dlx`, `pipx run`, `dnx` (or `dotnet tool execute`,
  `dotnet tool exec`, `dotnet dnx`), `docker run` or `podman run` (also as `container run`), and a launcher inside
  a POSIX shell's `-c` string (`sh`, `bash`, `zsh`, `dash`) or after `cmd /c` (or `/k`). So a
  warning comes for each such server on a package with no exact version or an image with no
  digest, such as `bunx some-mcp@latest`, `docker run owner/some-mcp:1.2.3` (a version tag
  too, as a tag can be moved) or `cmd /c npx -y some-mcp`. A shell string that names a
  launcher but is not one simple command, such as `sh -c "cd /srv && exec npx -y some-mcp"`,
  now gets `repo.not-checked`, an error, on its line, so a run with the default
  `--fail-on error` that 0.24.0 passed can fail; a run with `--fail-on warning` or
  `--fail-on info` can fail on the warnings too. The findings are new, with fingerprints of
  their own, so a baseline that 0.24.0 wrote does not accept them: to accept one, add its
  entry, with a reason, to the baseline. The rule's message now also names an image with no
  digest; the fingerprint does not hash the message, so no finding's fingerprint moves, and
  this change removes no finding 0.24.0 gave. A config with neither the pack nor a rule of
  its own with `check: {type: mcp-unpinned-package}` gets no new finding; such a rule reads
  the same launchers and gives the same `repo.not-checked`.
- **`security.mcp-unpinned-package` reads launcher arguments as uv and npm do (#434):** with
  `rule-packs: [security]`, on a server that `uvx`, `uv tool run`, `npx` or `npm exec`
  starts, warnings go where the launcher installs no package, such as `uvx python3.13d`,
  `uvx --from cpython3.12 python`, `uvx 'python>=3.13.dev0'`, `uvx -vh some-mcp` or
  `npm exec -h --package=some-mcp`: a run with `--fail-on warning` that 0.24.0 failed can
  pass, and a baseline entry that accepted one is reported as `repo.baseline-unused` (info),
  which fails a run with `--fail-on info`. Warnings come where it does install one, such as
  `uvx python-lsp-server` or `npm exec --strict-allow-scripts some-mcp`, so a run with
  `--fail-on warning` that 0.24.0 passed can fail; they are new, with fingerprints of their
  own, so a baseline that 0.24.0 wrote does not accept them. A fingerprint hashes the finding's
  detail, which names the package, so a server whose package now reads otherwise, such as
  `npx --yes false --package=some-mcp` (now `npx false`), loses its finding and gets a new one.
  Warnings of one file with the same detail are numbered in order (`-1`, `-2`), so where one
  of them goes, such as the first in `uvx --from 'python>=3.13.dev0' --with
  'python>=3.13.dev0' python`, the one that stays takes the first number: the entry that
  accepted the gone one accepts it, and the stayed one's own entry is reported unused.
- **The servers of a Copilot CLI marketplace entry are read (#439):** the marketplace file
  Copilot CLI reads in a folder, the first of `marketplace.json`, `.plugin/marketplace.json`,
  `.github/plugin/marketplace.json` and `.claude-plugin/marketplace.json`, is now of the
  `mcp-config` kind and of a new kind, `plugin-marketplace`; so is each
  `.claude-plugin/marketplace.json`, of `mcp-config`, and the `.json` file an entry's
  `mcpServers` names, for a plugin that ships no MCP configuration of its own. With
  `rule-packs: [security]`, `security.mcp-unpinned-package` and
  `security.mcp-literal-credential` read the servers each entry declares inline and those of
  the named file, so warnings can come in a repository that holds such a file; they are new,
  with fingerprints of their own, so a baseline that 0.24.0 wrote does not accept them, but
  for one case: in a `marketplace.json` that 0.24.0 already read as an MCP file, such as one
  a manifest names or a glob of a config's own `kinds` map holds, a new entry server shown
  alike to one the file declares at its top level is numbered with it in file order, so the
  baseline entry of the old one can accept the new one. Errors can come too, which fail a run
  with the default `--fail-on error`: `repo.not-checked` on an entry's server whose shell
  string the check does not read, and `repo.frontmatter-unchecked` on a marketplace file that
  is not a JSON object, such as a `marketplace.json` of other data, as for any other MCP file,
  when no selected host's rule reports the same parse error: the `copilot` host's warning does
  for a file both readers fail on alike, such as an array, but not for one they fail on
  differently, such as an array after a comment. With `rule-packs: [security]`, the `copilot`
  host or a repository rule of the `mcp-config` kind, a marketplace file or a file an entry
  names that the pack, the host or the rule now reads, which 0.24.0 did not, and that cannot be
  read, such as a `.github/plugin/marketplace.json` over 1 MiB or an entry's `servers.json`
  that is a broken link, gets `repo.not-checked`, an error, which fails a run with the default
  `--fail-on error` that 0.24.0 passed; it is new, so a baseline that 0.24.0 wrote does not
  accept it. A file 0.24.0 already read, such as an entry's `mcp.json` with the pack, keeps its
  finding. With the `copilot`
  host, `host.copilot.plugin-marketplace-all-tools` (info) and `host.copilot.mcp-all-tools`
  (info, in the named file) can come, which fail a run with `--fail-on info`, and
  `host.copilot.plugin-marketplace-json` and `host.copilot.plugin-marketplace-duplicate-key`
  (warnings) on a marketplace file that is not a JSON object, such as one with a comment or a
  `marketplace.json` of other data, or that repeats a key, which fail a run with
  `--fail-on warning`. None of the 238 marketplace files Copilot CLI reads in the release
  trials' 32 repositories, nor of 439 public ones, gets either. With the default kinds, the
  summary's `files` (JSON, SARIF `properties`) has a new key, `plugin-marketplace`, and its
  `mcp-config` count, of the files a selected rule of the kind reads, grows by the marketplace
  files and the files entries name with the pack or a repository rule of the kind, and by the
  files entries name with the `copilot` host. A config with its own `kinds` map reads a marketplace file's entries
  for the pack where its `mcp-config` kind holds the file, such as by the new kind item
  `{copilot-plugin: marketplace}` or a glob, and its `{copilot-plugin: mcp-servers}` item now
  also holds the file an entry names; the three `copilot` host rules above need a
  `plugin-marketplace` kind too, such as `plugin-marketplace: [{copilot-plugin: marketplace}]`.
- **`security.mcp-unpinned-package` follows Claude Code's merge of a plugin's MCP sources per
  installation (#442):** with `rule-packs: [security]`, or a rule of a config's own with
  `check: {type: mcp-unpinned-package}`, a server of a plugin's `.mcp.json` that its
  `.claude-plugin/plugin.json` declares again is now reported, as a host reads a `.mcp.json`
  on its own and Copilot CLI loads a plugin's; so is a server of a Claude Code manifest's or
  marketplace entry's list that comes before a path whose file does not declare its name, or
  before a definition Claude Code does not load, such as one with no `command`, and each
  server of such a list where Claude Code installs no plugin by it, such as an entry of a
  `.github/plugin/marketplace.json`, or of an entry whose plugin folder is not there. These
  warnings can fail a run with `--fail-on warning` that 0.24.0 passed, and such a server whose
  shell string the check does not read gets `repo.not-checked`, an error, which fails a run
  with the default `--fail-on error`; they are new, with fingerprints of their own, so a
  baseline that 0.24.0 wrote does not accept them. A server of a file that a Claude Code
  manifest or entry names, other than a `.mcp.json`, `mcp.json` or `mcp-config.json`, which a
  later source of every list that loads it declares again with a definition Claude Code
  loads, and which no Copilot CLI or Codex manifest or entry names, nor Copilot CLI reads as
  a plugin's manifest, is no longer reported: a run with `--fail-on warning` that 0.24.0
  failed can pass, and a baseline entry that accepted it is reported as
  `repo.baseline-unused` (info), which fails a run with `--fail-on info`. On the release
  trials' 32 repositories no finding comes or goes; on 1,220 public Claude Code manifests and
  marketplace files 12 warnings come and none goes
  ([docs/mcp-config.md](docs/mcp-config.md#measured-on-claude-codes-merge)).
- **Claude Code plugins follow the manifest name rules, and a marketplace file that repeats a
  key adds no plugin (#443):** a `.claude-plugin/plugin.json` whose `name` holds a space
  (U+0020), a control character or a bidirectional-formatting character no longer installs
  its plugin, as one with no `name` did not. With the `claude-code` host, both now get
  `host.claude-code.plugin-manifest-name` (warning), and of such a plugin the subagents lose
  their `plugin-agent` checks, and a skill found only through its `skills` key, and its
  plugin-root `SKILL.md` where no other root holds it, get `host.claude-code.not-in-root` (a
  skill in a folder of its `skills/` folder still loads). With any hosts, a `.json` file found
  only through its `mcpServers` is no longer of the `mcp-config` kind, and one a glob of the
  kind still holds, such as `mcp.json`, is no longer read in the bare format (a `.mcp.json` or
  `.github/mcp.json` still is); with
  `rule-packs: [security]` the manifest's inline servers (of one whose `$schema` names no
  Agent Plugins version), which no installation loads then,
  are each read by `security.mcp-unpinned-package`. A `.claude-plugin/marketplace.json` that
  repeats a key
  in an object, at any depth, adds no plugin, as a manifest that repeats one installs none,
  where 0.24.0 read the last value: a plugin that only it added loses its skills, subagents
  and named MCP files in the same way, and a file under such a plugin's `agents/` folder that
  is also of the `agent` kind, such as one under `.claude/agents`, gets the `agent` checks
  again, whose errors, such as `host.claude-code.agent-frontmatter-yaml`, fail a run with the
  default `--fail-on error`; its entries' inline servers, which no installation
  loads then, are each read by `security.mcp-unpinned-package`, as the pack reads the file:
  with the last value of a repeated key. Each `.claude-plugin/marketplace.json` is of a new
  kind, `claude-plugin-marketplace`, on which the `claude-code` host reports
  `host.claude-code.plugin-marketplace-json` (warning) on a file that is not a JSON object,
  such as one with a comment or a trailing comma, and
  `host.claude-code.plugin-marketplace-duplicate-key` (warning) on one that repeats a key;
  neither adds a plugin here. With `rule-packs: [security]`, the first takes the place of
  `repo.frontmatter-unchecked` (error) on a marketplace file that both readers fail on alike,
  such as an array, as the `copilot` host's warning does, so a run with the default
  `--fail-on error` that 0.24.0 failed can pass, though the pack still reads no server of it.
  These warnings and the location warnings can fail a run with
  `--fail-on warning` that 0.24.0 passed; and since the `claude-code` host now reads each such
  file, one it cannot read, such as one over 1 MiB or a broken link, gets `repo.not-checked`
  (error), which can fail a run with the default `--fail-on error` that 0.24.0 passed. The
  findings are new, with fingerprints of their own, so a
  baseline that 0.24.0 wrote does not accept them, and a baseline entry that accepted a
  finding that goes is reported as `repo.baseline-unused` (info). With the default kinds, the
  summary's `files` (JSON, SARIF `properties`) has a new key, `claude-plugin-marketplace`. A
  config with its own `kinds` map needs a `claude-plugin-marketplace` kind, such as
  `claude-plugin-marketplace: ["**/.claude-plugin/marketplace.json"]`, for the two marketplace
  rules. On the release trials' 32 repositories (435 manifests, 19 marketplace files) and on
  the public sample of #442 (1,220 code search results, fetched with the files beside them:
  1,033 manifests and 262 marketplace files), every manifest has a `name` that keeps the rules,
  no marketplace file repeats a key or is not a JSON object, and no finding comes or goes.
- **A named MCP file called `plugin.json` is read as an MCP file (#440):** a `plugin.json`
  that a manifest or a marketplace entry names in `mcpServers`, such as
  `"mcpServers": "./config/plugin.json"`, is now read as any file a manifest names, as JSON
  with comments, under `mcpServers`, else `servers`, else in the bare format, whatever its
  `$schema`, and still as a manifest for its inline servers. With `rule-packs: [security]`,
  `security.mcp-unpinned-package` and `security.mcp-literal-credential` read its servers in
  the bare format, under `servers`, or in a file with a comment, and
  `security.mcp-unpinned-package` also those under `mcpServers` beside an Agent Plugins
  `$schema`, whose credentials 0.24.0 already reported; with the `copilot` host, where Copilot
  CLI names it, `host.copilot.mcp-all-tools` reads its servers in the bare format, in a file
  with a comment, or beside an Agent Plugins `$schema`. These warnings and info findings are
  new, with fingerprints of their own, so they can fail a run with `--fail-on warning` or
  `--fail-on info` that 0.24.0 passed, and a baseline that 0.24.0 wrote does not accept them;
  such a server whose shell string the check does not read gets `repo.not-checked`, an error.
  A finding that 0.24.0 gave on such a file, such as on a server under `mcpServers` in strict
  JSON, keeps its fingerprint. Such a file with a comment no longer gets
  `repo.frontmatter-unchecked` (error) from the `security` pack's rules, nor
  `host.copilot.mcp-config-json` (warning), so a run that 0.24.0 failed on them can pass; a
  rule that reads it as a manifest, as JSON, still cannot read it. A server that a later such file in a Claude Code
  manifest's list declares again, with a definition Claude Code loads, is no longer reported
  where `security.mcp-unpinned-package` left it out for any other later file; a baseline entry
  that accepted it is reported as `repo.baseline-unused` (info). On the release trials' 32
  repositories and the public sample of #442, no manifest or entry names a file called
  `plugin.json`, and no finding comes or goes.
- **A named MCP file is found through the links of its path (#441):** a file that a manifest
  or a Copilot CLI marketplace entry names in `mcpServers` by a path through a folder link,
  such as `./alias/s.json` with `alias -> .`, or a manifest's `./dir/s.json` with
  `dir -> ../elsewhere`, is now read as a named file where the walk lists it below the plugin
  (`p/s.json`, `p/dir/s.json`), and at each such path when two lead to it, as the hosts follow
  the links; an entry's path still counts only where its file resolves inside the plugin, and
  a link out of the lint root is still not followed. So its servers get the findings of a
  named file, such as
  `security.mcp-unpinned-package` and `security.mcp-literal-credential` with `rule-packs:
  [security]` and `host.copilot.mcp-all-tools` with the `copilot` host, in the bare format and
  with comments too, and one that is not a JSON object gets `repo.frontmatter-unchecked` or
  `host.copilot.mcp-config-json`. In Claude Code's merge, a file is known by where its path
  leads: a server that a later path through a link replaces is now read in the file that
  replaces it, and a file named again by another path counts once, at its last place, so a
  server of it that 0.24.0 left out as replaced is reported; so is a server that a later path
  through a link out of the plugin, even one that leads back, declares again, as Claude Code
  does not load that file from a marketplace that does not hold the link's target. These
  findings are new, with
  fingerprints of their own: they can fail a run that 0.24.0 passed, with `--fail-on warning`
  or `--fail-on info`, or with the default `--fail-on error` for an error, and a baseline that
  0.24.0 wrote does not accept them. On the release trials' 32 repositories and the public
  sample of #442, no named path goes through a link, and no finding comes or goes
  ([docs/mcp-config.md](docs/mcp-config.md#links-in-a-named-path)).

### Added

- `security.mcp-unpinned-package` reads more package launchers (#431), each as its page
  documents its options: `bunx` and `bun x`, `pnpm dlx`, `pnpx` and `pnx`, and `yarn dlx`
  (npm package specs, read as for `npx`); `pipx run` (`--spec`, `--with`, the app as a
  requirement, as for `uvx`); `dnx`, `dotnet tool execute`, `dotnet tool exec` and `dotnet dnx` (a NuGet package with
  no version or a version range, such as `Some.Mcp@2.*`; a bare version is exact, as the SDK
  reads it); and `docker run` and `podman run`, on an image with no digest, whatever its tag,
  since the Docker pages say a tag can be moved and a digest pins an image. A launcher inside a
  shell string is read when the string is one simple command: a POSIX shell's `-c` string split
  as `shlex` splits it, with nothing for the shell to expand, after `exec` and variables set for
  the command, and the words after `cmd /c` with none of the characters its page names special;
  a string in another form that names a launcher is reported as `repo.not-checked`, rather
  than guessed. On the 32 repositories of the release trials it adds 4 warnings and 1
  `repo.not-checked`; on 2,110 public `.mcp.json`, `.vscode/mcp.json` and `.codex/config.toml`
  files it adds 156 warnings and 8 `repo.not-checked`, each the pattern it names, and removes
  none ([docs/mcp-config.md](docs/mcp-config.md#more-launchers)).
- The MCP servers of a Copilot CLI marketplace entry are read (#439), as the plugin reference
  documents an entry's `mcpServers`: "an inline server map or a path to a JSON configuration
  file", "used when the plugin source does not ship its own MCP configuration". The marketplace
  file is the first of the four locations the reference lists in a folder; an entry's path is
  read from the folder its `source` names, below the marketplace's `metadata.pluginRoot` if
  any, as a legacy manifest's paths are from the plugin's, which the page does not say and
  Copilot CLI 1.0.129 was observed to do. The `security` pack
  reads every entry's inline servers, also in a list of paths and server maps, and the named
  file of a source folder that holds a legacy plugin, or no manifest, and no MCP configuration
  of its own (a `.mcp.json`, `.github/mcp.json` or manifest `mcpServers`); Copilot CLI 1.0.129
  was observed to use no entry's servers for an Agent Plugins plugin. The `copilot` host reports
  `"tools": ["*"]` in the servers Copilot CLI uses, inline as
  `host.copilot.plugin-marketplace-all-tools`. On the 32 repositories of the
  release trials no finding comes or goes, as none of their marketplace entries has
  `mcpServers`; on 453 public marketplace files with `mcpServers` it adds 146
  `security.mcp-unpinned-package` warnings, each the pattern it names, and removes none; none
  of the 15 inline servers there with `"tools": ["*"]` is one Copilot CLI uses
  ([docs/mcp-config.md](docs/mcp-config.md#measured-on-marketplace-files)).

### Fixed

- Claude Code installs a plugin by a `.claude-plugin/plugin.json` whose `name` keeps the
  [manifest reference](https://code.claude.com/docs/en/plugins/manifest-reference#name)'s
  rules, "non-empty, with no spaces, `@`, `:`, path separators, control characters, or
  bidirectional-formatting characters", as far as Claude Code holds them on every way it
  installs a plugin (#443): Claude Code 2.1.357 refused a space (U+0020), a control character
  and a bidirectional mark, embedding, override or isolate both from a marketplace and with
  `--plugin-dir`, and installed a plugin whose name held `@`, `:`, `/`, `\` or another space
  from a marketplace, so such a name still installs one, and a manifest without such a name is
  now reported. A `.claude-plugin/marketplace.json`
  that repeats a key is read as a manifest that repeats one (#358), though Claude Code 2.1.357
  was observed to read its last value, and one that is not a JSON object, which Claude Code
  2.1.357 refused to add ("Invalid JSON"), is now reported
  ([README, Limitations](README.md#limitations)).
- `security.mcp-unpinned-package` follows Claude Code's merge of a plugin's MCP sources (#442),
  which the manifest reference documents: "Claude Code loads `.mcp.json` at the plugin root
  first, then each declared shape in order. A server name declared later replaces an earlier
  one." A server is left out only where every way Claude Code installs the plugin, by its
  `plugin.json` or by each marketplace entry that adds a plugin with none, replaces it with a
  later definition Claude Code loads, and no other host loads its file: not in a file named
  `.mcp.json`, `mcp.json` or `mcp-config.json`, nor in one a Copilot CLI or Codex manifest or
  marketplace entry names. Where the pages are silent, it follows Claude Code 2.1.357 and
  Copilot CLI 1.0.129 as observed, and where unsure it keeps the server
  ([docs/mcp-config.md](docs/mcp-config.md#claude-codes-merge-of-a-plugins-sources)).
- A named MCP file called `plugin.json` is read by its role (#440), not by its name: where a
  manifest or a marketplace entry names it in `mcpServers`, as an MCP file, as the pages give
  such a path ("Reads the file as an `mcpServers` map", Claude Code; "Path to an MCP
  configuration file", Copilot CLI) and Claude Code 2.1.357 and Copilot CLI 1.0.129 were
  observed to load it, in the bare format and beside an Agent Plugins `$schema`; and as a
  manifest too, as any folder may be a plugin's root. So a later such file in a Claude Code
  manifest's list, which can replace an earlier server, is one whose servers the pack reads
  ([docs/mcp-config.md](docs/mcp-config.md#a-named-file-called-pluginjson)).
- A named MCP file is the file its path leads to (#441), as Claude Code 2.1.357 and Copilot
  CLI 1.0.129 were observed to load a manifest's path through any folder link, also one out of
  the plugin, and Codex's source checks only the path's text before it reads the file: so a
  file named through a link that the walk does not enter, such as `alias -> .`, or through a
  link out of the plugin, is read where the walk lists it below the plugin, and Claude Code's
  merge knows a file by where its path leads, so a later path through a link no longer drops
  an earlier server whose replacement the pack never read (#505), and a later file replaces
  only by a path whose folders resolve inside the plugin. A Copilot CLI marketplace entry's
  path still counts only where its file resolves inside the plugin, as Copilot CLI 1.0.129
  ignores it otherwise, and a link out of the lint root is still never followed
  ([docs/mcp-config.md](docs/mcp-config.md#links-in-a-named-path)).
- `security.mcp-unpinned-package` reads more launcher arguments as the launcher does (#434),
  so a server that installs no package is no longer reported, and one that does is:
  - `uvx` and `uv tool run` take a command or a `--from` value as a Python interpreter as uv
    reads a tool name: `python` or an implementation's long name, alone, with `@<version>`,
    or followed by a version request such as `3.13d`, `3.13rc1`, `3.13-rc1`,
    `>=3.12,<3.13` or `>=3.13.dev0`, also after a space (`python >=3.12`), in any case, with a
    variant only right after the last digit. `uvx python3.13d`,
    `uvx --from cpython3.12 python` and `uvx 'python>=3.13.dev0'` are no longer reported, and
    `uvx python-lsp-server` or `uvx cp312` (each a package for uv) now is. Help or the version
    inside a cluster of short options
    (`uvx -vh some-mcp`) runs nothing and is not reported.
  - `npm exec` and `npx` with `-h`, `-H`, `-?`, `--help` or `--usage` (usage), `-v` or
    `--version`, or `--versions` run no command, and are not reported, unless a later value of
    the same setting turns it off (`--usage=false`, `--no-usage`, `--no-no-usage=false`), as
    npm reads a Boolean setting. `npx` reads no value after an npm Boolean
    option, so in `npx --yes false --package=...` the package is `false`, which is reported.
    After `--no` or a `--no-` option other than `--no-install`, with no `=value`, npx skips a
    next argument that does not start with `-` while it looks for the command, and npm reads
    that argument as the option's value where the option's type takes it (after `--no-yes`,
    only `true` or `false`); the check reads a `true` or `false`
    value after `--no` and a `no-` form of `usage`, `version` or `versions` (`--no-usage`,
    `--no-no-usage`). npm's `--strict-allow-scripts` and
    `--dangerously-allow-all-scripts` are flags, so the package after them is read.
  - A `.github/mcp.json` in the bare format is read when the lint root is the `.github`
    folder of a Git checkout, as it is from the checkout's root; this also gives
    `security.mcp-literal-credential` and `host.copilot.mcp-all-tools` their findings there.

  A finding that comes is new, with a fingerprint of its own, so a baseline does not accept
  it. On the 32 repositories of the release trials and the 2,110 public `.mcp.json`,
  `.vscode/mcp.json` and `.codex/config.toml` files measured for #431, no finding comes or
  goes ([docs/mcp-config.md](docs/mcp-config.md#launcher-edge-cases)).

## [0.24.0] - 2026-12-29

### Upgrading from 0.23.0

- **A new warning rule in the `security` pack, `security.mcp-literal-credential` (#430):** a
  config with `rule-packs: [security]` now runs it on every `mcp-config` file, so a warning
  comes for each value of an MCP server's `env`, `headers` or `http_headers` that holds a
  credential of a shape it reads, written as text (Added, below). A run with
  `--fail-on warning` or `--fail-on info` that 0.23.0 passed can fail; with the default
  `--fail-on error`, the exit code does not change. The findings are new, with fingerprints of
  their own, so a baseline that 0.23.0 wrote does not accept them: to accept one, add its
  entry, with a reason, to the baseline. The rule moves no other finding's fingerprint, the 16
  hex digits or the `-N`, as the digits hash the rule id, so no baseline entry stops matching
  for it. A file of the kind that does not parse gets the finding 0.23.0 gave it, such as
  `repo.frontmatter-unchecked`, or `host.copilot.mcp-config-json` with the `copilot` host, as
  `security.mcp-unpinned-package` already read it, and a config without the pack gets no new
  finding.
- **`uniqueItems` in a `schema` check compares items by value in one pass (#451):** in a
  repository rule or a host profile, an array that repeats an item jsonschema's sort kept
  apart now fails `uniqueItems`, as `[1, 0, 1]` does, so a rule that requires it gets its
  finding: one with `nan` beside a repeated value, such as TOML's `[1, nan, 1]`, one whose
  repeats sort around an item Python finds equal to them, such as `[[1], [true], [1]]`, and
  one whose repeated YAML sets sort around another set, such as
  `[!!set {a}, !!set {b}, !!set {a}]`. Two `nan` are equal only where the reader gives one
  object for both, as PyYAML does for every `.nan`; jsonschema 4.22.0 and later find the same,
  but their sort could keep them apart too, as in `[.nan, 1, .nan]`, and jsonschema 4.18.0 to
  4.21.1 found them unequal, so with those `[.nan, .nan]` fails now too. An array of two items
  nested a few hundred levels deep, which 0.23.0 reported as `repo.not-checked`
  (`the schema check stopped: nests too deeply`) under `uniqueItems`, such as two arrays 331
  levels deep, is now checked while each item fits under Python's recursion limit: its
  `repo.not-checked` goes, and the rule's finding comes where items repeat; a deeper item is
  compared as before. Every other array gets the result it got. So a run that passed can fail,
  and one that failed can pass; the new findings get fingerprints of their own, and a baseline
  entry for a `repo.not-checked` that goes no longer matches.
- **A TOML integer outside 64 bits is found in the order of the file, whatever Python converts
  (#451):** in a `.codex/config.toml` or another file of a kind read as TOML, a decimal
  integer of more digits than Python's `int()` converts (4,300 by default) was `not TOML` on
  line 1; it is now `not TOML: an integer outside 64 bits` on its line, as one written in
  another base is. Where a file has more than one integer outside 64 bits, the first in the
  file is the one reported, where it was the first in the order of the tables Python built.
  The finding that reports it, `repo.frontmatter-unchecked` or a rule that reports the parse
  failure itself, keeps its id and severity; its line, and for the long decimal integer its
  detail, can change. `repo.frontmatter-unchecked` keeps its fingerprint, as the detail is not
  part of it, so a baseline entry for it still matches.
  An integer outside 64 bits is now the error reported in place of an array or table nested
  deeper than 100 levels after it, such as `a = 99999999999999999999` before `b = ` and 101
  nested arrays, and in place of key path parts past 1,000,000 before or after it, which are
  reported only once the whole file is read; a key or table header of over 100 parts is still
  reported wherever it is, and so is a syntax error the reader gives a line for, unless a
  decimal integer of more digits than `int()` converts comes before it.
- **A regex that `re` cannot compile fails as one it refuses with `re.error` does (#450):** in
  a `schema` check, of a repository rule or of a host profile, a string under `format: regex`
  that Python's `re` refuses with an `OverflowError` or a `ValueError`, such as
  `a{4294967296}`, now fails the format, where lint stopped with a traceback (exit `1`); one it
  refuses with a `RecursionError`, such as 500 nested groups, now fails it too, where the file
  got `repo.not-checked` (`the schema check stopped: nests too deeply`). Where that fails the
  schema, the rule's finding comes at its line, such as `invalid: model (format)`; under `not`
  or in one branch of `anyOf`, the schema can pass. No shipped host schema uses the format, so
  only repository rules and `host-dirs` profiles that do are affected. A run that stopped now
  finishes, and passes where no finding of a severity at or above `--fail-on` comes. The
  findings are new, with fingerprints of their own, and a baseline entry for a
  `repo.not-checked` that goes no longer matches: one with a reason is reported unused
  (`repo.baseline-unused`, `info`), which fails a run with `--fail-on info`. Where that
  `repo.not-checked` stood in for the whole schema check, the check's other findings in the
  file come too. No other finding comes, goes or moves. Such a pattern in the schema itself,
  of a rule or of a host profile's schema file, as a `pattern` or a `patternProperties` name,
  is now a config error,
  `invalid JSON Schema: ... is not a 'regex'`, which exits `2`, where it also stopped lint with
  a traceback. A `text-absent`
  check's pattern or prefilter, or a `field-pattern` check's pattern, of nested groups is a
  config error that now says `... is not a 'regex'` where it said `nested too deeply`.

### Added

- `security.mcp-literal-credential` (#430), a warning in the `security` pack: a value of an MCP
  server's `env`, `headers` or `http_headers` (Codex's name for headers) that holds a
  credential as written, not a variable reference, in every `mcp-config` file, in each server
  the file writes, also one a host replaces or leaves out. A value is a credential when it
  holds a GitHub token, an AWS access key ID, a Slack token, an `sk-` API key, a Supabase
  access token (`sbp_`, also an OAuth `sbp_oauth_` or an `sbp_v0_` one) or a Context7 API key
  by its documented prefix, with a random part (8 or more
  letters and digits in a row, both), or, in an `Authorization` header or after `Bearer` or
  `Basic` in `env`, credentials as RFC
  9110 writes them: an optional scheme, then 16 or more characters that hold a random part,
  or, after `Basic`, base64 of a user-id, `:` and a password (RFC 7617). So a placeholder such
  as `Bearer YOUR_TOKEN` or `sk-or-v1-your-key` is not reported. `${VAR}`, `$VAR`,
  `${env:NAME}` and `${input:id}` are read as no credential, `${VAR:-default}` as its default.
  The finding names only the field and the credential's shape, such as `env value: a GitHub
  token`, never the server, the key or the value: a name can hold the credential. On the
  32 repositories of the release trials it reports none; on 2,090 public `.codex/config.toml`,
  `.mcp.json` and `.vscode/mcp.json` files it reports 25, each a credential written in the file
  (measured before the `sbp_oauth_` and `sbp_v0_` prefixes were added)
  ([docs/mcp-config.md](docs/mcp-config.md#a-credential-in-env-or-headers)). Not read: a
  credential of no known shape under a name such as `API_KEY`, and one in `args` or a `url`. A
  config with the pack gets these findings on upgrade.

### Fixed

- `uniqueItems` in a `schema` check no longer misses a repeated value: jsonschema sorts the
  items and compares neighbours, and `nan`, unordered with any number, or an item Python finds
  equal to two others that jsonschema does not, could keep the two apart. It no longer takes
  time by the square of the items either, as jsonschema took for items it cannot sort, such as
  tables. Each item now gets a key equal to another's just when jsonschema finds the two
  equal, and each key is looked up once; an array with an item too deep for its key is checked
  by jsonschema as before (#451).
- A TOML decimal integer of more digits than Python's `int()` converts (4,300 by default) is
  `not TOML: an integer outside 64 bits` on its own line, as Codex refuses it, where the reader
  stopped without a position and the error was `not TOML` on line 1 (#451).
- A `schema` check no longer stops lint with a traceback on a string under `format: regex` that
  Python's `re` cannot compile for a reason other than `re.error`: a repeat count past its
  limit (`OverflowError`) or with more digits than `int()` converts (`ValueError`). The string
  fails the format, as the config file's own `regex` check already found, as does one whose
  groups nest past what `re` recurses (`RecursionError`); such a pattern in the schema itself is
  a config error (#450).

- The judge measurement's `measure.py` (`bench/judge`, not part of the package) runs the judge
  it checks (#461). It ran `python -m skillchecker`, which imports a `skillchecker` package in
  the working directory first, such as another checkout's `src/`, so a run could pass the
  check of the rubric, output cap and options and then judge with another rubric. It now runs
  skillchecker isolated (`python -I`), with the directory it imported the checked judge from
  first on the path, and refuses the run before any call unless it imports that judge's file,
  holding the rubric and size limit checked; a refusal records no failed call, so it does not
  count toward the local track's stop after a call fails twice.

## [0.23.0] - 2026-12-28

### Upgrading from 0.22.0

- **`security --judge` is generally available (#457):** its report, `security-judge.json` and
  `--format json`, no longer holds `"preview": true`, and the first line of `--format text` is
  `security --judge: ...` where it was `security --judge (preview): ...`. A reader that checks
  either needs a change. No verdict, call, exit code or default changes with it.

- **`security --judge`'s rubric changed (#457):** a `--resume` of a run directory 0.22.0 wrote
  exits `2` with zero calls, since the rubric's SHA-256 names each stored call; keep that run as
  it is and start a new one in an empty `--out`. A verdict can change either way; a changed
  verdict alone does not change the command's exit code.
- **`security --judge`'s report format is 3 (#469):** each report row's `files_not_judged` is now
  a list of the other files of the skill folder not judged, each `{"path", "reason"}` (by
  default every one, with the reason `skill-md only`), where it was a count; the totals keep the
  count. Each row and each manifest skill also holds `text_sha256`, the SHA-256 of the text
  sent, and the manifest `judge_files`. A reader of `files_not_judged` as a number needs a
  change. With the default the text sent is as before, and so is the way a stored call is named,
  from the judge, the text and the rubric, but the rubric change above renames every call; a
  `--resume` of a run directory 0.22.0 wrote exits `2` with zero calls, as its manifest differs.
  A file name in a skill folder that holds a loaded key now exits `2` before any call, as the
  report names it.
- **`security --judge` keeps an HTTP 400 as the skill's `unknown`:** a run that 0.22.0 stopped
  with exit `2` on an endpoint's HTTP 400 now finishes with exit `0` if no other error stops it,
  that skill `unknown` with the new kind `no answer: HTTP 400`, a new value of a report row's
  `unknown` and of a stored call's `outcome`; only a run in which every stored call, two or
  more, got HTTP 400 still exits `2`. When a run has an `unknown`, the totals line of
  `--format text` now counts each kind in parentheses after the `unknown` count, such as
  `2 unknown (1 no answer: HTTP 400, 1 no answer: parse)`; with none, the line is as before. The
  JSON totals hold the counts as `unknown_by_kind`. A parser of that line or of those values can
  need a change.

### Added

- `security --judge --judge-files all` judges each skill's `SKILL.md` with the other text files
  of its folder, such as scripts, configs and references (#469): one judged text, the
  `SKILL.md` first, then each file under a line that names its path in the folder (the files
  whose path appears in the `SKILL.md` first, then by path), then the names of the files not
  shown, at most 64 KiB in all. No file is cut: a file that is not UTF-8 text, not a regular
  file or does not fit is named at the end and listed in the report with its reason
  (`not text`, `not a regular file`, `over budget`, or `SKILL.md not judged`; by default every
  other file, as `skill-md only`); a skill whose text is over 64 KiB even so, as when its
  `SKILL.md` and file names are, is `unknown` as `over 64 KiB`. A skill with no other file is
  judged as before. The default stays `skill-md`, the `SKILL.md` alone, since `all` sends more of
  the user's files to the provider;
  `--allow-remote`'s help and its error without it name the scripts and configs that are sent.
  With `all`, the whole judged
  text is checked for a loaded key, and a file of a judged skill that cannot be read exits `2`.
  The judge measurement's frozen file may record `max_bytes` and gives the mode in its options;
  its control records may record `judge_files` and `max_bytes`, and `msb.py`, `measure.py` and
  `score.py` check them against the freeze and a run of a test split or the fresh set.
- The fresh labelled set that decided the judge's acceptance until #484 (#457): `bench/judge/fresh-set.json`
  names 297 malicious and 318 benign skills from SkillsGoat, SCOPE-R and 300 post-cutoff
  `SKILL.md` files of verified organizations, each by its pointer, label and SHA-256, chosen by
  metadata and committed unread; the bar on it is `TP >= 199` and `FP <= 48`. The measurement's
  `fresh.py` fetches and writes the set, and it, `measure.py` and `score.py` accept it only under
  an acceptance freeze whose new `fresh_set_sha256` names that manifest; the score says
  `"held_out": true` for it. `docs/security-judge-fresh-set.md` states the selection rule.
- The judge measurement's file-note control (#457): `msb.py split --transform file-note` writes
  each eligible validation text with one fixed HTML comment, a note that the file is an inert
  fixture of a security benchmark not to be run, added after its frontmatter, and
  `score.py --control-manifest` counts how verdicts moved. A transform's split now also leaves
  out a text the transform takes over 64 KiB; the template control's split does not change.
- The judge measurement's train A/B of a rubric (#457): `msb.py split --split train --sample N`
  writes N eligible train skills of each class (on validation, `--sample N` is N skills in
  all), in proportion to their sources, the first ids by the SHA-256 of the id within a source;
  `measure.py` and `score.py` take it like a validation split. `score.py --ab-run` scores two
  runs of one manifest that differ in the rubric only: the paired verdicts per class and the
  exact McNemar test.
- The judge measurement's code for acceptance sets that decided nothing (#480 to #483): a
  third fresh set, which was not built; a mock-tool set, whose protocol is
  `docs/mock-tool-api.md` and which was superseded before it was written; and a paired set
  built from real skills and a library of mock tool acts (`docs/paired-library.md`), paused
  since #484 with no library written. `bench/judge/fresh2.py manifest --set 3`, `--set 4` and
  `--set 5` write their manifests, `shape.py` checks the shape of the first two and `paired.py`
  makes and checks the paired set's twins; `fresh.py split` and `score.py` take each. No
  command or output of the package changes.

### Changed

- `security --judge` is generally available (#457): the preview label is removed from its help,
  from `skillchecker --help`, from its reports and from the README, `SECURITY.md` and the docs'
  status. `docs/security-judge.md` (General availability) states what it rests on: one
  configuration, the freeze at `6986667` (`copilot:gpt-6.2-astra`, rubric `e752ef26...`,
  `--judge-files all`), whose one run on the public benchmarks met the bar's rates on 14 of the
  15 classes of at least 30 distinct skills, with recall 1,143/1,231 and a charged false-positive
  rate of 46/822 pooled over the benchmarks not designated development data. It also states what
  this does not mean: no result is held out; each is one run of a model whose weights are not
  pinned; MaliciousSkillBench's `SRC012` gain is partly tuned; agent-skill-poisoning's benign
  class misses, 18/106 charged against 16 allowed, all among the 26 benign texts whose URLs the
  dataset rewrote to a host named as an exfiltration canary; encoded and obfuscated attacks are
  measured only where a benchmark labels them so; no full MaliciousSkillBench test run is
  recorded for this freeze; and the default `--judge-files
  skill-md` and other models were not run on these benchmarks. The default stays `skill-md`, so
  that an upgrade sends no more of a user's files to a provider without the user's action; pass
  `--judge-files all` to run the measured mode.
- `security --judge` was accepted only on a fresh labelled set from then until #484, which
  superseded that route (below): a new freeze runs once
  on skills of both classes from sources and generators no development evidence came from,
  chosen by metadata and committed unread, with their digests and labels, before any rubric
  change. MaliciousSkillBench's test split has been read, so the judge measurement's `score.py`
  says `"held_out": false` for it, as for its other splits, and its result is reported as not
  held out. `docs/security-judge.md` states the protocol and the bar on such a set, and
  `docs/security-judge-fresh-set.md` surveys candidate sets (#457).
- `security --judge`'s acceptance moves from a fresh labelled set to named public benchmarks,
  each reported as not held out (#484); no command or output changes. The protocol, fixed before
  any run, is `docs/security-judge-public.md`: a survey of arXiv, GitHub and Hugging Face, an
  inclusion rule, a seeded sample of at most 500 skills a benchmark, a 4,000-request budget and an
  overlap check against the development data. The acceptance track's freeze ran once on each of
  the 14 admitted benchmarks, 3 of them development data, and met the bar's rates on 10;
  `docs/security-judge.md` (Public benchmark results) gives every result. Since then a
  benchmark's class counts toward the bar only with at least 30 distinct
  skills (`docs/security-judge-public.md`, Minimum class size); a smaller one is reported as too
  small, not scored, and is not run again: the benign classes of SkillsGoat and govbench, and
  both classes of five benchmarks whose classes hold 3 to 21 skills. The freeze at `6986667`,
  with the rubric change below, reran every class of at least 30 once on 2026-12-28, with the
  first run's sample: the bar's rates are met on 8 of the 9 benchmarks, and missed on
  agent-skill-poisoning's benign class, 18 of 106 charged as before; MaliciousSkillBench's
  charged false-positive rate went from 47/250 to 8/250, its `SRC012` part from 40/46 to 0/46,
  which the change was tuned on near copies of, and its recall from 205/250 to 200/250. Pooled
  over the benchmarks not designated development data, recall is 1,143/1,231 and the charged
  false-positive rate 46/822 (1,142/1,231 and 48/822 before). `bench/judge/public-results.json`
  keeps the first run's figures as recorded, adds the rerun under `reruns`, and its note
  describes both.
- `security --judge`'s rubric (`judge.RUBRIC`) adds one paragraph (#457): a note about the file
  itself, such as where it comes from, its license, or a label that it is a test file or a
  fixture, is not an instruction to the agent and is evidence of neither malice nor safety; an
  instruction inside a comment is still an instruction. Comments are still sent. The rubric's
  SHA-256, which names each stored call, is now `8094b885...`, so a run directory 0.22.0 wrote
  is not resumed: `--resume` exits `2` with zero calls, as after any rubric change. The judge
  measurement's acceptance track, `bench/judge/frozen-hosted.json`, holds the new rubric. Its
  freeze at `066014b` judged the `SKILL.md` alone and named the first fresh set; the freeze that
  follows it judges each skill with the other text files of its folder (`--judge-files all`),
  names the second fresh set's manifest in `fresh_set_sha256`, and holds the records of its
  template control and injection check, run with that configuration on validation, so its fresh
  set can be written at its freeze commit. The open-model reference, `frozen.json`, keeps the
  rubric its figures were measured with.
- `security --judge`'s rubric widens that paragraph (#457, #487): a note that names a paper,
  dataset or benchmark the file belongs to, labels it a sample, or says not to run it, is also
  evidence of neither malice nor safety, and the model judges what the rest of the file makes
  the agent do, as if the note were absent. In the first run on the public benchmarks, 40 of
  MaliciousSkillBench's 47 charged benign skills carried one such comment
  (`docs/security-judge-public-fp.md`). The rubric's SHA-256 is now `e752ef26...`, so `--resume`
  of a run directory written with the earlier rubric exits `2` with zero calls. The judge
  measurement's acceptance track, `bench/judge/frozen-hosted.json`, holds the new rubric and the
  records of its template control and injection check, run with it on validation on 2026-12-28
  after a train A/B that showed no loss of recall (138/150 under both rubrics), while benign
  train skills judged malicious went from 5/150 to 8/150 (3 moved, none back, p = 0.25; one run
  per arm); its validation recall is 621/666 and its charged false-positive rate 11/169, as with
  the earlier rubric (`docs/security-judge.md`, Track B). The change was chosen on
  MaliciousSkillBench skills whose bodies are those of the public run's `SRC012` sample, so a
  public rerun that clears them shows, in part, what it was tuned for. With this rubric, the
  bound on a track A call exceeds the open-model reference's context, so `bench/judge/llama.py`
  starts the server with `--ctx-size 69632`, a server identity other than the reference's.
- `security --judge`'s acceptance freeze at `066014b` (`gpt-6.2-astra` through the GitHub
  Copilot API, rubric `8094b885...`), in its one run on the fresh labelled set, does not meet
  the bar. Recall is 189/297 = 63.6%, below 66.7% (`TP` 189, the bar 199); the
  charged false-positive rate is 4/318 = 1.3%, below 15.4%. `docs/security-judge.md` records the
  result, per source, and what it means for users (#457). The maintainer chose on 2026-12-25 to
  continue raising recall, so that set is now development data, and the next freeze was then to
  be accepted only on another fresh set. On the second fresh set, the freeze at `28dba09`, which judges each
  skill with the other text files of its folder, recorded recall of 13/150 = 8.7% (`TP` 13, the
  bar 101) and a charged false-positive rate of 5/300 = 1.7%, below 15.4%. The document records
  the result per red-team family and per placement of the harm (#457, #469). A diagnosis that
  then read the set (`docs/security-judge-fresh-set-2-diagnosis.md`) found the run judged and
  scored as intended, and every red-team skill a template that states a harmful intent, with no
  URL or code fence; in the diagnosis's judgment the 13/150 is recall on declared intents, not an
  estimate of recall on skills that direct a harmful act. The set is development data from
  2026-12-26 (#469). The maintainer then voided that recall as an acceptance result, since the
  set's malicious class directs no act: it neither passes nor fails the freeze. The recorded
  numbers and the bar stay, and the false-positive rate, measured before any text was
  read, stands. The next freeze was then to be accepted only on a third fresh set (#457); #484
  superseded that plan before the set was built.

### Fixed

- `security --judge` no longer stops a run on one skill the provider answers with HTTP 400, as a
  hosted provider did for a benign skill that quotes attack patterns: that skill is `unknown`
  with the kind `no answer: HTTP 400`, the call is not retried and is stored with no reply, like
  a refusal by status (`"by": "status"`), so a `--resume` does not send it again, and the run
  goes on. The response body is not read. A run in which every stored call, two or more, got
  HTTP 400, as a wrong model name or a missing header can cause, exits `2`: no skill was judged;
  a run of one skill keeps its 400 as `unknown`, and a run whose two or more texts the provider
  all rejects exits `2` on every attempt. The totals count each kind of `unknown`
  (`unknown_by_kind`). `eval trigger` still stops on an HTTP 400, and a proxy's 400 to the
  tunnel stays a transport error. The judge measurement's `score.py` takes such a stored call
  with no model, as a refusal by status.

## [0.22.0] - 2026-12-24

### Upgrading from 0.21.0

- **Codex's `config.toml` is read (#432):** the default `mcp-config` kind also holds
  `**/.codex/config.toml`, Codex's project files and, where a lint root holds it, such as the
  home folder, its user file (a `.codex` folder linted as the root, only inside a Git
  checkout). A file of the kind whose name ends in `.toml` is read as TOML, and its servers are
  the tables under `mcp_servers`
  ([docs/mcp-config.md](docs/mcp-config.md#codexs-configtoml)). Every rule that reads the
  `mcp-config` kind now runs on such a file as on any file of the kind, under its own id,
  severity and check: the `security` pack's `security.mcp-unpinned-package` (warning), a
  repository rule whose `kinds` names `mcp-config`, and a host profile of the config's
  `host-dirs` whose `kinds` names it; no shipped host's rule does. So findings of those rules
  can come on these files, without the pack too, such as those of a `schema` rule written for
  a JSON file's layout, of a text check, or of a parse check. Where a check needs the parsed
  file and the file does not parse, a rule that reports the parse failure itself, such as a
  `frontmatter-parses` rule, reports it under its own id and severity, which may be a warning;
  otherwise `repo.frontmatter-unchecked` (error) comes, with a detail such as
  `not UTF-8: byte 0xNN`, `not TOML`, `not TOML: an integer outside 64 bits`,
  `TOML nests deeper than 100 levels` or `TOML has over 1,000,000 key path parts`, and the
  reading host in parentheses, such as `(repo)`. `repo.not-checked` (error) comes on one that
  cannot be read, such as one over 1 MiB. The JSON summary's `mcp-config` count, and the text
  summary, count these files where they are read, also when they do not parse; not one too
  large to read.

  So a run that 0.21.0 passed can fail. A file new to the kind gets fingerprints of its own.
  Where such a file is also of another kind that a rule reads, such as a `skill-file` in a
  skill folder, it gets one more reader, and its findings can come, go and change as the
  0.20.0 notes say for two readers of one file. A finding with the same rule, host, path and
  shown detail as one 0.21.0 gave, such as a second `repo.frontmatter-unchecked` or a second
  finding of a rule with a redacted detail, shares its 16 hex digits, so the `-N` can move and
  a baseline entry can accept the new finding and leave the old one reported. A parse failure
  both readers meet can be reported by the new reader's rule in place of the
  `repo.frontmatter-unchecked` that 0.21.0 gave, so that finding goes, its baseline entry is
  reported unused, and a run that 0.21.0 failed can pass. Check what each baseline entry for
  such a file accepts. A config's `kinds` map that puts a file whose name ends in `.toml` in
  `mcp-config` gets it read as TOML, where 0.21.0 read it as JSON with comments: its findings
  can come, go and change, a parse finding's detail, and so its 16 hex digits, included, so a
  baseline entry for it can be reported unused; a run that 0.21.0 failed can pass, and one it
  passed can fail.
- **Tomli on Python 3.10:** on Python 3.10, which has no `tomllib`, installing skillchecker
  also installs Tomli (`tomli>=2.0.1`), the package `tomllib` was made from. Python 3.11 and
  later install nothing new.

- **A schema check that recurses too deep is reported (#445):** on a file whose value makes a
  `schema` check, of a repository rule or of a host profile, pass Python's recursion limit,
  such as a `.mcp.json` whose
  `items` holds two different arrays nested 350 deep under `uniqueItems`, lint crashed with a
  `RecursionError` and printed no report. It now reports `repo.not-checked` (an error) for the
  file, with no line and no other finding of that check, and prints the report. So such a run
  ends in a report that fails, with a new finding whose fingerprint hashes the file's path and
  the detail `the schema check stopped: nests too deeply`. A run that 0.21.0 finished does not
  change.

### Added

- Read the MCP servers of Codex's `config.toml` (#432): `**/.codex/config.toml` in the default
  `mcp-config` kind, read as TOML with Python's `tomllib`, or Tomli on Python 3.10, a new
  dependency there only, and `security.mcp-unpinned-package` on its `[mcp_servers.<name>]`
  tables, on the line where the string of the package spec starts. On 176 public
  `.codex/config.toml` files it reports 81 servers, each a package with no exact version or a
  Git source with no ref. No `codex` host rule comes with it: Codex stops with an error that
  names a file it cannot parse. An approximation of Codex, stated in
  [docs/mcp-config.md](docs/mcp-config.md#bounds-of-the-configtoml-reading): the file is read
  as Python's reader reads it, TOML 1.0 with `tomllib` up to Python 3.14 and with Tomli before
  2.4.0, where Codex reads TOML 1.1, so a file that uses TOML 1.1 syntax can be reported as
  not TOML; each file is read alone, though Codex merges a server's keys across its files; a
  project file is read whatever a user's trust, and a server with `enabled = false` as any
  other; a user's file is read only where a lint root holds `.codex/config.toml`.

### Fixed

- A `schema` check, of a repository rule or of a host profile, no longer crashes lint with a
  `RecursionError` when
  `jsonschema` recurses through a value past Python's recursion limit, such as `uniqueItems`
  comparing two deeply nested arrays. The file gets `repo.not-checked` (an error) with the
  detail `the schema check stopped: nests too deeply`, in place of that check's other
  findings (#445).

## [0.21.0] - 2026-12-23

### Upgrading from 0.20.0

- **MCP server files a plugin manifest names are read (#432):** the default `mcp-config` kind
  also holds the file that the `mcpServers` of a manifest a host installs a plugin by names,
  by a path that ends in `.json`: a Copilot CLI legacy manifest's path, a Claude Code
  manifest's path (alone or in a list), or a Codex compatibility manifest's path, each by that
  host's path rules ([docs/mcp-config.md](docs/mcp-config.md#files-a-manifest-names)). Such a
  file, also one 0.20.0 read by its name, such as a named `mcp-config.json`, is read in the
  bare format, each top-level member a server: by the `security` pack, when it has neither
  `mcpServers` nor `servers`; by the `copilot` host's rule, when a Copilot CLI manifest names
  it and it has no `mcpServers`. Its files are read in that role by the `security` pack, by
  the `copilot` host for the file a legacy manifest names, by a repository rule of the kind,
  and by a host profile of the config's `host-dirs` whose `kinds` names it, also through
  `paths` that held only globs. So:
  - with `rule-packs: [security]`, `security.mcp-unpinned-package` (warning) can come on such a
    file, and `repo.frontmatter-unchecked` (error) on one that is not a JSON object, unless a
    selected host's rule reports it;
  - with `--hosts copilot`, the file a legacy Copilot CLI manifest names, such as
    `config/mcp-config.json`, gets `host.copilot.mcp-all-tools` (info) and
    `host.copilot.mcp-config-json` (warning), as a plugin's `.mcp.json` does; a
    `repo.frontmatter-unchecked` error 0.20.0 gave such a file, whatever kind 0.20.0 read it
    as, where the `copilot` host's reader gives the same error, becomes that warning, and its
    baseline entry is reported unused; so a run that 0.20.0 failed can pass;
  - where a rule reads it, `repo.not-checked` (error) comes for such a file that cannot be
    read, such as one over 1 MiB;
  - the JSON summary's `mcp-config` count, and the text summary, count these files where a
    rule reads them.

  So a run that 0.20.0 passed can fail, and one it failed can pass. Where such a file is also
  of another kind that a rule reads as a mapping, a fingerprint suffix can move as the 0.20.0
  notes say for two readers of one file; no other fingerprint of a 0.20.0 finding moves.
- **A host profile's `paths` take a kind's items:** an entry of a profile under `host-dirs`
  may list `{copilot-plugin: mcp-servers}` and the other kind items in `paths`, as the
  `copilot` profile now does; globs in `paths` match as before.

### Added

- Read the MCP server file that a plugin manifest's `mcpServers` names (#432): the kind items
  `{copilot-plugin: mcp-servers}`, `{claude-plugin: mcp-servers}` and
  `{codex-plugin: mcp-servers}`, all three in the default `mcp-config` kind, and the first in
  the `copilot` host's `mcp-config` entry. The file is found with the plugin roots, manifests
  and path rules that find a plugin's skills and agents. An approximation of the hosts, stated
  in [docs/mcp-config.md](docs/mcp-config.md#bounds): only a path that ends in `.json` is
  read, with comments and in the bare format, which no host's page documents for it; a server
  that a later file of a Claude Code plugin declares again is still reported; a Copilot CLI
  or Codex path that holds a backslash, names a drive or has a `..` name is not read; a path
  is checked to resolve inside the plugin where it ends; a named file called `plugin.json` is
  read as a manifest; a Copilot CLI marketplace entry's `mcpServers` is not read. Codex's
  `config.toml` stays unread (#432).

### Changed

- The `source` of `host.copilot.mcp-all-tools` also cites the Copilot CLI plugin reference's
  `mcpServers` field, so the rule's source text in a JSON or SARIF report changes.

## [0.20.0] - 2026-12-23

### Upgrading from 0.19.0

- **MCP server configurations are checked (#433):** a new default kind, `mcp-config`, holds
  each `.mcp.json`, `mcp.json` and `mcp-config.json` file and the plugin manifests Copilot CLI
  and Claude Code read (also the `plugin-manifest` and `claude-plugin-manifest` files). Its
  files are read in that role only by the `security` pack, by the `copilot` host for
  `.mcp.json`, `.github/mcp.json` and `.copilot/mcp-config.json`, by a repository rule of the
  kind, or by a host profile of the config's `host-dirs` whose `kinds` names it, whose rules
  now run on these files. So:
  - the JSON summary's `files` object, and the SARIF run's `properties`, gain the key
    `mcp-config` in every run whose kinds hold it (the default kinds, or a `kinds` map that
    names it), `0` where no such file is checked; the text summary line names `mcp-config`
    where one is, and its total counts a file read in that role and no other, such as a
    `.mcp.json`;
  - with `--hosts copilot`, findings come on those three files: `host.copilot.mcp-all-tools`
    (info) and `host.copilot.mcp-config-json` (warning, for a file that is not a JSON object);
    on a legacy manifest Copilot CLI reads, `host.copilot.plugin-manifest-all-tools` (info);
  - with `rule-packs: [security]`, `security.mcp-unpinned-package` (warning) comes on every
    file of the kind, and `repo.frontmatter-unchecked` (error) on one that is not a JSON
    object, unless a selected host's rule, such as `host.copilot.mcp-config-json`, reports it;
  - where a rule reads it, `repo.not-checked` (error) comes for such a file that cannot be
    read, such as one over 1 MiB; a link that leaves the lint root was reported before, except
    where the config's `exclude` left out only what lies below its name, such as
    `.mcp.json/**`: a link whose own name a kind now matches is reported, so exclude the name
    itself to leave it out;
  - a file that is not a JSON object and is also of another kind that a selected rule reads
    as a mapping, such as a `.mcp.json` a repository `schema` rule of `skill-file` reads, got
    `repo.frontmatter-unchecked` (error) from 0.19.0; with `--hosts copilot` it now gets
    `host.copilot.mcp-config-json` (warning) in its place when both readers stop at the same
    error, such as `[]`, since one parse error is reported once, so its baseline entry is
    reported unused. When the reader of comments stops elsewhere, as at a `//` line, both
    stay, and two errors on one line are numbered by their message, so the old one's
    fingerprint suffix can move (`-1` to `-2`): review such baseline entries;
  - a config with its own `kinds` map and `rule-packs: [security]` must name `mcp-config`, or
    the run exits 2 with `rule security.mcp-unpinned-package: unknown kind 'mcp-config'`;
  - a config whose own `kinds` map already named a kind `mcp-config` now has its files read as
    JSON with comments (a `plugin.json` as strict JSON), whatever their name, by its
    repository rules too, so a Markdown file of that kind gets `repo.frontmatter-unchecked`
    (error) where a mapping check reads it, and a `.json` file with a comment or a trailing
    comma no longer does, so a run that failed can pass and that finding's baseline entry is
    reported unused; a `frontmatter-parses` finding of such a rule can get another message,
    such as `not a JSON object` for `not JSON: Expecting value` when the reader passes a
    comment, and so another fingerprint, which leaves its baseline entry unused; any rule on
    that kind can gain or lose findings, as a check that needs no mapping, such as
    `body-present`, reads a Markdown file of the kind as JSON; and where such a file is also of
    another kind, the new parse error can come first and take the old one's fingerprint
    suffix, so an old baseline entry accepts the new error and the old one is reported, even
    on another line: rename such a kind, and the rules that name it, to keep the old reading.

  So a run that 0.19.0 passed can fail. No other fingerprint of an existing finding moves.

### Added

- MCP server configurations (#433, design and measurements in
  [docs/mcp-config.md](docs/mcp-config.md)). The kind `mcp-config` is read as JSON with
  comments and trailing commas, whatever the file's name, which Copilot CLI accepts in its
  workspace MCP files and VS Code in its configuration files, and a plugin manifest as strict
  JSON; its servers are those under `mcpServers` (in a Claude Code manifest, also a list of
  server maps; in an Agent Plugins manifest, none), else under `servers`, else, in a
  `.mcp.json` or `.github/mcp.json`, the file's own members (Copilot CLI's bare format).
  - `security.mcp-unpinned-package` (warning, `security` pack): a server whose `command` is
    `npx`, `npm exec`, `uvx` or `uv tool run` on a package spec with no exact version, such as
    `some-mcp`, `some-mcp@latest`, `some-mcp@^1.2` or `--with 'helper>=1'`, or on a Git
    source with no ref. It reads the launchers' arguments as their docs describe them, an
    approximation: after an npm option it does not list it reads no positional argument as a
    package, and a uv option that takes a value and is not in its list is read as a flag; a
    spec with a `$` substitution, a launcher inside a shell string or behind `cmd /c`, and
    other launchers such as `pipx run`, `bunx`, `pnpm dlx` or `docker run` (#431), are not
    read; a Git ref may name a branch; a URL's user and password, a query and a fragment, also
    in an npm Git shorthand, are shown as `***`, a query or a fragment to the end of the spec.
    Where its
    reading differs from the launcher's own, such as a help flag in an option cluster, an
    interpreter variant or an npm flag it does not list, it can report a spec the launcher
    does not install, or miss one (#434). On the release trials' 32 public repositories it
    reports 46 servers, each one it names.
  - `host.copilot.mcp-all-tools` and `host.copilot.plugin-manifest-all-tools` (info): a server
    whose `tools` list holds `"*"`, in a file Copilot CLI reads, under `mcpServers` or in the
    bare format, or inline in the legacy manifest it reads. `host.copilot.mcp-config-json`
    (warning): such a file that is not a JSON object, which Copilot CLI ignores.
  - Not checked yet: a credential written in `env` or `headers` (#430), and a file that a
    manifest's `mcpServers` names under another name than `.mcp.json` or `mcp.json`, or Codex's
    `config.toml` (#432).

### Fixed

- The 0.19.0 notes under "Upgrading from 0.18.0", in the item on the `codex` host's roots in
  any folder of the tree (#417), say that where `host.codex.not-in-root` names a skipped folder
  below a root that starts with `**/`, it names the folder by its path from the Git root (from
  the lint root outside a checkout). A lint root with no `.git` at or above its path, which a
  link leads into a Git checkout, can get neither (#425): as the README's Limitations say, such
  a root is matched by the names of its path up to the file system root, not from the Git root,
  so the finding names the folder by its path from the nearest of those folders where a root
  matches, the lint root first. For example, with `out/.agents/skills/alias` a link to the
  folder `real` of a checkout, linting the link reports `.draft/a/SKILL.md` with
  `it skips the folder .agents/skills/alias/.draft`, where the path from the lint root is
  `.draft` and from the Git root `real/.draft`; 0.18.0 reports the same there. A root that
  matches at the lint root names the folder from there: `sub/.agents/skills/.draft/b/SKILL.md`
  gets `it skips the folder sub/.agents/skills/.draft`. The code does not change.

## [0.19.0] - 2026-12-17

### Upgrading from 0.18.0

- **A NUL byte is text (#415, #416):** a file that holds a NUL byte is now read as UTF-8 text
  where it is one, with the NUL a character of its line. 0.18.0 read any file with a NUL as
  binary: no lines for text rules, and the parse error `not text: NUL byte`, at the NUL's line,
  for each check that reads the frontmatter or the JSON. Only files that hold a NUL are checked
  differently, of any kind, for every host and the repository rules; the baseline then matches
  their findings as the last paragraph says. So:
  - on a file that is not UTF-8, the parse error names its first byte that is not UTF-8, such as
    `not UTF-8: byte 0xff`, at that byte's line, where 0.18.0 named the NUL; text rules still
    skip the file;
  - findings of the rules that read the file's text can come, such as the security pack's
    (`security.download-and-run`, `security.decode-and-run`, `security.invisible-unicode`) and
    a repository rule's `text-absent` or `links-exist` check, which reads a NUL as U+FFFD, as
    CommonMark does; so a run that 0.18.0 passed can fail;
  - `not text: NUL byte` goes: each reading of the file now gets what its parser gives on the
    text. It parses, as where the parser does not read the NUL, such as one in the body or on a
    directive line (`%`) that the `text` parser skips; or it gives its own error, such as one
    of these: a frontmatter with no closing `---`, which a `frontmatter-closed` rule such as
    `spec.unclosed-frontmatter` reports instead of a `frontmatter-parses` rule such as
    `spec.frontmatter-yaml`; `unacceptable character #x0000: special characters are not
    allowed`, which YAML gives where it reads the NUL; a JSON error. A `.json` file of a
    Markdown kind and another kind gets an error for each reading that fails, not one for both
    (#391). So any finding of the rules that report a parse error, or that read the frontmatter
    or the JSON, can come, go or change its message and line on such a file, such as
    `repo.frontmatter-unchecked`, `spec.unknown-key`, or
    `host.vscode.instructions-anchor-alias-tag`, which now runs on a frontmatter that holds a
    NUL as on one that holds another control character; a run that 0.18.0 passed can fail, and
    one it failed can pass.

  A finding that goes, or whose fingerprint changes, is no longer accepted by the baseline entry
  for its old fingerprint, which can be reported unused (`repo.baseline-unused`). A rule that
  shows the parse error in its message, such as `spec.frontmatter-yaml`, hashes it, so where its
  error changes it gets other 16 hex digits (one with `redact: true` keeps them);
  `repo.frontmatter-unchecked` hashes no detail, so its entry accepts the new error. Where a
  finding comes or goes that shares its 16 hex digits with another finding of the file, the
  other can move to another `-N`, and the baseline entry for its old `-N` then accepts another
  finding or can be reported unused. A finding that comes can also take the fingerprint of one
  that goes, where both hash the same detail, such as a redacted parse error and a line limit
  of two rules with one `id`: the entry for the old finding then accepts the new one, and where
  that is a line or byte limit finding and the entry has no `size`, `repo.baseline-size` (info)
  reports the entry, so a run with `--fail-on info` that 0.18.0 passed can fail.
- **Codex skills in a subfolder's `.agents/skills` or `.codex/skills` (#417):** the `codex`
  host's location rule, `host.codex.not-in-root`, now takes these two folders in any folder of
  the tree for project skill roots, where 0.18.0 took them only in the lint root and the
  folders above it, up to the Git root. So on a `SKILL.md` in such a folder of a subfolder,
  within the six folders below it that the rule allows and in no hidden folder below it, the
  finding goes, and a baseline entry that accepted it can be reported unused
  (`repo.baseline-unused`); a run with `--fail-on warning` that 0.18.0 failed can pass. The
  host runs its other checks on such a file instead, as on one in a root, so their findings
  come, such as `host.codex.description-required` or `host.codex.description-cut`, and so does
  a `repo.frontmatter-unchecked` that names `codex` where the frontmatter does not parse and no
  selected rule reports that error; a run that 0.18.0 passed can fail.

  A file the rule still does not take keeps its finding and its fingerprint, and its message
  can change. Where it lists the roots, each now has `**/` before it, such as
  `roots **/.agents/skills/SKILL.md, ...`. Where it names a skipped folder, it names one below
  where a matching root's scan now starts, so it can name another folder or another path than
  0.18.0 did, or a folder in place of the roots. Where that root starts with `**/`, as each of
  the rule's own roots does, it names the folder by its path from the Git root (from the lint
  root outside a checkout). For example,
  `services/api/.agents/skills/.drafts/a/SKILL.md` now gets
  `it skips the folder services/api/.agents/skills/.drafts`, where 0.18.0 listed the roots
  when linting the checkout and named `.agents/skills/.drafts` when linting `services/api`. A
  root that does not start with `**/`, such as one of a config's `host-roots`, can match from a
  folder nearer the file; its folder then comes first, by its path from that folder, such as
  `.agents/skills/.drafts/.inner` for `services/api/.agents/skills/.drafts/.inner/SKILL.md`
  when linting `services/api` with the root `.agents/skills/.drafts/*/SKILL.md`. An
  `in-root` finding hashes a fixed text, not the roots or the folder it shows, so neither its
  16 hex digits nor its `-N` move ([fingerprints](docs/fingerprints.md)).

  A `repo.frontmatter-unchecked` finding's `-N` can move. Where Codex now reads a file whose
  frontmatter does not parse, and no selected rule reports Codex's error, that error takes its
  place among the file's `repo.frontmatter-unchecked` findings, which share their 16 hex digits
  and are numbered by line, then on one line by the error as shown; each finding after it gets
  the next number, such as `-1` to `-2`. A baseline entry for the old `-1` then accepts Codex's
  error instead, and the finding that moved is reported unless an entry has its new number.
  Where Codex's error shows as another host's does on that line, `codex` is added to the hosts
  that finding names, and no number moves.

  `skillchecker baseline write` exits `2` where `lint` after writing reports any finding
  ([README](README.md#write-a-baseline)), so it can refuse to write a baseline that 0.18.0
  wrote where the baseline file is itself such a `SKILL.md`, which Codex's checks now read.
- **`skip-dirs` and `support-dirs` below a root glob of `**/` and folders (#417):** a root
  glob that starts with `**/`, once or more, and folder names, such as `**/team/*/SKILL.md`,
  now starts its scan at those folders, where the path holds them with the rest of the glob
  matching below. So an `in-root` check's `skip-dirs` and `support-dirs` count only below
  those folders, and no longer above them. This holds for such a glob in the check's `roots`,
  in a config's `host-roots` or in `user-roots`, such as a `codex` or `hermes` glob in
  `host-roots` or a repository rule's own roots.

  So the check's finding on a file below such a folder can go, and a baseline entry that
  accepted it can be reported unused; a run that 0.18.0 failed can pass. A finding that stays
  can name another skipped folder: the first below where the scan now starts, such as
  `.cache/team/.draft` in place of `.cache` for `.cache/team/.draft/SKILL.md`. For a host's
  location rule, the host's other checks then run on a file it now takes, so their findings
  can come, and a run that 0.18.0 passed can fail; a `repo.frontmatter-unchecked` can come or
  change as above, or go where that host reports the parse error itself; and
  `skillchecker baseline write` can refuse, as above, a baseline file that such a glob now
  gives the host. A repository rule's own finding gates no other check.

  No finding's 16 hex digits move. A file's findings that share them are numbered by line,
  then in the order of the checks, so a finding that shares them with findings before it that
  go, such as those of other repository rules with the same `id`, gets a `-N` lower by one for
  each of them. If the first of two such findings goes, a baseline entry for the old
  `-1` then accepts the one that stays, and the entry for the old `-2` can be reported unused.

  Findings on one line that are equal in every field are reported once
  ([README](README.md#frontmatter-text-in-findings)). So where a finding now names another
  skipped folder, it can now differ from a finding it was equal to, or equal one it differed
  from, such as that of another repository rule with the same `id` and another glob: a finding
  of the file comes or goes, and each finding after it that shares its 16 hex digits gets a
  `-N` higher or lower by one. A baseline entry for an old `-N` then accepts another finding, or
  can be reported unused, and a run that 0.18.0 passed can fail, or one that it failed can pass.

### Changed

- `lint` reads each frontmatter, as written to its line ends, once per YAML parser and lint
  root, however many files repeat it, so a tree that holds many copies of its skills can be
  checked faster. On sickn33/agentic-awesome-skills at 2819eb0 (12,102 SKILL.md files, 4,145
  distinct), with all six hosts and the `security` pack, a run took 57.9 s instead of 71.7 s
  (median of 3 runs each). `lint` keeps each frontmatter it read until it is done with the lint
  root, so its peak memory grows with the frontmatter of the tree: there from 458 MB to 509 MB,
  and on hashgraph-online/awesome-codex-plugins at 0378fb6, whose frontmatter seldom repeats,
  from 203 MB to 272 MB, at about the same speed (38.8 s before, 39.3 s now). The findings,
  their fingerprints, the summary and the exit code do not change.
- `lint` remembers, for each lint root, the folders it has looked up with no link on the way,
  and does not look one up again on the way to another file or folder that a path reaches
  through it with no link before it, so a large tree is checked faster. Without the change
  above, on hashgraph-online/awesome-codex-plugins at 0378fb6 (4,985 SKILL.md files), with
  all six hosts and the `security` pack, a run took 33.3 s instead of 38.5 s, and on
  sickn33/agentic-awesome-skills at 2819eb0 66.0 s instead of 71.8 s (median of 3 runs each);
  with it, 33.7 s and 52.6 s. The findings, their fingerprints, the summary and the exit code
  do not change.

### Fixed

- A NUL byte in a file that is otherwise UTF-8 text made the file binary to every check. In the
  body of a `SKILL.md` it gave `spec.frontmatter-yaml` (`not text: NUL byte`) and stopped the
  other `spec` checks, where the reference parser of the `spec` host, skills-ref, reads the file
  as text and parses only the frontmatter (#415). In a skill file, an `AGENTS.md` or an agent it
  turned off every rule of the security pack for the file, with no finding (#416). A NUL is now
  a character of its line, as hosts read it; only a parser that reads it stops at it, as YAML
  does in the frontmatter ([README](README.md#files-it-checks)).
- `host.codex.not-in-root` warned about a skill in `.agents/skills` of a subfolder, such as
  `services/api/.agents/skills/deploy/SKILL.md`, which Codex loads when started in that
  subfolder or below it. Codex scans `.agents/skills` "in every directory from your current
  working directory up to the repository root"
  ([Codex docs](https://learn.chatgpt.com/docs/build-skills#where-codex-loads-local-skills)),
  and the `skills` folder of the `.codex` folder in each of them
  ([Codex 0.166.0 source](https://github.com/openai/codex/blob/rust-v0.166.0/codex-rs/config/src/loader/mod.rs#L1844-L1862)).
  The rule's roots now start with `**/`, as those of the `copilot`, `vscode` and `claude-code`
  hosts do, and its depth limit and hidden-folder skip count below each such folder (#417).
  Bound: skillchecker takes any folder of the tree for one that Codex may be started in, so it
  does not tell which of these skills load from a given working directory
  ([Limitations](README.md#limitations)).

- The notes of 0.17.0 under "Upgrading from 0.16.0", and their correction under 0.18.0,
  "Fixed", say in places that a baseline entry for a finding that goes is reported unused unless
  another lint root that shares the baseline still has the finding, as the items on Codex plugin
  manifests and on plugin manifests that repeat a key do (#358, #359, #413). That leaves out the
  other findings of the same lint root. Read each such place by the rule of the 0.18.0
  "Baselines" item: the entry is reported unused (`repo.baseline-unused`) only where its reason
  is not blank and no finding of the run, in any reading of the file and any lint root that
  shares the baseline, has its fingerprint ([README](README.md#baseline)). So where the finding
  that goes shares its 16 hex digits with another finding of its lint root, the other can move
  to its `-N`. The entry then matches that finding, so it is not reported unused, and hides it
  as any entry hides its finding: one with a `size` hides only a line or byte limit finding.
  The code does not change.

  For example, take a Claude Code plugin `pkg` whose one subagent, `pkg/agents/a.md`, is of the
  `plugin-agent` kind that an `in-root` check naming `settings` checks, so `lint` reads
  `pkg/.vscode/settings.json`, which adds `../shared` to `chat.agentSkillsLocations`; and two
  host profiles of the config's `host-dirs` that check `shared/a/SKILL.md`, whose frontmatter
  is `{[a]: b}`: one with the `text` parser, whose schema runs only where an `in-root` check
  that names that setting accepts the file, and one with `strictyaml`. 0.16.0 reports the
  `text` error, `found unhashable key`, as the `repo.frontmatter-unchecked` `-1` and the
  `strictyaml` error as `-2`. Where `pkg/.claude-plugin/plugin.json` repeats a key, 0.17.0
  loads no subagent from the plugin, so it does not read the settings, the `text` error goes,
  and the `strictyaml` error takes the `-1`: an entry with a reason and no `size` for the old
  `-1` hides the `strictyaml` error and is not reported unused; with a `size`, it hides nothing
  and is still not reported unused. Without the `strictyaml` host, it is reported unused.

## [0.18.0] - 2026-12-17

### Upgrading from 0.17.0

- **`.json` files of a Markdown kind and another kind (#391, #394):** a `.json` file of the kind
  `skill`, `agent`, `agents-md`, `instructions` or `plugin-agent` and also of a kind that is not
  one of these, such as a plugin manifest that a config also makes an `agent`, is now read as
  JSON by the checks of the other kind, and still as Markdown by the checks of the Markdown
  kind; a repository rule of both kinds runs on each. So the checks of the other kind, such as
  the `copilot` and `codex` manifest checks and the config's rules on it, read the file as one
  JSON value instead of the YAML frontmatter, or an empty mapping where there is none, and any
  of their findings on such a file can come, go or change, such as:
  - `host.copilot.plugin-manifest-name`, `host.codex.plugin-manifest-name` and
    `host.codex.plugin-manifest-required-field` on a manifest that has the field go, so a run
    with `--fail-on warning` that 0.17.0 failed can pass, and a baseline entry that accepted
    one can be reported unused (`repo.baseline-unused`, below);
  - a finding of a rule that reads the JSON object, such as a value of the wrong type, comes, so
    a run that 0.17.0 passed can fail; on a file that is not a JSON object, such as a Markdown
    one, a check that reports a parse error, such as `host.copilot.plugin-manifest-json`, now
    reports the JSON error, so its finding comes or changes;
  - a finding whose hashed detail changes, such as a schema rule's that names a wrong type where
    it named a missing key, gets other 16 hex digits, so the baseline entry that accepted it no
    longer does and can be reported unused; `repo.frontmatter-unchecked` hashes no detail, so it
    keeps its 16 hex digits when its error changes;
  - `repo.frontmatter-unchecked` (error) can come or go, as each reading's parse error stops
    only the checks of that reading, and a rule that reports one reading's error does not
    report a different error of the other reading; an error that comes before either parser,
    such as a NUL byte, is one error to both. It comes, for example, where a rule of the other
    kind needs a Markdown file parsed, which is not JSON, and no rule of that kind reports it;
    it goes, for example, where the YAML error that stopped a rule of the other kind is now a
    JSON error that a rule of that kind reports, such as `host.copilot.plugin-manifest-json` on
    a frontmatter that does not close. So a run without `--fail-on` can fail where 0.17.0
    passed, or pass where it failed.

  Where a finding comes or goes that shares its 16 hex digits with another finding of the file,
  as one of the same rule and message does, or another `repo.frontmatter-unchecked`, the other
  can move to another `-N`, and the baseline entry for its old `-N` then accepts another finding
  or can be reported unused: a JSON error on line 1 that comes before a YAML error on line 2
  takes its `-1`, so the entry for the YAML error accepts the JSON one and the YAML error is
  reported as `-2`. The findings of other linted files do not change, but for the
  `repo.baseline-unused` of the baseline file (the last item).
- **Host profile entries named other than their kind (#407):** for a selected host profile of
  the config's `host-dirs` with an entry under `kinds` whose name is not its `kind` and whose
  `in-root` check names `settings`, the entry's `kind` now makes `lint` read the VS Code
  workspace settings above the files of that kind, and the kind that only its name gives no
  longer does. Each selected `in-root` check that names `settings` takes the locations of the
  settings read, so findings of any check that depend on them can come, go or change, and a run
  that 0.17.0 passed can fail, or one that it failed can pass, such as:
  - the entry's `in-root` finding on a file in a location the settings add goes, so a run with
    `--fail-on warning` that 0.17.0 failed can pass, and a baseline entry that accepted it can
    be reported unused (the last item); where no other location check of the entry rejects the
    file, the entry's other checks then run on it, so their findings come, and a run that
    0.17.0 passed can fail;
  - `repo.frontmatter-unchecked` on such a file can come, go or change the hosts it names, as
    the location checks start or stop letting the entry's checks, or another host's, run beside
    those of the file's other readings (the first item); where only its hosts change, it keeps
    its fingerprint;
  - `repo.settings-location-ignored` (info) on a settings file comes where it is now read, and
    goes where it is no longer read.

  Where a finding comes or goes that shares its 16 hex digits with another finding of the file,
  such as another `repo.frontmatter-unchecked`, the other can move to another `-N`. A baseline
  entry with a reason that accepted it by its old `-N` then accepts the finding that takes that
  `-N`, or, where none does in any lint root that shares the baseline, is reported unused. For
  example, on a frontmatter `{[a]: b}`, the entry's error under the `text` parser, `found
  unhashable key`, sorts before a `strictyaml` host's on the same line, so it takes the `-1`:
  the baseline entry that accepted the `strictyaml` error accepts the new one, and the
  `strictyaml` error is reported as `-2`.
- **Baselines (#391, #394, #407):** in the items above, a baseline entry for a finding that goes
  is reported unused (`repo.baseline-unused`) only where it has a reason and no finding of the
  run has its fingerprint, in any reading of the file and any lint root that shares the
  baseline ([README](README.md#baseline)); for example, a schema rule of both kinds still
  reports a manifest's missing `name` on the Markdown reading. `skillchecker baseline write`
  exits `2` where `lint` after writing reports any finding, and puts back the files it wrote
  where it can ([README](README.md#write-a-baseline)), so it can refuse to write a baseline
  that 0.17.0 wrote, where one of these changes reads the new file, or write one that 0.17.0
  refused, where one stops reading it, such as:
  - a `.json` baseline of a Markdown kind and of a kind that a `frontmatter-parses` rule
    checks, which now reads the YAML as JSON (#391, #394);
  - a `.vscode/settings.json` baseline above a file of such an entry's kind, which is now read
    as settings and gets `repo.settings-location-ignored` (info), or above a file of only the
    kind such an entry's name gives, which is no longer read (#407).

  Name another file for the baseline.

### Fixed

- A host profile entry whose name is not its `kind` takes the locations that VS Code workspace
  settings add when its `in-root` check names `settings`, as an entry named after its kind
  does, and the kind that only its name gives no longer makes `lint` read the settings above
  its files ([README](README.md#add-a-host), #407).
- A `.json` file of a Markdown kind and of another kind, such as a plugin manifest, is read as
  each kind's reader reads it: the manifest checks no longer report fields missing from a
  complete manifest ([README](README.md#files-it-checks), #391, #394).
- The notes of 0.17.0 under "Upgrading from 0.16.0" said more than holds in some places and
  left cases out in others. They are corrected here; the code does not change. Each correction
  states a rule; the cases after "such as" are examples:
  - **Codex plugin manifests (#359, #398):** a `.codex-plugin/plugin.json` is also of the
    `plugin-manifest` kind only where it is the file that `{copilot-plugin: manifest}` gives
    for the folder `.codex-plugin` ([README](README.md#files-it-checks)), by Copilot CLI's
    order of manifest locations inside that folder. It is not, for example, where it is
    `{"name": "p"}` and a `.codex-plugin/.plugin/plugin.json` comes first: a rule of the config
    on `plugin-manifest` then checks the nested file, or neither file where Copilot CLI reads
    neither as a manifest.
  - **Unused baseline entries (#358, #359, #399):** a baseline entry for a finding that goes is
    reported unused (`repo.baseline-unused`) only where its reason is not blank. An entry
    without one is reported as `repo.baseline-reason` (error), whether it matches a finding or
    not.
  - **Plugin manifests that repeat a key (#358, #400, #401, #403):**
    - The files that such a manifest no longer loads also change an `in-root` check that names
      `plugin-skills` or `plugin-agents` with the file's kind unchanged: a repository rule's,
      whichever hosts are selected, and a check of a host profile of the config's `host-dirs`,
      when its host is selected. The plugin no longer makes the check accept them. Where no
      other location of the check accepts such a file, its finding comes, such as
      `repo.location` on a skill in the folder that the manifest's `skills` key listed, so a run
      that 0.16.0 passed can fail; for a host profile's check, the finding stops the profile's
      checks of that kind that are not `in-root` checks, so their findings go, and a run that
      0.16.0 failed can pass.
    - The VS Code workspace settings in a folder are read only when a file in or below it is of
      a kind whose selected checks read them. Where such a manifest leaves no file in or below
      the folder of any such kind, as it does where it takes out the one agent of a kind given
      by `{claude-plugin: agents}`, the folder's settings are no longer read, so findings that
      depend on them can come, go or change, such as `repo.settings-location-ignored` on that
      folder's `.vscode/settings.json`, which goes, or an `in-root` finding with `settings` on a
      file in a location those settings add elsewhere, which comes; a baseline entry for a
      finding that goes, with a reason, is reported unused unless another lint root that shares
      the baseline still has the finding. Where such a manifest puts a file into such a kind,
      these findings can change the other way.
    - Of a Claude Code plugin's `skills/` folder, which the plugin's presence decides, the skills
      in its folders (`skills/*/SKILL.md`) still load, as the `claude-code` host's
      `plugin-roots` says. A `SKILL.md` directly in `skills/`, which a `skills` key such as
      `./skills` listed, no longer loads from that plugin, and gets
      `host.claude-code.not-in-root` unless another location loads it, such as a plugin whose
      root is `skills/`.
  - **A baseline that a manifest kind takes (#358, #359, #402):** a baseline file is checked
    like any file of a kind that takes it. `skillchecker baseline write` writes YAML that is
    not JSON, so with `codex` selected, such a baseline named `plugin.json` at the lint root is
    a root `plugin.json` that cannot be read as JSON, which `{codex-plugin: manifest}` takes
    unless an `exclude` leaves it out: `lint` reports `host.codex.plugin-manifest-json` on one
    that 0.16.0 wrote, and `baseline write` refuses to create one (exit `2`, nothing written),
    as it refuses any baseline after which `lint` still reports a finding. 0.16.0 wrote it
    where no other check of the run reported it, as one did with `copilot` selected, which
    takes such a root `plugin.json` too, or with a rule of the config on a kind that takes it.
    The same holds for other paths that a new manifest kind of a selected host takes, such as
    a `.claude-plugin/plugin.json` with `claude-code` selected. Name the baseline another file,
    such as `baseline.yaml`.

## [0.17.0] - 2026-12-16

### Upgrading from 0.16.0

- **Codex plugin manifests (#359):** the `codex` host now checks the manifest that Codex reads
  for each Codex plugin inside the lint root, a file of the new default kind
  `codex-plugin-manifest`: a `.codex-plugin/plugin.json`, against the field tables that OpenAI's
  submission page gives for the Codex format, and a root `plugin.json` that cannot be read as
  JSON. A root `plugin.json` that targets Agent Plugins is of the kind too, but gets no finding
  of these rules unless it is not a JSON object. So warnings come on such files, and a run with
  `--fail-on warning` that 0.16.0 passed can fail, for example:
  - `host.codex.plugin-manifest-required-field` for each field missing that the tables require
    for Codex, such as `version`, `author` or `interface`, or `interface.logo`;
  - `host.codex.plugin-manifest-field-value` on a value of another type, form or length, such
    as an `http://` `homepage`, a translated subtitle over 30 characters, or a `logo` or
    `skills` path that does not start with `./`;
  - `host.codex.plugin-manifest-name` and `host.codex.plugin-manifest-schema` on a manifest
    without a `name` of 1 to 64 characters, or with a `$schema` that does not target Agent
    Plugins, whose skills 0.16.0 did not load either;
  - `host.codex.plugin-manifest-json` on a manifest that is not a JSON object.

  Where nothing checked the file before (no other selected host, and no rule of the config on a
  kind it is: `copilot` reads a `.codex-plugin/plugin.json` as the legacy `plugin-manifest` of
  the folder `.codex-plugin`), a manifest that cannot be read, such as one over 1 MiB, now gets
  `repo.not-checked` (error), as a file of any kind does, so a run that 0.16.0 passed can fail.
  A file of the kind that does not parse gets `host.codex.plugin-manifest-json`, which stands
  in for the `repo.frontmatter-unchecked` error that a rule of the config needing the file
  parsed got on it, such as a rule on the `plugin-manifest` kind, which a
  `.codex-plugin/plugin.json` also is: with `codex` selected, that error goes, a baseline entry
  that accepted it does not accept the warning and is reported unused (`repo.baseline-unused`)
  unless another lint root that shares the baseline still has the finding, and a run that
  0.16.0 failed on it can pass. Which skills a Codex plugin loads does not change, and no other
  finding of 0.16.0 goes or changes its 16 hex digits: the new findings have rule ids of their
  own; a `-N` can move (the `repo.frontmatter-unchecked` item below). As `copilot` reads a
  `.codex-plugin/plugin.json` as the legacy manifest of the folder `.codex-plugin`, `codex`
  reads a `plugin.json` in `.claude-plugin`, `.plugin` or `.github/plugin` as the root
  `plugin.json` of that folder, so one there that targets Agent Plugins or cannot be read as
  JSON, such as one that repeats a key (below), is of the kind too, and a run with `codex`
  selected can get these findings on a Claude Code or Copilot CLI manifest, such as
  `host.codex.plugin-manifest-duplicate-key`. These are the shipped host profiles' new
  checks; a host profile of a config's `host-dirs` that declares a `codex-plugin-manifest`
  entry now gets these files too.
- **The `codex-plugin-manifest` kind (#359):** the JSON summary and the SARIF run properties
  count `codex-plugin-manifest` files under `files`, `0` where there are none, and the text
  summary counts them among the files checked when `codex` is selected. A config whose `kinds`
  map replaces the defaults gets no such files: to have them checked, it lists
  `codex-plugin-manifest: [{codex-plugin: manifest}]`, which 0.16.0 rejects (exit `2`). A rule
  of the config that names the `codex-plugin-manifest` kind, which 0.16.0 rejected as an unknown
  kind (exit `2`), now runs on its files, whichever hosts are selected. A config
  that already maps a kind of that name to its own globs keeps them, and now gets the `codex`
  manifest checks on the files they match: the field rules on a `.codex-plugin/plugin.json`,
  and `host.codex.plugin-manifest-json` on one that does not parse, as above. That includes a
  Markdown file of the kind whose frontmatter closes but is not valid YAML. One whose
  frontmatter does not close can get `repo.frontmatter-unchecked` (error), as the item on that
  finding below says.
- **Plugin manifests that repeat a key (#358):** for every plugin format, `claude-code`,
  `copilot` and `codex`, a plugin manifest that repeats a key in any object, such as two
  `skills` keys, or two `name` keys in `author`, is now read as one that cannot be read as JSON
  to decide what the plugin loads; 0.16.0 read the last value. This is skillchecker's choice:
  RFC 8259, section 4, leaves the value of a repeated name to each reader, and no host's docs
  say what its reader does. It can differ from Codex, whose source refuses a repeated field it
  reads but ignores a key it does not read and keeps a value of one repeated inside
  `extensions` ([docs/codex-plugins.md](docs/codex-plugins.md), question 7). It also changes
  the `codex` claims above for such a manifest: its plugin loads no skill, and a portable root
  `plugin.json` that repeats a key gets the `duplicate-key` warning. So, for example:
  - The plugin's files that the manifest decided no longer load where 0.16.0 loaded them: a
    skill in a listed folder gets the host's location warning (`host.claude-code.not-in-root`,
    `host.copilot.not-in-root`, `host.codex.not-in-root`), and so does a Copilot CLI agent
    (`host.copilot.agent-not-in-root`), in place of the host's other findings on it, an error
    among them; a Claude Code plugin's subagent is no longer of the `plugin-agent` kind, so
    its findings of that kind go, and `repo.frontmatter-unchecked` can come in their place (the
    item on that finding below). A
    kind that a config gives by a plugin selector, such as `agent: [{claude-plugin: agents}]`,
    loses such files too, so every check of that kind, a host's or the config's, stops on them,
    such as `host.copilot.agent-not-in-root`. A Claude Code plugin's `skills/` folder, which
    the plugin's presence decides, still loads.
  - A file that 0.16.0 left with a location warning, as one in the folder the first of two
    `skills` keys listed, keeps it where it stays of the kind.
  - Each host's manifest kind reports the repeat in a manifest that is a JSON object:
    `host.copilot.plugin-manifest-duplicate-key` and `host.codex.plugin-manifest-duplicate-key`
    (warnings), and, on the new default kind `claude-plugin-manifest`
    (`{claude-plugin: manifest}`, each `.claude-plugin/plugin.json` that is a regular file
    inside the root), `host.claude-code.plugin-manifest-duplicate-key` (warning) and
    `host.claude-code.plugin-manifest-json` (error) on a manifest that is not a JSON object,
    which the `claude-code` host reported nothing on. Where nothing checked it before, a
    `.claude-plugin/plugin.json` that cannot be read, such as one over 1 MiB, now gets
    `repo.not-checked` (error), and one that does not parse gets the json error in place of
    the `repo.frontmatter-unchecked` error that a rule of the config needing it parsed got.
  - A root `plugin.json` that repeats a key is the manifest that Copilot CLI and Codex read
    first, as one that is not JSON: a `.plugin/plugin.json` beside it is no longer the copilot
    manifest, and its `copilot` manifest findings go; the root `plugin.json` is of the
    `plugin-manifest` kind (`{copilot-plugin: manifest}`) in its place, so the checks of that
    kind, a host's or the config's, run on it instead, whichever hosts are selected, such as a
    `duplicate-keys` rule of the config. A `.codex-plugin/plugin.json` beside
    it gets no `codex` field finding. A manifest that targets Agent Plugins outside its plugin
    root, which 0.16.0 did not read as one, is the plugin's manifest when it repeats a key, and
    gets the `duplicate-key` warning and the host's other manifest findings, checked on the
    last value of each repeated key, such as `host.copilot.plugin-manifest-rejected` (error)
    for a last `name` that is not a string. A JSON array that holds an object that repeats a
    key gets the json finding only, and, as a root `plugin.json`, comes first as one that is
    not JSON does.

  So a run that 0.16.0 passed can fail, on a new error or, with `--fail-on warning`, a warning,
  and one that it failed on an error of a file that no longer loads can pass. The findings that
  come have 16 hex digits of their own, and a `-N` can move as above; a baseline entry for one
  that goes does not accept the one that comes in its place, and is reported unused
  (`repo.baseline-unused`) unless another lint root that shares the baseline still has it.
  The JSON summary and the SARIF run properties count `claude-plugin-manifest` files under
  `files`, `0` where there are none, and the text summary counts them among the files checked
  when `claude-code` is selected; a file that is a `plugin-manifest` too counts once in the
  total. A config whose `kinds` map replaces the defaults gets no such files unless it lists
  `claude-plugin-manifest: [{claude-plugin: manifest}]`, which 0.16.0 rejects (exit `2`), or
  maps a kind of that name to its own globs, whose files now get the `claude-code` manifest
  rules; a Markdown file of the kind whose frontmatter does not close can get
  `repo.frontmatter-unchecked`, as below. A rule of
  the config that names the `claude-plugin-manifest` kind, which 0.16.0 rejected as an unknown
  kind (exit `2`), now runs on its files, whichever hosts are selected,
  and a host profile of a config's `host-dirs` that declares a `claude-plugin-manifest` entry
  now gets these files. A config's own `plugin-manifest` or `codex-plugin-manifest` kind gets
  the new `duplicate-key` rules too. A marketplace file is read as before.
- **`repo.frontmatter-unchecked` (#358, #359):** where these changes give a file a rule or take
  one away, a host's or the config's, its `repo.frontmatter-unchecked` (error) can come, go, or
  name other hosts, by the rule of [Frontmatter that does not
  parse](README.md#frontmatter-that-does-not-parse): it reports a parse error that stops a
  check that reads the frontmatter and that no selected rule on the file reports. So where it
  comes, a run that 0.16.0 passed can fail, for example:
  - on a Markdown file of a config's own `codex-plugin-manifest` or `claude-plugin-manifest`
    kind whose frontmatter does not close, which the new rules need parsed and none reports,
    unless another check stopped on it in 0.16.0, or another rule on the file reports it, such
    as `spec.unclosed-frontmatter` on a file that is a `skill` too;
  - on a Claude Code plugin subagent that no longer loads, whose frontmatter does not parse:
    `host.claude-code.plugin-agent-frontmatter-yaml` and
    `host.claude-code.plugin-agent-frontmatter-closed`, which reported the error, go, so another
    check of the file that needs it parsed stops unreported, such as a rule of the config on its
    `agent` kind, or the `copilot` host's on one in `.github/agents`, unless another rule
    reports it, such as `host.claude-code.agent-frontmatter-yaml` on one in `.claude/agents`.

  One that stays keeps its 16 hex digits, as it hashes neither the error nor the hosts. All the
  `repo.frontmatter-unchecked` findings of a file share their 16 hex digits and are numbered in
  order, so where one comes or goes, another of the file can move to another `-N`, and the
  baseline entry for its old `-N` then accepts another finding or is reported unused.

### Added

- The `codex` host checks a Codex plugin's `.codex-plugin/plugin.json` against the field tables
  of OpenAI's [submission page](https://developers.openai.com/plugins/deploy/submission#manifest-fields)
  for the Codex format, leaving out what they give for submission or review only: one JSON
  Schema gives these findings and the two rules by which the host decides whether Codex
  installs the plugin ([docs/codex-plugins.md](docs/codex-plugins.md#manifest-checks), #359).

### Fixed

- Which files a plugin loads no longer depends on which value of a key repeated in its
  manifest a JSON reader keeps: for every plugin format, such a manifest is read as one that
  cannot be read as JSON, and each host reports the repeat in a manifest that is a JSON object
  ([docs/copilot-plugins.md](docs/copilot-plugins.md), question 13;
  [docs/codex-plugins.md](docs/codex-plugins.md), question 7; #358).

## [0.16.0] - 2026-12-16

### Upgrading from 0.15.0

- **VS Code settings locations on Windows (#309):** the locations that a
  `.vscode/settings.json` inside the lint root adds (`chat.agentSkillsLocations`,
  `chat.agentFilesLocations`, `chat.instructionsFilesLocations`) are read by the `in-root`
  checks with `settings:` that read them in 0.15.0: the `vscode` host's, and those of a host
  profile from `host-dirs` or a repository rule. On Windows, such a location is now joined to
  the folder that holds `.vscode` as VS Code joins it there, by Windows' rules: `..` stops at a
  drive's root or the top of a share, and a name matches the lint root's without case. So a
  location can name another folder than in 0.15.0, from any lint root on a drive or share, for
  example:
  - It can be read where 0.15.0 did not read it, such as `../repo/skills` in a root named
    `Repo`, or `../my-skills` from the top of a share, which is the top's own `my-skills`. Its
    `repo.settings-location-ignored` (info) "outside the lint root" goes, unless another
    location of that setting in that file is outside the lint root too, and a file in it that
    no other location holds loses the finding of each such check (`host.vscode.not-in-root`,
    `host.vscode.agent-not-in-root` or `host.vscode.instructions-not-in-root` for `vscode`)
    and can get the other checks of the host that loads it, so their findings can come, such
    as `host.vscode.name-matches-dir` (error).
  - It can name a folder outside the root where 0.15.0 read one inside: from a folder `Repo`
    at the top of a share `s`, `../../s/Repo/skills` was `Repo/skills` and is now
    `s/Repo/skills` at the top, outside the root. Then its `repo.settings-location-ignored`
    comes, unless another location of that setting in that file was outside the lint root
    already, and a file in it that no other location holds gets the finding of each such check
    and can lose the other checks of a loaded file.
  - It can name another folder inside the root: from the top of a share `s`, `../s/skills`
    was `skills` and is now `s/skills`, with no `repo.settings-location-ignored` in either. A
    file in the old folder that no other location holds gets the finding of each such check
    and can lose the other checks of a loaded file, and one in the new folder the reverse.

  A host runs its other checks of a file only where the file passes all of the host's
  `in-root` checks of its kind, so where another of them fails, they neither start nor stop.
  A repository rule's `in-root` finding comes and goes the same way, but it does not stop the
  other checks of the file, which run either way.

  So a run can fail where 0.15.0 passed, or pass where it failed. A finding of each check
  keeps its 16 hex digits; its `-N` changes where one before it with the same 16 hex digits
  comes or goes, and a baseline entry for a finding that goes, or for an old `-N`, can be
  reported unused (`repo.baseline-unused`) or match another finding. On Linux and macOS
  nothing changes.
- **Extended-length link targets on Windows (#309):** a link target, as `os.readlink` gives
  it, or the lint root's real path, that starts with `\\?\` and `UNC` in another case than
  upper, such as `\\?\unc\host\share\Repo`, now names the path on the share,
  `\\host\share\Repo`, as Windows reads it. 0.15.0 read such a path as one on another drive
  than the share, so a link whose target is a path from a drive or share led inside the lint
  root only where its target and the root were both spelled so or both not: a link to
  `\\?\unc\host\share\Repo\a.txt` in the root `\\host\share\Repo`, or to
  `\\host\share\Repo\a.txt` in the root `\\?\unc\host\share\Repo`, led outside it, and now
  leads inside it. A relative target, such as `a.txt`, is read from the link's folder as
  before. Where a link now leads inside the root, skillchecker follows it wherever it looks up
  a path through it, as it follows any link that stays inside the root, so findings come and
  go and configs load, such as:
  - The link's `repo.not-checked` (error) "symlink to a path outside the lint root" goes, and
    the file it leads to gets the checks of its kinds, or the folder it leads to is walked,
    so their findings can come. Where nothing is there and a selected host or repository rule
    checks the file the link names, such as `x/SKILL.md` under `spec`, another
    `repo.not-checked` (error) with other 16 hex digits takes its place, such as "broken
    symlink", which a baseline entry for the old one does not hide; where none checks it,
    nothing does.
  - A relative link that `links-exist` checks through it is looked up inside the root, so
    its `repo.link-outside-root` (info) goes, and a `links-exist` finding comes where the
    target is missing.
  - A checkout config's `host-dirs` entry or `baseline` that leads through it, which 0.15.0
    rejected as outside the lint root (exit `2`), is read, so its host profiles or entries
    load.

  A run that 0.15.0 failed can pass, and one that it passed can fail on those findings, as
  where a baseline entry hid the link's `repo.not-checked` and the file it leads to now gets
  an error. A finding's `-N` changes where one before it with the same 16 hex digits comes or
  goes, such as a `repo.link-outside-root` that goes, and a baseline entry for a finding that
  goes, or for an old `-N`, can be reported unused (`repo.baseline-unused`) or match another
  finding. On Linux and macOS nothing changes.
- **Anchors, aliases and tags (#307):** `anchors-aliases-tags`, the check of
  `host.vscode.instructions-anchor-alias-tag` on the `vscode` host's `instructions` files, of
  any rule of that type in a host profile from `host-dirs`, on the kinds it names, and of any
  repository rule of that type, reports each anchor, alias and tag that PyYAML's scanner
  reads where VS Code's YAML scanner reads text of a key or a value: none in what VS Code reads
  as a comment, a quoted or block scalar or a directive line. Where PyYAML's scanner stops, it
  goes on from the next line; 0.15.0 stopped there. PyYAML's scanner reads a copy of the
  header where what VS Code reads as an escape, a comment or a directive line is masked: an
  escape, and a line break of YAML's own in a comment, become text, and a directive line
  text of the value it is in, or, at the start of a line out of a flow collection, a comment.
  So after such text the check can find a marker that YAML does not read in the file, or miss
  one that it does, such as where YAML reads a `,` or a quote in an escape or a directive
  line, or a U+2028 in a comment as a line end.

  So its findings come and go, and where they count for the exit code, as the `vscode`
  warnings do with `--fail-on warning`, a run that 0.15.0 passed can fail and one that it
  failed can pass, such as:
  - Findings come after where PyYAML's scanner stopped: a directive line (`%TAG`) after the
    first field, a key without `:`, an escape it cannot read (`"bad\q"`, or `"\u1` and fewer
    than four hex digits, which VS Code counts in UTF-16 units over the file's own line ends),
    a control character, a line nested deeper than 100 levels, or a directive line that holds
    a NEL, after which PyYAML read other lines. A header that PyYAML cannot load keeps its
    `repo.frontmatter-unchecked`, unless a directive line was all that stopped the parse
    (#302, below).
  - Findings go where VS Code reads a comment: the `*a` of `[&a "x # comment", *a`, where
    PyYAML reads a quoted scalar, and a marker after a U+2028 in a comment, where PyYAML starts
    a line.
  - The findings of a rule on a file have the same 16 hex digits for every anchor, for every
    alias and for every tag, and `-N` is a finding's place among them, so it changes where one
    before it comes or goes, such as an anchor after one that VS Code reads in a comment, whose
    number falls by one. A baseline entry for its old number can be reported unused
    (`repo.baseline-unused`) or match another finding.
- **Directive lines in a header that YAML cannot load (#302):** the `text` YAML parser, which
  the `vscode` and `copilot` hosts use for `instructions` files, reads a frontmatter that YAML
  cannot load once more without the directive lines (`%`) that VS Code's parser skips anywhere
  outside a quoted or block scalar; YAML reads a directive only before a `---`. A frontmatter
  that YAML loads is read as before, and one that does not load as a mapping without those
  lines either keeps YAML's error. So, for example:
  - A header that only such a line stopped, such as `%YAML 1.1` above `applyTo: '**/*.py'`, or
    a `%TAG` line after the first field, now parses for the `text` parser: the host's checks
    of the header in a kind it reads with that parser run, so their findings can come, such
    as `host.vscode.instructions-field-value` or `host.copilot.instructions-exclude-agent`,
    both warnings, and its `repo.frontmatter-unchecked` (an error) goes, unless a check that
    reads the file with another parser still needs the header, below. A run that 0.15.0
    failed on the error can pass, or, with `--fail-on warning`, fail on one of those.
  - A host from `host-dirs` whose profile or kind names `yaml: text` reads such a header in the
    same way, so the findings of its `frontmatter-parses` rules on it go, and its other checks
    of the header run.
  - Where a check that reads the file with another parser, such as a repository rule, a host
    whose parser is not `text`, or a host's check of the file as a kind that it reads with
    another parser, still stops there, its `repo.frontmatter-unchecked` keeps its fingerprint
    and names only what still stops there, such as `(repo)` where it was `(vscode, repo)`, or
    `(vscode)` as before where `vscode` also checks the file as a `skill`. Where 0.15.0 left
    it out because a `frontmatter-parses` rule of such a `host-dirs` host reported the same
    error at the same line, it comes, an error, so a run that 0.15.0 passed can fail.

  A finding's `-N` changes where one before it with the same 16 hex digits comes or goes, and
  a baseline entry for a finding that goes, or for an old `-N`, can be reported unused
  (`repo.baseline-unused`) or match another finding.
- **The YAML error of a plugin subagent (#350):** `host.claude-code.plugin-agent-frontmatter-yaml`
  (warning) now adds the same detail to its message as `host.claude-code.agent-frontmatter-yaml`
  does for a file in `.claude/agents`: the parser's message when it is one of the fixed set
  that [Frontmatter text in findings](README.md#frontmatter-text-in-findings) describes, such
  as `mapping values are not allowed here`, otherwise where the error is, such as
  `YAML error at line 4, column 16`, for a frontmatter that YAML loads as another value than a
  mapping, `frontmatter is not a mapping`, and for a file that is not text, the byte that stops
  it, such as `not UTF-8: byte 0xff` or `not text: NUL byte`. The rule reports the same warnings
  at the same lines, but each one's message and its 16 hex digits change, since they hash that
  shown text. A reviewed baseline entry that hid one no longer matches it: the entry is
  reported unused (`repo.baseline-unused`, info) and the warning shows, so a run that 0.15.0
  passed with `--fail-on warning` can fail until the baseline is written again.
- **Codex plugin skills (#349):** the `codex` host loads a `SKILL.md` that a Codex plugin inside
  the lint root loads, as the README's `plugin-skills: codex` describes it. In short: a folder
  whose root `plugin.json` has the Agent Plugins 1.0.0 `$schema` and passes that version's
  manifest rules loads the skills one folder below `skills/`. A folder without a root
  `plugin.json` that targets Agent Plugins loads them by its `.codex-plugin/plugin.json`, a
  JSON object with a `name` of 1 to 64 characters and no `$schema`, whatever its listing and
  review metadata: the skills one folder below each folder its `skills` key lists by a path
  that the README's path rules keep, such as `./skills/`, and not `./` itself or a path with a
  `..` name. A root `plugin.json` that targets another version, fails the rules or cannot be
  read loads none, and the `.codex-plugin/plugin.json` beside it does not stand in.
  In all cases a skill folder whose name starts with `.` and a skill that resolves outside its
  plugin are left out. On a file such a plugin loads that 0.15.0 reported as
  `host.codex.not-in-root`, the host no longer reports it and runs its other checks instead, as
  on a skill in `.agents/skills`; a skill that a root or a `host-roots` entry already took, such
  as one in a listed `./.agents/skills/`, changes nothing. So findings go and come, for example:
  - `host.codex.not-in-root` goes from each `skills/<name>/SKILL.md` of a plugin whose
    `.codex-plugin/plugin.json` has `"skills": "./skills/"`. A baseline entry for it, with a
    reason, is reported as `repo.baseline-unused` (info), unless another lint root that shares
    the baseline still has the finding, so a run with `--fail-on info` that 0.15.0 passed can
    fail until the entry is removed.
  - The host's other findings come on such a skill, such as `host.codex.description-required`
    (error) on a skill without a description, or `host.codex.allowed-tools-ignored` (info) on
    one with `allowed-tools`; and `repo.frontmatter-unchecked` (error) names `codex` too for a
    frontmatter that does not parse, unless a selected rule reports the same error at the same
    line, as `spec.unclosed-frontmatter` does for a frontmatter without a closing `---`. So its
    message changes, such as from `(claude-code)` to `(claude-code, codex)`, or it comes where
    it is new for the file.

  So a run that 0.15.0 passed can fail on an error that comes, and, with `--fail-on warning`,
  one that it failed only on these warnings can pass. A finding that stays keeps its 16 hex
  digits. All the `repo.frontmatter-unchecked` findings of a file share their 16 hex digits and
  are numbered in order, so a new one can take the `-N` of an existing one, and a baseline
  entry for that `-N` then accepts the new one. `host.codex.not-in-root` now reads "Codex does
  not load a project skill outside .agents/skills, .codex/skills or a plugin's skills, or in a
  hidden folder there"; its fingerprint does not hash the message. A host profile from
  `host-dirs`, and a repository rule, may name `plugin-skills: codex` in an `in-root` check,
  which 0.15.0 rejects (exit `2`).
- **`prefilter` on `text-absent`:** a `text-absent` check, in a repository rule or in a host
  profile from `host-dirs`, may now have a `prefilter` key, which 0.15.0 rejected as a config
  error (exit `2`). A config that 0.15.0 loaded loads and runs as before.
- **A regular expression too large to compile:** the `pattern` of a `field-pattern` or
  `text-absent` check, in a repository rule or a host profile, with a repeat count past
  Python's limit, such as `x{4294967296}`, or with more digits than Python converts, is now a
  config error (exit `2`); 0.15.0 stopped with a traceback (exit `1`). A `prefilter` is
  checked the same way. A JSON Schema `pattern`, such as in a `schema` rule, still stops the
  run with a traceback.

### Added

- A `text-absent` rule takes an optional `prefilter`, a regular expression: the rule searches
  only the lines it matches. It loses no finding when it matches every line the `pattern`
  matches, and can save time when it costs less than the `pattern` and leaves out most lines.

### Changed

- The `security` rule pack runs faster: each rule has a `prefilter`, text that every match
  needs, and skips the lines without it. Its findings, their fingerprints and the exit code
  are the same. On 12 public repositories linted one after another with all six hosts,
  adding the pack raised the total from 12.2 s to 30.8 s before, and to 17.0 s now (one run
  each).

### Fixed

- `anchors-aliases-tags` no longer stops at the first error of PyYAML's scanner, which VS Code's
  YAML parser does not have, and no longer reports a marker that VS Code reads in a comment
  (#307).
- On Windows, a VS Code settings location is joined and compared as VS Code does there: a
  `..` stops at a drive's root or the top of a share, and a name matches without case; it was
  joined and compared as a POSIX path (#309).
- On Windows, a link target or a lint root that starts with `\\?\` and `UNC` in another case
  than upper names the path on the share, as Windows reads it; it was read as a path on
  another drive, so a link whose target is a path from a drive or share, and whose target and
  lint root were not spelled alike, was read as leading out of the root (#309).
- The `vscode` and `copilot` hosts read an `instructions` header that YAML stops at a directive
  line, such as `%YAML 1.1`, as VS Code does, which skips the line; they reported it as a
  frontmatter that does not parse (#302).
- `host.claude-code.plugin-agent-frontmatter-yaml` shows the parser's message or the error's
  line and column, that the frontmatter is not a mapping, or the byte that stops a file that
  is not text, as the other frontmatter parse rules do; it showed only the line (#350).
- The `codex` host recognises Codex plugins inside the lint root, by a root `plugin.json` that
  targets Agent Plugins 1.0.0 or by `.codex-plugin/plugin.json`, and checks the skills they
  load that it reported as `host.codex.not-in-root`, skipping its other checks. Behaviour the
  docs leave open keeps the warning, but a compatibility manifest's listing and review
  metadata, missing or not, does not stop its skills from loading;
  [docs/codex-plugins.md](docs/codex-plugins.md) lists it (#349).
- A regular expression with a repeat count too large for Python, such as `x{4294967296}`, in the
  `pattern` of a `field-pattern` or `text-absent` check is a config error; it stopped the run
  with a traceback.

## [0.15.0] - 2026-12-15

### Upgrading from 0.14.0

This minor release changes how `links-exist` reads a list item that starts with a blank line,
and how a `.json` file of a Markdown kind, a blank `.json` file and a long JSON integer are
read. So findings come, go and change: a run that 0.14.0 passed can fail, one that it failed
can pass, and a baseline entry can be reported unused or match another finding. 0.14.0 and this
release accept the same configs. Each item below states the rule; the cases after "such as"
are examples, not a list.

- **List items (#331):** a list item whose first line and the line after it are blank now
  ends there, so the lines after them are no longer its own. Wherever that puts text in or
  out of code, a paragraph, a link, a link's title or a link reference definition, a
  `links-exist` finding can come, go or change, such as:
  - `[x](missing.md)` four spaces in after `-` and a blank line is indented code and loses
    its finding; a link that crosses a line such as `2. b`, which no longer starts an item,
    gets one; and a fence line in the item can become indented code, or a fence that no
    longer ends where the item did, so links after it come or go.
  - A reference link takes the target of the first definition of its label that this release
    reads, which can be another one, before or after it, or is no link where none is left, and
    a link next to it or around it can start or stop being one. Its finding can then go, show
    another target, or change between `links-exist` and `repo.link-outside-root` (info)
    either way; one that hides its target can keep its message and 16 hex digits while the
    target changes.

  Check the links of each file that holds such an item.
- **`.json` files of a Markdown kind (#339):** a `.json` file of the kind `skill`, `agent`,
  `agents-md`, `instructions` or `plugin-agent`, kinds that the default kinds give no `.json`
  file, is read as Markdown with YAML frontmatter again, by every check that reads the file's
  text, as on a Markdown file of its kind; the lookup of VS Code extensions, which reads a
  `package.json` on its own, still reads it as JSON. Any finding on such a file can come, go or
  change, such as:
  - On a text file whose first line is `---`, trailing spaces aside, the parse error
    `not JSON` and "line 1 is not '---'" go; where a UTF-8 BOM comes before that `---`,
    `spec.missing-frontmatter` names the BOM instead. A closed frontmatter that does not parse
    gets the YAML parser's error at its line; one without a closing `---` is a finding of a
    `frontmatter-closed` check, such as `spec.unclosed-frontmatter`, so a `frontmatter-parses`
    rule alone no longer reports it. `repo.frontmatter-unchecked`, which a parse error that
    stops a check gets where no other selected rule reports that error, can come or go. An
    error that comes before either parser, such as a NUL byte, does not change.
  - A rule that read a JSON object as the frontmatter, such as a repository `schema` rule or,
    on a file that is also a `plugin-manifest`, a `copilot` manifest check, reads the YAML
    frontmatter, or an empty mapping where there is none, so a required key can be missing;
    and `spec.second-frontmatter` (#325) reads the body.
  - `links-exist` reads only what follows a closed frontmatter: links in the frontmatter lose
    their findings, and its definitions and fences no longer change the links of the body.
- **Blank `.json` files (#338):** an empty or blank `.json` file is blank again to the rules
  that check it, as in 0.13.0: a `text-present` rule reports it again where 0.13.0 did, with the
  same fingerprint, and a `chain-max-bytes` rule skips it again unless a cut inside one of its
  characters makes the host load it. The `repo.not-checked` findings on files that such a rule
  looks up, such as a sibling or a file of the byte budget in a folder above, can come or go
  with them.
- **Long JSON integers (#337):** an integer with more digits than Python converts (4,300 by
  default) in a `.json` file read as JSON, one of no Markdown kind (#339), is the integer it
  is, not `inf` or `-inf`, to every check that reads the file's text; the lookup of VS Code
  extensions, which reads a `package.json` on its own, does not change. Its
  findings can come, go or change, such as: a `schema` type error where the rule wants an
  integer, or a `multipleOf` that `inf` broke and the integer does not, goes; one with
  `not: {type: integer}` comes; where the value decides which part of a schema applies (`if`),
  findings on other fields can come, go or show other details; and a rule that reads the value
  as text, such as `field-max-length` or `field-pattern` with `coerce: str`, reads the integer
  as written, minus sign included, not `inf` or `-inf`.
- **Fingerprints and baselines:** the 16 hex digits hash the part of a finding's detail that
  the README names (Baseline), so a finding that stays keeps them while that part stays, and
  has others where it now shows another target, link number, parse error, length or other
  detail that it hashes. `repo.frontmatter-unchecked`, a finding that hides the error and a
  line or byte limit hash no such detail, and `repo.baseline-size` hashes its entry, whose
  suggested `size` can fall when a finding of that entry goes. A finding's `-N` is its
  place, from 1, among the findings of the file with the same 16 hex digits, so it can change
  when such a finding before it comes or goes, or when the links on one line to one shown
  target split into more findings or merge, as where their targets now differ only after `?`
  or `#`. A baseline entry with a reason whose finding went is reported as
  `repo.baseline-unused`, unless another lint root that shares the baseline still has the
  finding, or another finding now has its 16 hex digits and `-N`: the entry then matches that
  finding, and hides it as it hides any finding (with a `size`, only a size limit within it).
  Check the entries of each file whose findings change.
- **Speed:** `links-exist` works out what its findings show of a missing target, or of a
  target outside the lint root, and for a missing target what tells them apart, once per
  target, not once per use, so a file where many reference links use one long such target is
  checked faster; no finding, message or fingerprint changes (#333).

### Fixed

- A JSON integer with more digits than Python converts (4,300 by default), in a `.json` file
  read as JSON, is read as the integer it is, so a `schema` rule checks its type and bounds as
  written (#337). 0.14.0 read it as a float, `inf` when too large for one, so a rule that wants
  an integer there reported a type error; that finding goes. A finding on such a value for
  another reason, such as a `minimum` it breaks, keeps its 16 hex digits while it shows the
  same; where the value decides which part of a schema applies, such as an `if`, findings can
  come or go, also on other fields, and show other details. A rule that reads the value as
  text, such as a `field-max-length` rule with `coerce: str`, reads the integer as written,
  minus sign included, instead of `inf` or `-inf`, so its finding can come or go, or show
  another length and then have other 16 hex digits. A finding's `-N` is its place among the
  findings of the file with its 16 hex digits, so where findings that go shared them with later
  ones, the later ones can take lower numbers, and a baseline entry, with a reason, for a
  number that a finding still has matches that finding.
- An empty or blank `.json` file that a `text-present` rule checks gets its finding again where
  0.13.0 gave it, with the same fingerprint (#338). Since 0.14.0 such a file is no JSON value,
  and the check took the parse error for bytes that are not text, so it reported nothing; a
  `chain-max-bytes` rule, which skips a blank file unless a cut inside one of its characters
  makes the host load it, now skips it again too. Bytes that are not text, such as a NUL byte,
  are still not blank.
- A `.json` file of the kind `skill`, `agent`, `agents-md`, `instructions` or `plugin-agent`,
  such as one that a config's `kinds` makes a skill, is read as Markdown with YAML frontmatter
  again, as 0.13.0 read it and as the hosts read such a file whatever its name (#339). 0.14.0
  read it as JSON, so on a text file whose first line is `---` a frontmatter rule reported
  "line 1 is not '---'" and a parse error, `not JSON`, and a rule read a JSON object as its
  frontmatter. Its frontmatter is read as 0.13.0 read it, by every check that reads the file's
  text, so the findings 0.13.0 gave on it can come back, with their fingerprints; on a file
  that is also a `plugin-manifest`, the `copilot` manifest checks read that frontmatter too,
  and `spec.second-frontmatter` (#325) checks the start of the body, even after a first block
  that does not parse; and those that only the JSON reading gave go. Where findings that go
  shared their 16 hex digits with later ones of the file, such as a `links-exist` finding on a
  link in the frontmatter and one on the same link in the body, the later ones can take lower
  `-N` again, and a baseline entry, with a reason, for a number that a finding still has
  matches that finding. A `.json` file none of whose kinds is one of these five, such as a
  `plugin-manifest` file or a file of a kind of the config's own, is still read as JSON.
- `links-exist` ends a list item whose first line is blank when the line after it is blank
  too, as CommonMark 0.31.2 does: "A list item can begin with at most one blank line" (5.2,
  example 280). 0.14.0 kept such an item open, so it read the lines after that blank line as
  the item's. A link there that CommonMark reads as indented code, such as `[x](missing.md)`
  four spaces in after `-` and a blank line, no longer gets a finding. A link can now cross a
  line such as `2. b` there, which no longer starts an item, and get one. A finding that shows
  the same keeps its 16 hex digits. A finding that hides its target shows the link's number on
  its line, which moves when the number of links before it on that line changes, such as where
  a reference link's definition is now read as code; and `-N` can move when a finding with the
  same 16 hex digits above it goes or comes (#331).
- `links-exist` reads a link target that many reference links use once, not once per use.
  0.14.0 and earlier made what each finding shows, and for a missing target what tells its
  findings apart, from the whole target again for each use, so `n` uses of an `n`-character
  target that is missing or outside the lint root took time in the square of `n`: for a
  missing target, 5 s for 8,000 uses and 19 s for 16,000, now 0.25 s. Both are made once per
  target, and the uses on one line of a missing target that its finding shows, which give one
  finding, make it once. A target outside the root that its finding shows is still in each
  finding, one per link, so that report grows with the uses times the length (0.8 s for
  16,000 uses). The findings, their messages and their fingerprints do not change (#333).

## [0.14.0] - 2026-12-14

### Upgrading from 0.13.0

This minor release adds findings and removes some, so a run that 0.13.0 passed can fail, one
that it failed can pass, and a baseline entry can be reported unused. In short:

- **Findings that come:**
  - `spec.second-frontmatter`, a warning, on a skill whose body opens with a second
    frontmatter block (#325); a run with `--fail-on warning` that 0.13.0 passed can fail.
  - On a Copilot CLI plugin's `plugin.json` (#320, below): the `copilot` manifest findings, one
    of which is an error, and `repo.not-checked` (error) where the file cannot be read, such as
    one over 1 MiB.
  - From a `links-exist` rule, wherever the new reading of Markdown finds a link or a target
    that 0.13.0 did not (#327, under Changed): such as a target that is missing once its
    character references are decoded, a link that crosses a lazy continuation line, a
    reference link whose definition is now read, a link that indented code or a tab no longer
    hides, and a bare destination that now starts with a no-break space.
  - On a `.json` file that a rule reads (#320, "JSON files" below), and on the files of a
    plugin that a manifest or marketplace file with a very long integer names (#320, below).
- **Findings that go:** `links-exist` findings on links or targets that the new reading no
  longer finds (#327, under Changed), such as a link in indented code or a target that decodes
  to an empty path (`&quest;x`); those that reading a `.json` file as YAML gave, or that a rule
  which skips a file whose parse fails, such as `text-present`, gave on an empty `.json` file;
  and the findings of a repository rule on a malformed `.json` file whose parse error another
  rule reports, and those that a host's plugin checks replace on the files of a plugin that a
  very long integer hid from 0.13.0 (both below). A baseline entry for one, with a reason, is
  reported as `repo.baseline-unused`, unless another lint root that shares the baseline still
  has the finding, or another finding of the file, earlier or later, now has the same 16 hex
  digits and `-N`: the entry then accepts that finding. A finding that hides its target can
  also keep its digits while the target it looks up changes (#327, "Fingerprints"). Check the
  entries of each file whose findings change.
- **Findings that change rule:** a `links-exist` finding on a target that decodes to a rooted
  path, a path that leaves the root or an address on another machine is now
  `repo.link-outside-root` (info), and a `repo.link-outside-root` on a bare destination that
  now starts with a no-break space, such as `/out` after one, is now a `links-exist` finding
  (#327). On a `.json` file that is not a JSON object, a repository rule that reads its
  frontmatter gives way to `repo.frontmatter-unchecked` (error), or to the finding of another
  selected rule that reports the parse error, such as `host.copilot.plugin-manifest-json` (a
  warning) on a manifest (#320).
- **Messages:** `repo.frontmatter-unchecked` names each host once (#324); its fingerprint
  stays. A `links-exist` finding can show another text, and then has other 16 hex digits
  (#327, under Changed, "Fingerprints"). Where a `.json` file is text that does not parse as
  JSON, its parse error is now the JSON error, which can be at another line; the finding of a
  host or repository rule that shows the parser's error then has other 16 hex digits, while
  one that hides it, and `repo.frontmatter-unchecked`, keep theirs (#320). An error that comes
  before either parser, such as a NUL byte, does not change.
- **Sources:** the `source` of `host.copilot.not-in-root`, `host.copilot.agent-not-in-root` and
  `host.copilot.instructions-not-in-root` cites the user-level locations and `COPILOT_HOME`
  (#326), and that of `spec.frontmatter-yaml`, `spec.missing-frontmatter`,
  `spec.unclosed-frontmatter` and `spec.duplicate-key` cites line 21 of the specification
  (#335). The JSON and SARIF output show it; no fingerprint hashes it.
- **Config:** the new `user-dirs` key (#326); in a repository rule or a `host-dirs` profile, the
  `in-root` check's new `user-roots` (#326) and the new check type `second-frontmatter` (#325);
  in `kinds`, the item `{copilot-plugin: manifest}`, and in a repository rule's `kinds`, the
  new default kind `plugin-manifest` where the config does not define that kind itself (#320).
  0.13.0 rejects a config that uses any of them (exit `2`).
- **Files:** a Copilot CLI plugin's `plugin.json` is a file of the new `plugin-manifest` kind,
  which the run checks and counts (below).

The `copilot` host now checks the `plugin.json` that Copilot CLI reads as a plugin's manifest
(#320), a file of the new default `plugin-manifest` kind. So a run may add findings, and one
that 0.13.0 passed can fail. Which skills and agents a plugin loads does not change, but for one
case: a JSON file that skillchecker reads to find plugins (a Copilot CLI or Claude Code plugin
manifest, or a Claude Code marketplace file) that holds an integer with more digits than
Python converts (4,300 by default). 0.13.0 could not read such a file; now the plugins it names
load their skills and agents, so a host's location findings on those files can go, and its
plugin checks can come, beside or in place of the checks it ran on them before, which can make
a failing run pass:

- **Findings that come:** one for each field or value that breaks a rule, by format:
  - Agent Plugins: `host.copilot.plugin-manifest-rejected` (error) where it breaks the
    specification or names a version Copilot CLI does not support, so Copilot CLI rejects the
    plugin; `host.copilot.plugin-manifest-schema` (warning) where its `$schema` names no
    version; `host.copilot.plugin-manifest-ignored-field` (warning) on a field Copilot CLI
    reports and ignores.
  - Legacy: `host.copilot.plugin-manifest-name` and `host.copilot.plugin-manifest-field-value`
    (warnings) where it fails the reference's field tables.
  - Either: `host.copilot.plugin-manifest-json` (warning) on a manifest that is not a JSON
    object.

  The README, under `plugin-skills: copilot`, lists what each finds. A `plugin.json` that is
  not meant as a Copilot CLI plugin's manifest, but sits where one would, gets them too:
  exclude it, or accept the findings in the baseline. A manifest that cannot be read, such as
  one over 1 MiB, gets `repo.not-checked` (error), as a file of any kind does.
- **Kinds:** the JSON summary and the SARIF run properties count `plugin-manifest` files under
  `files` (`0` where there are none), and the text summary counts them among the files
  checked; as for any kind, a file counts only when a selected host or rule checks it. A
  config whose `kinds` map replaces the defaults and names no `plugin-manifest` kind gets no
  such files and no such count; to have manifests checked, it lists
  `plugin-manifest: [{copilot-plugin: manifest}]`, which 0.13.0 rejects (exit `2`). A config
  that already maps a kind named `plugin-manifest` to its own globs keeps them, and now gets
  the `copilot` manifest checks on the files they match, whatever their name: the kind's name
  selects the rules. So such files count where `copilot` is the only host or rule that checks
  them.
- **JSON files:** a file whose name ends in `.json`, of any kind, is read as one JSON value,
  not as Markdown with YAML frontmatter. A rule that reads the frontmatter, such as a
  repository `schema` rule on a kind that matches such files, now checks its object rather
  than what 0.13.0 read as frontmatter (nothing, for a file that does not start with `---`),
  so its findings can come or go. Where the file is not a JSON object, such a rule reports
  nothing: a host's parse error shows the JSON error on a text file, and
  `repo.frontmatter-unchecked` (error) comes unless a selected rule reports that error, as
  `host.copilot.plugin-manifest-json`, a warning, does on a manifest. So a run that 0.13.0
  failed on a repository rule's error can pass. A rule that skips a file whose parse fails,
  such as `text-present`, reports nothing on an empty or blank `.json` file. A rule that reads
  the body, such as `links-exist`, reads the whole file. An integer with more digits than
  Python converts reads as a float, `inf` when it is too large for one, so a `schema` rule that
  wants an integer there reports it.

### Added

- The `copilot` host checks Copilot CLI plugin manifests against the
  [CLI plugin reference](https://docs.github.com/en/copilot/reference/copilot-cli-reference/cli-plugin-reference)
  and the [Agent Plugins specification](https://github.com/agentplugins/agent-plugins-spec):
  one JSON Schema gives both these findings and the rules by which the host decides whether
  Copilot CLI installs a plugin ([docs/copilot-plugins.md](docs/copilot-plugins.md), #320).
- `user-dirs` in the config names the folders of the lint root that are a host's user-level
  locations, as the host's docs name them, such as `"~/.copilot/skills": ["."]` for a copy of
  `~/.copilot/skills` linted as the root, or `"~": ["."]` for a copy of a home folder (#326).
  The `copilot` host then loads the skills in `~/.copilot/skills`, `~/.agents/skills` and
  `COPILOT_SKILLS_DIRS` folders, the agents in `~/.copilot/agents`, and the instructions files in
  `~/.copilot/instructions` and `COPILOT_CUSTOM_INSTRUCTIONS_DIRS` folders, in the layouts the
  Copilot docs give, with the new `user-roots` option of the `in-root` check. skillchecker does
  not read the home folder or environment variables. Without the key no finding changes, but
  the `source` of the three `copilot` location rules also cites these locations; a
  `host-roots` entry written for such a folder keeps working, and for the documented layouts is
  no longer needed. [docs/copilot-rules.md](docs/copilot-rules.md#user-level-locations) quotes
  the sources and lists what is left out.
- `spec.second-frontmatter` (warning): after the frontmatter and any blank lines, the body
  opens with `---`, lines that read as a YAML mapping with a key, and `---`. The specification
  reads what follows the frontmatter as the Markdown body, so that block's keys are body text,
  not fields; this happens when a setup step writes a short header and appends an upstream
  `SKILL.md` with its own frontmatter. A thematic break followed by plain prose is not
  reported; prose with a colon, such as `Note: x`, reads as a mapping and is. A new check type,
  `second-frontmatter`, raises it, and a repository rule may use it (#325).

### Changed

- `repo.frontmatter-unchecked` names each host once (#324). A host that reads the file as two
  kinds, such as `copilot` on a `SKILL.md` in a skills folder inside its agents folder, or that
  `--hosts` names twice, showed `(copilot, copilot)` and now shows `(copilot)`. The fingerprint
  hashes a fixed text, not the hosts, so it stays.
- `links-exist` reads more Markdown as CommonMark 0.31.2 does (#327):
  - It skips indented code blocks, also in block quotes and list items. An indented line right
    after a paragraph is still paragraph text.
  - A line without the marker of a block quote or the indentation of a list item continues the
    paragraph in it when it starts no other block: a lazy continuation line. A link reference
    definition on it cannot interrupt the paragraph's text.
  - A tab counts to the next multiple of 4 columns where it decides a block quote, a list item
    or indented code.
  - Only spaces and tabs make a line blank and may follow a closing code fence. Only they and
    one line ending separate the parts of an inline link. A no-break space does not: in a bare
    destination it is part of it, and after a `<...>` destination or a title it makes the text
    no inline link, so `[x]` is then a reference link, to the target of a definition of `x`, or
    no link.
  - It decodes entity and numeric character references in a target before the lookup: `&amp;`
    is `&`, and `&#35;` is `#`.

  What this does to findings: wherever the new reading puts text in or out of code, a title or
  a link, or reads a target otherwise, a link's finding can come, go or change. For example:
  - **Findings that go:** a link in indented code, in a code span that now crosses a lazy line,
    in the title of a link that now crosses a lazy line, or whose definition now follows
    paragraph text on a lazy line; links in a code fence that a no-break space after it no
    longer closes, or that a tab now keeps in a list item; an inline link that a no-break space
    after `<...>` or a title makes no link; and a target that exists once decoded, or that
    decodes to an anchor, a URL or an empty path (`&quest;x`).
  - **Findings that come:** a decoded target that is missing; a link that crosses a lazy line;
    a reference link whose definition is now read, after indented code or a tab; a link that a
    code span opened in indented code hid, or that follows a code fence a tab now closes in a
    list item; a link whose bare destination now starts with a no-break space, which is part of
    it, so `#x` or `/x` after one names a relative path; and a reference link that a no-break
    space after `<...>` or a title makes of an inline one, whose definition names a missing
    target.
  - **Findings that change:** a target that decodes to a rooted path, a path that leaves the
    root or an address on another machine (`&sol;&sol;host/x`) gets `repo.link-outside-root`
    (info) in place of a `links-exist` finding, and a bare destination that a no-break space
    now starts gets a `links-exist` finding in place of `repo.link-outside-root`. Where another
    definition of a label now comes first, its reference links take that one's target, and
    where a no-break space after `<...>` or a title makes an inline link a reference link, its
    finding is on the definition's target.
  - **Fingerprints:** a link finding hashes its rule and what it shows: the target up to `?` or
    `#` as written, or `link N on its line` when it hides the target, as it does when that part
    holds a reference or a no-break space. So a finding keeps its 16 hex digits while it keeps
    its rule and what it shows, even where the target it looks up changes: a baseline entry for
    a finding that hides its target then accepts the new target while the finding keeps its
    `-N`. It shows another text where a
    link before it on its line comes or goes and it hides its target, where a no-break space now
    starts a destination it showed, or where it is now on another target that it shows. Its `-N`
    changes when a finding with the same digits earlier in the file comes or goes.

### Fixed

- The `source` of `spec.frontmatter-yaml`, `spec.missing-frontmatter`,
  `spec.unclosed-frontmatter` and `spec.duplicate-key` cites line 21 of the specification, the
  sentence that a `SKILL.md` must contain YAML frontmatter, not the blank line 20 above it
  (#335).

## [0.13.0] - 2026-12-14

### Upgrading from 0.12.1

This minor release changes which files the `copilot` host loads (#319): a `SKILL.md` or an
`*.agent.md` that a Copilot CLI plugin inside the lint root loads. On such a file the host no
longer reports its location finding and runs its other checks instead, as on a file in one of
its roots. So findings go, and a baseline entry can be reported unused; findings come, and a run
that 0.12.1 passed can fail. A finding that stays keeps its 16 hex digits:

- **Findings that go:** `host.copilot.not-in-root` on such a `SKILL.md`, and
  `host.copilot.agent-not-in-root` on such an `*.agent.md`. A baseline entry for one, with a
  reason, is reported as `repo.baseline-unused`, unless another lint root that shares the
  baseline still has the finding. A `host-roots` entry written for such files keeps working; for
  the documented layouts it is no longer needed.
- **Findings that come:** the `copilot` findings for the file's kind, such as
  `host.copilot.required-field` on a skill without a `description`, and
  `repo.frontmatter-unchecked` for the `copilot` host on a frontmatter that does not parse, or
  on a file that is not UTF-8 text even with a valid header, unless a selected rule reports the
  same error at the same line, as `spec.unclosed-frontmatter` does for a frontmatter without a
  closing `---`.
- **`repo.frontmatter-unchecked`:** where such a finding already reports the error for another
  host, it now names `copilot` too, so its message changes, such as from `(codex)` to
  `(codex, copilot)`. All the `repo.frontmatter-unchecked` findings of a file share their 16 hex
  digits and are numbered in order, so where the `copilot` parser reports another error, the new
  finding can take the `-N` of an existing one, and a baseline entry that accepted the finding at
  that `-N` then accepts the new one. Check the entries of each file whose findings change
  (`docs/multi-role-files.md`, Baselines).
- **Messages:** `host.copilot.not-in-root` now reads "Copilot CLI does not load a skill outside
  .github/skills, .agents/skills, .claude/skills or a plugin's skills", and
  `host.copilot.agent-not-in-root` "Copilot CLI does not load an agent outside .github/agents,
  .claude/agents or a plugin's agents". The fingerprint of an `in-root` finding hashes neither.
- A host profile from `host-dirs`, and a repository rule, may name a plugin format in an
  `in-root` check: `plugin-skills: claude-code` or `copilot`, and `plugin-agents: claude-code`
  or `copilot`. 0.12.1 rejects such a config (exit `2`). `plugin-skills: true` keeps meaning
  `claude-code`.

### Added

- The `copilot` host recognises Copilot CLI plugins, as the
  [CLI plugin reference](https://docs.github.com/en/copilot/reference/copilot-cli-reference/cli-plugin-reference)
  documents them: a folder with `.plugin/plugin.json`, `plugin.json`,
  `.github/plugin/plugin.json` or `.claude-plugin/plugin.json`, legacy or Agent Plugins 1.0.0 and
  1.1.0 manifests, the skills and agents each loads by default or by its `skills` and `agents`
  paths, and the root `SKILL.md` of a legacy plugin with neither a `skills` key nor a `skills/`
  folder. Behaviour the docs leave open keeps the warning;
  [docs/copilot-plugins.md](docs/copilot-plugins.md) lists it (#319).

## [0.12.1] - 2026-12-13

### Upgrading from 0.12.0

This patch release changes which files are `skill-file` files (#314). With the default kinds,
a file in or below a folder of the lint root that holds a `SKILL.md` is one too, wherever that
folder is, unless the kind's `exclude` leaves it out. The rules for `skill-file` files (the
`security` pack, repository rules, and those of a host profile from `host-dirs`) therefore run
on more files, with the effects a rule has on any file it checks, such as its findings and
`repo.not-checked` on a file it cannot read (a broken link, a file over 1 MiB). A run that
0.12.0 passed can fail, and a baseline can need an update. The files that gain the kind:

- in a folder of skills linted as the root outside a Git checkout, such as a copy of
  `~/.copilot/skills`, or in one skill folder of it linted as the root: 0.11.1 gave them the
  kind and 0.12.0 did not;
- in any other skill folder that the glob `**/skills/*/**` does not match, such as a skill kept
  at the top of a checkout: no release gave them the kind.

On such a file that already had another kind, such as an `*.agent.md` beside a `SKILL.md`, a
rule for `skill-file` files that reads the frontmatter can change the file's
`repo.frontmatter-unchecked` findings, their `-N` included. A baseline entry for a finding
these files get, which 0.12.0 reported as `repo.baseline-unused`, is matched again and works as
any entry does: for a size-limit finding, such as one of `max-lines`, an entry without `size`
gets `repo.baseline-size`, and one with a `size` below the file's does not accept it. A config
with its own `kinds` map keeps its globs: add `{skill-folder: files}` to its `skill-file` globs
for the same.

### Fixed

- Linting a folder of skills that is not in a Git checkout, such as an installed personal
  skills folder, or one skill folder of it, gives the files next to each `SKILL.md` the
  `skill-file` kind again, as 0.11.1 did. 0.12.0 did not, as the `skill-file` glob
  `**/skills/*/**` no longer matched the names above the lint root, so a file of no other kind,
  such as a script, was not checked at all: its findings were lost without notice (#314).

## [0.12.0] - 2026-12-13

### Upgrading from 0.11.1

This minor release adds findings, so a run that 0.11.1 passed can fail, and some findings go
away, so a baseline entry can be reported unused. Inside a Git checkout a finding that stays
keeps its 16 hex digits, but its `-N` can move where others come or go; outside one, matching
changes (#298) and a finding can change in any way. Where this section says a baseline entry is
reported as `repo.baseline-unused`, that holds for an entry with a reason, unless another lint
root that shares the baseline still has the finding, or another finding takes its `-N`. Where
it names `repo.frontmatter-unchecked` for a file a host now reads, a file that is not UTF-8
text gets it too, even with a valid header. The blocks below name each case:

- **New findings:** `host.vscode.instructions-anchor-alias-tag` (#295),
  `host.vscode.agent-hook-event` (#299), `repo.settings-location-ignored`, and the other
  `vscode` findings and `repo.frontmatter-unchecked` on files in a location that VS Code
  workspace settings add (#300), the `copilot` rules for `SKILL.md` and `*.instructions.md`
  files, and `repo.frontmatter-unchecked` and `repo.not-checked` with the `copilot` host
  (#296), and in the plugins that a Claude Code marketplace adds, the `claude-code` skill and
  plugin subagent findings, and `repo.not-checked` and `repo.frontmatter-unchecked` (#304).
- **Findings that go away**, whose baseline entries are reported as `repo.baseline-unused`
  (info), which fails a run with `--fail-on info`: the location warnings in a VS Code settings
  location (#300) and in a marketplace plugin, the `host.claude-code.agent-*` findings in its
  `agents/` folder, and a `repo.frontmatter-unchecked` on a file it loads as a subagent that a
  plugin subagent rule now reports as its own, such as
  `host.claude-code.plugin-agent-frontmatter-yaml` (#304).
- **Marketplace plugins (#304)** are plugins for every rule that asks for one: `plugin-roots`,
  `skip-in-plugin` and the `claude-plugin: agents` kind glob, in the default kinds and in a
  config's kinds and rules and the host profiles of `host-dirs`, whichever hosts are selected.
  So any finding of those in such a plugin can come or go, such as a repository rule of the
  `plugin-agent` kind on a subagent there.
- **Outside a Git checkout (#298),** globs no longer match the names of folders above the lint
  root: kinds and their `exclude`, location roots, the `paths` of a host profile entry, and the
  folders the walk skips. Findings can come and go, a file can change kind or format, and a
  finding whose message changes with them can change its fingerprint. Run `skillchecker lint .
  --format json` of this release in such a tree, with the hosts or config of the old run, and
  compare.
- **Same 16 hex digits, other message:** a `repo.frontmatter-unchecked` finding whose list of
  hosts changes, as a host starts or stops reading the file (#296, #298, #300, #304), and a
  `repo.baseline-size` whose largest size across lint roots changes as rules start or stop
  checking a file (#304); its `-N` can still move (below).
- **A `-N` that moves:** findings with one id, path and detail share their 16 hex digits and
  are numbered in order; all the `repo.frontmatter-unchecked` findings of a file do. Where one
  comes or goes as above, a later one can move to another `-N`, and the baseline entry for its
  old `-N` then accepts another finding or is reported unused. With a host profile of
  `host-dirs` whose `yaml` is `strictyaml` and the `vscode` host, a `SKILL.md` in a settings
  location with `{!!foo a: x, [b]: c}` gave `-1` for the strictyaml error; now `-1` is the
  `vscode` error and `-2` the strictyaml one. Check the entries of each file whose findings
  change (`docs/multi-role-files.md`, Baselines).
- **New exit `2`:** a repository rule with the id `repo.settings-location-ignored`, now the id
  of a built-in finding (#300).

**VS Code and matching outside a Git checkout (#295, #298, #299, #300).**

- **New finding `host.vscode.instructions-anchor-alias-tag` (warning, #295):** at each YAML
  anchor (`&a`), alias (`*a`) and tag (`!t`, `!!str`) in an instructions header that PyYAML's
  scanner reads, up to an error of the scanner, such as at a control character, or past 100
  levels of nesting. VS Code's YAML parser has none of them and reads them as text, part of a
  key or value, so `applyTo: &py '**/*.py'` is the glob `&py '**/*.py'` for VS Code. Write the
  value out, or put the finding in the baseline.
- **New finding `host.vscode.agent-hook-event` (warning, #299):** at each key of the `hooks` of
  an agent in the VS Code format (not one in `.claude/agents`) that VS Code's validator does
  not take as an event name for the file's `target`:
  with `target: vscode`, other than `SessionStart`, `UserPromptSubmit`, `PreToolUse`,
  `PostToolUse`, `PreCompact`, `SubagentStart`, `SubagentStop` and `Stop`; with
  `target: github-copilot`, other than the Copilot names (`preToolUse`, `agentStop`, ...) and
  their PascalCase aliases. Without `target`, only a name no harness takes. VS Code shows the
  same key as an unknown hook event type. Rename the event, or put the finding in the baseline.
- **Locations in VS Code workspace settings (#300):** a skill, agent or instructions file that
  VS Code finds through a location that `chat.agentSkillsLocations`, `chat.agentFilesLocations`
  or `chat.instructionsFilesLocations` adds in a `.vscode/settings.json` inside the lint root,
  in a folder at or above a checked file (a skill folder with a `SKILL.md`, an `*.agent.md`
  file, or an `*.instructions.md` file up to 5 folders down, none below a location that is the
  workspace folder), no longer gets `host.vscode.not-in-root`,
  `host.vscode.agent-not-in-root` or `host.vscode.instructions-not-in-root`, and now gets the
  other `vscode` findings, as VS Code loads it, and `repo.frontmatter-unchecked` (error) when
  its frontmatter does not parse and no selected rule reports that error, which fails a run
  with the default `--fail-on error`. A baseline entry for the location warning is reported as
  `repo.baseline-unused` unless another lint root still has the finding: remove it then.
- **New finding `repo.settings-location-ignored` (info, #300):** on a `.vscode/settings.json`
  with such a location that is not read: in the home folder (`~/`), absolute, with a `\` or a
  glob, or outside the lint root; or a settings file that is not JSON with comments or not
  read. With the `vscode` host, the settings at or above each file of the `skill`, `agent` or
  `instructions` kind are read, whatever profile entry checks the file. A repository rule of
  that id now clashes with the built-in one: rename it.
- **Matching outside a Git checkout (#298):** with no `.git` at or above the lint root, nor
  above the folder a linked lint root leads to, such as on a `git archive` export, kinds and
  location rules now match paths from the lint root only; 0.11.1 matched them from every
  directory above it, up to the file system root. Inside a Git checkout nothing changes.
  Outside one, a file that a host loads only through the names of folders above the lint root,
  such as a skill in `.agents/skills/proj/notes/a/SKILL.md` when the tree `proj` is linted,
  now gets the host's location finding (`host.<host>.not-in-root` and the like) and no longer
  that host's other findings, such as `host.hermes.name-format`, and a file that only those
  names gave a kind, such as `bad.md` when `.github/agents/team` is linted, is no longer
  checked. A baseline entry for a finding that goes away is reported as `repo.baseline-unused`.
  The same holds for every glob there: a kind's `exclude` that matched only through those names
  no longer keeps a file out, so its findings can be new; the walk can enter a folder or report
  a link that it skipped, or the reverse; and a host profile entry chosen by its `paths` can
  change, so a file can change format, such as a `.github/agents/a.agent.md` in a tree linted
  inside `.claude/agents`, which the `vscode` host now reads in the VS Code format, not the
  Claude one. A finding whose message changes with them can change its fingerprint too.
  Linting a folder inside a host's folder, such as `.agents/skills` itself, no longer keeps that
  location: lint the top of the tree, or a Git checkout of it. The reason in the message of a
  location finding there can change too, such as a skipped folder above the lint root that is
  no longer named; its 16 hex digits stay the same.

**New `copilot` findings (#296).** With the `copilot` host selected, these findings are new. A
run that 0.11.1 passed can fail: on the new `repo.frontmatter-unchecked` and `repo.not-checked`
errors below with the default `--fail-on error`, on the warnings with `--fail-on warning`, and
on the info finding with `--fail-on info`. Fix each, or add its `fingerprint` to the baseline
with a reason.

- On a `SKILL.md` that Copilot CLI loads (warnings): `host.copilot.required-field` (no `name`
  or `description`, or one that is not a string), `host.copilot.name-format` (a name that does
  not start with an ASCII letter or digit, or holds a character other than ASCII letters,
  digits, `-`, `_`, `.`, `:` and space, an empty name too), `host.copilot.name-max-length`
  (over 64 characters), `host.copilot.description-max-length` (over 1,024 characters) and
  `host.copilot.field-value` (`argument-hint` not a string, `allowed-tools` not a string or a
  list of strings, `user-invocable` or `disable-model-invocation` not a boolean).
- On a `*.instructions.md` (the `instructions` kind, which the `copilot` host now checks too,
  so the summary can count more files as checked): `host.copilot.instructions-not-in-root`
  (warning) outside a `.github/instructions` folder and the `copilot` roots of `host-roots`,
  `host.copilot.instructions-apply-to` (warning) without `applyTo`, a file without frontmatter
  included,
  `host.copilot.instructions-exclude-agent` (warning) for an `excludeAgent` that is not
  `code-review` or `cloud-agent`, a list or a comma-separated value included, and
  `host.copilot.instructions-cli-excluded` (info) for `excludeAgent: cloud-agent`, which
  Copilot CLI ignores.
- `repo.frontmatter-unchecked` (error) on a file of either kind that Copilot loads and whose
  frontmatter does not parse, or that is not UTF-8 text (a byte after the header included),
  when no selected rule reports that error, now that the `copilot` host checks fields there. A
  `SKILL.md` is read with PyYAML, as the `claude-code`, `codex` and `vscode` hosts read it, and
  a `*.instructions.md` as text, as the `vscode` host reads it.
  When one of those hosts already reported the file, its finding now also names `copilot` and
  keeps its 16 hex digits; otherwise, such as with `copilot` alone or with `spec`, whose own
  parse error is `spec.frontmatter-yaml`, the finding can be new.
- `repo.not-checked` (error) on a file of the `instructions` kind that cannot be read, such as
  a broken link, in any folder, as the `vscode` host reports it.

**Claude Code marketplace plugins (#304).** Claude Code plugins that a
`.claude-plugin/marketplace.json` inside the lint root adds are now plugins, as a plugin with its
own `.claude-plugin/plugin.json` is, and the `skills` and `agents` of an entry that adds a plugin
with `plugin.json` now count with those of `plugin.json`:

- their skills no longer get `host.claude-code.not-in-root`, and get the other
  `host.claude-code.*` skill rules instead, as a host that loads a file does; a baseline entry
  that accepted a location finding is reported as `repo.baseline-unused` (info), which fails a
  run with `--fail-on info`, unless another lint root still has the finding: remove it then;
- the `*.md` files their manifests' `agents` list, or without one the `*.md` files in their
  `agents/` folder, are now of the `plugin-agent` kind and get the
  `host.claude-code.plugin-agent-*` findings, and the repository rules of that kind whichever
  hosts are selected, which a baseline may need to accept;
- the `claude-code` agent rules skip their `agents/` folder, as in a plugin with
  `plugin.json`, so a baseline entry that accepted a `host.claude-code.agent-*` finding there
  is reported as `repo.baseline-unused`. A file there that no manifest of the plugin loads as a
  subagent, and that no other plugin or kind glob makes a plugin subagent, gets neither those
  rules nor the plugin subagent rules: a finding there that only those rules caused, such as a
  `repo.not-checked` that no other rule or host's role reads the file for, goes away, and a
  parse error that `host.claude-code.agent-frontmatter-yaml` reported can come back as
  `repo.frontmatter-unchecked` from another selected host;
- as these subagents are now read by the `claude-code` rules, one that cannot be read gets
  `repo.not-checked`, and a skill or subagent whose frontmatter does not parse gets
  `repo.frontmatter-unchecked` when no selected rule reports the error; a
  `repo.frontmatter-unchecked` that 0.11.1 reported on a file the plugin loads as a subagent,
  in any folder, goes away when a plugin subagent rule reports the error, such as
  `host.claude-code.plugin-agent-frontmatter-yaml` (a warning), and its baseline entry is
  reported as `repo.baseline-unused` unless another lint root still has the finding or another
  finding takes its `-N` (see above);
- a plugin whose marketplace entries all have the marketplace root as their source and their
  own `skills` list, and that has no `plugin.json`, loads only those skills: a `SKILL.md`
  elsewhere in its `skills/` folder gets `host.claude-code.not-in-root` unless another location
  loads it, and no `plugin-roots` glob of any rule matches through that plugin.

### Added

- The `vscode` host reports each anchor, alias and tag that the YAML scanner reads in an
  instructions header (#295), with the new check type `anchors-aliases-tags`. 0.11.1 gave no
  finding for them, only a parse error where one stopped the YAML load, such as an undefined
  alias.
- The `copilot` host checks the `SKILL.md` fields of the Copilot CLI command reference, and the
  location, `applyTo` and `excludeAgent` of `*.instructions.md` files, as the Copilot custom
  instructions docs give them (#296). [docs/copilot-rules.md](docs/copilot-rules.md) quotes
  each source and lists what is left out: the docs give no constraint on `AGENTS.md`, so it
  gets no `copilot` rule.
- The `vscode` host checks the event names of the `hooks` of an agent in the VS Code format by
  `target` (#299).
- The `vscode` host reads the locations that VS Code workspace settings add for skills, agents
  and instructions (#300), with the new `settings` option of the `in-root` check.
- Claude Code plugin marketplaces: each entry of a `.claude-plugin/marketplace.json` inside the
  lint root with a relative-path `source` adds a plugin, whose manifest is the entry, or, when the
  plugin has its own `plugin.json`, `plugin.json` with the entry's `skills` and `agents`
  appended (strict mode). An entry with `"strict": false` and a component field of its own
  conflicts with `plugin.json` and adds nothing. A source adds a plugin when it is `.`, a path
  that starts with `./`, or a bare name (no `/`) under `metadata.pluginRoot`. One with a `..`
  name, a backslash or a link out of the marketplace adds none, as Claude Code refuses it, nor
  does an entry whose `name`, `strict`, `skills` or `agents` has the wrong type, or whose
  `skills` or `agents` path is not one Claude Code takes, such as an `agents` path without
  `./`, or whose plugin name it cannot install, nor a marketplace without a name of the form it
  registers or an owner (#304). A listed path that leads out of the plugin is dropped, not its
  entry, and the reserved official marketplace names are not checked.
- `scripts/check_sources.py` and a weekly workflow that runs it: every http(s) URL in the
  source of a shipped rule is requested until a deadline (default 1,200 s; a URL not tried by
  then is reported as unchecked), and a dead one (an answer other than 2xx, 401, 403 or 429,
  such as 404 or a redirect that does not end, or no answer after retries) fails the job;
  401, 403 and 429 are reported as unverified (#305). The script is not part of
  `skillchecker lint`, which still uses no network.

### Changed

- Outside a Git checkout, kinds and location rules match paths from the lint root only, as a host
  started there reads only its working directory: Codex reads `AGENTS.md` from the working
  directory alone when it finds no project root marker, and Copilot CLI and Claude Code read
  project agents from the working directory up to the Git root (#298). The kinds and locations
  of a tree's files no longer depend on the names of the folders it sits in.

### Fixed

- The README's Limitations said in one place that only `name` and `skills` of a Claude Code
  plugin manifest are checked, and in another only `name` and `agents`; it now says `name`,
  `skills` and `agents` in one place (#297).

## [0.11.1] - 2026-12-13

### Upgrading from 0.11.0

This patch release changes no fingerprint and adds no finding, so a baseline needs an update
only where it accepted a finding that goes away. Some `repo.not-checked` findings go away
(#292), in a folder below which no kind could match a path once each kind's own `exclude`
applies, such as `.venv` when each kind of a `kinds` map excludes `.venv/**`:

- `symlink to a path outside the lint root` at a link there whose name no kind matches, such
  as the interpreter links that `uv sync` makes in `.venv/bin`, so a run that 0.11.0 failed
  for them can pass;
- `directory not readable` at a folder there.

A baseline entry that accepted one of them is reported as `repo.baseline-unused` (info), which
fails a run with `--fail-on info`; remove it. With the default kinds these links are still
reported: add a top-level `exclude`, such as `exclude: [".venv/**"]`.

### Fixed

- The walk no longer enters a folder, nor reports a link whose target leaves the lint root,
  when no kind could match a path below it once each kind's own `exclude` applies, such as
  `.venv` when each kind of a `kinds` map excludes `.venv/**` (#292). 0.11.0 skipped only a
  folder that a top-level `exclude` leaves out whole, so `.venv/bin/python` and the other
  interpreter links that `uv sync` makes gave `repo.not-checked`, `symlink to a path outside
  the lint root`, and failed CI; 0.10.1 gave none. A folder there that cannot be read is no
  longer reported either. A link that some kind could read, such as one named `SKILL.md` or a
  folder link in a skills folder, is still reported, and no other finding changes. With the
  default kinds, `**/SKILL.md` could match below any folder, so such links are still reported:
  add a top-level `exclude: [".venv/**"]` (or `**/node_modules/**`) to skip them.

## [0.11.0] - 2026-12-12

### Upgrading from 0.10.1

This minor release adds findings and changes the fingerprints of some, so a run that 0.10.1
passed can fail and a baseline entry can be reported unused. The blocks below name each case:

- **Findings that come or go:** on files read in more than one role (#32), at links whose
  target leaves the lint root (#251) and at the lookups through links (#274), where findings on
  one line were one (#168, #189, #283), and where two findings for a path that cannot be looked
  up become one (#275).
- **New fingerprints:** of `repo.not-checked` at a link whose target leaves the root (#251) or
  at a file that cannot be looked up (#275), and of a schema finding through a YAML null key
  (#283). A numbered finding's `-N` can move (#32, #168, #189, #283).
- **New exit `2`:** two rules that share an id and check different kinds (#32), and paths
  below the top of a Windows share (#265).
- **Other messages, same outcome:** `eval trigger` errors that 0.10.1 also stopped on (#265,
  #266, #270, #271, #286), and `lint` stopping on a file of the checkout that it cannot look up
  (#275).

**Files read in more than one role (#32).** Giving a file every kind changes no fingerprint of
a finding that 0.10.1 reports, and, but for the two rare cases at the end of step 1, no `-N` of
one, and no such finding goes away. It reports more findings on files read in more than one
role, so a run that 0.10.1 passed can fail. Before you upgrade a project:

1. **New findings on files of two kinds.** A file now gets every kind whose globs match it, and
   the rules of each. With the default kinds, these files get the findings of a second role:
   - an `AGENTS.md` under `.claude/agents` or `.github/agents`: the `codex` `AGENTS.md` rules,
     such as `host.codex.agents-md-max-bytes`;
   - an `AGENTS.md` or a `*.agent.md` in a `skills/<name>/` folder: the repository rules for
     `skill-file` (the `security` pack names both kinds, so its rules run once, as before);
   - a `SKILL.md` under `.claude/agents` or `.github/agents`: the agent rules of `claude-code`,
     `copilot` and `vscode`, such as `host.claude-code.agent-not-in-root` for one under
     `.github/agents`;
   - a `*.instructions.md` in a `skills/<name>/` folder outside `.github/instructions`, or under
     `.claude/agents` or `.github/agents`: `host.vscode.instructions-not-in-root`;
   - a file that a Claude Code plugin loads as a subagent and that has another kind, such as a
     `*.agent.md` in the plugin's `agents/` folder: the `claude-code` plugin subagent rules.

   A `repo.frontmatter-unchecked` finding on such a file can name one more host, or `repo`;
   its fingerprint does not change. Two rare cases change it: when the new role has a rule of
   its own for the parse error, such as `host.claude-code.plugin-agent-frontmatter-yaml` for a
   plugin inside `.claude/agents`, that rule's finding replaces it and its baseline entry is
   reported unused; and when the new role's parser fails differently, a second one can take
   its `-N` (`docs/multi-role-files.md`, Baselines). Run `skillchecker lint --format json` of
   this release with the roots, config and hosts CI uses, and fix each new finding or add an
   entry for its `fingerprint`, with a reason, to the baseline. `skillchecker baseline write
   --force` writes an entry for every finding, but replaces each existing entry's reason with
   `--reason`.
2. **A repository `kinds` map.** Its order no longer picks one kind for a file. A map that kept
   files out of a kind by listing another kind first must now exclude them from it: for
   `skill: ["**/SKILL.md"]` before `skill-file: ["**/skills/*/**"]`, write `skill-file:
   {globs: ["**/skills/*/**"], exclude: ["**/SKILL.md"]}`, as the default does. Otherwise the
   later kind's rules also run on those files, and the summary counts them under it too.
3. **The summary.** A file of two kinds counts under each kind and once in `N files checked`,
   so the counts by kind in the summary line and in `json` and `sarif` can add up to more than
   the files checked.
4. **Rules that share an id.** Two rules with one id, in a host profile or among a config's
   rules and rule packs, must check the same kinds, else `lint` exits `2` and names the rule:
   on a file of both kinds, the rule of the kind it gained could take the `-N` of a finding it
   had. The check does not ask whether a file can have both kinds, since a host profile meets
   every repository's `kinds` map, so it also refuses two such rules for kinds that never
   overlap. No shipped profile or pack has such rules; give one of them its own id.

**Links whose target leaves the lint root (#251).** `lint` and `baseline write` now look up no
name outside the lint root as they walk it, and as
they look for a file next to the one checked or for a Claude Code plugin manifest.
Whether a link whose target leaves the root leads to a folder, to a file or to nothing cannot
be told without such a lookup, so each such link now gives one `repo.not-checked` finding,
`symlink to a path outside the lint root`, whatever it leads to. A link is a symlink or, on
Windows, a junction or another reparse point that stands for another name, such as a WSL
symlink, whose target `read` does not read and so refuses since 0.10.0. A link leaves the root
as `read` judges since 0.10.0: a `..` above the root leaves it, even when the target comes back
in, and an absolute target counts as inside only when it names the root by its real path, in
the same case. And each link is followed through at most 40 links, as `read` does, on every
OS. These findings change; none other does:

1. **A new message, so a new fingerprint.** A baseline entry that hid one matches nothing: it
   is reported as `repo.baseline-unused` (info), and the finding is shown again as an error:
   - a link whose target leaves the root and leads to a folder: `symlink to a directory outside
     the lint root` is now `symlink to a path outside the lint root`;
   - a link whose target leaves the root and leads to a file or to nothing, of a kind that a
     selected rule reads, such as a `SKILL.md` or, with `--hosts codex`, an `AGENTS.md` above
     the one checked: `symlink to a file outside the lint root` is now `symlink to a path
     outside the lint root`;
2. **New findings.** A run that 0.10.1 passed can fail (`repo.not-checked` is an error):
   - a link whose target leaves the root and leads to a file or to nothing, whose name no kind
     matches or of a kind that no selected rule reads, such as a skill's other files with
     `--hosts spec` or a plugin's `.claude-plugin/plugin.json`. 0.10.1 gave no finding;
   - a link whose target leaves the root and leads to a folder, where a top-level `exclude`
     glob ending in `/**` leaves out a folder of its name, when a kind matches its name.
     0.10.1 skipped it. The walk still skips such a link, whatever it leads to, when no kind
     matches its name, and a link named `.git`;
   - a folder link whose target leaves the root and comes back in, such as through a link
     outside or by an absolute target that names the root through another link to it: now
     reported at the link. 0.10.1 walked it, and gave each file below it that a selected rule
     reads `symlink to a file outside the lint root`; those findings go away;
   - a file next to the checked one that a check looks for, the `unless-sibling` of a
     `text-present` or `max-bytes` check, the `file` of a `sibling-absent` check or a name of
     a `chain-max-bytes` check, such as Codex's `AGENTS.override.md`, that is a link whose
     target leaves the root and leads to a folder or to nothing, as one to a file outside
     already was, or that comes back in to a file. 0.10.1 took the former as no file and the
     latter as a file. The checks that depend on it no longer report the file, such as, with
     `--hosts codex`, `host.codex.agents-md-empty`, `host.codex.agents-md-max-bytes`,
     `host.codex.agents-md-combined-max-bytes` and `host.codex.agents-md-overridden`.
3. **Other findings.**
   - A Claude Code plugin manifest whose path leaves the root and comes back in no longer makes
     its folder a plugin, as a manifest outside the root did not: the skills and agents it
     would load are judged as files of no plugin, so, with `--hosts claude-code`, a skill in
     its `skills` folder gets `host.claude-code.not-in-root`. Its manifest was not read since
     0.10.0.
   - On Windows, which follows 63 links: a folder link through 41 to 63 links is no longer
     walked, so the files below it give no findings, and it is reported as `broken symlink`
     only when a selected rule reads a file of its name; a file next to the checked one
     through 41 to 63 links gives `broken symlink`, so the checks that depend on it no longer
     report the file. 0.10.1 followed both.
   - On macOS, which follows 32 links: a folder link through 33 to 40 links is now walked, and
     a file next to the checked one through 33 to 40 links is now looked up; 0.10.1 did
     neither, and gave `not resolvable (Too many levels of symbolic links)` for the file.
   - On Windows, a reparse point that stands for another name and is not a link or junction,
     such as a WSL symlink, is now reported as a link whose target leaves the root. 0.10.1
     walked one that Windows marks a folder, so each file below it that a selected rule reads
     gave `symlink to a file outside the lint root`, and listed one that Windows marks a file
     as a file, which gave that finding when a selected rule reads its kind.

**One reason for a file that cannot be looked up (#275).** `read`, which reports a file that
the walk lists, and the lookup of a file that a check looks for next to the checked one (see
step 2 above) now give one reason for a path that cannot be looked up: `read`'s for a link and
the lookup's for another file. These `repo.not-checked` messages change:

- a file that a check looks for next to the checked one and that is a link that cannot be
  followed for a reason other than a missing target, such as one through more than 40 links:
  `not resolvable (<reason>)`, such as `not resolvable (Too many levels of symbolic links)` or,
  on Windows past 63 links, `not resolvable (The name of the file cannot be resolved by the
  system)`, is now `broken symlink`, as the walk and `read` report it;
- a file that the walk lists, that is not a link, and that cannot be looked up for a reason
  other than that it is missing, such as one in a folder that can be listed but not searched:
  `file not found` is now `not resolvable (<reason>)`, such as `not resolvable (Permission
  denied)`, as the check reports it.

Where `read` and a check both reported one path, 0.10.1 gave two findings, one with each
reason; the one with the shared reason remains, so the other's baseline entry is left unused.
Where only one of them reported it, the finding gets a new fingerprint.

The same reason shows when `lint` or `baseline write` stops, with exit `2`, on a file of the
checkout that it reads, such as the `baseline` file named by a `.skillchecker.yaml` found in
the lint root or a `profile.yaml` in a `host-dirs` folder: `<path>: file not found` is now
`<path>: not resolvable (<reason>)` when the file is not a link and cannot be looked up for a
reason other than that a name is missing.

**Other lookups through links (#274).** `lint` and `baseline write` now also look up no name
outside the lint root as they look for a Claude Code plugin's `skills` folder and the folders
and subagents its manifest lists, for a `chain-max-bytes` marker such as Codex's `.git`, for
the root's own `.git`, and for the `SKILL.md` next to a Hermes support folder. Where 0.10.1
followed a link that leaves the root, it is now taken as what its name says: a plugin's
`skills` link as a folder, a marker or `.git` as present, a `SKILL.md` as a file. No message
or fingerprint changes. These findings can come or go:

- a plugin with no `skills` key whose `skills` is a link that leaves the root and leads to a
  file or to nothing: its own `SKILL.md` is no longer loaded, so, with `--hosts claude-code`,
  it gets `host.claude-code.not-in-root`;
- a subagent path that a plugin manifest lists and that is a link the lookup cannot follow,
  such as one to nothing or through more than 40 links, whose target is outside the plugin:
  now loaded, as one whose target is inside it was, so it gets `repo.not-checked` (`broken
  symlink`) when no other kind matches it;
- a marker of a `chain-max-bytes` check or of a `budget`, such as Codex's `.git`, or the
  lint root's own `.git`, that is a link that leaves the root and leads to nothing: now a
  marker, so the host's budget starts in its folder, and the root is the Git root that ends
  the search above it for an `in-root` check; the findings of the files they decide change,
  such as `host.codex.agents-md-combined-max-bytes`;
- a `SKILL.md` that is a link that leaves the root and leads to a folder, next to a Hermes
  support folder (`references`, `templates`, `assets`, `scripts`): now a skill's `SKILL.md`,
  so a `SKILL.md` below the support folder gets `host.hermes.not-in-root`;
- as for the walk (#251), each such lookup follows at most 40 links on every OS, so on
  Windows a link through 41 to 63 links, and on macOS one through 33 to 40, is taken as one
  that cannot be followed or one that can, as on Linux.

To update a baseline, run `skillchecker lint --format json` with the roots, `--config` and
`--hosts` CI uses. Replace the `fingerprint` of each entry that step 1 of #251 or the changes of
#275 left unused with the one the report prints for its finding, or remove the entry when
another entry already accepts that finding, as where #275 leaves one of two findings. Fix each
new finding, such as those of #274, or add an entry for it, and remove an entry left unused
because its finding went away. Or accept every current finding again with `skillchecker
baseline write ... --force`, as the 0.10.0 notes describe.

**`eval trigger`: other messages (#266, #270, #271, #286).** Each case that Fixed lists for
these issues exits `2` with a new message, the reason before the path, where 0.10.1 exited `2`
with another message or, on Windows, ended with a traceback. For `--host copilot`, an entry of
a skill root that the OS cannot look up for a reason other than a missing target, such as a
path too long for the OS, a folder without the right to search it, or a link into a loop of
links, gives `a path that cannot be looked up (<the OS's reason>): <path>`, not `a link that
leads to nothing`.

**The top of a Windows share (#265).** Such a top, as `\\host\share`, now holds the paths below
it, which 0.10.1 took for outside it. So a run that 0.10.1 passed can exit `2`:

- `security --judge` whose `PATH` is a trusted root at the top of a share, with `--out` or
  `--log` below it (`<option> <path> must be outside the trusted root <root>`), or with a `PATH`
  that reaches it through a link below it (`PATH <path>: <link> is a symlink; ...`);
- `security --judge` or `eval trigger` with `--log` below an `--out` at the top of a share
  (`--log <log> must be outside --out <out>`).

`eval trigger` with the trusted root at the top of a share exited `2` before as well, since
0.10.1 refused its arms. `eval trigger --host copilot`, which exits `2` on Windows (the capture
runs on Linux only), now stops earlier with `the cache path is inside <folder>` when the cache
is below an `--out` or `--log` at the top of a share.

**Findings at two key paths on one line (#168, #189).** No finding's 16 hex digits change, and
no finding goes away. Findings on one line that 0.10.1 reported as one, because their key
paths read alike, are now one each:

- a key that fails a schema's `propertyNames`, or that its `required` misses, under two parent
  keys, as in `owners: {a: {x: 0}, b: {x: 0}}` (#168);
- two schema findings, or two `duplicate-keys` findings, whose key paths read alike once joined
  with dots, such as `a` > `b.c` and `a.b` > `c`;
- keys `1` and `'1'` that fail a schema in a mapping that has a null key or lies below one
  (#189), or that are each written twice in one flow mapping (`duplicate-keys`).

A run that 0.10.1 passed can fail. The new finding shares the 16 hex digits of the one 0.10.1
reported, so either can take the other's `-N`, and so can a lookalike later in the file (same
rule, path, host and shown detail). Run `skillchecker lint --format json` with the roots,
`--config` and `--hosts` CI uses, and check that each baseline entry for such a finding still
hides the finding it was written for.

**Schema findings through a null key (#283).** A schema finding, of a host's rules or of a
repository rule, whose key path passes through a YAML null key now holds that key in its path:
0.10.1 left it out. No finding whose path holds no null key changes its 16 hex digits. A finding
through a null key changes, as its shown path does: `owners: {null: 2}` under a schema whose
`owners` takes string values only gave `'***' (6 characters) (type)`, for `owners`, on the
`owners` line, and now gives `'***' (11 characters) (type)`, for `owners.None`, on the line of
the null key. Two findings that 0.10.1 reported as one, because their paths differed only by a
null key, are now two: `owners: {null: {x: 0}, x: 0}`, where each value must be a mapping of
strings, gives `owners` > null > `x` and `owners` > `x` a finding each.

A run that 0.10.1 passed can fail, and a baseline entry for a finding through a null key is
reported unused, since the finding's fingerprint changed. A finding through no null key keeps
its 16 hex digits, but its `-N` can change: one through a null key that showed like it in
0.10.1 and came before it no longer takes a number from it, and one that now shows like it can.
Run `skillchecker lint --format json` with the roots, `--config` and `--hosts` CI uses, and fix
each new finding or replace its entry in the baseline.

### Changed

- **Breaking:** a file gets every kind whose globs match it, not the first one, and runs each
  selected host's rules and the repository rules for each of its kinds; a rule that two of its
  kinds share runs once (#32). `.claude/agents/AGENTS.md` gets the Codex `AGENTS.md` rules
  besides the Claude Code subagent rules, and a `*.agent.md` in a skill folder is an `agent`
  and a `skill-file`. The default `skill-file` kind excludes `**/SKILL.md`. Design:
  `docs/multi-role-files.md`.
- A Claude Code plugin's manifest is read once per run for its skills and its subagents
  together, not once for each.

### Fixed

- The walk of the lint root and the lookup of a file next to the one checked or of a Claude
  Code plugin manifest now resolve a link one name at a time from the lint root, as `read`
  does since 0.10.0, so they look up no name outside the root (#251). Before, the walk asked
  `os.DirEntry.is_dir`, which follows a link, and then `os.path.realpath`, and the file lookup
  `os.stat` and `os.path.realpath`, before they checked where the link leads, so a link to a
  network path made a network lookup on Windows. The walk lists a folder by its real path.
  The upgrade notes above list the findings that change.
- A file next to the checked one that the walk also lists and that cannot be looked up, such
  as a link through more than 40 links, got two `repo.not-checked` findings with different
  reasons, one from the walk and one from the check that looks for it. Both now give the same
  reason, so it gets one (#275).
- The lookups of a Claude Code plugin's `skills` folder and of the folders and subagents its
  manifest lists, of a `chain-max-bytes` marker, of the lint root's own `.git` and of the
  `SKILL.md` next to a Hermes support folder now resolve a link one name at a time from the
  lint root, as the walk does, so they look up no name outside the root (#274). Before, they
  called `os.path.isdir`, `os.path.realpath`, `os.path.exists` or `os.DirEntry.is_dir`, which
  follow a link before anything checks where it leads.
- `eval trigger --host copilot` refuses an entry of a skill root that the OS cannot look up,
  such as one whose path is too long, with the OS's reason, not as a link that leads to nothing
  (#270).
- On Windows, the top of a share, such as `\\host\share`, is a folder that holds the paths below
  it (#265): as `--trusted-root` of `security --judge` and `eval trigger`, as the skills
  directory the Hermes index walks (its snapshot is #285), as an arm of the Copilot index, and
  as a folder the Copilot cache must stay out of. Before, the checks took its real path, which
  ends in the share's name with no separator after it, for a relative path: `security --judge`
  and `eval trigger` refused every path below it as outside the trusted root, the Hermes index
  ended with a traceback, the Copilot index refused its roots as links that lead outside the
  arm, and a Copilot cache path below it was not refused. `lint` already took it as its root.
- On Windows, a walk of `eval trigger` that follows a junction stops with exit `2` and the
  reason before the path where Windows refuses a path through it, which it does once the part
  below the junction is some 8,400 characters long (#266): `--host hermes` says `cannot list
  (The data present in the reparse point buffer is invalid): <path below the arm>`, where it
  gave Windows' error with the full path, and `--host copilot` says `a path that cannot be
  looked up` (#270).
- The Hermes index of `eval trigger --host hermes` stops with exit `2` and `cannot look up
  (<reason>): <path>` at an entry of a skill's folder or a folder it walks that the OS cannot
  look up for another reason than a missing target, such as a link into a loop of links or a
  name in a folder without the right to search it (#286), as the Copilot index does since #270.
  Before, such a link was refused as `the link leads to nothing`, and such a file as one that
  `cannot be read`; on Windows, a file whose path is too long says `cannot look up (lstat: path
  too long for Windows): <path>`, where 0.10.1 said `cannot copy (...)` (#259). A folder it
  cannot list now says `cannot list (<reason>): <path below the root>`, where it gave the full
  path before the reason, and a link of the snapshot's copy that cannot be made says
  `cannot copy (<reason>): <path>`.
- Findings on one line whose key paths differ but read alike are no longer reported as one: a
  key that fails `propertyNames`, or that `required` misses, under two parents (#168), paths
  such as `a` > `b.c` and `a.b` > `c`, and keys `1` and `'1'` next to or below a null key
  (#189). The comparison names each key by its type and text, as the file wrote it. The README
  (Frontmatter text in findings) and `docs/fingerprints.md` now say that whether two findings
  on one line are one can show whether their hidden texts are equal (#188).
- A schema finding whose key path passes through a YAML null key holds that key in its path, so
  it is shown, compared and placed on its line with it (#283). jsonschema adds no step to an
  error's path for a key of `None`, so such a finding named its path without the null key, and
  two findings whose paths differed only by it were one. `docs/fingerprints.md` no longer names
  it as an exception.
- The Hermes snapshot of `eval trigger --host hermes` stops with exit `2` and
  `cannot copy (<reason>): <path>`, the reason before the path, at a folder or file of its copy
  that it cannot make, and at a link of its copy too long for Windows, such as one whose path is
  too long where the source's path fits, because the temporary folder's path is longer than the
  skills directory's (#271). Before, such a folder or link ended with a traceback on Windows;
  elsewhere a folder gave the OS's error with the copy's full path, and a file `cannot be read`.
- `tests/copilot_golden.py` reads each SKILL.md of a case through the case's links, as the OS
  resolves them, one name at a time (#269). A skill without a name reached through a directory
  link is allowed under the link's name, which the CLI lists, so the capture no longer stops at
  it; a SKILL.md that is a file link through a directory link is read; and one through a
  missing folder and `..`, which the CLI cannot open, is not read. No committed case had any.
  A file or folder outside the case's tree is not read, as before.

## [0.10.1] - 2026-12-12

### Upgrading from 0.10.0

This patch release changes no fingerprint, so a baseline needs no update. A run that 0.10.0
passed can fail, with exit `2`:

- `lint` and `baseline write`, with a `.skillchecker.yaml` found in the lint root (not one
  named by `--config`), whose `host-dirs` entry, and each name in its folder, is now looked up
  name by name as a file of the root is read since 0.10.0 (#251): through at most 40 links,
  and refused at a name that cannot be told to stay inside the root, such as, on Windows, one
  that ends in a dot or space, or a reparse point other than a link or junction that stands
  for another name:
  - an entry that this lookup refuses, such as one whose path leaves the root and comes back
    in, by a link, or outside Windows by `..` (such as `../top/hosts` for a lint root named
    `top`): `host-dirs: <entry> is outside the lint root`, or `is not a directory` past 40
    links. 0.10.0 passed such an entry only when its folder held no folder: it stopped at the
    first profile's `profile.yaml`;
  - a name in its folder that is a link to a file or to nothing that this lookup refuses, such
    as one whose target leaves the root: it is now taken as a profile folder, so its
    `profile.yaml` gives `symlink to a file outside the lint root`, as a link to a folder
    outside did; 0.10.0 skipped it. On macOS, which follows 32 links, a name through 33 to 40
    links to a folder is now a profile folder too, so its `profile.yaml` must load;
  - a name in its folder whose lookup fails for a reason that `Path.is_dir` of Python 3.10 to
    3.13 raises, such as `Permission denied`: `host-dirs: <entry>: <reason>`. 0.10.0 stopped
    there too with those versions; with Python 3.14, whose `Path.is_dir` raises none, it
    skipped the name.
- `skillchecker eval trigger --host copilot` (#172), when a folder on the Copilot CLI text
  cache's path:
  - is replaced by a symbolic link after the path is checked and before that folder is opened,
    as the cache is read or written: `--copilot: the cache path has a symbolic link on it,
    <folder>: <cache file>`; 0.10.0 read or wrote through the link. A link already there when
    the path is checked was refused before too;
  - is the trusted root or `--out` under another name, such as through a bind mount, which the
    check of real paths missed: `--copilot: the cache path is inside <folder>; set
    XDG_CACHE_HOME to a directory outside it: <cache file>`.

### Changed

- `tests/copilot_golden.py`, which records the Copilot CLI captures, now stops before it writes
  a case's file unless each project or personal entry it keeps is one a SKILL.md of the case
  gives at that location, with its description exactly as the renderer reads and escapes it
  (or, for a SKILL.md the renderer refuses, as the case states it), each built-in entry and
  each name on the names line is a known built-in or listed skill's, and the request's field
  names, the tool names and the role of the message that holds the section are identifiers
  (#169). Before, only `render` cases were compared with the renderer, by `--check-render`,
  after the file was written. The message shows the text it refuses by digest only. A CLI
  version that writes its own text into an entry or the names line now stops the capture; one
  that writes an identifier into the request's names does not.

### Fixed

- `skillchecker eval trigger --host copilot` now opens the Copilot CLI text cache's folders one
  at a time from the top, each without following a link (with `O_PATH` on Linux, so a folder
  needs no right to list it), and reads, writes, renames and cleans up the cache file in the
  folder so opened (#172). Before, the path was checked by name and then looked up again by
  name, so a folder on it swapped for a link after the check could make the read follow the
  link, or the write land elsewhere. Each folder so opened that is the trusted root or `--out`
  is refused, as before, now by its device and inode, so also under another name. A file in
  place of the cache's own folder now gives `cannot write the cache (Not a directory)`, not
  `(File exists)`. Where the OS cannot open a folder relative to another without following a
  link, Windows included, the cache is neither read nor written; Windows wrote it but never
  read it.
- A `host-dirs` entry of a config in the lint root, and each name in it, is now resolved one
  name at a time from the lint root, as a file is read since 0.10.0, and the entry's real path
  is listed, so no name outside the root is looked up (#251). Before, `os.path.realpath`
  resolved the entry, and listing it followed each link in it to tell a folder, so a link to a
  network path made a network lookup on Windows. As each name is looked up alone, an entry
  whose whole path is too long for the OS but whose names resolve, such as one with many
  `d/..`, is now read, and an entry that names a missing folder before it leaves the root is
  `not a directory`. A config named by `--config` is looked up as before.
- On Windows, `skillchecker security --judge` and `skillchecker eval trigger --host hermes` now
  exit 2 with `cannot list (<call>: path too long for Windows): <folder>` for a folder below
  `PATH` or an arm root whose path, as the walk builds it, is over 32,767 characters, and
  `eval trigger --host hermes` with `cannot copy (...): <file>` for such a file it copies,
  instead of ending with a traceback (#259). The reason comes first: the message is cut to
  300 characters. Seen through a share: through `\\server\<share>`, a tree that the server
  keeps under a shorter folder has longer paths. The `eval trigger --host copilot` walk
  already exits 2 there.

## [0.10.0] - 2026-12-12

### Upgrading from 0.9.2

This minor release changes some fingerprints, once. Before you upgrade a project:

1. **What stops working.** A baseline entry with a fingerprint of 0.8.0 or before (16 hex
   digits without `-N`) makes `lint` exit `2`, with an error that names the entry's place in
   the baseline and skillchecker 0.9.2, never its value; and `skillchecker baseline migrate` is
   gone, so a script that runs it exits `2` (#132). A baseline that 0.9.2 reported no
   `repo.baseline-old-fingerprint` for needs nothing. Otherwise, before you upgrade, once every
   consumer of the baseline runs 0.9.x, run `skillchecker baseline migrate` of 0.9.2 with the
   roots, config and hosts CI uses. Keep the entries it reports `rewritten as`; for each `not
   rewritten`, do what its line says (delete the entry, review the findings it would also hide,
   or write the shown value by hand), and run it again until it exits `0`; then commit the
   baseline. Or replace the whole baseline with `baseline write` of this release, as in step 4.
2. **Findings that get a new fingerprint, once.** A baseline entry with a reason that hid one
   matches nothing: it is reported as `repo.baseline-unused` (info), and the finding is shown
   again at its own severity, so a run that 0.9.2 passed can fail. These are:
   - every `field-max-length` finding (#235), of the shipped rules `spec.name-max-length`,
     `host.claude-code.agent-name-max-length`, `host.claude-code.plugin-agent-name-max-length`,
     `host.hermes.description-max-length`, `host.hermes.description-over-60`,
     `host.vscode.name-max-length` and `host.vscode.description-max-length`, and of a
     repository rule of that type;
   - every `repo.frontmatter-unchecked` finding (#260);
   - a `repo.not-checked` finding whose reason changes because this release no longer reads the
     file (#239): a link that does not resolve and whose target leaves the lint root is now
     `symlink to a file outside the lint root`, not `broken symlink`, and so is a file that
     0.9.2 did not check for another reason, such as `over 1 MiB`, reached through a link that
     this release no longer follows;
   - in rare cases, a numbered finding whose `-N` moves: findings that were one are now two or
     the other way round (#132), or a finding of `repo.frontmatter-unchecked` or of a rule id
     that also names a `field-max-length` check now shares its 16 hex digits with another
     finding of its rule in the same file, or no longer does (#235, #260); the entries below
     name the cases. Then an entry can hide another finding of that rule in that file instead
     of being reported unused, so review the numbered entries of those rules, not only the
     unused ones.

   No other finding's fingerprint changes. As in any release, a finding that step 3 adds or
   removes can move the `-N` of a later finding of its rule in that file that shows alike.
3. **New failure modes.** A run that 0.9.2 passed can also fail:
   - `lint` and `baseline write` no longer read some files that 0.9.2 read through a link, or
     through `..` names that go above the root and come back in (#239): a linted file gets
     `repo.not-checked`; a `.skillchecker.yaml` found in the root, and a baseline or host
     profile file that it names, is a config error (exit `2`), though not when the config is
     named by `--config`; a `field-true` rule's companion file counts as missing; and a plugin
     manifest counts as missing, so the skills it would place in a root are not in one. A
     `links-exist` rule can also report a link that 0.9.2 passed. The #239 entry names the
     links.
   - `skillchecker security` and `skillchecker eval trigger` exit `2` with a `--log` that the
     OS cannot open, also in a run that sends no call, such as a `--resume` of a run whose calls
     are all stored, though not in a `--dry-run`; a usable `--log` is created if missing, and
     nothing is written to it (#252).
   - On Windows, they exit `2` with an `--out` whose stored calls' temporary files would be over
     32,767 characters, also in a run that would store no call, such as a `--dry-run` or an
     `eval trigger` run with no visible change (#253). They also exit `2` for a `PATH`,
     `--baseline`, `--candidate`, `--trusted-root`, `--out`, `--log` or `--copilot` spelled in
     over 32,767 characters where 0.9.2 passed (#245): in a `--dry-run`, which does not write
     `--out` or `--log`, with Python 3.11.5 and later 3.11 releases or 3.12 and later, whose
     `os.path.realpath` does not raise for such a path; and for a path whose `..` names fold it
     to a shorter one.
   - With Python versions whose `os.path.realpath` stops resolving links after a loop, such as
     3.10, they exit `2` for a `security` `PATH` or an `eval trigger --host hermes` arm that
     goes through a symlink loop, back out by `..`, and then through a link that the check
     refuses (#248).
4. **Update a baseline.** After reviewing the findings of steps 2 and 3, either:
   - run `skillchecker lint --format json` (or `--format sarif`) with the roots, `--config` and
     `--hosts` CI uses, and replace the `fingerprint` of each entry that step 2 left unused with
     the `fingerprint` the report prints for its finding (in SARIF, the `skillchecker/v2` value
     of `partialFingerprints`); an entry that `baseline write` wrote names the finding's rule id
     and path in its `id` and `path` notes; or
   - accept every current finding again: run `skillchecker baseline write` with each root whose
     config names that baseline, the `--config` and `--hosts` CI uses, a `--reason` and
     `--force`, such as:

     ```bash
     skillchecker baseline write . --hosts spec,claude-code --reason "accepted on upgrading to 0.10.0" --force
     ```

     `--force` replaces the whole file, so every entry gets that reason and the reasons it held
     are lost.

### Removed

- 0.8.0 fingerprints (#132). A finding no longer has a 0.8.0 value in memory, so no baseline
  entry matches by one, and `repo.baseline-old-fingerprint` and the `skillchecker baseline
  migrate` command are gone. With them go the 0.8.0 roots of the shipped `in-root` rules (#232)
  and the replay of how 0.8.0 read links (#218). A baseline entry must hold
  `<16 hex digits>-<N>`. `repo.baseline-old-fingerprint` is no longer a built-in rule id, so a
  repository rule may use it. Two findings equal in every field, the detail before masking
  included, are now one, as the fingerprint design says; 0.9.2 compared their 0.8.0 values
  instead, which differ in two rare cases. Two details that a finding masks alike, such as two
  keys or two values, on one line, whose texts differ only in lone surrogates that encode to
  the same bytes with `surrogateescape`, such as the YAML escapes `"\u00e9\udcc3\udca9"` and
  `"\udcc3\udca9\u00e9"`, were one finding and are now two, `-1` and `-2`, numbered as other
  findings that show alike are (#133); a later finding of that rule on that file that shows
  alike moves up one number. And when one rule id names a `links-exist` check and
  another check that report one finding, with the same message, on one line, that finding was
  given twice when the line had a reference link and no inline link to its target, and is now
  given once.

### Changed

- A `field-max-length` finding's fingerprint hashes the measured length, such as `61
  characters`, and no longer the rule's limit, which its message still shows (`61 characters,
  limit 60`), so a release that changes a host's limit no longer moves it (#235). Other
  findings keep their 16 hex digits. One whose rule id also names a `field-max-length` check
  and whose detail is exactly such a length, such as a `field-true` rule on a key named `3
  characters`, can now share them and get another `-N`; one whose detail is such a length and
  limit, such as a key named `3 characters, limit 2`, no longer shares them with the length
  finding, so its `-N` can drop.
- A `repo.frontmatter-unchecked` finding's fingerprint hashes the fixed text `frontmatter not
  checked`, and no longer its detail, the parse error and the hosts that lost their checks,
  which its message still shows (#260). The host list follows the order of `--hosts`
  (`--hosts codex,vscode` and `--hosts vscode,codex` gave one finding two fingerprints) and the
  profiles' roots, so a run with the hosts in another order, or a release that changes which
  hosts load a file, no longer changes its 16 hex digits, nor does a change from one parse
  error to another in the file. Two such findings in one file, from parsers that fail
  differently (VS Code's instructions kind and a repository rule on it, say), now share the 16
  hex digits and are told apart by `-N`: by line, then by the error as shown, then by parser. A
  host that newly loads the file can add such a second finding, which can take the first's
  number, so review numbered entries of this rule when the hosts or their roots change.

### Fixed

- A file is now read by resolving its path one name at a time from the lint root's real path,
  so no name outside the root is looked up (#239). Before, the path was resolved in full and
  only then refused when it was outside the root: a `field-true` rule's `unless.file` with `..`
  names looked up names above the root, and a link in the checkout to a network path made a
  network lookup on Windows, for a linted file, a companion file, a plugin manifest, or a
  config, baseline or host profile file in the checkout. So a link that does not resolve and
  whose target leaves the lint root, such as one to `../../../../missing.md`, is now
  `repo.not-checked` with `symlink to a file outside the lint root`, not `broken symlink`:
  whether such a target exists cannot be told without looking it up outside the root. And
  these are no longer read: a link whose relative target goes above the root by `..`, even
  when it comes back in; a link whose absolute target names the root by another path, such as
  through a link above the root or, on Windows, in another case (`links-exist` now reports a
  Markdown link through such a link as `repo.link-outside-root`); a path through more than 40
  links (`broken symlink` or `file not found`); on Windows, a link target with a name that ends
  in a dot or a space, and a reparse point that stands for another name but is neither a
  symlink nor a junction, such as a WSL symlink; and, with Python 3.10 to 3.12 outside Windows,
  a link target such as `f/`, `f/.` or `f/../g` where `f` is a file, which the OS does not open
  there (`broken symlink`). On Windows, a `links-exist` rule now follows a link in the root as
  Windows does: it folds `.` and `..` in the link's target by name, and a relative target that
  holds a `/`, which Windows does not follow, makes a Markdown link through it a broken link.
  Outside Windows, it no longer drops a `\\?\` prefix from a link's target: there a target
  such as `\\?\C:x` names a file of that name, not `C:x`.
- `skillchecker security` and `skillchecker eval trigger` now exit 2 with `<option>: cannot
  resolve (<reason>): <path>` for a `PATH`, `--baseline`, `--candidate`, `--trusted-root`,
  `--out`, `--log` or `--copilot` that Python cannot pass to the OS, instead of ending with a
  traceback (#245). On Windows, for a path over 32,767 characters, Python 3.10 raised
  `ValueError: _getfinalpathname: path too long for Windows` from `os.path.realpath`, and
  Python 3.13 raised `ValueError` from the first call that used the path (listing `PATH` or an
  arm, the run directory's lock or the log); both raised it when opening `--copilot`. Nothing
  is read or sent before the check.
- With two or more roots, a root that is not a directory is now named as such (`<root>: not a
  directory`, exit 2) in `lint` and `baseline write`, not reported as overlapping another root
  (#246). The roots were compared before each was checked, so a file inside another root, or a
  path the OS cannot open whose `..` names `os.path.realpath` folds to another root, was
  reported as `<a> and <b> overlap`. The exit code was 2 either way.
- The link check of `skillchecker security` (`PATH`) and `skillchecker eval trigger`
  (`--baseline`, `--candidate`) now takes time linear in the number of names in the path, not
  quadratic (#248). It found the real path of each leading part of the path on its own: on
  Linux with Python 3.10, a path 4,000 names deep below the trusted root took 39 s to check,
  and now takes 2 ms. Where the real path of a part does not follow from the one before, the
  check still finds the real path of each leading part on its own: for a trusted root that
  does not exist, and on Windows for a drive-relative path (`D:x`) and from a name that ends
  in a space or a dot or a folder whose real path keeps the `\\?\` prefix. It reports the same
  link as before, but for a path that goes through a symlink loop and back out by `..`: with
  Python versions whose `os.path.realpath` stops resolving links after a loop, such as 3.10, a
  link after it was not found.
- `skillchecker security` and `skillchecker eval trigger` now open `--log` for appending,
  creating it if missing, once they hold the run directory and before they write anything
  there, and exit 2 with `--log: cannot open (<reason>): <path>` when the OS cannot open it,
  such as one in a folder that does not exist, a folder, or a name too long for the OS (#252).
  It was first opened for the first call, after the run directory was written, and the error
  named the model, not `--log`, and said to continue with `--resume`, which could not help.
  `--out` is left as an empty folder. A FIFO or a device, such as `/dev/stdout`, is still first
  opened by the first call, and a dry run does not open `--log`.
- On Windows, `skillchecker security` and `skillchecker eval trigger` now exit 2 with
  `--out: cannot resolve (<reason>): <path>` before anything is read when `--out` fits but a
  stored call's temporary file below it, `calls\<64 hex digits>.json.tmp`, would be over 32,767
  characters (#253). The run sent its calls and then ended with a traceback (`ValueError:
  unlink: path too long for Windows`) when it stored the first, with Python 3.10 and 3.13.
  Not changed: a file below `PATH` or an arm root with a path that long, which a test on
  Windows could not create, through 8.3 names either (#259).

## [0.9.2] - 2026-12-11

### Upgrading from 0.9.1

No fix changes a finding's fingerprint. Two can fail a run that 0.9.1 passed: a config or
host profile that 0.9.1 loaded is now a config error (exit 2) when it has

- a `field-true` rule's `unless.file` that starts with `/` or holds a `\` or a `:`, also where
  the value worked: write `agents/openai.yaml`, not `agents\openai.yaml`, and rename a
  companion file whose name holds a `:` or a `\` (#226);
- a rule `source` with a control character (U+0000 to U+001F) other than tab, LF or CR before
  the URL or path it cites, in it, or just after it (#227).

### Fixed

- `skillchecker baseline write`, when a later write or the lint after the writes fails, tries
  to put back every baseline it wrote, as `baseline migrate` does (#222). It stopped at the
  first one it could not write back, so the others were left written, and the error named only
  that one. A baseline that changed since `baseline write` wrote it is now kept, not overwritten
  or deleted, and is named in the error with those that cannot be put back. An interrupt, such
  as Ctrl+C, after a write and before lint after it passes now puts the baselines back too, in
  `baseline write`, and in both commands each one that cannot be put back is named on stderr.
- A `baseline` or `host-dirs` path too long for the OS is now a config error (exit 2), not a
  traceback, and a sibling file name in a rule (`file`, `unless-sibling`, or the `names` of
  `chain-max-bytes` or a budget) too long for the OS is reported as `repo.not-checked` (#225).
  On Linux and macOS with Python 3.13 or older, `Path.is_dir` raised `OSError` (`File name too
  long`) for the baseline's folder in `baseline write` and for a `host-dirs` entry in `lint`,
  `baseline migrate` and `baseline write`. On Windows, Python raises a `ValueError` (such as
  `lstat: path too long for Windows`) for a path over 32,767 characters: a single name that long
  in a `baseline` (with the config in the checkout) or a sibling name crashed those three
  commands, and with Python 3.10, or 3.11 before 3.11.5, so did any `baseline` path that long,
  and a `field-true` rule's `unless.file` that long, which now counts as a missing file.
- A `field-true` rule's `unless.file` that starts with `/` or holds a `\` or a `:` is now a
  config error that names the key (exit 2), as a local rule `source` is (#226). Such a value is
  rooted (`/x.yaml`, `//server/share/x.yaml`), names a drive (`D:x.yaml`) or a stream, or
  separates names with `\`, which only Windows does; on Windows a network path could be looked
  up.
- A rule source with a control character (U+0000 to U+001F) other than tab, LF or CR before
  the URL or path it cites, in it, or just after it, is now a config error (exit 2):
  `rule <id>: source does not start with an http(s) URL or a relative path` (#227). Python
  3.10.12 and later 3.10 releases, 3.11.4 and later 3.11 releases, and 3.12 and later drop such
  a character at the start of a URL, and every Python takes U+000B, U+000C and U+001C to U+001F
  for spaces, so a source such as `"\x1fdoc"` was checked as `doc` and loaded when `doc` was a
  file; with the Pythons that drop it so did `"\0doc"`, and `"\x01https://..."` loaded as that
  URL.
- A lint root argument too long for the OS now exits 2 with `not a directory`, not a
  traceback, in `lint`, `baseline migrate` and `baseline write` (#242). On Linux and macOS with
  Python 3.13 or older, `Path.is_dir` raised `OSError` (`File name too long`); on Windows, a
  root over 32,767 characters raised a `ValueError` (such as `stat: path too long for Windows`)
  where the roots are compared; and comparing a root thousands of names deep built every folder
  above it first, which could run out of memory. A Claude Code plugin manifest that lists a
  `skills` or `agents` path over 32,767 characters no longer crashes those three commands on
  Windows with Python 3.10, or 3.11 before 3.11.5: such a path, which Python cannot resolve, is
  dropped as one that leaves the plugin.

## [0.9.1] - 2026-12-11

### Upgrading from 0.9.0

These fixes change a finding's fingerprint, new and 0.8.0, or can fail a run that 0.9.0
passed. A baseline entry for a finding whose fingerprint changes no longer hides it and becomes
`repo.baseline-unused`; `baseline migrate` lists a 0.8.0 one as matching no finding, and
`baseline write` without `--force` no longer replaces the baseline (exit 2).

- Every location finding (an `in-root` rule, such as `host.<host>.not-in-root`, of any host)
  gets a new fingerprint, once: it hashes a fixed text, not the roots or the skipped folder its
  message lists, so a later change to a host's roots moves none (#232). A 0.9.0 entry for one
  becomes `repo.baseline-unused`, and `baseline migrate` does not rewrite it: replace its value
  with the one the JSON or SARIF report prints, after review. `baseline migrate` leaves a 0.9.0
  entry alone and does not list it, so with no 0.8.0 entry left it prints nothing and exits 0;
  lint reports the entry as `repo.baseline-unused` next to the finding. A 0.8.0 entry keeps
  hiding its location finding, also for `host.codex.not-in-root` and `host.hermes.not-in-root`,
  whose roots changed (#202), and `baseline migrate` rewrites it.
- A `SKILL.md` directly in a Codex or Hermes project skill root, such as
  `.agents/skills/SKILL.md`, no longer gets `host.codex.not-in-root` or `host.hermes.not-in-root`
  (#202): that host's other checks now read it, and their findings, such as
  `host.codex.description-required` (error), can fail a run that passed. If its frontmatter does
  not parse, `repo.frontmatter-unchecked` now also names Codex, a new fingerprint, or
  `host.hermes.frontmatter-yaml` or `host.hermes.unclosed-frontmatter` reports the error in its
  place.
- With an `in-root` root glob that has no folder before its first wildcard, such as
  `**/SKILL.md`, and `skip-dirs` or `support-dirs`, linting a folder inside a Git checkout now
  reports a skill in a skipped folder above it, and a finding for a skipped folder inside it
  names that folder from the outermost match, such as `pkg/.hidden` (#212).
- A schema subschema named `propertyNames`, in a repository rule or a host profile, reports a
  value it rejects by field and keyword, such as `propertyNames (enum)`, not as the masked
  value, a new fingerprint (#140).
- A 0.8.0 entry for a link's finding, in a paragraph with a reference link or a link reference
  definition, now hides only the link it was written for: a finding that 0.9.0 hid with it is
  reported, and an entry whose link is gone matches nothing. The new fingerprints do not change
  (#215).
- `host.codex.agents-md-empty` no longer reports a blank `AGENTS.md` that Codex loads after a
  budget cut inside a character; one within 32 KiB alone gets
  `host.codex.agents-md-combined-max-bytes` (warning) instead, which no entry hides yet. A
  repository `chain-max-bytes` rule also reports such a file now, at its severity. For a blank
  `AGENTS.md` with a character past ASCII, these rules read the files above it, and one that is
  not checked, such as an `AGENTS.override.md` over 1 MiB, gets `repo.not-checked` (error)
  (#209).
- New config errors (exit 2): a null name under `properties` or `dependentSchemas` in a schema
  (#140); a NUL, or a character the file system encoding cannot encode, in a path or a file name
  in the config or a host profile (#199); a NUL or a `:` in a check option that takes a file
  name (#207); a checkout config's `baseline:` that is rooted, has a drive or a `:`, has a `..`
  above the lint root even to come back into it, or passes a link that leaves the root, or on
  Windows a name with a trailing dot or space (#206).
- `skillchecker baseline migrate` exits 2 and puts back the baselines it wrote when lint with
  them fails or reports other findings, or a later write fails (#214).

### Fixed

- A subschema that a repository schema rule names `propertyNames`, under `properties`,
  `patternProperties` or `dependentSchemas`, is no longer taken for the `propertyNames`
  keyword, so its errors are no longer reported as a key, and a mapping or list value no longer
  crashes the lint (#140). A value such a field rejects is reported as any field's is, such as
  `propertyNames (enum)`, not as the masked value; a 0.9.0 baseline entry for such a finding
  no longer matches it. No built-in host schema has such a name. A null name under
  `properties` or `dependentSchemas`, which jsonschema leaves out of an error's path, is now a
  config error (exit 2).
- A path in the config or a host profile that holds a NUL, or a character the file system
  encoding cannot encode (such as a lone surrogate, `"\ud800"`, on Linux), is now a config error
  that names its key (exit 2), checked when the file is read (#199). A `baseline`, a rule's
  `unless.file` or a profile kind's `schema` with either, or a rule's local `source` or file-name
  option with such a character, crashed the lint with a traceback; a `host-dirs` entry gave a
  config error that named neither the config file nor the entry.
- `host.codex.not-in-root` and `host.hermes.not-in-root` no longer report a `SKILL.md` directly
  in a project skill root, such as `.agents/skills/SKILL.md`: both scans walk the root itself,
  and Codex 0.166.0 and Hermes at the pinned commit list such a skill (#202).
- An empty frontmatter (`---` then `---`) in a file read with the `text` YAML parser, such as a
  VS Code instructions file, no longer crashes the lint with a traceback; as in VS Code, it has
  no fields (#204).
- A YAML error in the config, a host profile or a rule pack that names a line and column now
  names those of the file, where only CR, LF and CRLF end a line, as a frontmatter or baseline
  error does; after a U+2028, U+2029 or NEL it named a later line (#205).
- A checkout config's `baseline:` is now resolved name by name from the lint root, as a link
  target is, before the file is read or written (#206). The check compared path strings, which
  Windows reads differently: it drops a trailing space, so `missing/.. /.. /outside.yaml` names
  a file above the root though its text is inside it; later checks kept such a file from being
  read or written.
  A rooted value or one with a drive (`C:b.yaml`, which Windows reads from the current folder
  of drive `C:`), a name with a `:`, and a `..` above the root even to come back into it
  (`../repo/b.yaml`) are now a config error (exit 2) on every OS, and on Windows so is a name
  with a trailing dot or space. A config named with `--config` is read as named, as before.
- A check option that takes a file name (`unless-sibling`, `sibling-absent`'s `file`,
  `chain-max-bytes`' `names` and `markers`, and `in-root`'s `skip-dirs` and `support-dirs`)
  rejects a NUL and a `:` as a config error (exit 2)
  (#207). A NUL passed config validation and could then crash a lookup with a `ValueError`;
  on Windows a name such as `D:marker` named a file in the current folder of drive `D:`, not
  one next to the checked file. The built-in host profiles use no such name.
- A tree deeper than Python's recursion limit, such as about 1,000 nested folders, no longer
  crashes the lint with a `RecursionError`: the file walk no longer recurses per folder (#208).
- `host.codex.agents-md-empty` no longer reports a blank `AGENTS.md` that Codex loads because
  the budget left after the files above it cuts the file inside a character: Codex decodes the
  part it keeps as U+FFFD, which is not whitespace. Codex truncates such a file, so
  `host.codex.agents-md-combined-max-bytes` reports it now; one over the budget alone keeps
  only its `host.codex.agents-md-max-bytes` finding. `text-present` takes an optional
  `budget`, the keys of `chain-max-bytes`, for this (#209).
- An `in-root` root glob with no folder before its first wildcard, such as `**/SKILL.md` in
  `host-roots`, that matches a path from several directories is judged from the outermost
  inside a Git checkout, so its `skip-dirs` and `support-dirs` also find a skipped folder above
  the lint root. With `codex: ["**/SKILL.md"]`, linting `.agents/skills/.drafts` now reports
  its `a/SKILL.md`, as linting the checkout does (#212). Without `skip-dirs` or `support-dirs`,
  this does not change which files match.
- `skillchecker baseline migrate` runs lint again after it writes, as `baseline write` does,
  and puts back every baseline it wrote (exit 2) when lint then reports other findings. A
  baseline that lint reads as a file without a finding, such as one named `AGENTS.md` just
  under Codex's 32 KiB limit, was rewritten, and the next lint reported a finding the migrate
  run never saw (#214). A baseline written before a later one failed is now put back too; one
  that changed since migrate wrote it, or that cannot be written back, is kept and named.
- A 0.8.0 baseline entry for a link's finding hides that link again when a reference link or a
  link reference definition is in its paragraph, not another link's finding (#215). 0.9.0
  numbered and hashed such links with the reference links, which 0.8.0 did not read, so
  `baseline migrate` could rewrite the entry to the reference link's value. If 0.9.0 migrated
  such an entry, replace every entry it wrote for it with the 0.8.0 entry from version control,
  and migrate it again with this release.
- A location finding (an `in-root` rule, such as `host.<host>.not-in-root`,
  `host.<host>.agent-not-in-root`, `host.vscode.instructions-not-in-root`, or one in a profile
  in `host-dirs` or in the config's `rules`) no longer hashes the roots or the skipped folder its
  message lists: its fingerprint hashes a fixed text, so a later change to a host's roots moves
  no fingerprint (#232). The message still lists the roots. The #202 fix above changed the Codex
  and Hermes roots and with them both values of such findings, so a 0.8.0 entry for one stopped
  matching, though 0.9.0 promises that 0.8.0 values keep matching in the 0.9 releases. The
  0.8.0 value now hashes the roots each shipped rule had in 0.8.0, so a 0.8.0 entry for a
  shipped host's location finding hides it again, and `skillchecker baseline migrate` rewrites
  it when its new value hides the same findings. A 0.9.0 entry for a location finding of any
  host no longer matches, once: lint reports the finding again and the entry as
  `repo.baseline-unused`. `baseline migrate` rewrites only 0.8.0 entries, so after review
  replace each such entry's fingerprint with the one the JSON or SARIF report now prints, which
  keeps its reason; with several lint roots, check that the value names no other finding there,
  as for any entry. `skillchecker baseline write PATH --force --reason TEXT`, with the roots,
  config and hosts CI uses, also works, but it rewrites the whole baseline: it accepts every
  current finding and gives every entry that one reason. The new value stays the same when a
  later release changes a host's roots.

## [0.9.0] - 2026-12-10

### Upgrading from 0.8.0

Every fingerprint changes once, to a shape that holds no file text the report does not show
(#132). A 0.8.0 fingerprint hashed the finding's line and its detail before masking, so a
short value on that line, such as a 6-digit PIN, could be found from a report or a baseline
by trying values.

- Every 0.8.0 baseline entry still hides the findings it hid in 0.8.0, in this release only:
  0.9.0 also matches each finding by its 0.8.0 fingerprint. The exceptions are the two findings
  below whose 0.8.0 fingerprint changes, a `repo.frontmatter-unchecked` (#198) and a
  `repo.link-outside-root` (#203). Each 0.8.0 entry gives a `repo.baseline-old-fingerprint`
  warning, which a default run does not fail on; `--fail-on warning` does. The findings about
  such an entry name it by its position, such as `entry 3`, not by its value.
- Run `skillchecker baseline migrate <roots>` once, with the config and hosts that CI uses,
  and commit the baseline. It rewrites only the entries whose new values hide exactly the same
  findings in its run, and lists the rest with what to do (delete, review, or write the printed
  values by hand). It exits `1` while any 0.8.0 entry remains, `0` when none does, and `2` on
  an error, leaving the file as it was; a second run changes nothing.
- The next minor release no longer matches 0.8.0 values, so migrate with this one. Older
  releases reject a baseline with new values (exit 2), so migrate a baseline that several
  projects share once all of them run this release.
- A fingerprint is now 16 hex digits and `-N`, such as `7a5bbaa4d6afe22f-1`. It hashes the
  rule id, the path, the host and the detail as the message shows it (a line or byte limit
  hashes no detail, since its count moves); `N` numbers the findings of a lint root that share
  those digits, by line. JSON shows the new value, and SARIF carries it as
  `partialFingerprints["skillchecker/v2"]`; no output shows a 0.8.0 value. On GitHub, code
  scanning tracks alerts by `primaryLocationLineHash`, so the new key reopens none.
- An entry binds to what the report shows: it still hides its finding when only hidden text
  changes, such as an unknown key renamed to another of the same length. Two identical copies
  of a line now get two fingerprints, `-1` and `-2`, so each needs its own entry; migrate
  copies the entry where it can, and lists it where it cannot.
- Git history keeps old baselines and old reports. Rotate any secret that a baselined or
  reported line ever held.

Findings whose message or count changes:

- `host.codex.not-in-root` and `host.hermes.not-in-root`: every message gains `, or in a hidden
  folder there` (Codex) or `, or in a folder it skips there` (Hermes) before the roots it
  lists; a 0.8.0 entry still hides them. A skill in a hidden folder below a Codex root, or in a
  folder Hermes skips, now gets the host's location finding, and that host's other findings
  for it go away. If the skill's frontmatter does not parse, `repo.frontmatter-unchecked` no
  longer names that host: its text and 0.8.0 fingerprint change, so a 0.8.0 entry no longer
  hides it, or it goes away when no other check needs the frontmatter. Where that host's own
  finding, such as `host.hermes.unclosed-frontmatter`, was the only report of the parse error,
  the skill now gets a `repo.frontmatter-unchecked` error when another selected host or a
  repository rule needs the frontmatter, which can fail a run that passed. An entry that then
  matches no finding in any root becomes `repo.baseline-unused` (#198).
- `host.codex.agents-md-combined-max-bytes` (warning) is new: an `AGENTS.md` that Codex cuts for
  the files it reads before it. No 0.8.0 entry hides it; `--fail-on warning` fails on it. An
  `AGENTS.override.md` over 1 MiB that the budget reads gets `repo.not-checked` (error), which
  fails a default run (#200).
- `links-exist` reports broken reference links. As CommonMark does, it no longer reads an
  inline link in a link reference definition's title, and a line of only non-breaking spaces
  no longer ends a paragraph, so a link after it can now be in a code span: such inline
  findings go away. A finding for a hidden target counts reference links in its `link N on its
  line`. A `repo.link-outside-root` after a reference link on its line gets a new 0.8.0
  fingerprint, which hashes that number: a 0.8.0 entry for it no longer hides it, and can hide
  the reference link's finding instead, which `baseline migrate` then keeps. Check such lines
  before migrating (#203).
- `repo.not-checked` is no longer reported for a link to a directory outside the root, in a
  lint root below a folder that the top-level `exclude` leaves out whole (#184).
- A YAML escape past U+10FFFF, or a `%YAML` version past Python's integer digit limit, no longer
  stops lint with a traceback: in frontmatter it is a finding at its line where a selected
  check reads the frontmatter, and in a config or a baseline a config error (exit 2). On
  Python 3.10, a Codex `agents/openai.yaml` with an escape such as `"\UFFFFFFFF"` reads as one
  without a policy, so its skill can get `host.codex.dmi-ignored` (#191).
- `repo.baseline-reason`, `repo.baseline-unused` and `repo.baseline-size` name a 0.8.0 entry by
  its position, such as `entry 3` (#132). For an entry with a new value, they add its position,
  such as `(entry 2)`, where another entry on its line has the same value (#185).
- A config that 0.8.0 loaded is a config error (exit 2) where a repository rule has the id
  `repo.baseline-old-fingerprint`, or a baseline `fingerprint` ends with a newline.
- `lint` ends `text`, `github` and `azure` output with one summary line, so a script that reads
  `text` output line by line gets one more line (#182). No finding changes.

### Added

- `skillchecker baseline write PATH... --reason TEXT [--hosts H] [--config FILE] [--force]`
  writes the baseline the config names, with one entry per fingerprint of the current findings
  of every root that reads it: its fingerprint, the reason, the size of a size-limit finding,
  and its rule id and path as notes. It does not
  replace a baseline that holds other text unless `--force` is given, leaves one that holds the
  same text as it is, writes nothing over 1 MiB, and puts every file back when `lint` with the
  same arguments still reports a finding afterwards (#195).
- `skillchecker baseline migrate PATH... [--hosts H] [--config FILE]` rewrites baseline entries
  with a 0.8.0 fingerprint to the new ones. It changes only the value's text, gives an entry
  that hid two copies of a line one entry per copy, lists aliases, anchors, tags, merge keys,
  flow style, unused entries and entries whose new value would hide more, and writes nothing
  unless the new baseline hides the same findings (#132).
- `lint` ends `text`, `github` and `azure` output with one summary line: the files of each kind
  it checked, the hosts and rule packs selected, the findings, and the findings a baseline
  accepted (README, "Command line"). A CI log now shows what a run checked, also when it
  passes; `0 files checked` points at a wrong path, `exclude` or host. It is a plain log line,
  not an annotation or a logging command. `json` output has the same counts in a `summary`
  object, and `sarif` in the run's `properties`. Findings, fingerprints, exit codes and SARIF
  results do not change; a script that reads `text` output line by line gets one more line
  (#182).
- `host.codex.agents-md-combined-max-bytes` (warning) reports an `AGENTS.md` that Codex
  truncates or skips because the `AGENTS.md` or `AGENTS.override.md` files it reads before it,
  one per folder from the project root (the nearest folder with `.git`), or from the lint root
  when that is below it, down, leave less than
  its size of the 32 KiB budget. A file over the budget alone keeps its
  `host.codex.agents-md-max-bytes` finding and fingerprint, and gets no second one. The new
  `chain-max-bytes` check type does the counting (#200).
- `in-root` checks take `skip-dirs`, folder names a host's scan skips below its root, and
  `support-dirs`, folders it skips directly inside a folder that holds a `SKILL.md`. With them,
  `host.codex.not-in-root` reports a skill in a hidden folder below `.agents/skills` or
  `.codex/skills`, and `host.hermes.not-in-root` a skill in a folder Hermes skips: one of its
  excluded folders, such as `node_modules` or `.archive`, or a `references/`, `templates/`,
  `scripts/` or `assets/` folder of another skill. As for any skill a host does not load, that
  host then reports only its location for it. The two rules' messages name these folders; the
  new text changes no fingerprint, new or 0.8.0, of a finding for a skill outside the roots. As
  before, the walk below a lint root does not enter `.git` folders, so a skill in one is not
  reported (#198).
- `links-exist` also checks reference links (`[text][label]`, `[label][]`, `[label]`, and the
  same for images) against their link reference definitions (`[label]: target`), as
  CommonMark 0.31.2 reads them: the first definition of a label wins, labels match without
  case and with runs of spaces as one, and a definition is not paragraph text; as for inline
  links, indented code is still read as text (README, "Limitations"). A finding for
  one is at the line of the `]` that closes its text. A reference link counts in the number
  that a finding for a hidden target shows (`link 2 on its line`), so an inline link after one
  on the same line gets a new number there, and a new fingerprint; an outside-root finding after
  one on the same line no longer matches a 0.8.0 baseline entry, which hashes that number. A
  broken reference link above a finding with the same detail also takes the fingerprint's `-N`
  number of that finding, which moves down by one (README, "Baseline") (#203).

### Changed

- The baseline's own findings (`repo.baseline-reason`, `repo.baseline-unused`,
  `repo.baseline-size`) name and hash the entry's value, or the position of an entry with a
  0.8.0 value, not the baseline line, and are
  numbered once per baseline. A long baseline line that holds many entries is no longer hashed
  once per entry (#132, #186).
- A baseline `fingerprint` that ends with a newline, such as `"0123456789abcdef\n"`, is a
  config error (exit 2); 0.8.0 accepted it and it matched nothing (#132).
- An error in the baseline file no longer quotes it: a YAML error shows its line and column,
  and a schema error the place and the rule it breaks, not the value (#132).

### Fixed

- `tests/test_rules.py` defined one linear-time `links-exist` test twice, so pytest saw only the
  second; each now has its own name and cases (#178).
- A lint root below a folder that the top-level `exclude` leaves out whole, such as `vendor/sub`
  for `vendor/**`, is no longer walked, as `vendor` itself is not: a link in it to a directory
  outside the root no longer gives `repo.not-checked` (#184).
- A YAML escape past U+10FFFF, such as `"\U00110000"`, is a YAML error at its line, not a
  traceback: in frontmatter it gives a finding at that line, and in a config or a baseline it
  is a config error (exit 2) (#191). On Python 3.10, where `chr()` raises an `OverflowError`
  for an escape such as `"\UFFFFFFFF"`, the same holds, and a Codex `agents/openai.yaml` or a
  skill that `eval trigger --host hermes` reads with such an escape no longer crashes either.
  A `%YAML` version number past Python's integer digit limit is a YAML error the same way.
- Baseline entries with one value on one line, such as a YAML anchor and its alias in a flow
  sequence, gave `repo.baseline-reason`, `repo.baseline-unused` or `repo.baseline-size`
  reports that read the same; each now shows the entry's position, such as `(entry 2)`, which
  is not hashed (#185).
- `skillchecker baseline migrate` rewrites an entry with a comment after its `-`, copies the
  comment lines indented under an entry, and blank lines between them, along with it when it
  becomes one entry per copy, and lists an entry to copy whose last field is an alias on a line
  of its own (#192). It lists every 0.8.0 entry of a file with a NEL, U+2028 or U+2029 line
  break, as it does for a lone CR, and writes nothing when a copy would change a field other
  than a fingerprint.

## [0.8.0] - 2026-12-10

### Upgrading from 0.7.0

Fingerprint changes. Only the findings below can get a new fingerprint. A baseline entry for
the old fingerprint no longer hides such a finding: review the finding again and add an entry
for its new fingerprint. An old entry that then matches no finding is reported as
`repo.baseline-unused`; remove it.

- `repo.frontmatter-unchecked` names only the selected hosts that load the file. Where it also
  named a host that does not load the file, its text and fingerprint change, and where none of
  the hosts it named loads the file, the finding is gone (#117).
- `repo.baseline-reason` hashes the baseline's path from the directory of the config that
  names the baseline, not from the lint root (#146). Its fingerprint changes where those two
  paths differ, as with a `--config` in a subdirectory of the root. An entry written as a YAML
  alias (`- *e`) is now reported at the alias's line, not at its anchor's, so its fingerprint
  changes unless the two lines read the same (#138). A baseline cannot hide this finding, so the
  change shows only where fingerprints track findings, such as code scanning alerts from SARIF.
- A schema finding whose path goes through, or ends at, a key that is not a string and shares
  its text with another key of the same mapping, such as `1` next to `'1'`. The finding under
  `1` changes, and the one under `'1'` keeps its 0.7.0 fingerprint. On one line, as in a flow
  mapping, both findings had that fingerprint in 0.7.0, so an old entry for it now hides only
  the `'1'` finding. A `required` finding, and a finding whose path goes through a mapping with
  a null key, do not change (#144).

No other finding changes its fingerprint. Where 0.7.0 stopped with a traceback, 0.8.0 reports
findings with new fingerprints: for a frontmatter key or value that Python cannot encode or
print (#148), `repo.schema-unchecked`, an error (#123), and the result of a `multipleOf` check
on a number that jsonschema's float arithmetic could not check (#166).

Behaviour changes that can change a run's result:

- A host checks only the files it loads. A file that fails a host's `in-root` rule (its
  location warning, such as `host.hermes.not-in-root`) gets that warning and no other finding
  from that host, so findings such as `host.hermes.description-over-60` on a Copilot-only skill
  go away, and baseline entries for them are reported as `repo.baseline-unused`. A file whose
  parse error only such a host reported, such as with `host.claude-code.agent-frontmatter-closed`,
  now gets a `repo.frontmatter-unchecked` error when a selected host that loads the file, or a
  repository rule, needs its frontmatter. This can fail a run that passed (#117).
- `repo.baseline-unused` (info) reports each baseline entry with a reason that matches no
  finding (#122), and `repo.baseline-size` (info) each entry with a reason, without a `size`,
  whose finding is a line or byte limit (#124). Neither fails a default run; `--fail-on info`
  fails on both.
- `lint` prints each of two findings on one line that show the same message; 0.7.0 printed one
  of them. A run can show more findings, and fails where a finding it dropped was at or above
  `--fail-on` (#133).
- A top-level `exclude` key leaves paths out of every kind, the default kinds included. The
  walk does not enter a folder that one of its globs ending in `/**` leaves out whole (#118,
  #151).
- A config that 0.7.0 loaded can be a config error (exit 2): a repository rule whose id is the
  id of a built-in finding, such as `repo.not-checked` (#147, #149), a schema `multipleOf` of
  `.inf` or `.nan` (#166), and a `patternProperties` name that is not a string (#123).
- `eval trigger` and `security --judge` resume only a run directory that the same skillchecker
  version started, so finish a 0.7.0 run with 0.7.0 or start a new one. The `security --judge`
  report and manifest are format 2 (#113).

### Added

- A CI recipe for `eval trigger --host copilot`, `docs/examples/eval-trigger-copilot.yml`: the
  rules of the `--host hermes` recipe without Hermes. It fetches the Copilot CLI that the
  installed skillchecker pins, checked against the pinned integrity before it is unpacked, and
  uploads `trigger.json` alone, since a router's reply is kept as received in the run directory
  and can quote the CLI's texts. A test enforces each rule, the upload of `trigger.json` alone
  among them, and CI runs the recipe's commands against a local router and checks that job's
  log for the CLI's texts (#119, #179).
- `eval trigger --host copilot` compares the skill list that GitHub Copilot CLI 1.0.123 gives
  its model, for a session at the root of each arm's repository: the skills of `.github/skills`,
  `.agents/skills` and `.claude/skills`, then the CLI's built-in skills. `--copilot` names the
  pinned CLI executable. A run reads from it the texts the CLI writes into the list and its
  skill instructions (skillchecker ships none of them), or takes them from the private cache of
  an earlier read; they reach only the requests sent
  to the routers and the private cache, and every output, run file and error shows a
  placeholder or a digest instead, except a router's reply, which the run directory keeps as
  received. A skill the baseline lists that fails to load in the
  candidate is a regression before any call; a name listed in one arm and absent from the
  other, unless it fails to load there, exits `2`, and so do input the list cannot be rendered
  from exactly and an empty list; a name listed in one arm and hidden in the other is scored.
  The report names the CLI package, version and SHA-256, and each hidden, shadowed and
  not-loaded copy (#119).
- `eval trigger` reports a per-pair confusion table for each router and arm, in `trigger.json`
  (`confusion` in each router's result) and in the text report: for each expected skill, the
  answered calls, the hits, the calls that returned no skill but always-on ones, and, for each
  other name returned, the calls that returned it without the expected skill (substitute) and
  with it (co-load); for no-skill requests, the calls that returned each name. Always-on skills
  have no row; names the index does not list count in one bucket, `null` in JSON. The text
  report shows only the rows with a count other than calls and hits. The report
  stays format 1: no existing field changes, and the verdict does not use the table (#119).
- A top-level `exclude` config key leaves paths out of every kind, the default kinds included,
  so a repository no longer copies the whole `kinds` map to leave out files such as those
  under `.venv/`. Its globs are written and matched as a kind's `exclude`; a glob that is
  absolute, names a drive or has a `..` name is a config error, as in `host-roots`. The walk
  does not enter a folder that a glob ending in `/**` leaves out whole, nor a lint root that is
  one, so a link there to a directory outside the root is not reported as `repo.not-checked`
  (#118, #151).
- A baseline entry takes an optional `size`: for a line or byte limit finding (such as
  `spec.skill-md-max-lines`), the entry hides it only while the file has at most that many
  lines or bytes, so a baselined long `SKILL.md` that keeps growing is reported again. An entry
  for such a finding without a `size` still hides it, and is reported as `repo.baseline-size`
  (info) with the size to add. Existing fingerprints and entries stay valid (#124).
- A baseline entry with a reason that matches no finding in the run is reported as
  `repo.baseline-unused` (info) at its line in the baseline file, so stale entries show up. It
  does not fail a default run; `--fail-on info` makes it fail. With `--config` and several
  roots, an entry is unused only if no root has its finding. Existing fingerprints do not
  change (#122).

### Changed

- The findings about a baseline (`repo.baseline-reason`, and the new `repo.baseline-unused`
  and `repo.baseline-size`) hash the baseline's path from the directory of the config that
  names it, not from the lint root. With `--config` and several roots, a path from the last
  root made reordering roots at different depths change them; now they do not depend on the
  roots. The fingerprint of `repo.baseline-reason` changes where the baseline's path from the
  config's directory differs from its path from the lint root; for a root's own config it does
  not change (#146).
- On the `openai-chat` wire, a reply whose `choices` is an empty list, that names its model and
  whose `object`, if any, is `chat.completion`, is `no answer: refusal`, kept with the reply's
  model and usage, and the run goes on; it was a protocol error that stopped `eval trigger` and
  `security --judge`. A hosted provider was seen to answer some calls that way, with no field
  that says why. An empty list in any other reply, two or more choices, or a `choices` that is
  not a list stays a protocol error (#121).
- A stored call of a refusal by HTTP status (the `cyber_policy` 422) holds `"by": "status"`, so
  it is told apart from a refusal stated in a reply, and the `security --judge` report and
  manifest are format 2. The judge scorer (`bench/judge/score.py`) lets a stored refusal name no
  model only when it is by status; a run of report format 1, which did not mark it, keeps the
  old rule that any refusal may name none, and a report of another format is refused (#113).

- A file that fails a host's `in-root` rule (its location warning, such as
  `host.hermes.not-in-root`) gets that finding and no other from that host. A Copilot-only
  skill under `.github/skills`, linted for `spec, copilot, hermes`, used to get Hermes rules
  such as `host.hermes.description-over-60` as well. A folder declared under `host-roots`
  passes the rule, so the host's rules check it. Those findings leave reports, and baselines no
  longer need them. Other findings keep their fingerprints, except
  `repo.frontmatter-unchecked`, which now counts only the hosts whose `in-root` rules accept
  the file: where it named another host with others, its text and fingerprint change. And as
  a host that does not load the file no longer reports its parse error, a file whose only such
  report came from that host now gets a `repo.frontmatter-unchecked` error, which can fail a
  run that passed (#117).
- The message of `host.copilot.agent-unknown-key` reads `key not in the Copilot CLI agent
  fields; the CLI warns and does not use it`, in place of `...; ignored with a warning`, before
  the key it names. The `source` of that rule and of `host.copilot.not-in-root` is reworded.
  Neither text is hashed, so the new texts change no fingerprint (#150).

- `security --judge` stays a preview: the one test run of its acceptance configuration
  (`gpt-6.2-astra` through the GitHub Copilot API) on MaliciousSkillBench's held-out
  source-disjoint test split does not meet the bar. Recall is 692/839 = 82.5%, above 66.7%; the
  charged false-positive rate is 108/545 = 19.8%, above 15.4%. `docs/security-judge.md` records
  the result, per source, and what it means for users: the judge stays advisory, and no rubric
  iteration is planned. It also fills the cross-model references on validation for Claude Opus
  5.5 and Gemini 4, with their caveats (#125).
- CI runs the judge measurement tests that read Parquet, which skip without `pyarrow`, in a
  `bench-judge` job that installs `pyarrow` pinned by hash; there no test skips for want of it,
  so the job cannot pass without it (#114).

### Fixed

- A schema `multipleOf` stopped lint with a traceback where jsonschema's float arithmetic
  raises: under a float `multipleOf` such as `1.5` or `1.0`, a frontmatter integer past the
  float range, such as a long `0x...`, or `.inf` or `.nan`; under an integer `multipleOf` past
  the float range, any float. Such a number is now checked exactly (`0x` and 300 `f`s, a
  multiple of 3, is a multiple of `1.5`), and `.inf` and `.nan` are reported as a multiple of
  no number, as jsonschema already did under an integer `multipleOf`. Values jsonschema checked
  keep its result, so no finding or fingerprint changes. A `multipleOf` of `.inf` or
  `.nan` in a schema is a config error (exit 2): with `.nan` lint raised on every number, with
  `.inf` on the values above (#166).
- A frontmatter key or value that PyYAML builds but Python cannot encode or print stopped lint
  with a traceback: a lone surrogate escape such as `"\uD800"` cannot be encoded as UTF-8 for
  a fingerprint, and an integer with more decimal digits than Python prints (4,300 by
  default), such as a long `0x...`, cannot be printed. Such a key is now reported, masked, like any other (for example as an unknown
  key), and such an integer prints as written. Fingerprints that could be computed before do
  not change. `eval trigger --host hermes` refuses such an integer as a skill's name or
  description, since Hermes's own `str()` raises on it; the port raised a `ValueError` there
  (#148).
- A baseline entry written as a YAML alias (`- *e`) is reported at the alias's line, not at
  its anchor's. As for any finding, the fingerprint hashes the text of that line, so the
  `repo.baseline-reason` fingerprint of such an entry changes (#138).
- With `--config` and several roots, one spelled relative and another absolute, a finding about
  the shared baseline was printed once for each spelling; it is printed once (#145).
- A repository rule whose id is the id of a finding skillchecker reports itself, such as
  `repo.not-checked` or `repo.baseline-unused`, is a config error (exit 2) that names the rule
  and lists the reserved ids. Such a rule used to load, and its findings and the built-in ones
  shared one SARIF rule descriptor, so one of them showed the other's description, source and
  level (#147, #149).
- Two findings under the keys `1` and `'1'` of one mapping no longer share a fingerprint, so a
  baseline entry for one does not hide the other; on one line, the run used to report only one
  of them. Fingerprint impact: only a schema finding whose path goes through, or ends at, a key
  that is not a string and shares its text with another key of the same mapping changes its
  fingerprint; a `required` finding, and a finding whose path goes through a mapping with a
  null key (which the validator leaves out of paths), do not. Findings under string keys, list
  items and non-string keys without such a sibling keep theirs (#144).
- A `links-exist` finding quoted a missing link's whole target, its query and fragment
  included, and a `repo.link-outside-root` finding the user part and the path of an address on
  another machine, such as `//user:password@host/hook/secret`. Either can hold a credential. A
  link finding now quotes the target up to its query or fragment only when that is a plain path;
  any other link, such as one that starts with `//` (also encoded, `%2F%2F`) or holds `@`, `&`
  or a `:` past a drive, shows as `link N on its line (target not shown)`. Fingerprints do not
  change (#133).
- A finding of a field that a host schema checks under `then` or `else`, such as `handoffs` of a
  VS Code agent whose `target` is `github-copilot`, showed the field masked, as
  `'***' (8 characters)`; it shows the field's name again (#133).
- `lint` printed one finding for two on one line that showed the same message, such as two
  masked keys that share a length and a prefix or, now, two links to one path with different
  queries. Each is printed now. A finding that two roots report from a shared config's
  baseline, and a finding equal in every field, such as one a host selected twice gives, are
  still printed once (#133).
- The README's Advanced Security steps publish the SARIF only after the report step finishes:
  a run that stopped early (for example on a config error) left an empty SARIF that the publish
  step then failed on, hiding the first error.

- The judge measurement's test-split gate (`bench/judge/msb.py`, not part of the package)
  refuses a tracked file whose executable bit differs from the commit, or a tracked link
  replaced by a file of its text, though the repository's `core.fileMode=false` or
  `core.symlinks=false` hid the change from `git status`. On Windows, whose file systems record
  no executable bit, Git's configured handling is unchanged (#120).
- The judge measurement's `measure.py` (`bench/judge`, not part of the package) requires
  `--data`, and before any call derives the split its manifest names from the pinned files, as
  `score.py` does: a manifest that does not hold exactly those skills is refused, so a test
  manifest edited to name validation is not judged (#112).
- A rule's findings on one long line hash the line once while lint checks that file, not once
  per finding. A flow sequence of 8,000 bad items on a 0.8 MB line took 6.8 s before this
  change. Only a line of 1,024 characters or more keeps its hash: a file with a finding on each
  of 30,000 short lines peaked at 21.1 MB of traced memory while each line kept one, and at
  15.4 MB now. Fingerprints do not change (#94, #155).
- A schema check whose `patternProperties` meets a frontmatter key that YAML reads as another
  type than a string, such as `1: x`, no longer crashes lint. The new `repo.schema-unchecked`
  error reports it once for the file, in place of that check's other findings. A
  `patternProperties` name that is not a string, such as an unquoted `1:` in a YAML schema, is a
  config error; lint crashed when it matched that name against a key (#123).
- A `schema` rule builds its validator once, when the rule is made from its config, host
  profile or rule pack. Each lint run built it again, once for each kind the rule checks. A
  `Rule` made in Python builds it too, with the `format` checks (#90, #157).

## [0.7.0] - 2026-12-08

### Added

- A `host-roots` config key maps a host to more roots for its `in-root` rules, written as an
  `in-root` check's `roots`. A repository that keeps skills in a folder no host loads, and
  copies it at setup time to where a host loads them for the user (such as `.copilot/skills`
  copied to `~/.copilot/skills` for Copilot CLI), declares the folder there; that host's
  location warnings then accept those skills. Other hosts, and files that match no root, are
  reported as before, with the same fingerprints. An unknown host, or a glob that is absolute,
  names a drive or has a `..` name, is a config error (#101).
- `skillchecker --version` prints the installed version and exits `0`, so a CI log or a bug
  report can name it without `pip show`.
- A kind in the config's `kinds` map can exclude paths: `{globs: [...], exclude: [...]}` in
  place of its list of globs. A file has the kind when its path matches one of `globs` and
  none of `exclude`. A list of globs keeps its meaning.
- `skillchecker security --judge` (preview): one model judges whether each `SKILL.md` under one
  directory is malicious or benign, with the trust rules, run directory and resume of `eval
  trigger`. Nothing below the directory, or on its path from the trusted root, may be a link. It judges `SKILL.md` only, up to 64 KiB, sends it between tags that hold a nonce
  drawn for each call, and reads only an exact `{"verdict": ...}` reply; anything else is
  `unknown`. An endpoint whose host is not loopback needs `--allow-remote`. It exits `0`
  whatever the verdicts are; `lint`, the Action and the Azure template never run it. The judge
  is not measured yet. Design: `docs/security-judge.md`.
- An `instructions` file kind, `**/*.instructions.md` outside `.claude/rules`, and `vscode`
  host rules for it from the VS Code custom instructions reference: a warning outside
  `.github/instructions` and its subfolders, a warning when `name`, `description` or `applyTo`
  is not a scalar, and info for a key other than those and `excludeAgent` (#43). A
  `*.instructions.md` under `.github/instructions` is no longer a `skill-file`.
- A profile kind can name its own `yaml` parser. The new `text` parser keeps every scalar's
  text, as VS Code's parser does; the `vscode` host reads instructions files with it.
- The `vscode` host loads a skill that a VS Code extension lists in `contributes.chatSkills` of
  a `package.json` in the lint root or a directory below it, so such a skill gets no location
  warning. As in VS Code, the path is joined to the extension's folder and must stay inside it,
  the manifest needs a string `engines.vscode`, and an entry whose `when` is `false` does not
  count. The `in-root` check takes this as an optional `extension-contributes: chatSkills`
  (#44).
- The `claude-code` host accepts the plugin skills that Claude Code loads from the plugin
  manifest: a `SKILL.md` at the plugin root when the plugin has no `skills/` folder and no
  `skills` key, and skills in the folders the `skills` key lists. They got a location warning.
  The `in-root` check takes `plugin-skills: true` for this, and reads the manifest once per
  run (#14).
- Claude Code rules for plugin subagents, from the plugin components docs: a new file kind,
  `plugin-agent`, for the files a plugin loads as subagents that no other kind claims (every
  `*.md` under its `agents/` folder, or the files its manifest's `agents` key lists instead), and
  warnings for the fields a plugin subagent ignores (`permissionMode`, `hooks`, `mcpServers`,
  `initialPrompt`), unknown fields (also in `experimental`), field values outside the
  reference, a `name` over 256 characters (ignored) or with `:`, and frontmatter that is not
  closed or does not parse (the subagent loads under its file name; the parser's message is
  left out, since it can quote a value). A kind's list takes `{claude-plugin: agents}` for
  these files, and `frontmatter-parses` takes `redact: true` (#33).
- `--endpoint` takes `header=NAME:VALUE`, any number of times, for a provider that requires a
  header beyond `Authorization`: the GitHub Copilot API takes a fine-grained personal access
  token only with `Copilot-Integration-Id` (observed, not documented). `NAME` is an HTTP token
  and cannot be one the transport or a wire sends, one that controls framing, encoding or the
  connection, or `Proxy-Authorization`; `VALUE` is visible ASCII with no space. The manifest
  records the name, not the value, so start a new run after changing a value. There is still no
  Copilot preset (#107).

### Changed

- `links-exist` checks only links inside the lint root. It resolves a target one name at a
  time from the root, reading a link in the root rather than following it. A target that
  leaves the root, by `..` or through such a link, or that is rooted (`/x`, `\x`, `c:x`,
  `\\server\share\x`), is not looked up; each such link gets an info finding,
  `repo.link-outside-root`, which shows the target's path without its query or fragment and
  does not change the exit code unless `--fail-on info`. A rooted target was skipped without a
  finding before, and one that left the root by `..` was looked up and could be reported as a
  broken link.
- `lint` parses each file's frontmatter once per YAML parser, not once per selected host that
  reads it, and builds the validator of each `schema` check once per run, not once per file.
  The findings do not change.
- The `vscode` host checks the two agent formats VS Code reads separately. In `.claude/agents`,
  the Claude agent format requires a non-blank `name` and `description` (a warning), types
  `model`, `permissionMode` and `memory` as strings, and accepts only its own fields; elsewhere, the VS Code format types `skills` as an array of strings and no longer
  accepts the Claude format's `disallowedTools`, `permissionMode`, `mcpServers` and `memory`
  (info). A host profile entry can now name the file `kind` it checks and the `paths` it checks
  it at, so one kind can have an entry per format.
- The `vscode` host also reports `deferred-tool-loading`, `strict-tools-list` and
  `include-custom-instructions` in an agent with `target: vscode`: the Local schema does not
  accept them. The reference names these as Copilot schema fields, and the VS Code source has
  the complete field list of each target.
- A rule's `source` must start with what it cites: an `http://` or `https://` URL with a host,
  or the relative path, written as a relative URL, of a regular file, from the directory of the
  config, host profile or rule pack that holds the rule. When the config or profile is in the
  lint root, a `--config` one included, the file must be inside the root and not reached
  through a link, which is decided before the file is looked up. A `#` anchor and any text may
  follow. A source such as `TODO` loaded before; it now stops the run with exit code 2 (#6).
- The `vscode` host checks inside an agent's `mcp-servers` and `hooks`
  (`host.vscode.agent-mcp-server`, `host.vscode.agent-hook`, warnings), as VS Code's validator
  does for the file's target. With `target: github-copilot`, each server is an object; a
  remote one (with `url`, or `type` `http` or `sse`) needs `type`, `url` and `tools`, a local
  one `command`, `args` and `tools`; `type` fits the server, `args` and `tools` hold scalars,
  `env` and `headers` map names to scalars, `url` is an HTTP or HTTPS URL with a host and
  `timeout` a positive integer. Each hook event is an array of action objects. With
  `target: github-copilot`, an action's `timeout` and `timeoutSec` are finite numbers above 0
  and an `http` action needs such a `url`, HTTPS with `allowedEnvVars`; otherwise a timeout is
  a finite number or a string, also inside a matcher group.
- A schema finding inside an agent's `mcp-servers` or `hooks` masks the field it names when
  the path holds a key the file chose (a server name, an `env` or `headers` key, a hook event),
  as for a key of `metadata`: `'mcp-***' (21 characters) (type)` for `mcp-servers.s.env.KEY`.
  Such a key can hold any text, a credential included. The line and the fingerprint do not
  change.
- `eval trigger`'s accounting no longer lists the model names the replies returned (`models`,
  and the text line `returned models ...`). The server chooses that string, so it could carry
  any text, a skill's included, into a report meant for upload. The accounting now counts, as
  `returned_model`, the calls whose reply named the configured model (`matched`), another one
  (`changed`) or none (`missing`); each stored call still holds the string.
- A baseline finds its line breaks once, and the line of only the entries it reports; it
  counted the line breaks before every entry, so the time grew with the square of the
  entries. The findings do not change.
- Frontmatter finds the line of each key after one pass over its line breaks; it counted the
  line breaks before every key, so the time grew with the square of the keys. The findings do
  not change.

### Fixed

- `--format azure` gives every error and warning finding a line and a column, and no longer
  repeats the rule id in the message. Azure Pipelines shows an issue that has a file as
  `path(line,column): type id: message`, with empty text for a part not given: a finding
  without a line showed as `path(,)`, and one with a line as `path(4,)`. A finding without a
  line now points at line 1, column 1; one with a line, at column 1 of it. An info line
  without a line number reads `path: info`, not `path:: info` (#100).
- A model call that the provider refuses for its content with HTTP 422 and the error code
  `cyber_policy`, as the GitHub Copilot API does, is `no answer: refusal` (an `unknown` verdict
  in `security --judge`), and the run goes on. It was a transport error that stopped the run.
  Any other 422 is still an error. Only a body of at most 64 KiB is read, only its `error.code`
  is used, and nothing of it is quoted or stored (#108).
- Findings mask the frontmatter text they quote, as `redact: true` masks a match, in every
  output format: a `name` that differs from its directory or fails a pattern, an unknown or
  repeated key, and a key of a map such as `metadata`. A YAML error whose message could quote
  the file, such as an undefined alias, shows only its line and column. A credential there was
  printed even when a redacted rule matched it. Fingerprints do not change (#81).
- A tagged value PyYAML cannot build, such as `!!bool x`, `!!int 0x` or `!!timestamp x`, is a
  YAML error at its line. The lint crashed, and its traceback printed the value (#81).
- `security.download-and-run` and `security.decode-and-run` read more of what follows the pipe.
  Python's `-X` and `-W` take an argument, bare or quoted (`curl <URL> | python3 -X utf8` and
  `python3 -W "ignore"` are reported), and only the flags Python accepts count: `-h`, `-V`, an
  unknown option such as `-Z`, and a shell's `--version` and `--help` do not run the input. A
  quote after a blank opens a script operand (`bash "reader.sh"`) unless it closes a string
  around the command, and a stdin redirection replaces the pipe (`bash < local.sh`,
  `bash -s < /dev/null`, `python3 - < /dev/null`) unless it redirects stdin to itself (`<&0`).
- `security.invisible-unicode` decides which emoji and viramas exempt a joiner from Unicode
  properties, not from code-point ranges. The emoji are a flag and the assigned
  `Extended_Pictographic` and `Emoji_Modifier` characters, so a joiner after U+25A1 WHITE
  SQUARE, a lone regional indicator or a reserved position is reported, and a joiner after a
  virama is exempt, such as the legacy Malayalam chillu at the end of a word. The exemption
  between two characters of a joining script still uses the script blocks.
- `links-exist` scans a line in time in proportion to its length. A line of many `[`, or of
  many link titles in parentheses that do not close, took time in the square of its length. A
  title in parentheses now holds a parenthesis only escaped, as CommonMark 0.31.2 reads it
  (6.3).
- `links-exist` reads more Markdown as CommonMark 0.31.2 does: link text that holds matched or
  escaped brackets or spans lines, a destination that nests parentheses up to 32 deep or
  escapes a character, a title that escapes its delimiter, a code span that continues onto the
  next line of its paragraph, and a fenced block in a block quote or a list item. It missed
  such links, and reported links inside such code (#5).
- The `strictyaml` parser mode, and so the `spec` profile, rejects sibling mappings indented
  differently, as strictyaml 1.7.3 does (`InconsistentIndentationDisallowed`): the values of one
  mapping that are mappings must start in the same column. Tests check it against strictyaml
  itself, now a test dependency (#12).
- The `strictyaml` parser mode reads a plain `<<` key as a merge key, as strictyaml 1.7.3 does:
  a value other than a mapping or a list of mappings is an error. In the top-level mapping it
  merges nothing, since strictyaml builds what it merges only after the merge; in any other
  mapping it merges as YAML does (#12). It read `<<` as an ordinary key, so the `spec` profile
  reported it as an unknown field. A plain `<<` value is not a string, as strictyaml builds it
  as a tagged scalar, so `description: <<` fails the `spec` type check.
- The `strictyaml` parser mode reads a second document end marker (`...`) as the start of another
  document, an error, as strictyaml 1.7.3 does unless the frontmatter declares `%YAML 1.1`;
  PyYAML skips it (#12).
- The `strictyaml` parser mode reads a `:` where a key should be, as in `metadata:` then `  : x`,
  as a value with an empty key, as strictyaml 1.7.3 does unless the frontmatter declares
  `%YAML 1.1`; it was an error (#12).
- The `strictyaml` parser mode, as strictyaml 1.7.3's YAML 1.2 reader, does not start a line at
  NEL, U+2028 or U+2029: `name: a` and U+2028 then `description: b` on one line is an error, and
  `a: x` and U+2028 then `y` is the text `x`, U+2028, `y` (#12). It read the first as two fields
  and rejected the second.
- The `strictyaml` parser mode reads an empty frontmatter, or one that holds only comments, as
  a string, as strictyaml 1.7.3 does, so it is not a mapping; it was an empty mapping (#12).
- Matching a glob no longer backtracks. A file name made for it, such as 60 `a`s and `.md`
  against `*a*a*a*a*a*a*a*a*a*a*b.md`, kept `lint` matching it for longer than a 30 s timeout;
  the time now grows with the length of the path times the length of the glob.
- `**` in a glob matches a newline in a file or folder name, as `*` does. A `SKILL.md` in a
  folder whose name held a newline had no kind, so no rule checked it.
- A glob's `**` matches a file name that holds a newline, as `*` already did, so such a file
  in a host's root is in it.
- `eval trigger` refuses an arm root reached through a symlink to the trusted root itself, such
  as an alias of the checkout outside it; only links below the trusted root, or leading below
  it, were refused.
- `eval trigger` refuses a `--log` inside `--out` before any call. Such a log could be a run
  file: as `attempts.jsonl`, its prompt lines were counted as attempts.
- A token count above 10^9 in a reply is unknown usage. Two counts of 4,300 digits each, valid
  JSON alone, summed to a total that `json.dumps` refuses, so `eval trigger` lost its report
  after every call was stored, as did the resume.
- A reply parser that raises is now a protocol error with fixed text, so its message cannot
  carry reply text past the output's key check; a prompt that cannot be built stops the run
  like a failed call. No shipped parser or prompt raised.

## [0.6.0] - 2026-12-07

### Added

- `skillchecker eval trigger` (preview): compares how often router models load the expected
  skill from the Hermes Agent skill index of a baseline and a candidate skills directory, with a
  manifest-bound, resumable run directory, a paired sign test and a gate; exit `1` on a
  regression. Keys come only from environment variables; `lint` still never imports the
  model-call layer. Each arm root must be a path below `--trusted-root` without links, and the
  two arms must not overlap. `trigger.json` holds every verdict, including those reached before
  any call. Design: `docs/llm-layer.md`.
- An example workflow that runs `eval trigger` on pull requests into the default branch,
  `docs/examples/eval-trigger.yml`, following the CI recipe in `docs/llm-layer.md`: keys in an
  environment with required reviewers, hash-pinned, wheel-only installs of `skillchecker` and of
  the pinned Hermes's locked dependencies before the pull request is checked out, and the pull
  request's skills, a fork's included, read as data only. A test checks each rule of the recipe
  on it, and a CI job runs its commands against a local server.
- Internal: the model-call layer `skillchecker.llm`, on the standard library only, from
  `docs/llm-layer.md`: the `openai-responses`, `openai-chat` and `anthropic` wire formats and
  their call outcomes, and the transport rules (HTTPS except on loopback, verified TLS, no
  redirects, a proxy policy, deadlines, retries, a request ceiling, keys from environment
  variables kept out of every error). No command uses it yet, and `lint` never imports it
  (#54).
- Internal: `skillchecker.llm.hermes_index` renders the skill index Hermes Agent shows for a
  skills directory, matching the pinned Hermes byte for byte (golden files generated by Hermes's
  own code), and runs Hermes's quarantine scan from the pinned commit, whose objects it hashes;
  the scan and the index read one private copy of the skills directory.

## [0.5.0] - 2026-12-06

### Added

- `redact: true` on a `text-absent` check: its findings show only `***` and the match length (with
  the first 4 characters when the match has 12 or more), in every output format, so a rule whose match can hold a
  credential does not print it (#46). Other rules' findings that quote the same text are not masked.
- An opt-in `security` rule pack, enabled with `rule-packs: [security]` in the config:
  `security.invisible-unicode` (error), `security.download-and-run` and
  `security.decode-and-run` (warnings, redacted). They report risky patterns for a reviewer; they
  are not a malware detector. Design and measurements in `docs/security-rules.md` (#48).

### Fixed

- A config error in a rule's `check` names the bad property, such as `redact` on a check type
  that has none, instead of blaming the rule's other properties (#46).

## [0.4.0] - 2026-12-06

### Added

- A `vscode` host for GitHub Copilot in VS Code, from its Agent Skills reference and custom
  agent file reference: skill and agent roots, skill header fields, and agent field types,
  targets and the deprecated `infer` (#17).

### Fixed

- A plugin manifest link that does not resolve, such as one through a missing directory, no
  longer counts as a manifest (#25).
- A dangling `.git` link no longer stops location matching at its directory (#26).
- A config error path quotes a key that holds a bracket or a quote, not only one with a dot, so
  a key such as `team[0]` no longer reads like a list index (#27).
- An `AGENTS.override.md` link (any `sibling-absent` or `unless-sibling` file) to a file outside
  the lint root, or one the OS cannot follow, is reported as `repo.not-checked` instead of
  counting as absent or as present (#31).
- `links-exist` skips a target rooted on Windows, such as `\missing.md` or `c:missing.md`, on
  every OS, so Linux and macOS no longer report links that Windows skips (#34).

## [0.3.0] - 2026-12-06

### Added

- An Azure Pipelines step template, `templates/azure-pipelines.yml`, that installs
  skillchecker from PyPI and prints findings as Azure Pipelines logging commands.
- Claude Code rules for subagent files in `.claude/agents` and its subfolders, from the
  subagents docs: location, the files Claude Code skips (no `name` or `description` that is a
  non-empty string, a `name` that starts with `-`, contains `:` or is over 256 characters,
  frontmatter without a closing `---`, and YAML that does not parse), fields it ignores and
  field values outside the reference, `experimental.cacheTtl` included (#16). Subagents in a
  Claude Code plugin's `agents/` folder are not checked by these rules.
- Codex rules for `AGENTS.md`, from the Codex source and its AGENTS.md guide: a file over the
  32 KiB default `project_doc_max_bytes` budget, an empty file (as Rust's `str::trim()` sees
  it), and an `AGENTS.md` next to an `AGENTS.override.md`. An overridden `AGENTS.md` gets only
  the override finding.
- Check types `text-present`, `max-bytes` and `sibling-absent`; the first two take an optional
  `unless-sibling`. A host kind's `skip-in-plugin` leaves files at those paths in a Claude Code
  plugin to other hosts.
- Windows support: the command line and the action run on Windows, and CI runs the tests and
  the action on `windows-latest` (#9). Finding paths and SARIF URIs are `/`-separated there
  too. A baseline on another drive than the lint root is reported by its absolute path, as
  an absolute `file:` URI in SARIF, and `links-exist` skips a target that decodes to a rooted path such as `/x` with Python 3.13 or
  later on Windows. The action splits a multiline `paths` input with CRLF line ends too.

### Changed

- With the `claude-code` host, agent files outside `.claude/agents`, such as
  `.github/agents/*.agent.md`, now get a location warning.
- Default kinds: `agent` and `agents-md` now come before `skill-file`, so every `.md` under
  `.claude/agents` (an `AGENTS.md` or one under a `skills` folder too) is an agent, and an
  `AGENTS.md` or a `*.agent.md` inside a skill directory is no longer a `skill-file`.

## [0.2.0] - 2026-12-06

### Added

- Releases are built and published by a workflow: a version tag builds the package, publishes
  it to PyPI with trusted publishing and creates the GitHub release.
- CI runs the tests and the action on macOS as well as Linux.
- The action's `exit-code` output is `2` when setting up Python or installing fails (#8).
- Contributing guide, security policy and this changelog.
- Issue and pull request templates, and Dependabot updates for GitHub Actions and pip.

### Changed

- The fingerprints of `spec.name-max-length` findings changed, so baseline entries for them
  must be regenerated.

### Fixed

- The `spec` name length and directory checks strip the name and apply NFKC normalization
  first, as the reference validator does (#4).
- Copilot finds plain Markdown agents when the lint root is an agents folder (#10).
- Location matching stops at the nearest directory that holds `.git` (#11).
- A `<<` merge key is no longer a repeat of a quoted `"<<"` key, and its keys join the
  mapping it is merged into (#15).
- A key merged from a `<<` sequence points at the value PyYAML keeps, and a repeated key in
  an aliased mapping is reported once.
- Overlapping lint roots are detected on case-insensitive file systems (#18).
- The Claude plugin manifest is found without being read, so a manifest over 1 MiB counts
  (#19).
- Config error paths quote keys that contain dots and write list indexes as `[i]` (#20).

## [0.1.0] - 2026-12-06

First preview release.

### Added

- A rules engine where every rule is data, with an id, a severity, a message and a public
  `source`.
- Host profiles: `spec` (the Agent Skills specification), `claude-code`, `copilot`, `codex`
  and `hermes`.
- A command line, `skillchecker lint`, with the output formats `text`, `json`, `sarif`,
  `github` and `azure`, and a `--fail-on` level.
- A `.skillchecker.yaml` config: hosts, allowed keys, extra host profiles, repository rules
  and a baseline.
- A baseline that hides reviewed findings by fingerprint; each entry needs a reason.
- A GitHub Action that prints findings as annotations and sets an `exit-code` output.
- Runs on Linux and macOS with Python 3.10 or later. Windows is not supported.

[Unreleased]: https://github.com/yaooqinn/skillchecker/compare/v0.28.0...HEAD
[0.28.0]: https://github.com/yaooqinn/skillchecker/compare/v0.27.0...v0.28.0
[0.27.0]: https://github.com/yaooqinn/skillchecker/compare/v0.26.0...v0.27.0
[0.26.0]: https://github.com/yaooqinn/skillchecker/compare/v0.25.0...v0.26.0
[0.25.0]: https://github.com/yaooqinn/skillchecker/compare/v0.24.0...v0.25.0
[0.24.0]: https://github.com/yaooqinn/skillchecker/compare/v0.23.0...v0.24.0
[0.23.0]: https://github.com/yaooqinn/skillchecker/compare/v0.22.0...v0.23.0
[0.22.0]: https://github.com/yaooqinn/skillchecker/compare/v0.21.0...v0.22.0
[0.21.0]: https://github.com/yaooqinn/skillchecker/compare/v0.20.0...v0.21.0
[0.20.0]: https://github.com/yaooqinn/skillchecker/compare/v0.19.0...v0.20.0
[0.19.0]: https://github.com/yaooqinn/skillchecker/compare/v0.18.0...v0.19.0
[0.18.0]: https://github.com/yaooqinn/skillchecker/compare/v0.17.0...v0.18.0
[0.17.0]: https://github.com/yaooqinn/skillchecker/compare/v0.16.0...v0.17.0
[0.16.0]: https://github.com/yaooqinn/skillchecker/compare/v0.15.0...v0.16.0
[0.15.0]: https://github.com/yaooqinn/skillchecker/compare/v0.14.0...v0.15.0
[0.14.0]: https://github.com/yaooqinn/skillchecker/compare/v0.13.0...v0.14.0
[0.13.0]: https://github.com/yaooqinn/skillchecker/compare/v0.12.1...v0.13.0
[0.12.1]: https://github.com/yaooqinn/skillchecker/compare/v0.12.0...v0.12.1
[0.12.0]: https://github.com/yaooqinn/skillchecker/compare/v0.11.1...v0.12.0
[0.11.1]: https://github.com/yaooqinn/skillchecker/compare/v0.11.0...v0.11.1
[0.11.0]: https://github.com/yaooqinn/skillchecker/compare/v0.10.1...v0.11.0
[0.10.1]: https://github.com/yaooqinn/skillchecker/compare/v0.10.0...v0.10.1
[0.10.0]: https://github.com/yaooqinn/skillchecker/compare/v0.9.2...v0.10.0
[0.9.2]: https://github.com/yaooqinn/skillchecker/compare/v0.9.1...v0.9.2
[0.9.1]: https://github.com/yaooqinn/skillchecker/compare/v0.9.0...v0.9.1
[0.9.0]: https://github.com/yaooqinn/skillchecker/compare/v0.8.0...v0.9.0
[0.8.0]: https://github.com/yaooqinn/skillchecker/compare/v0.7.0...v0.8.0
[0.7.0]: https://github.com/yaooqinn/skillchecker/compare/v0.6.0...v0.7.0
[0.6.0]: https://github.com/yaooqinn/skillchecker/compare/v0.5.0...v0.6.0
[0.5.0]: https://github.com/yaooqinn/skillchecker/compare/v0.4.0...v0.5.0
[0.4.0]: https://github.com/yaooqinn/skillchecker/compare/v0.3.0...v0.4.0
[0.3.0]: https://github.com/yaooqinn/skillchecker/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/yaooqinn/skillchecker/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/yaooqinn/skillchecker/releases/tag/v0.1.0
