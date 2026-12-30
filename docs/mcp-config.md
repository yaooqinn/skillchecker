# MCP server configurations: design

Status: implemented. `security.mcp-unpinned-package` and, after 0.23.0,
`security.mcp-literal-credential` ship in the `security` rule pack
([`security.yaml`](../src/skillchecker/data/packs/security.yaml)), and
`host.copilot.mcp-all-tools`, `host.copilot.plugin-manifest-all-tools` and
`host.copilot.mcp-config-json` in the `copilot` host profile
([`profile.yaml`](../src/skillchecker/data/hosts/copilot/profile.yaml)). From 0.21.0 the
`mcp-config` kind also holds the `.json` file, of any other name, that a plugin manifest's
`mcpServers` names ([Files a manifest names](#files-a-manifest-names)), and from 0.22.0
Codex's `.codex/config.toml`, read as TOML ([Codex's config.toml](#codexs-configtoml)). After
0.24.0 it also holds the marketplace file Copilot CLI reads, for the servers its entries declare,
and the `.json` file an entry names, and `host.copilot.plugin-marketplace-all-tools` checks the
entries' servers ([A marketplace entry's servers](#a-marketplace-entrys-servers)), and
`security.mcp-unpinned-package` leaves out a server only where Claude Code replaces it in
each installation that loads it and no other host loads its file
([Claude Code's merge of a plugin's sources](#claude-codes-merge-of-a-plugins-sources)). The
pages below were read on 2026-12-23, the Codex `config.toml` pages and source on 2026-12-24,
and Claude Code's plugin pages again on 2026-12-30.
Every count in this document was measured on 2026-12-23 on the public repositories that
[`scripts/corpus.yaml`](../scripts/corpus.yaml) lists, each at the commit it pins, `slow` ones
included ([Corpus](#corpus)), except those of the `config.toml` sections, measured on
2026-12-24 on that corpus and on a sample of public files
([Measured on Codex's config.toml files](#measured-on-codexs-configtoml-files)), and those of
[A credential in env or headers](#a-credential-in-env-or-headers), whose pages were read and
whose counts were measured on 2026-12-29, as were the launcher pages and the counts of
[More launchers](#more-launchers); the counts of the sections measured for #439 and #442
([Measured on marketplace files](#measured-on-marketplace-files),
[Measured on Claude Code's merge](#measured-on-claude-codes-merge)) were measured on
2026-12-30, as each says.

## Problem

A plugin or a repository can declare MCP servers that a host starts as local processes. A
common way to start one is a package launcher, such as `uvx`, `uvx --with <package>` or
`npx -y <package>`, which installs the package into a cache and runs it. When the package spec
names no exact version, the file does not say which release runs: the launcher takes what the
registry and its cache give when it starts. An update of the package, or of one of its
dependencies, changes the code that runs, with no change to the file under review. A server
entry can also make every tool of a server available (`"tools": ["*"]`), including tools that
write or delete and tools that a later release of the server adds.

skillchecker did not read MCP configuration files, and neither did the other skill scanners
it was compared with ([docs/security-rules.md](security-rules.md)).

## Sources

A rule rests only on a public page, cited in its `source`. Where the pages are silent, this
note says "not documented".

- Claude Code: [Connect Claude Code to tools via MCP](https://code.claude.com/docs/en/mcp)
  ("Project scope", "Environment variable expansion in `.mcp.json`", "Plugin-provided MCP
  servers"), the [plugin manifest reference](https://code.claude.com/docs/en/plugins/manifest-reference)
  (`mcpServers`, "Path rules", "Standard layout") and the
  [marketplace reference](https://code.claude.com/docs/en/plugins/marketplace-reference)
  ("How an entry combines with plugin.json").
- GitHub Copilot CLI: [Adding MCP servers for GitHub Copilot CLI](https://docs.github.com/en/copilot/how-tos/copilot-cli/customize-copilot/add-mcp-servers),
  the [command reference](https://docs.github.com/en/copilot/reference/copilot-cli-reference/cli-command-reference#mcp-server-configuration)
  ("MCP server configuration" and its subsections) and the
  [plugin reference](https://docs.github.com/en/copilot/reference/copilot-cli-reference/cli-plugin-reference)
  ("Components", "Component path fields", "File locations"), from
  [github/docs](https://github.com/github/docs) at `736ba06`; its "`marketplace.json`" section
  ("Plugin entry fields", "Plugin source types") and the
  [`cli-path-to-plugins`](https://github.com/github/docs/blob/4810584fb4e8cbac9a162cda0bdcad0b35de0dea/data/reusables/copilot/copilot-cli/cli-path-to-plugins.md)
  text it includes, at `4810584`, read on 2026-12-30.
- VS Code: the [MCP configuration reference](https://github.com/microsoft/vscode-docs/blob/98fd20ed40dfda56a143a4f10fa7f244e70ad07a/docs/agents/reference/mcp-configuration.md)
  and [JSON with Comments](https://github.com/microsoft/vscode-docs/blob/98fd20ed40dfda56a143a4f10fa7f244e70ad07a/docs/languages/json.md#json-with-comments).
- Codex: [Model Context Protocol](https://developers.openai.com/codex/mcp) ("Connect Codex to
  an MCP server", "Configure with config.toml"), [Config basics](https://developers.openai.com/codex/config-basic)
  ("Configuration precedence"), the [plugin build guide](https://developers.openai.com/plugins/build/plugins)
  ("Path rules") and the [submission page](https://developers.openai.com/plugins/deploy/submission)
  ("Manifest fields"); for `config.toml`, the Codex source at
  [`rust-v0.180.0`](https://github.com/openai/codex/tree/rust-v0.180.0/codex-rs/config/src)
  (commit `cc8ab2ea`), cited by line in [Codex's config.toml](#codexs-configtoml), and the
  TOML reader it uses, `toml` 0.9.11 with `toml_parser` 1.1.3 (its `Cargo.lock`), at
  [`toml_parser-v1.1.3`](https://github.com/toml-rs/toml/tree/toml_parser-v1.1.3/crates/toml_parser).
- Python's TOML readers: [`tomllib`](https://docs.python.org/3/library/tomllib.html) (Python
  3.11 and later) and [Tomli](https://github.com/hukkin/tomli), which `tomllib` was made from
  ([PEP 680](https://peps.python.org/pep-0680/)); Tomli's
  [changelog](https://github.com/hukkin/tomli/blob/2.4.0/CHANGELOG.md) lists "TOML v1.1.0
  compatibility" under 2.4.0.
- The [Agent Plugins specification 1.0.0](https://github.com/agentplugins/agent-plugins-spec/blob/a22c4937fb463d79e4a9d361580aa56d2116a631/spec/1.0.0.md),
  sections 7.2 and 9.2.
- Credential formats, read on 2026-12-29: GitHub's
  [token formats](https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/about-authentication-to-github#githubs-token-formats),
  AWS IAM's [unique ID prefixes](https://docs.aws.amazon.com/IAM/latest/UserGuide/reference_identifiers.html#identifiers-unique-ids),
  Slack's [token types](https://docs.slack.dev/authentication/tokens/), Anthropic's
  [API key page](https://platform.claude.com/docs/en/get-api-key), OpenAI's
  [admin API key reference](https://developers.openai.com/api/reference/resources/admin/subresources/organization/subresources/admin_api_keys),
  Supabase's [Management API reference](https://supabase.com/docs/reference/api/introduction)
  (`Bearer sbp_...`) and [personal access tokens](https://supabase.com/docs/guides/platform/personal-access-tokens)
  (a scoped token starts with `sbp_fc`) and its CLI's
  [access token pattern](https://github.com/supabase/cli/blob/811f6b9ac9a31f1cfe825a0c49c5f99998a0b6c7/apps/cli/src/auth/access-token.ts)
  (`/^sbp_(oauth_|v0_)?[a-f0-9]{40}$/`: an OAuth token starts with `sbp_oauth_`), Context7's
  [API keys](https://context7.com/docs/howto/api-keys) ("The format is `ctx7sk-...`"),
  [RFC 9110](https://www.rfc-editor.org/rfc/rfc9110.html#section-11.4), sections 11.2 and
  11.4 (`credentials` and `token68`), and [RFC 7617](https://www.rfc-editor.org/rfc/rfc7617.html#section-2),
  section 2 (Basic credentials).
- The launchers: uv's [tools concept page](https://docs.astral.sh/uv/concepts/tools/#tool-versions),
  [tools guide](https://docs.astral.sh/uv/guides/tools/#requesting-specific-versions) and
  [CLI reference](https://docs.astral.sh/uv/reference/cli/#uv-tool-run); npm's
  [`npm exec` page](https://github.com/npm/cli/blob/7acc37758c66bd6c7fb04d80e21b61c2e886a71a/docs/lib/content/commands/npm-exec.md);
  the [PEP 508](https://peps.python.org/pep-0508/) requirement grammar and the
  [version specifiers](https://packaging.python.org/en/latest/specifications/version-specifiers/)
  specification.
- The launchers of #431, read on 2026-12-29: pipx's [CLI reference](https://pipx.pypa.io/stable/reference/cli.html)
  (`pipx run`) and [examples](https://pipx.pypa.io/stable/reference/examples.html); Bun's
  [`bunx` page](https://bun.com/docs/pm/bunx); pnpm's [`pnx` page](https://pnpm.io/cli/dlx)
  (`pnpm dlx`); Yarn's [`yarn dlx`](https://yarnpkg.com/cli/dlx); .NET's
  [`dotnet tool exec`](https://learn.microsoft.com/en-us/dotnet/core/tools/dotnet-tool-exec)
  and the SDK's [`VersionRangeUtilities.cs`](https://github.com/dotnet/sdk/blob/f3f4919724e5d54a0c42983848e9f124eb84e8cc/src/Cli/dotnet/Commands/Tool/Install/VersionRangeUtilities.cs),
  with NuGet's [`NuGetVersionFactory.cs`](https://github.com/NuGet/NuGet.Client/blob/1c8d35c3f51d9fc0d7fa69dab289530f7066b58b/src/NuGet.Core/NuGet.Versioning/NuGetVersionFactory.cs)
  (one to four numbers); Docker's [`docker run`](https://docs.docker.com/reference/cli/docker/container/run/)
  reference (its options table, at
  [`docker/cli@58061ce`](https://github.com/docker/cli/blob/58061ce5aee82acd508c2d43605dbd7b18fb05de/docs/reference/commandline/container_run.md)),
  [`docker image pull`](https://docs.docker.com/reference/cli/docker/image/pull/) and
  [building best practices](https://docs.docker.com/build/building/best-practices/#pin-base-image-versions);
  Podman's [`podman run`](https://docs.podman.io/en/latest/markdown/podman-run.1.html) man page
  and the option files it includes; POSIX's [`sh`](https://pubs.opengroup.org/onlinepubs/9799919799/utilities/sh.html)
  and [Shell Command Language](https://pubs.opengroup.org/onlinepubs/9799919799/utilities/V3_chap02.html)
  (quoting, simple commands, reserved words, `exec`); Python's
  [`shlex`](https://docs.python.org/3/library/shlex.html); and Windows'
  [`cmd`](https://learn.microsoft.com/en-us/windows-server/administration/windows-commands/cmd).

## What the docs say

### Files and their shape

| Host | File | Top-level object | Read as |
|---|---|---|---|
| Claude Code | `.mcp.json` at the project root (project scope) | `mcpServers` | not documented beyond JSON |
| Claude Code | a plugin's `.mcp.json`, a `.json` file its manifest's `mcpServers` names, or `mcpServers` inline in `.claude-plugin/plugin.json` | `mcpServers`; inline, the server map itself | as above |
| Copilot CLI | `.mcp.json` in any folder from the working folder up to the Git root, and `.github/mcp.json` | `mcpServers`, or the bare format: each top-level key a server | "support comments and trailing commas" |
| Copilot CLI | `~/.copilot/mcp-config.json` (`$COPILOT_HOME/mcp-config.json`) | `mcpServers` | not documented |
| Copilot CLI | a legacy plugin's `.mcp.json`, `.github/mcp.json` or `mcpServers` manifest field (a path or inline servers); an Agent Plugins plugin's `mcp.json` | `mcpServers` | not documented |
| Copilot CLI | the `mcpServers` of a marketplace entry, inline in the marketplace file or a path to a JSON file ([A marketplace entry's servers](#a-marketplace-entrys-servers)) | inline, the server map itself | not documented |
| VS Code | `.vscode/mcp.json` and a profile's `mcp.json` (editor-managed format); workspace-root `.mcp.json` and the Copilot `mcp-config.json` (portable format) | `servers`; `mcpServers` | the MCP pages do not say; VS Code reads its configuration files as JSON with comments |
| Codex | `~/.codex/config.toml`, and `.codex/config.toml` in each folder from the project root down to the working folder, read only in a trusted project ([Codex's config.toml](#codexs-configtoml)) | `[mcp_servers.<name>]` tables | TOML 1.1 |
| Codex | a plugin's `.mcp.json` (compatibility manifest) or `mcp.json` (Agent Plugins), or the file a compatibility manifest's `mcpServers` names | `mcpServers` | JSON |

Copilot CLI's command reference: "Workspace `.mcp.json` and `.github/mcp.json` files support
comments and trailing commas". Its add-MCP-servers page: "The `.vscode/mcp.json` file for VS
Code is not read by Copilot CLI. It uses the unsupported top-level key `servers`", and it
shows the bare format: "Project-level files can use either the `mcpServers` top-level object
... or the bare top-level format where each key is an MCP server name." Claude Code's pages
show the `mcpServers` object, and a plugin manifest's `mcpServers` as a path, an inline map,
or an array of them; nine plugins of Anthropic's own plugin marketplace in the corpus use the
bare format in their `.mcp.json`, which is an observation, not documentation.

The Agent Plugins specification, section 7.2.1: "`mcp.json` MUST be a JSON object containing
the required `$schema` and `mcpServers` fields", and "MCP configuration MUST NOT be declared
inline in `plugin.json`".

### Files a manifest names

Each host's page gives a plugin manifest's `mcpServers` a path to a file of servers, and its
own rules for that path:

| Host | Manifest | Value | Path rules |
|---|---|---|---|
| Copilot CLI | a legacy manifest ([plugin reference](https://docs.github.com/en/copilot/reference/copilot-cli-reference/cli-plugin-reference#component-path-fields), "Component path fields") | "Path to an MCP configuration file (e.g., `.mcp.json`), or inline server definitions" | not given for `mcpServers`; read as the other component path fields are ([docs/copilot-plugins.md](copilot-plugins.md)): from the plugin root, with or without `./`, not absolute, with no `..` name and no backslash; where it leads, [Links in a named path](#links-in-a-named-path) |
| Claude Code | `.claude-plugin/plugin.json` ([manifest reference](https://code.claude.com/docs/en/plugins/manifest-reference#mcpservers), `mcpServers`) | a `.json` file path, an MCP bundle path or URL, an inline map, or a list that mixes them; a bundle ends in `.mcpb` or `.dxt` | "Path rules": every component path starts with `./`; one that resolves outside the plugin root does not load, and a server file path that is absolute or has `..` is not read |
| Codex | `.codex-plugin/plugin.json`, the compatibility manifest ([submission page](https://developers.openai.com/plugins/deploy/submission#manifest-fields), "Manifest fields") | the path of the MCP configuration file, such as `"./.mcp.json"` | the [build guide](https://developers.openai.com/plugins/build/plugins#path-rules), "Path rules": relative to the plugin root and starting with `./` |

Copilot CLI's plugin reference, "File locations": "Legacy plugins: `.mcp.json`,
`.github/mcp.json`, or the `mcpServers` manifest field", and "Component path fields such as
`agents`, `skills`, `hooks`, `mcpServers`, and `lspServers` are not Agent Plugins 1.0 manifest
fields". The Codex submission page says the same of a portable plugin: its servers come from
`mcp.json` at the root, and an `mcpServers` declaration applies only to a package without a
portable root manifest. Claude Code's page says it reads such a file as an `mcpServers` map,
loads the plugin's `.mcp.json` first and then each declared shape in order, a later server of
one name replacing an earlier one. No page says whether a named file may hold comments or the
bare format.

### Server entries

A local (stdio) server has `command` and `args`, and `env`; a remote one `url` and `headers`.
`args` is a list of separate arguments. The specification, 7.2.1: "The `command` field MUST
contain a single executable token, not a shell command string"; Claude Code's
`claude mcp add`: "Everything after `--` is passed to the server untouched". Whether every host
starts `command` without a shell is not documented; the check reads `command` and `args` as the
literal list, with no shell parsing, except a shell's own command string in `args`
(`sh -c "..."`, `cmd /c ...`), read as [How a launcher is read](#how-a-launcher-is-read) says.

Copilot CLI's command reference, "Local server configuration fields" and "Remote server
configuration fields": `tools` is required, "Tools to enable: `[\"*\"]` for all, or a list of
specific tool names"; `copilot mcp add --tools`: "`\"*\"` for all (default), a
comma-separated list, or `\"\"` for none". VS Code's portable format: "`[\"*\"]` makes all
server tools available; use specific names to limit the selection. This doesn't bypass tool
approvals." Claude Code's and the editor-managed format's server entries have no `tools`
field; Codex documents `enabled_tools` as an allow list, with no wildcard.

### Variable references

| Host | Reference | Where |
|---|---|---|
| Claude Code | `${VAR}`, `${VAR:-default}` | `command`, `args`, `env`, `url`, `headers` |
| Copilot CLI | `$VAR`, `${VAR}`, `${VAR:-default}` | `env`; `headers` "Supports variable expansion" |
| VS Code, portable | `${NAME}`, `${NAME:-default}` | `command`, `args`, `env`, header values |
| VS Code, editor-managed | `${env:NAME}`, `${input:id}` | not listed field by field |
| Agent Plugins 1.0.0 | `${PLUGIN_ROOT}`, `${PLUGIN_DATA}` only | `args`, `env`, `cwd`; no environment variables |
| Codex (`config.toml`) | none documented: `http_headers` hold "static values"; `env_vars`, `bearer_token_env_var` and `env_http_headers` name the variables to read | `env_vars` (for `env`), `bearer_token_env_var` and `env_http_headers` (for headers) |

Each host asks not to write a credential in a shared file: Copilot CLI ("Do not commit
credentials in a project-level MCP configuration"), VS Code ("Do not commit tokens,
passwords, or populated authentication headers"), the specification ("Plugins MUST NOT embed
credentials or other secrets in `headers`", and in `env`). `claude plugin validate` warns
about "a header value that looks like a literal credential".

### The launchers

- uv: "`uvx` is provided as a convenient alias for `uv tool run`, their behavior is
  identical." The command "can include an exact version in the format
  `<package>@<version>`"; otherwise `--from` takes a requirement, such as `'ruff==0.3.0'`
  or `'ruff>0.2.0,<0.3.0'`, and `--with` adds packages. Without a version, "`uvx` will use
  the latest available version of the requested tool _on the first invocation_. After that,
  `uvx` will use the cached version of the tool unless a different version is requested, the
  cache is pruned, or the cache is refreshed", and an installed tool's version once
  `uv tool install` has run. `uvx python` and `uvx python@<version>` start Python, not a
  package; uv's Python request formats also name an implementation, such as `cpython`,
  `pypy3` or `python3.13t`.
- npm: `npx` runs `npm exec`. With no `--package`, the first positional argument is the
  package spec; with one or more, they are the packages and the first positional argument is
  the command. "Package names provided without a specifier will be matched with whatever
  version exists in the local project", else the package is installed into the npm cache,
  which the CLI reuses.
- pipx: `pipx run`, in its CLI reference: "Download the latest version of a package to a
  temporary virtual environment, then run an app from it. The environment will be cached
  and reused for up to 14 days"; `--spec` takes "The package name or specific installation source", such as
  `mypackage==2.0.0` or `git+https://github.com/user/repo.git@branch`, and `--with` "Extra
  dependencies". Without `--spec`, pipx reads the app as a requirement (`pipx run 'pkg==1.0'`
  installs that version), unless it names a script ([examples](https://pipx.pypa.io/stable/reference/examples.html):
  "A bare filename is ambiguous: pipx runs it as a local file when the file exists, otherwise
  as a PyPI package").
- bun: "`bunx` is an alias for `bun x`"; "With a version (`bunx my-cli@2`), it does not use
  the local package", and "`bunx my-cli` asks the registry for newer versions of the package
  and of its dependencies once a day".
- pnpm: `pnx`, with the aliases `pnpm dlx` and `pnpx`, "Fetches a package from the registry
  without installing it as a dependency, hotloads it, and runs whatever default command binary
  it exposes"; a `catalog:` version comes from the workspace's catalogs.
- Yarn: `yarn dlx` "makes your project non-deterministic (Yarn doesn't keep track of the
  packages installed through `dlx` - neither their name, nor their version)".
- .NET: `dnx` and `dotnet dnx` run `dotnet tool exec`, which "Checks the version (or version
  range) you specify (or the latest version if none is specified) against your configured
  NuGet feeds"; `dotnetsay@2.1.0` "runs version 2.1.0", `dotnetsay@2.*` the latest in 2.x.
- Docker and Podman: `docker run [OPTIONS] IMAGE [COMMAND] [ARG...]` and
  `podman run [options] image [command [arg ...]]` pull the image when it is missing; a tag
  can be moved to another image, a digest cannot ([An image's tag](#an-images-tag)).
- Shells: `sh -c` reads "commands from the *command_string* operand", the first operand after
  the options; `cmd /c` "Carries out the command specified by `<string>`", and its page lists
  the characters `/c` treats as special and how it strips quotes.

So an entry without an exact version does not fetch the newest release at every start: it
runs what the cache, a local install or the registry gives on that machine at that time. Two
machines, or one machine before and after its cache is cleared, can run different code from
the same file.

## Design

### Files in scope

A new default kind, `mcp-config`, is every file that declares MCP servers, in JSON or, for
Codex's `config.toml`, in TOML:

```yaml
mcp-config: ["**/.mcp.json", "**/mcp.json", "**/mcp-config.json", "**/.codex/config.toml",
             {copilot-plugin: manifest}, {claude-plugin: manifest},
             {copilot-plugin: marketplace}, "**/.claude-plugin/marketplace.json",
             {copilot-plugin: mcp-servers}, {claude-plugin: mcp-servers},
             {codex-plugin: mcp-servers}]
```

- `**/.mcp.json`: Claude Code's project and plugin file, Copilot CLI's workspace and legacy
  plugin file, Codex's plugin file, VS Code's workspace-root file.
- `**/mcp.json`: Copilot CLI's `.github/mcp.json`, VS Code's `.vscode/mcp.json` and profile
  file, an Agent Plugins plugin's `mcp.json`, and the same name of other clients, such as
  `.cursor/mcp.json`.
- `**/mcp-config.json`: Copilot CLI's user file, where a lint root holds it.
- `**/.codex/config.toml`: Codex's user file and its project files
  ([Codex's config.toml](#codexs-configtoml)).
- The plugin manifests that Copilot CLI and Claude Code read, for inline `mcpServers`.
  Codex's manifest is not included: its `mcpServers` is a path.
- `{copilot-plugin: marketplace}`: the marketplace file Copilot CLI reads in a folder, for the
  servers its entries declare ([A marketplace entry's servers](#a-marketplace-entrys-servers)),
  and `**/.claude-plugin/marketplace.json`, which Claude Code reads whatever lies beside it, for
  the pack.
- `{<host>-plugin: mcp-servers}`: the `.json` file, of any other name, that the `mcpServers`
  of a manifest the host installs a plugin by names, by that host's path rules
  ([Files a manifest names](#files-a-manifest-names)). It is found as the skills and agents a
  plugin loads are found: the same plugin roots, the same manifests (those the host installs
  the plugin by, for Claude Code also a marketplace entry that is its manifest), and the same
  path rules, `_copilot_path` for Copilot CLI, `_component_path` for Claude Code and
  `_codex_path`, the `./` rule of a Codex skills path, for Codex; but where the path leads is
  followed through links inside the lint root, out of the plugin too
  ([Links in a named path](#links-in-a-named-path)), where a skill or an agent must resolve
  inside the plugin. A Copilot CLI path is a string; a Claude Code path is a string,
  alone or in a list; a Codex path is a compatibility manifest's string. Only a path that, as
  written, ends in `.json` names a file: each page names a JSON file there (Claude Code: a
  `.json` file path; Copilot CLI and Codex: an MCP configuration file such as `.mcp.json`), so
  a Claude Code bundle or URL, a `config.toml`, or a path such as `s.json/`, which names a
  folder, does not (`_mcp_path`). A Copilot CLI or Codex manifest that targets
  Agent Plugins names none; Claude Code ignores `$schema` when it loads a manifest (its
  "Fields" table), so its `mcpServers` counts whatever the `$schema`. For Copilot CLI, it is
  also the `.json` file a marketplace entry names
  ([A marketplace entry's servers](#a-marketplace-entrys-servers)).

The kind is read as JSON with comments and trailing commas, which Copilot CLI documents for its
workspace files and VS Code uses for its own; a strict JSON reader would report a parse error
for a file these hosts read. A file of the kind is read so whatever its name, as a `kinds` map
may give the kind other globs, except a plugin manifest (`plugin.json`), which the hosts read
as strict JSON and which is read so, and a file whose name ends in `.toml`, which is read as
TOML ([Codex's config.toml](#codexs-configtoml)). A file is read by each role it has, not by
its name: a `plugin.json` that a manifest or a marketplace entry names in `mcpServers` is also
a file a manifest names, read as JSON with comments and as below
([A named file called plugin.json](#a-named-file-called-pluginjson)). The server map is the object under `mcpServers`, else
under `servers`; in a `.mcp.json` or a `.github/mcp.json`, the project files for which Copilot
CLI documents it (`.github/mcp.json` by its path from the Git root, as a kind's globs match, so
also when the lint root is the `.github` folder), and in a file a manifest names, which the hosts' pages call an MCP
configuration file such as `.mcp.json`, a top-level object with neither key is read in the bare
format. In a Claude
Code manifest (`.claude-plugin/plugin.json`), `mcpServers` may also be a list of paths and
server maps; a server that Claude Code replaces with a later definition of its name, wherever
it loads it, is left out ([Claude Code's merge of a plugin's sources](#claude-codes-merge-of-a-plugins-sources));
a manifest whose `$schema`
names Agent Plugins declares no inline servers, as the specification forbids them and Copilot
CLI ignores the field. A file named `marketplace.json` also declares the servers of its entries;
in the `copilot` host's `plugin-marketplace` role, it declares only those.

Not in scope, with its reason:

- Claude Code's `~/.claude.json`: it holds a user's state and the servers of the local and
  user scopes, not a file a repository shares.

### A marketplace entry's servers

Issue #439. The plugin reference, "`marketplace.json`", table "Plugin entry fields":
`mcpServers` is "string | object", "MCP servers to activate when the plugin is installed.
Accepts an inline server map or a path to a JSON configuration file. Used when the plugin
source does not ship its own MCP configuration." Its "File locations" table gives the
marketplace file, "`marketplace.json`, `.plugin/marketplace.json`,
`.github/plugin/marketplace.json`, or `.claude-plugin/marketplace.json` (checked in this
order)", and a plugin's own MCP configuration: "Agent Plugins: `mcp.json`. Legacy plugins:
`.mcp.json`, `.github/mcp.json`, or the `mcpServers` manifest field." An entry's `source` is
"the path to the plugin's directory, relative to the root of the repository. It is not
necessary to use `./` at the start of the path", or an object for a GitHub repository or a Git
URL, whose files are not in the tree.

Not documented: the folder an entry's path starts from, and how an entry's servers combine with
an Agent Plugins plugin. Copilot CLI 1.0.129 was observed on 2026-12-30, with a local
marketplace in a scratch folder (`copilot plugin marketplace add`, `copilot plugin install`,
`copilot mcp list`): an entry's `config/servers.json` loaded the file in the plugin's folder,
not the one at the marketplace root, and `./cfg.json` loaded too; `../shared/s.json` loaded
nothing; a plugin with a `.mcp.json`, a `.github/mcp.json` or inline `mcpServers` in its
manifest loaded its own servers and not the entry's; a folder with no `plugin.json` installed
and loaded the entry's file; an inline value is the server map itself; a valid Agent Plugins
1.0 plugin with no `mcp.json` loaded neither an entry's inline servers nor the file it names;
an Agent Plugins manifest at `.plugin/plugin.json` rejected the plugin; a source folder
that is not there installed nothing; and with `metadata.pluginRoot` set, the sources `./pr`
(under `sub`), `q` and `deep/r` (under `./sub`) installed from `sub/pr`, `sub/q` and
`sub/deep/r`, and a source found only at the marketplace root did not install. The design
follows the pages, and the observation where they are silent:

- **The file.** `{copilot-plugin: marketplace}` is, in each folder of the lint root, the first
  of the four locations that is a regular file inside the root; a location's folder
  (`.plugin`, `.github/plugin`, `.claude-plugin`) belongs to the folder above it, as a manifest
  location's does. It is of the `mcp-config` kind, for the pack, read as JSON with comments,
  and of a new kind, `plugin-marketplace`, for the `copilot` host, read as JSON, where
  `host.copilot.plugin-marketplace-json` (warning) reports one that is not a JSON object and
  `host.copilot.plugin-marketplace-duplicate-key` (warning) one that repeats a key, as the
  manifest kinds do. Each `.claude-plugin/marketplace.json` is of the `mcp-config` kind too,
  for the pack, also where a Copilot CLI location before it shadows it, as Claude Code reads
  it whatever lies beside it. Its entries'
  servers are read in a file named `marketplace.json`: by the pack, after the servers it
  declares as any other MCP file, such as a `marketplace.json` that a manifest names; by the
  host, in the `plugin-marketplace` role only, so its `mcp-config` role reads such a named
  file as before and no server is read twice.
- **The plugin.** An entry's string `source` is a path from the marketplace root, with or
  without `./`, below the marketplace's `metadata.pluginRoot` if it is a non-empty string, read
  as a legacy component path is (`_copilot_paths`): not absolute, no `..` name, no backslash,
  resolving inside the marketplace root. An object source names no folder in the tree.
- **The servers it declares inline**: the members of the entry's `mcpServers` object, in the
  marketplace file, on their own lines. Each entry is a plugin of its own, so two entries may
  declare one name and each is read, as a finding of its own even on one line.
- **The file it names**: a string that ends in `.json` (as for a manifest, [Files in
  scope](#files-in-scope)), a path from the plugin's folder read as a legacy manifest's path,
  joins `{copilot-plugin: mcp-servers}`, and is read as a file a manifest names: with comments
  and in the bare format.
- **When Copilot CLI uses them**: for a source folder that is there, holds a legacy plugin, or
  no manifest at any of the four locations, and ships no MCP configuration of its own: no
  `.mcp.json`, `.github/mcp.json` or manifest `mcpServers`. Not for an Agent Plugins plugin,
  nor a folder whose manifest Copilot CLI installs no plugin by (the plugin model,
  [docs/copilot-plugins.md](copilot-plugins.md)). The entry makes the named file of the kind
  only then; a glob of the kind, such as `**/mcp.json`, or another manifest that names it, can
  make it one of the kind whatever the entry. The
  `copilot` host's `host.copilot.plugin-marketplace-all-tools` reads an entry's inline servers
  only then, or when its source is an object; the pack reads those of every entry, as they are
  written in the file whichever plugin a host uses them for, as
  `security.mcp-literal-credential` reads every server a file writes, also in an entry's list
  of paths and server maps, Claude Code's form, read as a Claude Code manifest's list is.

### Claude Code's merge of a plugin's sources

Issue #442. The [manifest reference](https://code.claude.com/docs/en/plugins/manifest-reference#mcpservers),
`mcpServers`: "Claude Code loads `.mcp.json` at the plugin root first, then each declared shape
in order. A server name declared later replaces an earlier one." A shape is a `.json` file path
("Reads the file as an `mcpServers` map"), an MCP bundle path or URL, or an inline map. The
[marketplace reference](https://code.claude.com/docs/en/plugins/marketplace-reference#entry-and-plugin-json),
"How an entry combines with plugin.json": with no `plugin.json`, "the entry is the manifest regardless of
`strict`" and its `mcpServers` applies; with one, "Entry `mcpServers` ... don't apply". Each
entry of a marketplace that adds a plugin is a way to install it, so one plugin can be installed
with different servers.

Not documented: what a later source that Claude Code cannot read, or a definition it does not
load, does to an earlier one. Claude Code 2.1.357 was observed on 2026-12-30 (`claude
--plugin-dir <plugin> mcp list`, and `claude plugin marketplace add` and `claude plugin install`
for a marketplace entry, each in a scratch home): a later file's or inline map's server replaced
the earlier one of its name; an inline map before a path stayed when the file did not declare its
name; a named file in the bare format was read, and one with a top-level `mcpServers` was read
under it only; a later file that is missing, is not JSON, has a comment or a trailing comma, or
whose `mcpServers` is no object replaced nothing, nor did a definition with no `command`, an empty
one, `args` that is not a list of strings, `env` with a number, or a `url` with no `type`, while
one with an unknown key, or a `type` of `http`, `sse` or `ws` and a `url`, did; a path
without `./` or a number in the list, or an inline server with no `command`, loaded no server of
the plugin; a path with a `..` name that stays in the plugin, such as `./sub/../b.json`, or
`./../p/b.json` for the plugin `p`, loaded its file; with no `plugin.json`, an entry's list
merged as a manifest's does, after the
plugin's `.mcp.json`, and with one, the entry's `mcpServers` was not used. Copilot CLI 1.0.129
(`copilot --plugin-dir <plugin> mcp list --json`) loaded a plugin's `.mcp.json` and not the
servers its `.claude-plugin/plugin.json` declares, inline or in a named file.

The pack reads what a file declares for any host, so a server leaves `security.mcp-unpinned-package`
only when no host loads it. The design follows the pages, and the observations where they are
silent, and where unsure it keeps the server:

- **An installation**: a plugin's own `.claude-plugin/plugin.json`, if Claude Code installs the
  plugin by it (a `name` that keeps the name rules, README, `plugin-skills: claude-code`); for
  a plugin with no `plugin.json`, each entry of a `.claude-plugin/marketplace.json` that adds
  the plugin (the plugin model of [Files in scope](#files-in-scope)), if the plugin's folder is
  there, and the marketplace file repeats no key. A `plugin.json` that Claude Code installs no
  plugin by leaves no installation: the entries do not stand in for it.
  Its sources are the members of its
  `mcpServers`, in order: an inline map, or a file a path names, as `{claude-plugin:
  mcp-servers}` finds it, read as strict JSON, with no key repeated, under `mcpServers` if the
  file has the key, else in the bare format; a file named twice, by one path or two, counts at
  its last place. A bundle, a URL, or a path out of the lint root gives no server, and a path
  through links stands for the file it leads to, which replaces nothing where a folder of the
  path resolves out of the plugin ([Links in a named
  path](#links-in-a-named-path)). A file whose servers the pack
  reads otherwise (one with `servers` and no `mcpServers`), whose top-level members Claude
  Code reads and the pack does not, and one a path out of the path rules names, such as
  `./x/../s.json` or `./../p/s.json` from `p`, which Claude Code 2.1.357 was observed to load
  though the manifest reference says such a path is not read, give servers that load but
  replace nothing. The plugin's `.mcp.json` comes first, so it replaces nothing.
- **A replacement**: a later definition of the name that Claude Code loads: a non-empty string
  `command`, with `args` a list of strings and `env` an object of strings if given, and a
  `type` that is left out or is `stdio`; or a `type` of `http`, `sse` or `ws`, a non-empty
  string `url`, and `headers` an object of strings if given.
- **Left out**: a server of a file that an installation loads, which, in each installation that
  loads it, a later source replaces. A server that one installation keeps is read, as is one no
  installation loads, such as one of a manifest Claude Code does not install a plugin by, or of
  an entry of a marketplace file it does not read.
- **Kept whatever Claude Code replaces**: a server of a file named `.mcp.json`, `mcp.json` or
  `mcp-config.json`, the names of the kind's globs, which a host reads on its own (Claude Code
  and Copilot CLI a project's `.mcp.json`, and Copilot CLI a plugin's, as observed), of a file
  that a Copilot CLI or Codex manifest or marketplace entry names, which that host loads, and
  the object of servers in the manifest Copilot CLI reads for a plugin, which it loads unless
  the manifest's `$schema` names Agent Plugins.

`security.mcp-literal-credential` still reads every server a file writes.

### A named file called plugin.json

Issue #440. A manifest's `mcpServers` may name a file called `plugin.json`, such as
`"mcpServers": "./config/plugin.json"`. The pages give such a file no role by its name: Claude
Code's [manifest reference](https://code.claude.com/docs/en/plugins/manifest-reference#mcpservers)
says a `.json` file path "Reads the file as an `mcpServers` map", and Copilot CLI's
[plugin reference](https://docs.github.com/en/copilot/reference/copilot-cli-reference/cli-plugin-reference#component-path-fields)
says "Path to an MCP configuration file". Copilot CLI also reads a `plugin.json` at a plugin's
root as its manifest ("File locations"), and any folder may be a plugin's root, so one file
may hold both roles.

Observed on 2026-12-30, each in a scratch home, with a manifest that names
`config/plugin.json`: Claude Code 2.1.357 (`claude --plugin-dir <plugin> mcp list`) and Copilot
CLI 1.0.129 (`copilot --plugin-dir <plugin> mcp list --json`) loaded its server in the bare
format, and under `mcpServers` beside an Agent Plugins `$schema` and a `name`; neither loaded a
server of one with a comment, or of one with `servers` only. In Claude Code, such a file later in
a manifest's list, in the bare format (also with a string `name` beside the server) or under
`mcpServers` with an Agent Plugins `$schema`, replaced an earlier file's server of the name, and
a later file's server replaced that of such a file with an Agent Plugins `$schema`.

The design reads a file by each role it has, not by its name:

- **A named file**: a `plugin.json` that a manifest or a marketplace entry names in `mcpServers`
  (`{<host>-plugin: mcp-servers}`) is read as any file a manifest names, as JSON with comments,
  whatever its `$schema`: by the pack when any host names it, under `mcpServers`, else under
  `servers`, else in the bare format; by the `copilot` host's `mcp-config` rules when Copilot
  CLI names it, under `mcpServers`, else in the bare format.
- **A manifest**: it is read as a plugin manifest too, for its inline servers under
  `mcpServers`, as before; a host's manifest kind, such as `plugin-manifest`, reads it in this
  role only, as JSON. A server that both roles read is one server for a rule; two kinds of a
  host still report it each under its own rule, as before, such as an inline server with
  `"tools": ["*"]` of a legacy manifest that Copilot CLI also names, under
  `host.copilot.mcp-all-tools` and `host.copilot.plugin-manifest-all-tools`.
- **Claude Code's merge**: such a file, later in a list, replaces a server as any named file
  does, so the server that replaces it is the one the pack reads. Its own servers under
  `mcpServers`, which Copilot CLI may load as a manifest's, stay whatever replaces them, unless
  its `$schema` names Agent Plugins: Copilot CLI loads no inline server of such a manifest.

A `plugin.json` that no manifest names is read as before: as a manifest, strict JSON, with
inline servers only.

### Links in a named path

Issue #441. A manifest's `mcpServers` path can go through a folder link, such as
`./alias/s.json` with `alias -> .`, or `./dir/s.json` with `dir -> ../elsewhere`. The pages:

- Claude Code's [manifest reference](https://code.claude.com/docs/en/plugins/manifest-reference#containment-and-existence),
  "Containment and existence": "Every component path must resolve inside the plugin root". Its
  [plugin loading page](https://code.claude.com/docs/en/plugins/loading#paths-that-escape-the-plugin-directory)
  rejects "A symlink that leads outside the plugin, other than links between plugins within one
  marketplace"; the [marketplace page](https://code.claude.com/docs/en/plugins/host-marketplace#share-files-within-a-marketplace-with-symlinks)
  says that when Claude Code copies a plugin into its cache, a link that resolves within the
  plugin is kept, one elsewhere in the marketplace is dereferenced, and one outside it is
  skipped; and the [error reference](https://code.claude.com/docs/en/errors#path-escapes-plugin-directory)
  says that for a plugin of a local marketplace, a file inside the marketplace is accepted.
- Copilot CLI's [plugin reference](https://docs.github.com/en/copilot/reference/copilot-cli-reference/cli-plugin-reference#component-path-fields)
  says nothing of links.
- Codex's source checks the path's text only: it must start with `./`, have no `..` name and
  stay under the plugin root as joined, and then the file is read through the OS, which follows
  links ([`manifest.rs#L440-L458`](https://github.com/openai/codex/blob/rust-v0.166.0/codex-rs/core-plugins/src/manifest.rs#L440-L458)
  and [`#L607-L658`](https://github.com/openai/codex/blob/rust-v0.166.0/codex-rs/core-plugins/src/manifest.rs#L607-L658)).

Observed on 2026-12-30, each in a scratch home, with a manifest that names one path, the
plugin in a folder of a tree, and the tree in a scratch folder: Claude Code 2.1.357 (`claude
--plugin-dir <plugin> mcp list`, and `claude plugin marketplace add <tree>` and `claude plugin
install` with a `.claude-plugin/marketplace.json` at the tree's root, which loads the plugin in
place) and Copilot CLI 1.0.129 (`copilot --plugin-dir <plugin> mcp list --json`, with a root
`plugin.json`):

| The path goes through | Claude Code, `--plugin-dir` | Claude Code, local marketplace | Copilot CLI |
|---|---|---|---|
| `alias -> .`, a link to the plugin's own folder | loads | loads | loads |
| a folder link to another folder of the plugin | loads | loads | loads |
| a folder link out of the plugin into the tree | loads | loads | loads |
| the same, to a file link back into the plugin | loads | loads | loads |
| the same, to a folder link back into the plugin | loads | loads | loads |
| a folder link out of the tree | loads | does not load | loads |
| the same, to a file link back into the plugin | loads | loads | loads |

In Claude Code, a later path through `alias -> .` replaced an earlier file's server of the
name, and with `["./a.json", "./b.json", "./alias/a.json"]` the server of `a.json` loaded: one
file named again by another path counts at its last place.

Copilot CLI 1.0.129 installed from a local marketplace (`copilot plugin marketplace add
<tree>`, `copilot plugin install`, which loads the plugin in place) loaded a manifest's path in
the cases above as with `--plugin-dir`, also through a folder link out of the tree, but not a
marketplace entry's path whose file resolves out of the plugin: "Ignoring
marketplace.mcpServers for plugin "p": path "dir/s.json" resolves outside the plugin source
directory via a symlink". It loaded an entry's path through `alias -> .`, and one through a
folder link out of the plugin to a file link back into it.

So the hosts resolve a manifest's path as the OS does, following each link, and the pages'
containment does not hold for a server file path in these versions, short of a link out of a
local marketplace; a Copilot CLI marketplace entry's path must end inside the plugin. The
design:

- **One file, many paths**: a named path stands for the file it resolves to, looked up as the
  walk reads a file, so no name outside the lint root is looked up. The pack reads that file at
  each path ending in `.json` that the walk lists it at inside the plugin (for a Copilot CLI
  marketplace entry, below the marketplace's folder), such as at `p/s.json` for `./alias/s.json`
  (the walk does not enter a link back up the tree), or at both `p/dir/back.json` and
  `p/s.json` where `dir/back.json` leads back to `p/s.json`. A manifest's path whose file is
  outside the plugin but inside the lint root is read where the walk lists it in the plugin
  (`p/dir/s.json`); a Copilot CLI marketplace entry's path is read only where its file
  resolves inside the plugin, as Copilot CLI ignores it otherwise, and a dangling link it
  names is reported as `repo.not-checked` only where its folder does.
- **Not out of the lint root**: a link out of the lint root is never followed, whatever it leads
  to, as for every file ([README](../README.md#files-it-checks)): the walk reports it as
  `repo.not-checked`, and a path through it names no file, even one whose link leads back.
- **Claude Code's merge** ([Claude Code's merge of a plugin's sources](#claude-codes-merge-of-a-plugins-sources))
  knows a file by where its path leads, so a file named twice by two paths counts once, at its
  last place, and a server that a later path through a link replaces is the one the pack reads
  where the walk lists that file. A later file replaces only by a path each folder of which,
  and the file, resolves inside the plugin, as Claude Code keeps a link in its copy of a plugin
  by where the link resolves (the marketplace page above). The merge does not know which
  marketplace, if any, installs the plugin, and Claude Code does not load a file through a
  folder that resolves out of the plugin from a marketplace that does not hold that folder
  (the pages above; the local marketplace of the table held it). So such a file, even where
  it leads back into the plugin, gives servers that load but replace nothing, which keeps the
  earlier server; and the walk may list such a file only outside the plugin, where the pack
  does not read it as a named file.

The path rules of each host still decide by the path's text, as before.

### Where the rules live

The pack's principle ([docs/security-rules.md](security-rules.md#principles)): "A pack rule
reads file content that any host loads. A rule whose effect depends on one host belongs in
that host's profile."

- An unpinned launcher depends on the launcher, not on the host that starts it. So
  `security.mcp-unpinned-package` is a pack rule, on the `mcp-config` kind, opt-in with the
  pack.
- A credential written in `env` or `headers` is one whatever host reads the file, and Copilot
  CLI, VS Code and the Agent Plugins specification ask not to write one
  ([Variable references](#variable-references)). So
  `security.mcp-literal-credential` is a pack rule too.
- `"tools": ["*"]` means "all tools" only in Copilot's format: Copilot CLI and the portable
  format VS Code reads for the Copilot harness. So the rule is the `copilot` host's. Its
  `mcp-config` entry checks the files Copilot CLI reads, `**/.mcp.json`,
  `**/.github/mcp.json`, `**/.copilot/mcp-config.json` and `{copilot-plugin: mcp-servers}` (an
  entry's `paths` take a kind's items too), under `mcpServers` or in the bare
  format (in a `.mcp.json`, a `.github/mcp.json` or a file a manifest names), not
  under `servers`, which Copilot CLI does not support; an Agent Plugins `mcp.json` has no
  `tools` field, and `.vscode/mcp.json` is not read, unless a legacy manifest or a marketplace
  entry names it. The inline servers of a legacy manifest
  are checked by the `plugin-manifest` kind, which is the manifest Copilot CLI reads, under its
  own id, since one id checks one kind; those of a marketplace entry by the
  `plugin-marketplace` kind, under `host.copilot.plugin-marketplace-all-tools`.
- A workspace file that Copilot CLI cannot read is ignored: "The CLI ignores the current
  contents of a file it cannot read or that has invalid syntax or an invalid top-level
  structure." So the `copilot` entry reports such a file as `host.copilot.mcp-config-json`, as
  its `plugin-manifest` kind does for a manifest.

### Rules

| Rule | Severity | Reports |
|---|---|---|
| `security.mcp-unpinned-package` | warning | a server whose `command` starts a package launcher (`npx`, `npm exec`, `bunx`, `pnpm dlx`, `yarn dlx`, `uvx`, `uv tool run`, `pipx run`, `dnx`), also inside a shell's command string, on a package spec that names no exact version, or a Git source with no ref, or that starts `docker run` or `podman run` on an image with no digest |
| `security.mcp-literal-credential` | warning | a value of a server's `env`, `headers` or `http_headers` (Codex's name for headers) that holds a credential as written, not a variable reference ([A credential in env or headers](#a-credential-in-env-or-headers)) |
| `host.copilot.mcp-all-tools` | info | a server whose `tools` list holds `"*"`, in a file Copilot CLI reads |
| `host.copilot.plugin-manifest-all-tools` | info | the same, inline in the plugin manifest Copilot CLI reads |
| `host.copilot.plugin-marketplace-all-tools` | info | the same, inline in an entry of the marketplace file Copilot CLI reads, that Copilot CLI uses ([A marketplace entry's servers](#a-marketplace-entrys-servers)) |
| `host.copilot.plugin-marketplace-json` | warning | the marketplace file Copilot CLI reads is not a JSON object |
| `host.copilot.plugin-marketplace-duplicate-key` | warning | the marketplace file Copilot CLI reads repeats a key; its entries name no file here |
| `host.copilot.mcp-config-json` | warning | a file Copilot CLI reads that is not a JSON object, with or without comments and trailing commas |

`mcp-unpinned-package` is a warning, as the pack's other rules that run code a reviewer cannot
read are. `mcp-all-tools` is info: the docs give `["*"]` as the default and the example, and a
tool call still asks for approval unless the session allows it; the finding shows a reviewer
what the server may do, and does not fail a run with the default `--fail-on error`.
`mcp-literal-credential` is a warning, as the hosts' pages ask not to commit a credential, and
the user's step is to revoke it and replace it with a reference.

#### How a launcher is read

The check reads `command` by its base name, without `.exe` or `.cmd`, and `args` as the
launcher reads them:

- `npx`, and `npm` with `exec` (or its alias `x`) first. `--package` (and `-p`, for `npx`
  only; in `npm` it is `--parseable`), `--call`/`-c`, `--workspace`/`-w`, `--registry`,
  `--userconfig`, `--globalconfig`, `--prefix`, `--cache`, `--node-options`,
  `--script-shell`, `--loglevel` and `--allow-scripts` take a value, as the npm page and
  Copilot CLI's "Private npm registry" section list; `-y`/`--yes`, `--no`, `--no-install`,
  `--ws`/`--workspaces`, `--include-workspace-root`, `--prefer-online`, `--prefer-offline`,
  `--offline`, `-q`/`--quiet`, `--silent`, `--strict-allow-scripts` and
  `--dangerously-allow-all-scripts` are flags. npm takes "any npm config value", most with a
  value, so after another option the next argument may be its value: then no positional
  argument is read as a package. `npx` reads options up to the first positional argument, and
  passes what follows to the command; it reads no value after an npm Boolean option, so in
  `npx --yes false ...` the package is `false`, but reads a following `true` or `false` as the
  value of `--no`, which it expands to `--no-yes`
  ([`npx-cli.js`](https://github.com/npm/cli/blob/7acc37758c66bd6c7fb04d80e21b61c2e886a71a/bin/npx-cli.js)
  puts `--` before the first argument that is neither an option nor the value of one, and takes
  a value only after an option that is not an npm Boolean one). `npm exec` reads them anywhere
  before `--` ("npm will parse the `--package` option first"), and a following `true` or
  `false` as a flag's value. The packages are the `--package` values, else the first
  positional argument; with `--call` and no `--package`, none. With `-h`, `-H`, `-?`, `--help`
  or `--usage`, npm prints the usage, with `-v` or `--version` its version, and with
  `--versions` it runs `npm version`, and runs no command
  ([`lib/npm.js`](https://github.com/npm/cli/blob/7acc37758c66bd6c7fb04d80e21b61c2e886a71a/lib/npm.js);
  the `usage`, `version` and `versions` definitions of `@npmcli/config`), so none is read.
  Each is a Boolean setting, read as
  [nopt](https://github.com/npm/nopt/blob/9c341d2f1f166e8856a913ad111142f2319ff8f4/lib/nopt-lib.js) reads one: the last value
  given counts, any value but `false` turns it on (`--usage=1`), and `--no-usage` turns it
  off; each `no-` of the name, in any case, turns the value over, so `--no-no-usage` turns it
  on, as `--usage` does, and the name may follow one dash (`-usage`).
- `uvx`, and `uv` with `tool run` first: options come before the command. The options that
  take a value are those the CLI reference lists for `uv tool run` with a value, such as
  `--from`, `--with`/`-w`, `--python`/`-p` and `--index`; a short option's value may be
  attached (`-whelper`). The packages are the `--from` value, else the command, and each
  requirement of each `--with` value, a list split at each comma before a name (not one inside
  `[extras]` or before a version clause). A `--from` value or a command that names a Python
  interpreter is no package: uv reads `python` or an implementation's long name (`cpython`,
  `pypy`, `graalpy`, `pyodide`), in any case, alone, with `@<version>`, or followed by a
  version request of the page's formats (`3.12`, `>=3.12,<3.13`, `3.13t`, `3.12.0d`,
  `3.13+freethreaded`), a version with a minor part also with a PEP 440 pre-release
  (`3.13rc1`, `3.13-rc1`, `>=3.13rc1`), and a specifier's version also with a post- or
  dev-release (`>=3.13.dev0`), after any whitespace (`python >=3.12`); a variant only right
  after the last digit, so `python3.13rct` is a package, as
  [`PythonRequest::try_from_tool_name`](https://github.com/astral-sh/uv/blob/26bb5c78b06c26b55bf29f766eeb5ab703ad0f1d/crates/uv-python-types/src/request.rs)
  reads a tool name; any other name, such as `python-lsp-server` or `cp312`, is a package.
  Help or the version, also in a cluster of short options before any option that takes a
  value (`-vh`), prints it and runs nothing, so none is read.
- `bunx`, and `bun` with `x` first: as `npx`, options up to the package ("The `--bun` flag must
  occur _before_ the executable name"); `-p`/`--package`, `--cwd`, `--env-file`,
  `--minimum-release-age` and `--registry` take a value, the page's other flags do not, nor do
  `-b` (`--bun`), and npm's `-y`/`--yes` and `--no`/`-n`, which bunx's parser
  ([`bunx_command.rs`](https://github.com/oven-sh/bun/blob/dab3439b1193/src/runtime/cli/bunx_command.rs))
  takes as flags. The packages are the `--package` values, else the first positional argument.
- `pnpm dlx`, `pnpx` and `pnx` (the page's aliases): `--package`, `--allow-build`,
  `--minimum-release-age`, `--minimum-release-age-exclude`, `--cpu`, `--os` and `--libc` take a
  value; `--shell-mode`/`-c` and `--silent`/`-s` are flags. The packages are the `--package`
  values, else the first positional argument, which pnpm installs in shell mode too
  ([`dlx.ts`](https://github.com/pnpm/pnpm/blob/v10.0.0/exec/plugin-commands-script-runners/src/dlx.ts):
  `opts.package ?? [command]`).
- `yarn dlx`: `-p`/`--package` takes a value and `-q`/`--quiet` is a flag; the packages are the
  `--package` values, else the command.
- After an option the lists above do not know, as for npm, no positional argument is read as a
  package.
- `pipx run`: options come before the app (`app ...`, the rest of the line); `--spec`,
  `--with`, `--python`, `--python-args`, `--fetch-python`, `--index-url`/`-i`, `--pip-args`,
  `--cooldown` and `--backend` take a value, as the CLI reference lists them. The packages are
  each `--with` value and the last `--spec` value, else the app, which pipx reads as a
  requirement ([`run.py`](https://github.com/pypa/pipx/blob/main/src/pipx/commands/run.py)),
  unless it ends in `.py` or is a URL, or `--path` or `--pypackages` asks for a local one;
  pipx also runs a local file of any other name, which the check, reading no file, reports as
  a package. With no app, which pipx refuses, or after an option the reference does not list,
  none is read.
- `dnx`, and `dotnet` with `tool execute` (or its alias `tool exec`) or `dnx` first: the first positional argument is the
  package, `<id>[@<version>]`; options may come before or after it, up to `--`, and the page's
  `--source`, `--add-source`, `--configfile`, `--framework`, `-a`/`--arch` and
  `-v`/`--verbosity` take a value, as does `--version`, which the SDK's command reads as the
  version of a package with none; a value may follow a space, `=` or `:`
  ([System.CommandLine](https://learn.microsoft.com/en-us/dotnet/standard/commandline/syntax#option-argument-delimiters)).
- `docker run` and `podman run`, also as `container run`: both read options up to the image,
  the first positional argument. The options that take a value are those of the `docker run`
  reference's options table whose type is not `bool`, with the aliases it hides (`--net`,
  `--net-alias`, `--dns-opt`, registered with a value in
  [`opts.go`](https://github.com/docker/cli/blob/58061ce5aee82acd508c2d43605dbd7b18fb05de/cli/command/container/opts.go)),
  and those of the `podman run` man page written `**--name**=*value*`; short flags may be
  clustered (`-it`), and a short option's value may be attached (`-p8080:80`). Help, and
  Podman's `--rootfs`, which runs a folder, not an image, read no image, unless given a false
  value (`=false`, `=0`, `=f`, as Go reads a boolean); Podman's local transports
  (`oci-archive:` and the like) are no registry image, `docker://` is one,
  while for Docker such a prefix is an image name with a tag. The first of several name
  components is the registry host when it has a `.` or a port, is `localhost`, or has an
  upper-case letter, as docker's `splitDockerDomain` reads a name. After an option the lists
  do not know, no image is read.
- A shell's command string: `sh`, `bash`, `zsh` or `dash` with `-c` (also in a cluster such as
  `-lc`, with `-o <option>` read as an option and its value) runs the first argument after its
  options as a command ([`sh`](https://pubs.opengroup.org/onlinepubs/9799919799/utilities/sh.html));
  `cmd` with `/c` or `/k`, after its other switches, runs the rest of its arguments. The string
  is read as the server's `command` and `args` when it is one simple command: for a POSIX
  shell, words as `shlex` splits them with POSIX rules, with nothing for the shell to expand or
  run first (no `|`, `&`, `;`, `<`, `>`, `(`, `)`, `$`, backquote, backslash, `*`, `?`, `[`,
  `{`, `}`, `!` or line break outside quotes, no `$`, backquote or backslash inside double
  quotes, no `#` or `~` that starts a word, no reserved word such as `if` or `time` first),
  after `exec` and the variables set for the command (`NAME=value`); for `cmd`, arguments with
  none of the characters its page names special for `/c` (`& < > ( ) @ ^ |`, `@` only before
  the command), no `%` or `!` of a variable, and no quote: one argument split at its spaces,
  which a host quotes and `cmd` unquotes (its page: "If the first character is an opening
  quotation mark, it's stripped along with the closing quotation mark"), or several, each one
  word, when the first, the command, has no space. A POSIX shell given `-n` or `-o noexec`
  only reads the string and runs nothing, so it is not read. A string in another form that
  names a launcher, such as `cd /srv && npx -y <package>` or `npx -y "$PKG"`, or a launcher more
  than 8 shells deep, is reported as `repo.not-checked` (an error) on its line:
  `server '<name>': the sh -c string names a package launcher in a form the
  mcp-unpinned-package check does not read`. Whether such a string names a launcher is read
  after taking out what the shell takes out of a word (quotes, a POSIX shell's backslashes and
  line continuations, cmd's `^`), so `"do"cker run` names `docker run`. A check that could not
  read what it reads must not pass, as for every check (`repo.not-checked`); the finding does
  not guess the package, nor whether the launcher's name is a command there: `echo npx > log`
  is reported too. A string that names no launcher is not reported in any form.

A package spec is reported when:

- an npm spec names a registry package, as `name` or `@scope/name`, and no version, or a
  version that is not one exact semantic version as npm reads it loosely (`=v1.2.3` is exact),
  such as `latest`, `^1.2.0`, `~1.2.0` or `next`; `name@<spec>`, and an alias
  `name@npm:<spec>`, are read as the inner spec;
- a Python requirement names a package and no version, a version that is not exact
  (`>=1.0`, `(>=1.0)`, `~=1.2`, `==1.*`), or, in the command position, `@latest`; `==` with a
  version and `===` are exact, as is `@<version>`;
- a Git source has no ref: `github:owner/repo`, `owner/repo`, `git+https://...` with no `#ref`
  (npm; a `#path:` folder or a `#semver:` range is no ref, a `#semver:` exact version is) or no
  `@ref` (uv, pipx);
- a NuGet package (`dnx`) has no version, or a version range, such as `2.*` or `[1.0,2.0)`:
  the SDK reads a bare version, of one to four numbers with a release label, as exact
  ([`VersionRangeUtilities.cs`](https://github.com/dotnet/sdk/blob/f3f4919724e5d54a0c42983848e9f124eb84e8cc/src/Cli/dotnet/Commands/Tool/Install/VersionRangeUtilities.cs):
  "interpret 'bare' versions as NuGet exact versions"), as is a range of one version
  (`[1.2.3]`, or equal inclusive bounds, `[1.2.3,1.2.3]`);
- an image reference names an image in a registry, with or without a tag, and no digest:
  `owner/image`, `owner/image:latest`, and `owner/image:1.2.3` too
  ([An image's tag](#an-images-tag)).

Other specs are not reported: a path, an archive (`.tgz`, `.whl` and the like, with or without
a folder), a URL, a Git source with a ref (a branch, a tag or a commit; a branch is not told
apart), a spec with a `$` substitution, whose value is not in the file (`${VERSION}`), or text
that is no package spec; of images, one with a digest (`owner/image@sha256:...`, with or
without a tag), an image ID (64 hexadecimal digits), podman's local transports
(`oci-archive:`, `dir:` and the like), and a reference docker refuses, such as one with an
upper-case name.

#### An image's tag

The existing reading counts `pkg@1.2.3` as pinned: the registries do not take a version's
files again (npm's [`npm unpublish`](https://github.com/npm/cli/blob/7acc37758c66bd6c7fb04d80e21b61c2e886a71a/docs/lib/content/commands/npm-unpublish.md):
"that specific name and version combination can never be reused"; PyPI's
[publishing troubleshooting](https://docs.pypi.org/publishing/troubleshooting/): "PyPI does
not allow for a filename to be reused"; NuGet's
[package creation guide](https://learn.microsoft.com/en-us/nuget/create-packages/creating-a-package-msbuild):
"Packages are immutable"), so the version names fixed content. A tag of an image does not, a
version tag included, and the Docker pages say so:

- [`docker image pull`](https://docs.docker.com/reference/cli/docker/image/pull/#pull-an-image-by-digest-immutable-identifier),
  "Pull an image by digest (immutable identifier)": "When using tags, you can `docker pull` an
  image again to make sure you have the most up-to-date version of that image. For example,
  `docker pull ubuntu:26.04` pulls the latest version of the Ubuntu 26.04 image", and pulling
  by digest "allows you to 'pin' an image to that version".
- [Building best practices](https://docs.docker.com/build/building/best-practices/#pin-base-image-versions),
  "Pin base image versions": "Image tags are mutable, meaning a publisher can update a tag to
  point to a new image."
- [`docker run`](https://docs.docker.com/reference/cli/docker/container/run/) pulls an image
  only when it is missing (`--pull`, default `missing`), so a machine that has the tag runs the
  image it pulled before, and another the image the tag names now: the registry and the cache
  decide, as for an unpinned package.

So an image is pinned only by a digest, or an image ID; a tag, `latest`, a version or any other,
is reported, and the finding shows it (`docker run owner/image:1.2.3`), so a reader sees that a
version tag was read. This departs from the analogy with `pkg@1.2.3` because the pages argue
otherwise; it is the reading of a reference, not of a version, so no tag is told apart.

#### A credential in env or headers

`security.mcp-literal-credential` reads each server the file writes, whether or not a host
loads it: under `mcpServers` and under `servers`, else in the bare format; inline in a plugin
manifest, in each object of its list, an Agent Plugins manifest's too; under `mcp_servers` in
TOML; each definition of a name in a manifest's list, and each server Claude Code replaces
([Claude Code's merge of a plugin's sources](#claude-codes-merge-of-a-plugins-sources)). A credential is in the file whether or not
a host starts the server it is written for. In each, it reads the values of `env`, `headers`
and `http_headers`, which Codex reads for headers in its `config.toml` and in a plugin's JSON
file alike, whose servers it reads into the same configuration
([`plugin_config.rs`](https://github.com/openai/codex/blob/cfbdbdcc4a6308425c91e70d30fca332f1bdd530/codex-rs/codex-mcp/src/plugin_config.rs)),
and reports a value that holds a credential as written:

- a credential's shape, anywhere in the value: a documented prefix, with no letter, digit or
  `_` right before it, then a random part:

  | Shape | Prefix, then the random part | Source |
  |---|---|---|
  | GitHub token | `ghp_`, `gho_`, `ghu_`, `ghs_`, `ghr_` or `github_pat_`, then 30 or more letters, digits or `_` | GitHub's token formats |
  | AWS access key ID | `AKIA` or `ASIA`, then 16 upper-case letters or digits, and no more | IAM's unique ID prefixes |
  | Slack token | `xox` and a letter (`xoxb-`, `xoxp-`), `xapp-` or `xwfp-`, then 10 or more letters, digits or `-` | Slack's token types |
  | `sk-` API key | `sk-` (such as `sk-ant-` or `sk-admin-`), then 20 or more letters, digits, `_` or `-` | Anthropic's API key page, OpenAI's admin key reference |
  | Supabase access token | `sbp_`, `sbp_oauth_` or `sbp_v0_`, then 30 or more letters or digits | Supabase's Management API reference, personal access tokens and CLI |
  | Context7 API key | `ctx7sk-`, then 30 or more letters, digits or `-` | Context7's API keys |

- in a header named `Authorization`, in any case, its credentials as RFC 9110 writes them
  (section 11.4): an optional scheme, such as `Bearer` or `Basic`, and a space, then a `token68`
  (section 11.2), the whole header, spaces at its ends aside. After `Basic`, the `token68` is
  base64 of text with a `:`, a user-id and a password as RFC 7617 (section 2) writes them, of
  any length; after any other scheme, or none, it is 16 or more characters and holds a random
  part. An `env` value that is the scheme `Bearer` or `Basic` and a `token68` is read the same
  way: mcp-remote's README passes an `Authorization` header through `env` as
  `"AUTH_HEADER": "Bearer <auth-token>"`.

A random part is what a placeholder lacks: a run of 8 or more letters and digits, between other
characters or the ends, that holds both a letter and a digit. A version in a prefix, such as
the `api03` of Anthropic's `sk-ant-api03-`, the `v1` of `sk-or-v1-` or the `1` of `xapp-1-`,
is too short to be one.

A reference holds no credential: before the shapes are read, each of the hosts' references
([Variable references](#variable-references)), `${VAR}`, `${env:NAME}`, `${input:id}` and
`$VAR`, is read as a `$`, which no credential holds, so the text on its two sides is not read
as one; `${VAR:-default}` is read as its default, which is written in the file, also when
`VAR` is `env` or `input`, as Claude Code reads `${input:-...}`. So
`Bearer ${TOKEN}` is not reported, nor `${input:<id>}` with no `:-` in its id
([Bounds](#bounds)), and a credential in a default is.

Placeholders. The hosts' examples write placeholders such as `YOUR-API-KEY`, which a user
fills in in a copy the review does not see. A value with no random part is read as a
placeholder: `ghp_` and 36 `x`, `sk-` and words, `Bearer YOUR_TOKEN`,
`Bearer replace-with-your-token`. A made-up value with letters and digits in a credential's
shape, as in a test fixture, is reported: its text does not tell it from a real one.

The finding is on the line of the key, and names only the field and the shape:
`headers value: credentials`, or `env value: a GitHub token`. It never shows the value, the
server's name or the key. A name is text the file chose, and it can hold the credential itself
or a part of it: a server named after its token, a key with the token inside it, or a short
Basic token that starts a longer name, which any preview of the name would show whole. Masking
names that pass as credentials cannot rule that out, and it hides ordinary names, such as
`Okta`, which decodes as base64 with a `:` in it. The line, which the finding gives, locates
the server and the key. Two findings that show alike, such as one credential written for two
servers, are two findings: each is told apart by its server and key, which only a digest
keeps.

#### Measured on literal credentials

Measured on 2026-12-29, linting with the six hosts and `rule-packs: [security]`, with this
change and without it, and comparing the findings; each finding of the rule was then read
against its file by its key and the value's shape (its length, its character classes and a
token prefix), never by printing the value.

- **The corpus** ([Corpus](#corpus)): the rule reports none of the 113 `env`, `headers` and
  `http_headers` values of its servers, and no finding comes or goes (178,491 findings either
  way). Its 9 `Authorization` headers are each a scheme and a variable reference.
- **Public samples**, since the corpus holds no true case: GitHub code search on 2026-12-29,
  each file fetched by its Git blob SHA and put at `<owner>__<repo>/<path>` in one tree per
  sample, as for [Codex's config.toml files](#measured-on-codexs-configtoml-files). The search
  API gives the first 1,000 results of a query; the `.mcp.json` sample is the union of two runs
  of its query, whose results differed.

| Sample (query) | Files | Values read | Reported |
|---|---|---|---|
| `.codex/config.toml` (`mcp_servers filename:config.toml`) | 604 in 591 repositories | 284 `env`, 18 `http_headers` | 5 |
| `.mcp.json` (`mcpServers filename:.mcp.json`) | 698 in 667 repositories | 288 `env`, 50 `headers`, 1 `http_headers` | 9 |
| `.vscode/mcp.json` (`servers filename:mcp.json path:.vscode`) | 788 in 788 repositories | 336 `env`, 113 `headers` | 11 |

No other finding comes or goes in any sample. Each of the 25 findings is a credential written
in the file, in the shape its detail names, on the reported line: 14 `Authorization` headers,
each `Bearer` and a value of 20 to 187 characters with letters and digits (such as a UUID, a
prefix and 32 random characters, or a JSON Web Token), and none a reference or a word; 5
Supabase access tokens (`sbp_` and 40 hexadecimal digits); 3 `sk-` API keys, 2 Context7 API
keys (`ctx7sk-` and a UUID) and a GitHub token (`ghp_` and 36 characters, 8 of them digits).
Precision is 25 of 25.

Not reported, as placeholders: 4 `Authorization` values in the `config.toml` sample (in one
demo repository, `Bearer` and words joined by `-`, three times; in a test fixture, `Basic` and
words) and the same words in its demo repository's `.mcp.json`; a `ghp_` value of 36 letters
and no digit in a scanner's test fixture; and in the JSON samples `Bearer` values of words or
of fewer than 16 characters, and `env` values in capitals and `_` that name the key to fill in.

The Supabase prefixes `sbp_oauth_` and `sbp_v0_` were added after this measurement; the
samples were not linted again with them.

### How the files enter the engine

- `kinds.yaml` gets `mcp-config`. A file of the kind is opened only when a selected rule
  reads it, as for every kind.
- `engine._parser` reads a file in the `mcp-config` role with the `jsonc` parser:
  `frontmatter.parse_json` on the text with each comment and each trailing comma replaced by
  spaces, so lines and columns stay where they are. The reader of VS Code's workspace
  settings, which already stripped comments, uses the same function. A `plugin.json` is read
  with the `json` parser, unless a manifest or a marketplace entry names it in `mcpServers`
  ([A named file called plugin.json](#a-named-file-called-pluginjson)), and a file whose name ends in `.toml` with the `toml` parser
  (`frontmatter.parse_toml`, [How a config.toml is read](#how-a-configtoml-is-read)).
- Three check types, `mcp-unpinned-package`, `mcp-literal-credential` and `mcp-all-tools`,
  read the parsed object. They are mapping checks: as for every such check, a file that does
  not parse gets
  `repo.frontmatter-unchecked` unless a rule of a selected host reports the error, as
  `host.copilot.mcp-config-json` does for the files Copilot CLI reads. That holds for the
  file's other kinds too: a `.mcp.json` that is not a JSON object and is also of a kind a
  repository rule reads gets the host's warning in place of the error, since the one error is
  reported once.
- A finding's line is the line of the package spec, of the `"*"`, or of the key whose value
  holds a credential; its detail names the server and, for a launcher, the launcher and the
  spec, such as `server 'docs': uvx markitdown-mcp`; for a credential, only the field and the
  shape, such as `env value: a GitHub token`.

### Left out

- **A credential by its name alone**, a value of no known shape under a name that reads as a
  credential (`TOKEN`, `SECRET`, `API_KEY` and the like). In the corpus, 111 `env` and
  `headers` values hold 35 such names; 33 of them are variable references, and the other two
  are not credentials: a flag (`..._DISABLE_IMPLICIT_TOKEN` set to `1`) and a path
  (`..._TOKEN_FILE`). The samples of
  [Measured on literal credentials](#measured-on-literal-credentials) add a secret manager's
  reference (`op://...`), a credential class name (`AzureCliCredential`), more paths, and
  placeholders. The values there that may be a credential of no known shape are few:
  passwords of 5 to 10 lower-case letters (MySQL, Postgres, RabbitMQ, a game server's RCON)
  and one value under a `..._SECRET` name in an example app, words and a UUID; whether any is
  in use cannot be told from the file. A long random value under any name is no better: those
  samples hold a UUID organization ID in a header, a SHA-256 digest and a wallet address in
  `env`.
- **Other credential shapes**, such as Google's `AIza`, GitLab's `glpat-`, npm's `npm_`,
  Hugging Face's `hf_` or Stripe's `sk_live_`: none is in the `env` or `headers` of the corpus
  or the samples. A JSON Web Token in an `Authorization` header is reported as its credentials.
- **A credential elsewhere in a server entry**, such as in `args` or in the query of a `url`:
  not read. The rule's shapes are in `args` 4 times in the samples (2 Context7 API keys in the
  `config.toml` sample, 2 Supabase access tokens after `--access-token` in the `.vscode/mcp.json`
  sample), in no `url`, and nowhere in the corpus. Codex's `oauth.client_secret`, where
  `codex mcp add --oauth-client-secret` stores a secret, is not read either; none of the 604
  `config.toml` files sets it.
- **Other launchers**: `uv run --with`, which installs a package for a script, a launcher behind
  another wrapper, such as `powershell -Command`, `wsl`, `mise x --` or `env`, and global
  options before a launcher's subcommand (`docker --context <name> run`, `pnpm --dir <dir>
  dlx`). The `config.toml` sample runs `uv run --with` once, on a range
  ([Measured on Codex's config.toml files](#measured-on-codexs-configtoml-files)).
- **A wildcard elsewhere**: the Codex page documents `enabled_tools` as a tool allow list and
  no wildcard for it; Claude Code's `.mcp.json` has no `tools` field.

### Bounds

The checks read a launcher's arguments as the pages above describe them; where they may
differ from the launcher:

- npm takes any of its configuration options, so after an npm option not in the lists above
  the check reads no positional argument as a package (`--package` values still count). A uv
  option that takes a value and is not in the list, such as one a later release adds, is read
  as a flag, so its value can be read as the package spec; a value that is no package spec,
  such as a path or a URL, is not reported.
- A version is exact by its text. An exact version still resolves its dependencies at install
  time, and a Git ref may name a branch.
- A file that a host does not read, such as a `.mcp.json` outside a project root, is checked
  as one it reads. Of Claude Code's merge of a plugin's servers
  ([Claude Code's merge of a plugin's sources](#claude-codes-merge-of-a-plugins-sources)), a
  server is left out only where the check can tell that every installation that loads it
  replaces it, and no other host loads its file: a later source the check does not read, such
  as a bundle, a URL, a path with a `..` name, which Claude Code 2.1.357 was observed to load
  though the manifest reference says it is not read (its file's servers count as loaded at
  that place, so a later source can still replace them), or a
  file that repeats a key, which it
  was observed to read with the last value, replaces nothing; and a definition replaces
  another only in the shapes observed to load. Claude Code's project scope, which also reads a
  plugin's `.mcp.json` when the plugin's folder is the project, and Copilot CLI's and Codex's
  reading of a plugin's own MCP files are read as a host reading the file on its own, by its
  name. A plugin that Claude Code loads no server of, as one whose list holds a path without
  `./`, is read as one that loads them. In a file that a host profile or a `kinds` glob of the
  config reads, a
  server is left out as Claude Code merges it unless the file is named `.mcp.json`, `mcp.json`
  or `mcp-config.json`.
- A file a manifest names is read as a `.mcp.json` is, with comments and in the bare format,
  which no host's page documents for it, and only when the path ends in `.json`: by the
  `security` pack when any host's manifest names it, by the `copilot` host's rules only when
  a Copilot CLI manifest does, so a file at another of Copilot CLI's paths, such as
  `.copilot/mcp-config.json`, keeps Copilot CLI's format there. A Copilot
  CLI path is read with the rules of its other component path fields, as the page gives none
  for `mcpServers`; with them, a Copilot CLI or Codex path that holds a backslash, names a
  drive or has a `..` name, even one that stays inside the plugin, is not read on any system,
  nor a Codex path that starts with `.//`, as for Codex skills
  ([docs/codex-plugins.md](codex-plugins.md)); a Claude Code path is read by its own rules,
  which name neither a backslash nor a drive. A manifest's path is followed through links as
  the hosts follow it, out of the plugin too (a Copilot CLI marketplace entry's must end
  inside the plugin), but never out of the lint root, though the hosts follow
  such a link too ([Links in a named path](#links-in-a-named-path)); a file outside a local
  marketplace's folder but inside the lint root, which Claude Code does not load from such a
  marketplace, is read. The named file is read at each path the walk lists it at inside the
  plugin whose name ends in `.json`, so one reached by two such paths can get a finding at
  each,
  and one the walk lists only outside the plugin, such as through a link to the folder above
  the plugin, which the walk does not enter, is not read as a named file. Paths to one file
  are matched by their names as spelled, as the walk reads every path, so on a file system
  that ignores case, a path through a link whose target spells a folder in another case is
  not matched to the file the walk lists. A named file
  called `plugin.json` is read in both roles with one reader, JSON with comments, so a server
  its manifest role reads, such as one of an `mcpServers` list, counts also where a comment
  keeps a host from reading it as a manifest; a host's manifest kind, such as
  `plugin-manifest`, still reads it as JSON, so one with a comment can get that kind's warning,
  such as `host.copilot.plugin-manifest-json`. The `mcpServers` of a
  Claude Code marketplace entry beside a `plugin.json` is read as a Copilot CLI entry's is: by
  the pack in every `.claude-plugin/marketplace.json`, by the `copilot` host only in the file
  it reads ([A marketplace entry's servers](#a-marketplace-entrys-servers)).
- The `copilot` host takes the inline servers of an entry whose source is an object, such as a
  GitHub repository, as used: whether that plugin ships an MCP configuration of its own, which
  would replace them, is in files outside the tree.
- Of a Copilot CLI marketplace entry's servers, where the reading may differ from Copilot CLI:
  a marketplace file in any folder of the lint root is read, whether or not a user adds it, as
  a plugin inside the root is taken as installed; an entry is read whether or not its fields,
  or the marketplace's `name` and `owner`, pass the CLI's validation, and `strict`, which the
  page does not explain, is not read; an entry's `mcpServers` list,
  Claude Code's form, is read by the pack only, as the page gives Copilot CLI a string or an
  object. Copilot CLI 1.0.129 was observed to load a named file called `servers.txt`, which
  the check does not read, as the page says "a JSON configuration file", and to load nothing
  from a named file with comments and trailing commas, which the check reads, as for a file a
  manifest names. The `plugin-marketplace` kind reads the file as JSON: one with comments, or
  that is not a JSON object, gets `host.copilot.plugin-marketplace-json`, a warning, when the
  `copilot` host is selected, as how Copilot CLI reads a marketplace file is not documented,
  also for a `marketplace.json` of other data, as the first location is a bare name; the pack
  reads it as JSON with
  comments, for the servers its entries declare inline, but the files its entries name are
  found only in a marketplace file that is JSON, with no key repeated in an object, as a
  manifest that repeats one loads none (#358). The `copilot` host tells its
  `plugin-marketplace` role from its `mcp-config` role by the reader, as a host's rules run
  once per reader: in a file named `marketplace.json` read as JSON, `mcp-all-tools` reads the
  servers of its entries only, also in a custom kind of a config's own `kinds` map, and a file
  of another name that a custom `plugin-marketplace` glob holds is read as any MCP file.
- A URL's user and password, a query (`?...`) and a fragment (`#...`), also in an npm Git
  shorthand such as `github:owner/repo?...`, are shown as `***` in a finding, as they can hold
  a token; a query or a fragment is masked to the end of the spec, tabs and line breaks
  included, which a URL parser drops; the rest of the spec is shown as
  written.
- Where this reading differs from a launcher's own parser, the check can report a spec the
  launcher does not install, or miss one. Such cases: an interpreter request in a spelling
  outside uv's documented formats, which uv's parser may read the other way
  (`python3.256`, a number above 255, is a package), and `pythonw`,
  which uv reads as Python on Windows only; a cluster of npm short options (`-yh`), read as one option the
  check does not know; and, before the package of `npx`, an option not in the lists above.
  After one with no `=value`, the check reads no positional package, while npx reads the next
  argument as the package when npm defines the option as Boolean; after another option, npx
  skips a next argument that does not start with `-` and goes on looking for the command, and
  npm then reads that argument as the option's value where the option's type takes it (after
  `--no-yes`, only `true` or `false`), else as the command. So after `--no` or a `--no-`
  option other than `--no-install`, such as
  `--no-yes`, npx goes on reading options past the next argument. The check reads a following
  `true` or `false` as the value of `--no` and of `usage`, `version` or `versions` after one
  or more `no-` (`--no-usage`, `--no-no-usage`, also after one dash: `-no-usage`), and stops
  at any other argument after them, which it reads as the package, so
  `npx -no-usage tsc --package=typescript@5.6.3` is reported as `npx tsc`, where npm installs
  the `--package` one, and an option past it is not read, so
  `npx --package=typescript --no-no-usage tsc --no-usage` is not reported, where the last
  option turns usage off. After another such option with no `=value`, it reads no positional
  package (`npx --no-yes false --package=some-mcp` is not reported), but it reads a
  `--package` before the first positional argument (`npx --no-yes --package=some-mcp
  some-bin`). npx also expands an alias
  given a value, such as `-h=false`, to `--usage false`,
  which leaves usage on, where the check reads it as off. nopt reads a value other than
  `true` or `false` given with `=` to a Boolean option, such as `--usage=1`, as a positional
  argument; the check reads no argument from it.
- A file named `plugin.json` that a `kinds` map gives the `mcp-config` kind, and that no
  manifest or marketplace entry names, is read as a
  plugin manifest, strict JSON with inline servers only: Copilot CLI reads a `plugin.json` at
  a plugin's root as its manifest, and any folder may be a plugin's root, so the name does not
  tell a manifest from another file. Such a file with comments gets `repo.frontmatter-unchecked`,
  as any file of the kind that does not parse.
- `pipx run` reads its options with Python's `argparse`, which also takes an unambiguous
  prefix of a long option (`--spe` for `--spec`); the check reads the names as written, so
  such a prefix is an option it does not know, and no package is read after it. `bunx`,
  `pnpm dlx` and `yarn dlx` take more options than their pages list, such as pnpm's
  configuration options; after one, no package is read.
- `docker run` reads a value after its hidden aliases `--net`, `--net-alias` and `--dns-opt`,
  and the check does too; another option it does not list is an option the check does not
  know, and no image is read after it. Podman resolves
  a short name, such as `owner/image`, through the registries in `registries.conf`, so which
  registry gives the image is not in the file either; it is reported as any image with no
  digest.
- A shell string is read only in its simple forms ([How a launcher is read](#how-a-launcher-is-read)).
  A POSIX shell reads its options as the check does only for the flags and options listed;
  after another long option, the string is not read and nothing is reported. `cmd`'s page also
  asks for quotes around ``[ ] { } = ; ' + , ` ~``, which the check reads as part of a word:
  the page does not say what `/c` does with them unquoted. How a host joins `args` into a
  Windows command line is not documented;
  the check reads one argument with spaces after `/c` as cmd unquotes it, and several as
  separate words when the first has no space, as a host quotes an argument with spaces and
  `cmd` strips no quote when the line does not start with one; it reads any other mix as not
  one simple command. A launcher behind a wrapper word in a simple string, such as
  `env FOO=1 npx ...` or `nohup npx ...`, is not read, as for a server whose command is that
  wrapper. In a string that is not read, a launcher whose words something other than space
  separates, such as a redirection (`docker 2>/dev/null run ...`), is not found, so that
  string is not reported.
- `security.mcp-literal-credential` reads a JSON file as its reader gives it: of a key that one
  object repeats, such as a server's name or an `env` name, only the last value, which is the
  one JSON readers keep; and in the bare format a server named `mcpServers` or `servers` is
  read as that key's map of servers. A credential in such a value is not reported.
- `security.mcp-literal-credential` reads the text after the first `:-` in a reference as its
  default, whatever comes before it; it does not tell the hosts apart. So a VS Code
  `${input:<id>}` whose id holds `:-`, such as
  `${input:profile:-<text>}`, is reported when `<text>` holds a credential, though VS Code
  reads the whole reference as an input's id.

## Corpus

Method: `scripts/corpus.py --slow` cloned the 32 repositories of `scripts/corpus.yaml` at
their pinned commits; each was linted with `--hosts copilot` and a config with
`rule-packs: [security]`, and every finding of the new rules was read by hand against the
file.

What the corpus holds: 314 `.mcp.json` paths (293 with `mcpServers`, 19 in the bare format,
one empty file and one link that leaves its repository), 157 `mcp.json` files (153 with
`mcpServers`, 4 with `servers`), 17 manifests with inline `mcpServers`, and 524 server entries.
Their commands start `npx` 70 times and `uvx` 13 times; no entry starts `npm exec`,
`uv tool run`, `pipx`, `bunx`, `pnpm` or `yarn`.

### Corpus findings

`security.mcp-unpinned-package` reports 46 servers in 7 repositories: 37 through `npx` and 9
through `uvx`; 27 name no version, 12 `@latest`, 3 a range and 4 a Git source with no ref. Each
is the pattern the message names: precision 46 of 46. The other `npx` and `uvx` servers name an
exact version, such as `@azure/mcp@4.0.0-beta.12`, `since-cutoff==0.5.0`, an alias
`<name>@npm:<package>@0.16.9`, or a Git source with a ref (`github:<owner>/<repo>#v1.3.0`).
Two entries that run `uvx` inside a shell string were not read before #431
([More launchers](#more-launchers)).

| Repository | File | Line | Server: launcher and spec | Why |
|---|---|---|---|---|
| anthropics/claude-plugins-official | `external_plugins/firebase/.mcp.json` | 4 | `server 'firebase': npx firebase-tools@latest` | `@latest` |
| anthropics/claude-plugins-official | `external_plugins/playwright/.mcp.json` | 4 | `server 'playwright': npx @playwright/mcp@latest` | `@latest` |
| anthropics/claude-plugins-official | `external_plugins/serena/.mcp.json` | 4 | `server 'serena': uvx git+https://github.com/oraios/serena` | Git source, no ref |
| athola/claude-night-market | `.mcp.json` | 6 | `server 'markitdown': uvx markitdown-mcp` | no version |
| fabioc-aloha/Alex_Skill_Mall | `test/fixtures/post-migration/flint-chart-plugin/plugin.json` | 35 | `server 'flint': npx flint-chart-mcp@^0.2.2` | a range |
| fabioc-aloha/Alex_Skill_Mall | `test/fixtures/pre-migration/flint-chart-plugin/mcp.json` | 6 | `server 'flint': npx flint-chart-mcp@^0.2.2` | a range |
| hashgraph-online/awesome-codex-plugins | `plugins/ASCIT31/darkmoon-mcp-server/.mcp.json` | 5 | `server 'darkmoon': npx @darkmoon_ai/mcp-server` | no version |
| hashgraph-online/awesome-codex-plugins | `plugins/BestLemoon/codex-seo/.mcp.json` | 7 | `server 'dataforseo': npx dataforseo-mcp-server` | no version |
| hashgraph-online/awesome-codex-plugins | `plugins/BestLemoon/codex-seo/.mcp.json` | 20 | `server 'firecrawl-mcp': npx firecrawl-mcp` | no version |
| hashgraph-online/awesome-codex-plugins | `plugins/BestLemoon/codex-seo/.mcp.json` | 30 | `server 'nanobanana-mcp': npx @ycse/nanobanana-mcp@latest` | `@latest` |
| hashgraph-online/awesome-codex-plugins | `plugins/MvikManners/aw1-circuit-breaker/.mcp.json` | 6 | `server 'aw1-circuit-breaker': uvx aw1-circuit-breaker` | no version |
| hashgraph-online/awesome-codex-plugins | `plugins/TranHoaiPhu/cachescope/.mcp.json` | 8 | `server 'cachescope': npx cachescope` | no version |
| hashgraph-online/awesome-codex-plugins | `plugins/TranHoaiPhu/cachescope/mcp.json` | 8 | `server 'cachescope': npx cachescope` | no version |
| hashgraph-online/awesome-codex-plugins | `plugins/Vladimir-Human/ru-marketplace-mcp/.mcp.json` | 7 | `server 'marketplace': uvx ru-marketplace-mcp` | no version (`--from`) |
| hashgraph-online/awesome-codex-plugins | `plugins/amflimited/threadfox-lite/.mcp.json` | 5 | `server 'threadfox-lite': uvx threadfox-lite` | no version |
| hashgraph-online/awesome-codex-plugins | `plugins/anzy-renlab-ai/pronounce/.mcp.json` | 6 | `server 'pronounce': uvx pronounce-mcp` | no version |
| hashgraph-online/awesome-codex-plugins | `plugins/colibird-ai/local-mcp-releases/.mcp.json` | 5 | `server 'local-mcp': npx local-mcp@latest` | `@latest` |
| hashgraph-online/awesome-codex-plugins | `plugins/danielneuron/auditdeck/.mcp.json` | 5 | `server 'auditdeck': npx github:danielneuron/auditdeck` | Git source, no ref |
| hashgraph-online/awesome-codex-plugins | `plugins/danielneuron/promptbill/.mcp.json` | 5 | `server 'promptbill': npx github:danielneuron/promptbill` | Git source, no ref |
| hashgraph-online/awesome-codex-plugins | `plugins/deonmenezes/mantishack/.mcp.json` | 5 | `server 'mantis': npx mantishack` | no version (`-p`) |
| hashgraph-online/awesome-codex-plugins | `plugins/ejentum/ejentum-mcp/.mcp.json` | 5 | `server 'ejentum': npx ejentum-mcp` | no version |
| hashgraph-online/awesome-codex-plugins | `plugins/fontego-ai/fontego-plugin/mcp.json` | 9 | `server 'fontego': npx fontego` | no version |
| hashgraph-online/awesome-codex-plugins | `plugins/giancarloerra/socraticode/mcp.json` | 5 | `server 'socraticode': npx socraticode` | no version |
| hashgraph-online/awesome-codex-plugins | `plugins/glenncalleja/wakewire/.mcp.json` | 4 | `server 'wakewire': npx wakewire` | no version (bare format) |
| hashgraph-online/awesome-codex-plugins | `plugins/henu-wang/tokrepo-codex-plugin/.mcp.json` | 6 | `server 'tokrepo': npx tokrepo-mcp-server` | no version |
| hashgraph-online/awesome-codex-plugins | `plugins/huytieu/decision-model-leaderboard/.mcp.json` | 5 | `server 'decision-models': npx decision-model-leaderboard` | no version |
| hashgraph-online/awesome-codex-plugins | `plugins/kevin592/codex-full-stack-workflow/.mcp.json` | 14 | `server 'heroui-react': npx @heroui/react-mcp@latest` | `@latest` |
| hashgraph-online/awesome-codex-plugins | `plugins/memtomem/memtomem/mcp.json` | 13 | `server 'memtomem': uvx huggingface-hub>=1.20` | a range (`--with`; the `--from` package is exact) |
| hashgraph-online/awesome-codex-plugins | `plugins/modelsalt/model-salt/mcp.json` | 7 | `server 'model-salt': npx @modelsalt/model-salt` | no version |
| hashgraph-online/awesome-codex-plugins | `plugins/ooples/token-optimizer-mcp/.mcp.json` | 5 | `server 'token-optimizer': npx @ooples/token-optimizer-mcp@latest` | `@latest` |
| hashgraph-online/awesome-codex-plugins | `plugins/rockdesk-io/rockdesk-skill/.mcp.json` | 5 | `server 'rockdesk': npx rockdesk-mcp` | no version |
| hashgraph-online/awesome-codex-plugins | `plugins/tim-osterhus/codex-remotion-plugin/.mcp.json` | 6 | `server 'remotion-documentation': npx @remotion/mcp@latest` | `@latest` |
| hashgraph-online/awesome-codex-plugins | `plugins/win4r/chrome-devtools-codex-plugin/.mcp.json` | 7 | `server 'chrome-devtools': npx chrome-devtools-mcp@latest` | `@latest` |
| microsoft/skills | `.github/plugins/microsoft-foundry/.mcp.json` | 5 | `server 'azure': npx @azure/mcp@latest` | `@latest` |
| microsoft/skills | `.vscode/mcp.json` | 14 | `server 'chrome-devtools': npx chrome-devtools-mcp@latest` | `@latest` |
| microsoft/skills | `.vscode/mcp.json` | 22 | `server 'context7': npx @upstash/context7-mcp@latest` | `@latest` |
| microsoft/skills | `.vscode/mcp.json` | 32 | `server 'ESLint': npx eslint` | no version; the repository has no `package.json` at its root to install it from |
| microsoft/skills | `.vscode/mcp.json` | 48 | `server 'markitdown': uvx markitdown-mcp` | no version |
| microsoft/skills | `.vscode/mcp.json` | 56 | `server 'memory': npx @modelcontextprotocol/server-memory` | no version |
| microsoft/skills | `.vscode/mcp.json` | 70 | `server 'playwright': npx @playwright/mcp@latest` | `@latest` |
| microsoft/skills | `.vscode/mcp.json` | 78 | `server 'sequentialthinking': npx @modelcontextprotocol/server-sequential-thinking` | no version |
| sickn33/agentic-awesome-skills | `plugins/agentic-awesome-skills-claude/skills/embedded-agents-agent-sdk/examples/research-agent/.mcp.json` | 6 | `server 'perplexity': npx perplexity-mcp` | no version |
| sickn33/agentic-awesome-skills | `plugins/agentic-awesome-skills-claude/skills/embedded-agents-messages-api/examples/research-agent/.mcp.json` | 6 | `server 'perplexity': npx perplexity-mcp` | no version |
| sickn33/agentic-awesome-skills | `skills/embedded-agents-agent-sdk/examples/research-agent/.mcp.json` | 6 | `server 'perplexity': npx perplexity-mcp` | no version |
| sickn33/agentic-awesome-skills | `skills/embedded-agents-messages-api/examples/research-agent/.mcp.json` | 6 | `server 'perplexity': npx perplexity-mcp` | no version |
| trailofbits/skills | `plugins/zeroize-audit/.mcp.json` | 8 | `server 'serena': uvx git+https://github.com/oraios/serena` | Git source, no ref |

`host.copilot.mcp-all-tools` reports 2 servers, both `"tools": ["*"]` in
jonathan-vella/apex-accelerator's `.mcp.json` (lines 7 and 23): precision 2 of 2. The two
other `tools` values in the corpus are a list of six names and an object, neither reported.
`host.copilot.plugin-manifest-all-tools` reports none: no manifest in the corpus has an inline
server with `tools`.

`host.copilot.mcp-config-json` reports the one empty `.mcp.json`
(hashgraph-online/awesome-codex-plugins, `plugins/epicsagas/epic-harness/.mcp.json`), and the
link that leaves its repository (Everyone-Needs-A-Copilot/claude-copilot, `.mcp.json`) gets
`repo.not-checked`, as a link out of the lint root does for every kind.

### Files a manifest names

Measured with the same corpus, pins and method, linting with all six hosts and the `security`
pack with 0.20.0 and with the `{<host>-plugin: mcp-servers}` items, and comparing the findings
and summaries. 344 manifests in the corpus have `mcpServers`: 17 an inline object and 327 a
path, of which 315 name a file called `.mcp.json` or `mcp.json`; none is a list. The other 12
are all Codex compatibility manifests in hashgraph-online/awesome-codex-plugins, naming such
files as `./codex.mcp.json`, `./mcp/servers.json` and `./.codex.mcp.json`; each resolves
inside its plugin, so the kind gains these 12 files there (the `mcp-config` count goes from
1278 to 1290) and no file in any other repository. Nine hold `mcpServers`, two are in the bare
format, and one holds only `mcp_servers`, Codex's TOML table name, whose one member the bare
reading takes as a server with no `command` or `url`, which no rule reports.

No finding comes or goes, in any repository: no new hit to classify. Of the 12 files' servers,
one starts `npx` on an exact version (`@asitis/mcp@0.4.10`), and one on the URL of an archive
of a release called `latest`, which a URL is not read as a package spec
([How a launcher is read](#how-a-launcher-is-read)); the others start a local command or
connect to a URL. None has a `tools` list with `"*"`, and Copilot CLI reads none of them.

### More launchers

Measured on 2026-12-29 for #431, linting with the six hosts and `rule-packs: [security]`, with
this change and without it (`main` at 0.24.0), and comparing the findings by fingerprint, which
does not hash the rule's message. Each new finding was read against its file by its launcher
and its package argument only (for an image, the reference and the options before it).

**The corpus** ([Corpus](#corpus)): of its 524 server entries, the launchers this change adds
start `docker run` 4 times and `dnx` once, and a shell string names `uvx` in 2; none starts
`pipx`, `bunx`, `pnpm dlx` or `yarn dlx`. 5 findings come (178,491 to 178,496) and none goes:

| Repository | File | Line | Finding | Why |
|---|---|---|---|---|
| anthropics/claude-plugins-official | `external_plugins/terraform/.mcp.json` | 9 | `server 'terraform': docker run hashicorp/terraform-mcp-server:0.4.0` | a version tag |
| github/awesome-copilot | `plugins/awesome-copilot/mcp.json` | 11 | `server 'awesome-copilot': docker run ghcr.io/microsoft/mcp-dotnet-samples/awesome-copilot:latest` | `:latest` |
| microsoft/skills | `.vscode/mcp.json` | 91 | `server 'terraform': docker run hashicorp/terraform-mcp-server` | no tag |
| hashgraph-online/awesome-codex-plugins | `plugins/mimfort/rag_for_git/.mcp.json` | 5 | `server 'reviewer': bash -c uvx rag-reviewer` | `/bin/bash -lc "uvx --from rag-reviewer reviewer-mcp"`, no version |
| hashgraph-online/awesome-codex-plugins | `plugins/sysevol-ai/CodeNib/.codex-plugin/plugin.json` | 30 | `repo.not-checked`: the `sh -c` string names a package launcher in a form the check does not read | a script of 20 lines that picks `codenib` or `uvx --from "codenib[graph,mcp]>=0.2.5"` at run time |

The image with a digest and `dnx` on an exact version
(`Microsoft.FluentUI.AspNetCore.McpServer@5.0.0-rc.5-26219.1`) are not reported.

**Public samples**: GitHub code search on 2026-12-29, each file fetched at the commit of its
search result and checked against the result's Git blob SHA, and put at
`<owner>__<repo>/<path>` in one tree per sample, as in
[Measured on literal credentials](#measured-on-literal-credentials). The search API gives the
first 1,000 results of a query; a file that could not be fetched at its blob SHA was left out
(one in each of the first two samples).
The first three samples are the queries of that section; the last is the union of 16 queries,
`<word> filename:.mcp.json` and `<word> filename:mcp.json` for each of `pipx`, `bunx`, `dlx`,
`dnx`, `docker`, `podman`, `bash` and `cmd`, the first 300 results of each, so it is chosen for
these launchers and is not a random sample.

| Sample (query) | Files | Warnings added | `repo.not-checked` added | Removed |
|---|---|---|---|---|
| `.mcp.json` (`mcpServers filename:.mcp.json`) | 713 | 21: `cmd /c` 7, `docker run` 5, `pnpx` 4, `bunx` 4, `yarn dlx` 1 | 1 | 0 |
| `.vscode/mcp.json` (`servers filename:mcp.json path:.vscode`) | 790 | 90: `docker run` 60, `cmd /c` 12, `bunx` 11, `pnpm dlx` 5, `podman run` 2 | 0 | 0 |
| `.codex/config.toml` (`mcp_servers filename:config.toml`) | 607 | 45: `pnpm dlx` 21, `cmd /c` 16, `bunx` 6, `docker run` 2 | 7 | 0 |
| Launchers (the 16 queries above) | 2,532 | 1,597: `bunx` and `bun x` 427, `pnpm dlx` 313, `cmd /c` 300, `docker run` 280, `dnx` and `dotnet` 152, `pipx run` 51, `podman run` 37, a POSIX shell's `-c` 18, `yarn dlx` 15, `pnpx` 4 | 93 | 0 |

In the first three samples every new finding was read against its file. Each warning is the
pattern its detail names, on the line of its spec, and its package
argument is the one the launcher installs: every `cmd /c` one is `npx` on a package with no
version or `@latest`; the `bunx`, `pnpx`, `pnpm dlx` and `yarn dlx` ones are a package with no
version or `@latest` (5 of the `bunx` ones pass `--no-install`, which runs an installed copy and
fetches none, and 4 pass `-y`; the file still names no version); of the 69 images, 46 have no tag, 5 `:latest`,
17 a version tag (such as `ghcr.io/github/github-mcp-server:1.0.2`), and 1 the tag `local` of a
local build. No image in these three samples has a digest. Each `repo.not-checked` is a string
with `$`, `;`, `&&` or a script around a launcher, such as `token=$(gh auth token) ...; exec npx
-y mcp-remote ...`; 2 of the 8 name an exact version inside (`fallow@4.0.1`,
`firecrawl-mcp@3.42.0`), which the check does not read out of such a string. The `docker`
servers not read start `docker mcp gateway run` or `docker compose`, not `docker run`.

In the launchers sample, 4 findings of each launcher, drawn at random (74 in all), were read the
same way, each right: such as `pipx run --python /usr/local/bin/python3.12 analytics-mcp`,
`dnx Community.Mcp.DotNet@1.*`, `dotnet dnx -y uno.devserver --mcp-app` (the package after a
flag), `cmd /c dnx NuGet.Mcp.Server --source <feed> --yes`, `podman run ... --tmpfs <spec> -v
<spec> ... ghcr.io/ebirn/rea-container:latest` and `sh -c "exec podman run -i --rm --pull
newer docker.io/timsmart/effect-mcp"`; its `repo.not-checked` strings are scripts such as
`source .env && npx -y ... "$PG_DATABASE_URL"`. After the first review round, `bunx -y` is
read (136 more findings, 2 of them under `cmd /c`, such as `bunx -y @upstash/context7-mcp`),
and 4 `cmd /c npx` servers with an argument holding a space after the package, such as a
Windows path, went from `repo.not-checked` to a warning on the package; those 4, and 6 of the
136 drawn at random, were read too, each right. Its servers that start `docker` or `podman`
and are not read start `docker mcp gateway run`, `docker compose` or `docker exec` (or
`podman exec`), and one runs `pipx` with no `run`.

### Launcher edge cases

Measured for #434 as for [More launchers](#more-launchers), with this change and without it
(`main` after #431), on the corpus and on the first three public samples of that section (the
same files). No finding comes or goes: the corpus has 178,496 findings with and without it, and
the `.mcp.json`, `.vscode/mcp.json` and `.codex/config.toml` samples 306, 512 and 307. None of
their servers takes a path this change reads otherwise: of their 119 `uvx` servers, none
starts a command or `--from` value that begins with an interpreter's name, the one `python`
command among them comes after `--from`, which names the package, and none has a cluster of
short options with `h` or `V`; of their 998 `npx` and `npm exec` servers, none passes a usage
option, an install-script switch, or `true` or `false`; and each tree is linted at its root,
where the `.github` reading does not change (the corpus holds no `.github/mcp.json`).

The follow-up that reads a specifier's post- and dev-release, whitespace before a specifier,
a variant only after a digit, and npm's `usage`, `version` and `versions` with `no-` or after
one dash was measured the same way, against `main` after #434: again no finding comes or goes
(178,496, 306, 512 and 307 findings with and without it). Of the same 119 `uvx` servers, none
has a command or `--from` value that begins with an interpreter's name but the one `python`
after `--from`, and of the 998 `npx` and `npm exec` servers, none passes one of those names
in any spelling.

### Measured on marketplace files

Measured on 2026-12-30 for #439, linting with the six hosts and `rule-packs: [security]`, with
this change and without it (`main` at `130f9ab`), and comparing the findings by fingerprint.
Each new finding was read against its file by its server and its launcher and package
argument only.

**The corpus** ([Corpus](#corpus)) holds 239 files named `marketplace.json`, of which 238 are
the marketplace file Copilot CLI reads in their folder and the other a
`.claude-plugin/marketplace.json` it shadows (`plugin-marketplace`, 0 to 238 files;
`mcp-config`, 2,507 to 2,746); none of their entries has `mcpServers`. No finding comes or goes
(178,496 findings either way).

**Public sample**: GitHub code search for `mcpServers filename:marketplace.json` on
2026-12-30 gave 494 results, its total count moving from 425 to 494 between pages; 5 could not
be fetched (an organization's SAML enforcement) and 36 are files of other names, such as
`claude-code-marketplace.json`, which the search matches. The other 453, in 385 repositories,
were fetched by their Git blob SHA and put at `<owner>__<repo>/<path>` in one tree, as in
[Measured on literal credentials](#measured-on-literal-credentials), with, from each
repository's tree at the search result's commit, the files the reading looks at: for each entry
with `mcpServers` and a path source, read below `metadata.pluginRoot`, the plugin folder (made
empty where the repository holds other files there), its four manifest locations, `.mcp.json`,
`.github/mcp.json` and `mcp.json`, and the file the entry names; and the marketplace locations
before the file's in its folder. Of the 460 marketplace files in the tree, 439 are the file
Copilot CLI reads in their folder; the other 21 are `.claude-plugin/marketplace.json` files
beside an earlier location. Their entries with `mcpServers` hold 441 objects (524 servers),
147 paths and 80 lists, in the 439 files Copilot CLI reads; 583 have a path source, 12 of them
below a `pluginRoot`, 77 an object source and 8 none.

| | Findings | `security.mcp-unpinned-package` | `host.copilot.plugin-marketplace-all-tools` | Removed |
|---|---|---|---|---|
| Public sample, 453 files | 135 to 281 | 146 added | 0 | 0 |

The `mcp-config` kind goes from 414 to 875 files: the 439 marketplace files Copilot CLI reads,
the 21 `.claude-plugin/marketplace.json` files it does not, and one file an entry names, whose
servers no rule reports. No `repo.frontmatter-unchecked`, `plugin-marketplace` warning,
credential or other finding comes. Each of the 146 warnings is an inline server of an entry, in
83 files of 77 repositories, 11 of them in 9 of the shadowed `.claude-plugin/marketplace.json`
files, on the line of its package spec, and is the pattern its detail names: `npx` 88, `uvx`
52, `dotnet dnx` 4, `bunx` 1 and `docker run` 1; 66 name `@latest`, 65 no version, 13 a tag
(`@alpha`), one image no tag or digest and one Git source no ref, such as `server 'cw':
uvx awslabs.cloudwatch-mcp-server@latest`. None of the 15 inline servers with `"tools": ["*"]`
is reported: 9 are in entries of a plugin whose manifest declares `mcpServers`, one of them
found below its marketplace's `pluginRoot`, and 6 in a `.claude-plugin/marketplace.json` that a
`.github/plugin/marketplace.json` beside it shadows.

Of the 149 entries that name a path, 147 in a file Copilot CLI reads, 93 are of a plugin with
its own MCP configuration or an Agent Plugins plugin (41 Agent Plugins, 32 a manifest's
`mcpServers`, 20 a `.mcp.json`), 30 have an object source, 6 a source folder the repository
does not hold, and 2 are in a shadowed file. The other 18 name 17 files: 3 the repository does
not hold, 8 called `mcp.json` or `.mcp.json`, already of the kind, 5 that a Claude Code
marketplace entry names too, already of the kind by `{claude-plugin: mcp-servers}`, and the
one file the kind gains.

### Measured on Claude Code's merge

Measured on 2026-12-30 for #442, linting with the six hosts and `rule-packs: [security]`, with
this change and without it (`main` at `9304501`), and comparing the findings by fingerprint.
Each finding that came or went was read against its file by its server and its launcher and
package argument only.

**The corpus** ([Corpus](#corpus)): of its 435 `.claude-plugin/plugin.json` files, 9 have
`mcpServers`, each a path; 7 of those plugins have a `.mcp.json`, and no manifest declares one
of its servers again. None of the entries of its 19 `.claude-plugin/marketplace.json` files has
`mcpServers`. No finding comes or goes (178,496 findings either way).

**Public sample**: GitHub code search on 2026-12-30, `mcpServers filename:plugin.json
path:.claude-plugin` (a total count of 4,424, of which the API gives the first 1,000 results,
959 of them a `.claude-plugin/plugin.json`) and `mcpServers filename:marketplace.json
path:.claude-plugin` (264 results, the total count moving from 242 to 264 between pages). The
files of 3 results could not be fetched (one repository not found, two behind an organization's
SAML enforcement). The other 1,220 were fetched by their Git blob SHA and put at
`<owner>__<repo>/<path>` in one tree, as in
[Measured on literal credentials](#measured-on-literal-credentials), with, from each
repository's tree at the search result's commit, the files the reading looks at: for each
manifest, and each plugin an entry with `mcpServers` names, the plugin folder, its manifests
at the locations of the three plugin hosts, its `.mcp.json`, `.github/mcp.json` and `mcp.json`,
and each `.json` file the manifests and the entry name; and the Copilot CLI marketplace
locations beside each marketplace file. The tree holds 1,033 `.claude-plugin/plugin.json`
files, whose `mcpServers` is an object 661 times, a path 338 times and a list 5 times, and 262
`.claude-plugin/marketplace.json` files, whose entries' `mcpServers` is an object 299 times, a
path 88 times and a list 42 times (40 with a path). 386 manifests with `mcpServers` sit beside a
`.mcp.json`, and 114 of them declare 131 of its servers again; in a list, one server is
declared again by a later source, in a file named `mcp.json`, on a `node` command.

| | Findings | `security.mcp-unpinned-package` added | Removed |
|---|---|---|---|
| Public sample, 1,220 files | 955 to 967 | 12 | 0 |

Each of the 12 warnings is a server of a plugin's `.mcp.json` whose `.claude-plugin/plugin.json`
declares the name again inline, which the check left out before (`npx` 10, `uvx` 2; 8 name no
version and 4 `@latest`), on the line of its package spec. In 7 the two definitions are alike;
in 10 the manifest's own definition was already reported. In the other 2 it is not, so before
this change no finding showed the unpinned launcher of the `.mcp.json`, which a host reads on
its own and Copilot CLI was observed to load for such a plugin, while Claude Code loads the
manifest's. No other finding comes or goes.

## Codex's config.toml

Read on 2026-12-24. The source links are to the Codex source at `rust-v0.180.0`.

### What the Codex docs and source say

The MCP page, "Connect Codex to an MCP server": "Codex stores MCP configuration in
`config.toml` alongside other Codex configuration settings. By default this is
`~/.codex/config.toml`, but you can also scope MCP servers to a project with
`.codex/config.toml` (trusted projects only)." Each server is a `[mcp_servers.<server-name>]`
table; a STDIO server has `command` (required), `args`, `env`, `env_vars` and `cwd`, a
Streamable HTTP server `url` (required) and its header and token settings.

Config basics, "Configuration precedence", lists "Project config files: `.codex/config.toml`,
ordered from the project root down to your current working directory (closest wins; trusted
projects only)" above the user's `~/.codex/config.toml`, and: "If you mark a project as
untrusted, Codex skips project-scoped `.codex/` layers, including project-local config, hooks,
and rules."

The source says the same, and what the pages leave out:

- The user file is `config.toml` in `CODEX_HOME`
  ([`config/src/lib.rs#L63`](https://github.com/openai/codex/blob/rust-v0.180.0/codex-rs/config/src/lib.rs#L63),
  [`loader/mod.rs#L378`](https://github.com/openai/codex/blob/rust-v0.180.0/codex-rs/config/src/loader/mod.rs#L378)).
- A project layer is the `.codex` folder of each folder from the project root down to the
  working folder, in that order, and its `config.toml`; a `.codex` folder that is `CODEX_HOME`
  is not one ([`loader/mod.rs#L2000-L2049`](https://github.com/openai/codex/blob/rust-v0.180.0/codex-rs/config/src/loader/mod.rs#L2000-L2049)).
- Trust: a project layer is disabled unless the decision for its folder is `trusted`
  ([`loader/mod.rs#L1221-L1223`](https://github.com/openai/codex/blob/rust-v0.180.0/codex-rs/config/src/loader/mod.rs#L1221-L1223),
  [#L2041-L2042](https://github.com/openai/codex/blob/rust-v0.180.0/codex-rs/config/src/loader/mod.rs#L2041-L2042));
  without a decision, the reason given is "To load project-local config, hooks, and exec
  policies, add <project> as a trusted project in <user config file>"
  ([#L1254-L1271](https://github.com/openai/codex/blob/rust-v0.180.0/codex-rs/config/src/loader/mod.rs#L1254-L1271)),
  where `[projects."<path>"]` holds a `trust_level`
  ([`config_toml.rs#L496`](https://github.com/openai/codex/blob/rust-v0.180.0/codex-rs/config/src/config_toml.rs#L496),
  [#L636-L637](https://github.com/openai/codex/blob/rust-v0.180.0/codex-rs/config/src/config_toml.rs#L636-L637)).
- A project file may set `mcp_servers`: it is not among the keys a project file cannot set
  ([`loader/mod.rs#L165-L178`](https://github.com/openai/codex/blob/rust-v0.180.0/codex-rs/config/src/loader/mod.rs#L165-L178)).
  A STDIO server's `command` is a string and `args` a list of strings
  ([`mcp_types.rs#L698-L708`](https://github.com/openai/codex/blob/rust-v0.180.0/codex-rs/config/src/mcp_types.rs#L698-L708)).
- The `mcp_servers` tables of the layers are merged key by key: a key of a later layer's table
  is merged into the same key of the one below, and any other value replaces it
  ([`merge.rs#L160-L171`](https://github.com/openai/codex/blob/rust-v0.180.0/codex-rs/config/src/merge.rs#L160-L171);
  the function's other branches are for other keys, such as `tui.status_line_provider`).
  So a project's `[mcp_servers.docs]` that sets only `args` keeps the `command` of the user's
  `[mcp_servers.docs]`.
- A file that is not TOML: in a trusted project, a project file stops the load with "Error
  parsing project config file"; in an untrusted one, it is an empty, disabled layer
  ([`loader/mod.rs#L2056-L2077`](https://github.com/openai/codex/blob/rust-v0.180.0/codex-rs/config/src/loader/mod.rs#L2056-L2077)).
  A user file that is not TOML stops it too
  ([#L738-L741](https://github.com/openai/codex/blob/rust-v0.180.0/codex-rs/config/src/loader/mod.rs#L738-L741)),
  and the CLI prints "Error loading config.toml" and exits with status 1
  ([`tui/src/lib.rs#L2730-L2746`](https://github.com/openai/codex/blob/rust-v0.180.0/codex-rs/tui/src/lib.rs#L2730-L2746)).
- The reader is the `toml` crate ([`loader/mod.rs#L2056`](https://github.com/openai/codex/blob/rust-v0.180.0/codex-rs/config/src/loader/mod.rs#L2056)),
  `0.9.11+spec-1.1.0` with `toml_parser` `1.1.3+spec-1.1.0` in Codex's `Cargo.lock`: TOML 1.1.
  It skips a UTF-8 BOM at the start
  ([`toml_parser` `lexer/mod.rs#L35-L36`](https://github.com/toml-rs/toml/blob/toml_parser-v1.1.3/crates/toml_parser/src/lexer/mod.rs#L35-L36)).

Not documented: none of the pages says what Codex does with a file that is not TOML, nor that
the user file is read from `CODEX_HOME`; the source is the reference for both. The layer list in
the loader's comment also names `${PWD}/config.toml`
([`loader/mod.rs#L204`](https://github.com/openai/codex/blob/rust-v0.180.0/codex-rs/config/src/loader/mod.rs#L204));
no page names it and the loader at that tag reads no such file, so it is not in scope.

### Design

- **Files**: `**/.codex/config.toml` joins the default `mcp-config` kind. In a repository it is
  each project file, in any folder, as Codex reads one in each folder from the project root
  down to where it starts, whichever folder that root is. The user's file is read where a lint
  root holds it, linting the home folder, as Copilot CLI's `.copilot/mcp-config.json` is. A
  project file is read whatever a user's trust: trust is a choice on a user's machine, not in
  the file, and a reviewer reviews what a project that a user trusts would load.
- **Servers**: the members of the top-level `mcp_servers` table whose value is a table, read
  for a launcher as a JSON server is ([How a launcher is read](#how-a-launcher-is-read)). Codex
  has no other key for them and no bare format.
- **Rules**: of the shipped rules, `security.mcp-unpinned-package`, as the launchers are
  the same whatever the file's format, and `security.mcp-literal-credential`, which reads
  `env`, `headers` and `http_headers` ([A credential in env or headers](#a-credential-in-env-or-headers));
  a repository rule of either type reads the servers too. The `mcp-all-tools` check, the
  `copilot` host's, reads none: Copilot
  CLI reads no TOML. The format is the parser's that read the file in the rule's role, so a
  `.toml` file of another kind, such as one a config reads as Markdown, keeps its frontmatter.
- **No `codex` host rule.** The one Codex behavior a host rule could report is a file that is
  not TOML, as `host.copilot.mcp-config-json` does for Copilot CLI. It is not warranted:
  Copilot CLI ignores such a file without a word, while Codex stops in a trusted project, and
  for the user's file, with an error that names the file, which its user sees at the next
  start; with the pack, such a file already gets `repo.frontmatter-unchecked`, an error; and
  none of the 176 files measured below fails to parse.
- **The finding** is on the line where the string of the package spec in `args` starts, with
  the server's name, as for JSON: `server 'docs': uvx markitdown-mcp`. For a multi-line string,
  that is the line of its opening quotes, though TOML drops a line break right after them.

### How a config.toml is read

- `engine._parser` reads a file of the kind whose name ends in `.toml` with the `toml`
  parser, `frontmatter.parse_toml`. It parses the text with Python's TOML reader: `tomllib`
  from Python 3.11, and on Python 3.10, which skillchecker supports and which has no
  `tomllib`, Tomli, the package `tomllib` was made from. Tomli is a dependency on Python 3.10
  only (`tomli>=2.0.1; python_version < '3.11'`), so Python 3.11 and later install nothing
  new. Since 2.0.0 Tomli refuses a dotted key that defines a value in a table a header
  defined, such as `b.c.t = 9` under `[a]` after `[a.b.c]`, as the `tomllib` of Python 3.11
  does and Tomli 1.2.3 does not; 2.0.1 is the oldest release the tests were run with. Skipping
  the file on Python 3.10 instead would give one tree other findings, fingerprints and exit
  code by the Python version that lints it, and a baseline made on one version would not hold
  on the other.
- A BOM at the start is skipped, as Codex's reader skips it.
- A file that is not TOML is the error `not TOML`, on the line the reader names (or the last
  line, for an error at the end of the document). The reader's own message is not shown: it
  can quote the file, such as a table
  name it says is declared twice, and it differs between Python versions and Tomli releases,
  which would move a fingerprint. An integer outside the 64-bit range, which Python's readers
  take, is `not TOML: an integer outside 64 bits`, on its line: Codex's reader refuses it, as
  TOML requires, its `toml::Value` holding an `i64`
  ([`toml` 0.9.11 `value.rs#L438-L448`](https://github.com/toml-rs/toml/blob/toml-v0.9.11/crates/toml/src/value.rs#L438-L448),
  [`de/deserializer/value.rs#L95-L106`](https://github.com/toml-rs/toml/blob/toml-v0.9.11/crates/toml/src/de/deserializer/value.rs#L95-L106)).
  So is a decimal integer of more digits than Python's `int()` converts (4,300 by default), on
  which the reader stops without naming a position: the walk below reads the text up to it,
  which the reader has accepted, and gives its line. Of several, the first in the file is
  reported, whatever `int()` converts. The walk stops there, so an array or table nested
  deeper than 100 levels after it is not reported, nor are key path parts past 1,000,000
  before or after it, which the walk reports only at its end; a key or table header of over
  100 parts is found before the reader runs, so it is reported wherever it is. A syntax error
  the reader names a position for is reported in place of every integer, as the walk does
  not run then, unless a decimal integer `int()` refuses comes before it, where the reader
  stops first: for such a file, the error follows the digit limit.
- The reader gives values without their positions, so `_TomlWalk` walks the text the
  reader has accepted and records the line of each key, table and array item by key path, as
  `_json_key_lines` does for JSON: table headers, an array of tables by its index, dotted and
  quoted keys, inline tables and arrays over several lines, comments, and the four forms of
  string, in which text that looks like a table or a key is not read as one. On the 176 files
  below, it gives a line to every key path the reader builds, and each of the 479 strings in
  an `args` list is on its line, or, for one multi-line string, starts on it.
- Each key path is a tuple of its own, so a small file of deep arrays would take memory by
  the product of its depth and its items. The walk stops a file that nests deeper than 100
  levels (`TOML nests deeper than 100 levels`, on line 1), the limit YAML frontmatter has
  (`MAX_DEPTH`), and one whose key paths hold over 1,000,000 parts in all
  (`TOML has over 1,000,000 key path parts`, on the line where they run out,
  `MAX_PATH_PARTS`), such as 10,000 items 99 levels deep; a flat file, such as a user's 5,000
  trusted projects, stays far below it. Past the parts, the walk keeps no more paths and goes
  on, so a file past both limits gets the depth error, and one past the parts that holds an
  integer outside 64 bits, before or after, gets the integer's error; the depth error is also
  what a reader that stops first gives (a `RecursionError`, or Tomli's own limit of 400
  levels): each Python gives one finding. The 176 files below have at most 178 key paths, 786
  parts and 7 levels.
- Before the reader runs, a dotted key or a table header of more than 100 parts is the same
  depth error (`_toml_key_too_deep`, a run of dots outside strings and comments): the reader
  keeps each prefix of a dotted key, so its memory grows by the square of the key's parts, and
  120 keys of 900 parts, 216 KB, took the `tomllib` of Python 3.13 419 MB. Under the limit,
  1 MB of 100-part keys took it 364 MB and 3.5 s (measured 2026-12-24).

### Bounds of the config.toml reading

- **TOML 1.0 or 1.1.** The file is read as Python's reader reads it: TOML 1.0 with `tomllib`
  up to Python 3.14 (the newest tried) and with Tomli before 2.4.0, TOML 1.1 with Tomli 2.4.0
  and later. Codex reads TOML 1.1. On a TOML 1.0 reader, a file that uses TOML 1.1 syntax, such
  as a line break or a trailing comma in an inline table, the escapes `\e` and `\xHH`, or a
  time without seconds, is reported as not TOML, and its servers are not read, though Codex
  reads them. A file with two errors, such as a syntax error and nesting past 400 levels, can
  get either, by which the reader meets first. All 176 files below parse with the `tomllib` of
  Python 3.13.
- **One file at a time.** Codex merges the `mcp_servers` tables of its files key by key, so a
  server's `command` can come from one file and its `args` from another. The check reads what
  each file declares: a server whose launcher and package spec are in different files is not
  reported.
- **Trust and `enabled`** are not read: a project file is checked whether or not a user
  trusts the project, and a server with `enabled = false`, which a later layer can enable, is
  read as any other. None of the 81 servers reported below is disabled.
- **Other places**: a user's file is read where a lint root holds `.codex/config.toml`. A
  `.codex` folder linted as the root is read only inside a Git checkout, as a kind's globs
  match the path from each folder above the root up to the Git root
  ([README](../README.md#files-it-checks)), not in a home folder outside one; nor is a
  `CODEX_HOME` of another name. A profile file (`<name>.config.toml` in `CODEX_HOME`), the
  system file (`/etc/codex/config.toml`), and a `config.toml` that a plugin manifest names are
  not read.
- **A config's `kinds` map**: a file it puts in `mcp-config` whose name ends in `.toml` is read
  as TOML, which 0.21.0 read as JSON with comments.

### Measured on Codex's config.toml files

The corpus of the release trials holds no `.codex/config.toml`: two of its TOML files have
`mcp_servers`, a test fixture (`codex-existing.toml`) and a `CODEX_HOME` of a workflow
(`.github/codex/home/config.toml`, a comment only), neither of the kind. No finding comes or
goes in it.

So the reading was measured on a sample of public files. GitHub code search for `mcp_servers`
in files named `config.toml` gave 300 results on 2026-12-24, of which 176, in 176
repositories, are at a path ending in `.codex/config.toml`. Each was fetched by its Git blob
SHA, the search result's, so the sample does not change, and put at
`<owner>__<repo>/<path>` in one tree, linted with the six hosts and `rule-packs: [security]`.
All 176 files parse, none starts with a BOM, and they declare 302 servers: 97 with a `url`,
and commands that start `npx` 79 times and `uvx` 13 times, counting a full path such as
`C:\Program Files\nodejs\npx.cmd`, among others.

`security.mcp-unpinned-package` reports 81 servers in 48 files; no other finding comes. Each
was read against its file: each spec is on the reported line, and each is the pattern the
message names, so precision is 81 of 81:

| Why | Servers | Such as |
|---|---|---|
| no version | 48 | `npx @upstash/context7-mcp`, `uvx mcp-server-git`, `uvx basic-memory[litellm]` (by `--from`) |
| `@latest` | 31 | `npx @playwright/mcp@latest`, `npx shadcn@latest` |
| a tag | 1 | `npx mcp-remote@next` |
| Git source, no ref | 1 | `uvx git+https://github.com/googlecolab/colab-mcp` |

Of the 11 `npx` and `uvx` servers not reported, 10 name an exact version, such as
`chrome-devtools-mcp@1.13.0` or `--from mcpforunityserver==10.3.0`, three of them through a
full path (`npx.cmd`, `uvx.exe`); one names the URL of an archive whose query asks for
`version=latest`, which, as a URL, is not read as a package spec
([How a launcher is read](#how-a-launcher-is-read)). Of the servers that start another
command, one runs `uv run --with 'mlflow[mcp]>=3.5.1'`, which installs a package with no exact
version too; `uv run` is not a launcher the check reads ([Left out](#left-out)).
