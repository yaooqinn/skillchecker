# Copilot CLI plugins: design

Status: implemented in the `copilot` host profile
([`profile.yaml`](../src/skillchecker/data/hosts/copilot/profile.yaml)) and `engine.Plugins`;
the manifest checks of issue #320 in the profile's `plugin-manifest` kind and
[`plugin-manifest.schema.json`](../src/skillchecker/data/hosts/copilot/plugin-manifest.schema.json).
Tracks issue #319. The pages below were read on 2026-12-14, from
[github/docs](https://github.com/github/docs) at `cdd66a4` and
[agentplugins/agent-plugins-spec](https://github.com/agentplugins/agent-plugins-spec) at
`a22c493`.

## Problem

The `copilot` host's location rules accept only project roots: `host.copilot.not-in-root`
takes `**/.github/skills/*/SKILL.md`, `**/.agents/skills/*/SKILL.md` and
`**/.claude/skills/*/SKILL.md`, and `host.copilot.agent-not-in-root` takes
`**/.github/agents/**` and `**/.claude/agents/**`. A Copilot CLI plugin installed from a
marketplace keeps its skills in `skills/<name>/SKILL.md` and its agents in
`agents/<name>.agent.md`, so linting it, or the marketplace repository it came from, warns
about every skill and agent that Copilot CLI loads. The only way out today is a hand-written
`host-roots` entry for each layout.

Only Claude Code plugins are modelled: `plugin-roots` and `plugin-skills: true` in the
`in-root` check, the `{claude-plugin: agents}` kind item and `skip-in-plugin`, all backed by
`engine.Plugins`, which knows one manifest location (`.claude-plugin/plugin.json`) and one
marketplace file (`.claude-plugin/marketplace.json`).

## Sources

A rule rests only on a public page. What the closed CLI does beyond its docs, as seen from its
binary or the prompts it sends, is not used: where the pages are silent, this note says "not
documented".

- GitHub Docs, under CC BY 4.0:
  - [GitHub Copilot CLI plugin reference](https://docs.github.com/en/copilot/reference/copilot-cli-reference/cli-plugin-reference)
    (the reference), sections "`plugin.json`", "`marketplace.json`", "File locations" and
    "Loading order and precedence".
  - [Creating a plugin for GitHub Copilot CLI](https://docs.github.com/en/copilot/how-tos/copilot-cli/customize-copilot/plugins-creating)
    (the how-to).
  - [Plugins for GitHub Copilot](https://docs.github.com/en/copilot/concepts/customizations/plugins)
    and [Plugin and marketplace reference](https://docs.github.com/en/copilot/reference/plugin-and-marketplace-reference)
    (the overviews).
  - [GitHub Copilot CLI command reference](https://docs.github.com/en/copilot/reference/copilot-cli-reference/cli-command-reference),
    "Skill locations" and "Custom agent locations".
- The [Agent Plugins specification](https://github.com/agentplugins/agent-plugins-spec)
  [1.0.0](https://github.com/agentplugins/agent-plugins-spec/blob/a22c4937fb463d79e4a9d361580aa56d2116a631/spec/1.0.0.md)
  and [1.1.0](https://github.com/agentplugins/agent-plugins-spec/blob/a22c4937fb463d79e4a9d361580aa56d2116a631/spec/1.1.0.md),
  which the reference links for `$schema` plugins. Its text is under CC BY 4.0, its schemas
  under Apache-2.0.

## What the docs say

### Two manifest formats

The reference, "`plugin.json`": "Copilot CLI supports both the legacy plugin manifest and the
Agent Plugins manifest. Copilot CLI recognizes the canonical `$schema` values for Agent Plugins
(Open Plugin Spec) v1.0.0 (`https://agent-plugins.org/schemas/1.0.0/plugin.schema.json`) and
v1.1.0 (`https://agent-plugins.org/schemas/1.1.0/plugin.schema.json`), opting a plugin into
Agent Plugins semantics. A manifest without one of these exact values uses the legacy format and
loads as before. If a plugin declares an Agent Plugins version that Copilot CLI doesn't support,
the CLI rejects the plugin instead of silently falling back to legacy mode. A rejected plugin
contributes no hooks, LSP servers, MCP servers, skills, commands, agents, rules, or extension
directories."

### Where the manifest is

The reference, "File locations", row "Plugin manifest": "Agent Plugins (v1.0.0 or v1.1.0):
`plugin.json` at the plugin root. A root manifest targeting Agent Plugins takes precedence over
`.plugin/plugin.json` and `.claude-plugin/plugin.json`" (citing section 5.1 of the
specification), and "Legacy plugins: `.plugin/plugin.json`, `plugin.json`,
`.github/plugin/plugin.json`, or `.claude-plugin/plugin.json` (checked in this order)."

"`plugin.json`": "All plugins consist of a plugin directory containing a manifest file named
`plugin.json`."

### Legacy manifests

The reference, "Legacy manifest fields": the required field is `name`, "Kebab-case plugin name
(letters, numbers, and hyphens only). Maximum 64 characters." The component path fields "tell
the CLI where to find your plugin's components. All are optional. The CLI uses default
conventions if omitted.":

| Field | Type | Default | Description |
|---|---|---|---|
| `agents` | string \| string[] | `agents/` | "Path(s) to agent directories (`.agent.md` files)." |
| `skills` | string \| string[] | `skills/` | "Path(s) to skill directories (`SKILL.md` files)." |

The how-to's legacy example lists `"agents": "agents/"` and `"skills": ["skills/",
"extra-skills/"]`: paths from the plugin root, without `./`. Its steps: "Add an agent by
creating a `NAME.agent.md` file in an `agents` subdirectory", and "Add a skill by creating a
`skills/NAME` subdirectory of your plugin directory ... Then, within this subdirectory, create a
`SKILL.md` file".

"File locations", row "Agents": "Legacy plugins: `agents/` (default, overridable in
manifest)." Row "Skills": "... Legacy plugins: `skills/` (default, overridable in manifest),
falling back to a root `SKILL.md` when no `skills/` directory exists."

### Agent Plugins manifests

The reference, "Agent Plugins 1.0 manifest fields": the schema is closed; `$schema` and `name`
are required; "Unknown top-level fields are reported and ignored. Component path fields such as
`agents`, `skills`, `hooks`, `mcpServers`, and `lspServers` are not Agent Plugins 1.0 manifest
fields." A name must "Contain between 1 and 64 characters", "Contain only lowercase ASCII
letters, digits, hyphens, and periods", "Start and end with an alphanumeric character" and "Not
contain `--` or `..`".

"Components": "Skills in immediate subdirectories of `skills/` that contain a `SKILL.md` file.
... These locations are fixed and cannot be configured in `plugin.json`. Skills load only from
`skills/`", and "there is no root `SKILL.md` fallback". Copilot CLI reads custom agents from
`com.github.copilot/agents/`, and the table ends: "These locations apply only to Agent Plugins
1.0 plugins." The how-to: "In an Agent Plugins 1.0 plugin, create the file in
`com.github.copilot/agents/`." No page says where a 1.1.0 plugin's agents are (open question
11). "File locations", row "Skills": "Agent Plugins: `skills/` (fixed, no root `SKILL.md`
fallback)", for both versions.

The specification adds what makes a manifest fatal. 1.0.0, section 5.2: "Any schema violation
other than an unknown top-level field or a non-object `extensions` field is fatal: the client
MUST reject the plugin and MUST NOT discover or execute any of its components." 1.1.0, section
5.2, drops the `extensions` exception and adds `displayName`, `privacyPolicyUrl` and
`termsOfServiceUrl` (strings). Both, section 5.4: "The `author` object MAY contain only the
`name`, `email`, and `url` fields, each with a string value." Section 7.1: "Each immediate child
directory containing a path named exactly `SKILL.md` that resolves to a regular file is treated
as one skill. Clients MUST NOT recursively search deeper descendants", and "If a discovered
skill does not conform to the Agent Skills specification, the client MUST skip that skill".
Section 4.1: "clients MUST reject package paths that resolve outside" the plugin root; "If
`plugin.json` does not resolve within the plugin root, the client MUST reject the plugin", and
"If a discovered `SKILL.md` does not resolve within the plugin root, the client MUST skip that
skill".

### Marketplaces and installed plugins

The reference, "File locations", row "Marketplace manifest": "`marketplace.json`,
`.plugin/marketplace.json`, `.github/plugin/marketplace.json`, or
`.claude-plugin/marketplace.json` (checked in this order)". Row "Installed plugins":
"`~/.copilot/installed-plugins/MARKETPLACE/PLUGIN-NAME` (installed via a marketplace) and
`~/.copilot/installed-plugins/_direct/SOURCE-ID/` (installed directly)".

"`marketplace.json`": for a source given as a relative path string, "The value of the `source`
field for each plugin is the path to the plugin's directory, relative to the root of the
repository. It is not necessary to use `./` at the start of the path." A `source` can also be an
object for a GitHub repository or a Git URL, whose files are not in the tree. An entry may
also list `agents` and `skills` ("Path(s) to agent directories", "Path(s) to skill
directories"), and `strict`: "When `true` (the default), plugins must conform to the full schema
and validation rules. When `false`, relaxed validation is used, allowing more flexibility". The
top-level `metadata` is "`{ description?, version?, pluginRoot? }`", with no more said about
`pluginRoot`.

The command reference lists "Plugin directories" among the skill locations and
"`<plugin>/agents/`" among the agent locations.

## Model

One plugin concept, with a plugin format per host. A plugin is a folder of the lint root that a
host loads as one package. Its format says:

1. which manifest files make a folder a plugin, and in which order the host checks them;
2. which of those manifests the host installs;
3. which marketplace files add plugins;
4. for a manifest, the folders whose own `SKILL.md` loads and the folders whose subfolders'
   `SKILL.md` loads;
5. for a manifest, the agent files it loads.

`engine.Plugins` keeps its walk and its caches (each folder looked at once, each manifest read
once per run for all formats, as `JsonFiles`; a `plugin-manifest` file is read once more to be
checked) and takes a format; a run keeps one `Plugins` per format, as the same
`.claude-plugin/plugin.json` can load different files in each host. The Claude Code format is
today's behaviour, unchanged, and `plugin-roots`, `{claude-plugin: agents}`, `skip-in-plugin`
and `plugin-skills: true` keep naming it. The Copilot CLI format is new:

| | Legacy plugin | Agent Plugins plugin |
|---|---|---|
| Manifest | The first of `.plugin/plugin.json`, `plugin.json`, `.github/plugin/plugin.json`, `.claude-plugin/plugin.json` that is a regular file inside the root, when the root `plugin.json` does not target Agent Plugins | A root `plugin.json` whose `$schema` targets Agent Plugins; it comes before the others, and a version other than 1.0.0 or 1.1.0 rejects the plugin (open question 7) |
| Installed when | It is a JSON object whose `name` is lowercase kebab-case (letters and digits in runs joined by single hyphens), 1 to 64 long | It passes the specification's manifest rules for its version |
| Skills | `<path>/*/SKILL.md` for each path of `skills`; with no `skills` key, `skills/*/SKILL.md` | `skills/*/SKILL.md` |
| Root `SKILL.md` | Loads when there is no `skills` key and no `skills/` folder | Never |
| Agents | `<path>/*.agent.md` for each path of `agents`; with no `agents` key, `agents/*.agent.md` | 1.0.0: `com.github.copilot/agents/*.agent.md`; 1.1.0: none (open question 11) |
| Marketplaces | Not read for skills and agents (see open question 1); an entry's MCP servers are ([docs/mcp-config.md](mcp-config.md#a-marketplace-entrys-servers)) | Not read for skills and agents |

A legacy component path is a string from the plugin root, with or without `./` and a trailing
`/`. It is normalized; one that is absolute, has a `..` name or a backslash, or resolves outside
the plugin through a link, is dropped. In both formats, a manifest, `SKILL.md` or agent that
resolves outside its plugin, through a link to elsewhere in the lint root, does not load: the
manifest rejects the plugin, the file alone is skipped. A file whose path leaves the plugin
through a linked folder, even one that leads back in, is skipped too (section 4.1 rejects the
component folder). A root `plugin.json` that cannot be looked at or read as JSON rejects the
plugin, as whether it targets Agent Plugins, and so comes first, is unknown. A manifest that
repeats a key in any object is read as one that cannot be read as JSON (open question 13). The
folder of a
manifest location, such as `.plugin/`, holds a `plugin.json` at its own root, but is part of
the plugin above it, not a plugin of its own.

The location rules say where Copilot CLI looks for a skill or an agent, not that it accepts
one: a skill that breaks the Agent Skills specification is skipped (section 7.1), and the
`spec` host and the other `copilot` rules report that.

The profile names the format in the `in-root` check: `plugin-skills: copilot` on
`host.copilot.not-in-root` accepts a `SKILL.md` that a Copilot CLI plugin loads, and the new
`plugin-agents: copilot` on `host.copilot.agent-not-in-root` accepts an agent it loads.
`plugin-skills: true` keeps meaning the Claude Code format, so user profiles that set it keep
working; the shipped `claude-code` profile may spell it `claude-code`. A plugin's agents get
the `agent` kind's rules as any other agent. The reference documents one difference, that
`${PLUGIN_ROOT}` expands in a plugin agent's `mcp-servers` ("Plugin-shipped agent MCP
servers"); no rule checks those values, so it changes no finding.

A plugin inside the lint root is taken as installed, as a Claude Code plugin is: the tool cannot
tell what the user installed. No path pattern such as `installed-plugins/*/*/skills/*/SKILL.md`
is added: a plugin is recognised by its manifest, which an installed plugin keeps, and a pattern
would also accept a folder whose manifest Copilot CLI refuses.

Within the `in-root` check, a `host-roots` entry is matched before any plugin is looked at, so
a config that lists a plugin's folders by hand keeps working; it becomes redundant for
documented layouts.

The rules only stop warning where a page says Copilot CLI loads the file. Where the pages are
silent, a skill or agent keeps the warning it gets in 0.12.1. Fingerprints do not change: an
`in-root` finding hashes a fixed anchor, not its message.

## Manifest checks

Issue #320. The pages are those of [Sources](#sources), at the same commits; the reference's
"`plugin.json`" section is unchanged on `main` as of 2026-12-14.

**Which file.** The `plugin-manifest` kind, `{copilot-plugin: manifest}`, is the one file per
plugin folder that the model above reads as its manifest: a root `plugin.json` that targets
Agent Plugins or cannot be read as JSON, else the first manifest location present. A
`plugin.json` that an earlier location shadows, and an Agent Plugins manifest outside the plugin
root (question 8), get no finding: Copilot CLI does not read them as the plugin's manifest. A
root `plugin.json` that repeats a key comes first, as one that cannot be read as JSON does. A
manifest at the first location present is the manifest when it repeats a key even where it
targets Agent Plugins outside the plugin root: the model reads no part of it, `$schema`
included, to choose it; its findings are checked on the last value of each repeated key
(question 13).

**One schema.** [`plugin-manifest.schema.json`](../src/skillchecker/data/hosts/copilot/plugin-manifest.schema.json)
holds the rules. The profile reports each break of it; `engine.Plugins` installs a plugin only
when its manifest breaks none of the `rejected`, `schema` and `name` rules, so a finding and
whether the plugin's files load cannot disagree. This replaces the code that checked an Agent
Plugins manifest and a legacy name for the model.

**Levels.** An error where a page says Copilot CLI rejects the plugin, a warning otherwise:

| Rule (`host.copilot.plugin-manifest-`) | Level | Finds | Source |
|---|---|---|---|
| `rejected` | error | A `$schema` of another version, such as `.../schemas/2.0.0/plugin.schema.json`. In a 1.0.0 or 1.1.0 manifest: a `name` that is missing or breaks the name constraints, a `version`, `description`, `homepage`, `repository` or `license` that is not a string, an `author` that is not an object of string `name`, `email` and `url`, `keywords` that is not an array of strings, an `extensions` member that is not an object (question 12), or, in 1.1.0, an `extensions` that is not an object | The reference: "Unsupported Agent Plugins versions are rejected." 1.0.0 section 5.2: "Any schema violation other than an unknown top-level field or a non-object `extensions` field is fatal: the client MUST reject the plugin"; 1.1.0 drops the `extensions` exception |
| `schema` | warning | A `$schema` under `https://agent-plugins.org/schemas/` that names no version (no `<n>.<n>.<n>/plugin.schema.json`) | The reference rejects a plugin that "declares an Agent Plugins version" it does not support, and reads one "without one of these exact values" as legacy; which one applies is not documented (question 7) |
| `ignored-field` | warning | A top-level field outside the version's fields, such as `skills`, or, in 1.0.0, an `extensions` that is not an object | The reference: "Unknown top-level fields are reported and ignored." 1.0.0 section 8.1: "If `extensions` is not an object, the client MUST report and ignore the field and continue loading components." |
| `name` | warning | A legacy manifest whose `name` is missing, not a string, not lowercase kebab-case, or over 64 characters | The reference, "Required field": "Kebab-case plugin name (letters, numbers, and hyphens only). Maximum 64 characters." No page says what the CLI does with one that fails (question 6) |
| `field-value` | warning | A legacy field of another type than the tables give, an `author` without a `name`, a `description` over 1,024 characters, a `version` that is no semantic version | The reference, "Optional metadata fields" ("Semantic version (e.g., `1.0.0`)") and "Component path fields"; no load behaviour |
| `json` | warning | A manifest that is not a JSON object | "All plugins consist of a plugin directory containing a manifest file named `plugin.json`". 1.0.0 section 5.2, "The manifest MUST be JSON and MUST contain a top-level object", binds only a manifest whose `$schema` targets Agent Plugins, which one that does not parse does not show |
| `duplicate-key` | warning | A manifest, a JSON object, that repeats a key in any object of it, as the `duplicate-keys` check finds it; a JSON array that holds such an object gets the `json` warning only | RFC 8259, section 4: "When the names within an object are not unique, the behavior of software that receives such an object is unpredictable." Neither the reference nor the specification says what a reader does (question 13) |

The `schema`, `name` and `duplicate-key` warnings keep their plugin from loading here, as the
model above does for questions 7, 6 and 13, though no page says Copilot CLI rejects the plugin.
A legacy field
outside the tables gets no finding: the reference calls the Agent Plugins schema closed and
says no such thing of the legacy tables. Nor do the types of a legacy author's `name`, `email`
and `url`, which the tables do not give, the shape of a legacy `extensions` object, given only
as an example (`{ paths: [...], exclusive: true }`), or an `extensions` key: section 8 asks for
a "reverse-domain namespace" but gives no grammar, and a client ignores a namespace it does not
implement. The `claude-code` host keeps its own install check (an object with a `name` that keeps
Claude Code's name rules, which repeats no key; see the README, `plugin-skills: claude-code`) and
reports only a manifest that is not a JSON object, has no such name, or repeats a key (its
`claude-plugin-manifest` kind); the `copilot` host checks a
`.claude-plugin/plugin.json` that Copilot CLI reads.

## Open questions

Each is a behaviour the docs leave open. The chosen option keeps the 0.12.1 warning for that
case; the other options would need a page, or a decision to follow observed behaviour.

1. **Marketplace entries.** How an entry's `skills` and `agents` combine with the plugin's own
   manifest, what `strict` changes, what `metadata.pluginRoot` does, and whether relaxed
   validation (`"strict": false`) installs a source folder without any `plugin.json`, which
   "All plugins consist of a plugin directory containing a manifest file named `plugin.json`"
   rules out, are not documented. Options: (a) marketplaces are not read, so only a plugin's
   own manifest counts (chosen); (b) read them as Claude Code does (entry appended to
   `plugin.json`); (c) the entry replaces `plugin.json`'s paths.
2. **A listed skill path that holds `SKILL.md` itself.** "Path(s) to skill directories" is read
   as folders of skill folders, as the default `skills/` is. Options: (a) only
   `<path>/*/SKILL.md` (chosen); (b) also `<path>/SKILL.md`, as Claude Code documents.
3. **Root `SKILL.md` with a `skills` key.** The fallback applies "when no `skills/` directory
   exists"; with a `skills` key that names other folders, not documented. Options: (a) no
   fallback when the key is present (chosen); (b) fallback whenever `skills/` is missing.
4. **Agents below the agents folder, and plain `.md` files.** The command reference, "Custom
   agents reference", documents subfolders (`agents/team/reviewer.agent.md`) and the `.md`
   suffix "For user, project, and added-root agents"; the plugin reference says only
   "`.agent.md` files" for a plugin. Options: (a) only `<path>/*.agent.md` (chosen); (b) every
   `.agent.md` and `.md` below, as for project agents.
5. **An invalid first manifest.** "checked in this order" does not say whether the CLI goes on
   to the next location when the first file is not a valid manifest. Options: (a) the first
   file that exists decides (chosen); (b) the first valid one.
6. **A legacy name that is not lowercase kebab-case, or over 64 characters.** "Kebab-case"
   with "(letters, numbers, and hyphens only)" leaves uppercase letters, and a leading,
   trailing or doubled hyphen, open, and whether the CLI refuses such a plugin is not
   documented. Options: (a) only lowercase kebab-case is a plugin (chosen); (b) any letters,
   digits and hyphens; (c) any non-empty string.
7. **A `$schema` for an unsupported Agent Plugins version.** "A manifest without one of these
   exact values uses the legacy format", but "If a plugin declares an Agent Plugins version
   that Copilot CLI doesn't support, the CLI rejects the plugin instead of silently falling
   back to legacy mode". Which `$schema` values declare a version is not documented. Options:
   (a) a root `$schema` under `https://agent-plugins.org/schemas/` that is not one of the two
   rejects the plugin, with no retry of a legacy location (chosen); (b) it is legacy.
8. **The Agent Plugins `$schema` in a legacy location** such as `.github/plugin/plugin.json`.
   Agent Plugins "requires the manifest at the plugin root". Options: (a) not a plugin
   (chosen); (b) a legacy plugin.
9. **A legacy plugin's path, manifest, skill or agent that leaves the plugin**, absolute, with
   `..`, or through a link. Options: (a) it does not load (chosen), as the Agent Plugins
   specification and Claude Code require; (b) followed.
10. **A legacy `skills` or `agents` value of another type**, such as a number, or a list item
    that is not a string. Options: (a) it lists nothing, and the item is dropped (chosen); (b)
    the default folder loads.
11. **Agents of an Agent Plugins 1.1.0 plugin.** The reference recognises the 1.1.0 `$schema`,
    but says the `com.github.copilot` locations "apply only to Agent Plugins 1.0 plugins", and
    the specification leaves agents to each client. Options: (a) a 1.1.0 plugin loads no agent
    (chosen); (b) it loads `com.github.copilot/agents/*.agent.md` as 1.0.0 does.
12. **An `extensions` member that is not an object.** The schemas make each member an object,
    and section 5.2 makes any schema violation fatal, but 1.0.0 section 8.1 says a client "MUST
    ignore manifest entries" "for namespaces it does not implement without validating the
    contents of their values". Options: (a) it rejects the plugin (chosen); (b) it is ignored.
13. **A manifest that repeats a key** (#358), at any depth, such as two `skills` keys. RFC 8259,
    section 4: "The names within an object SHOULD be unique", and when they are not, "Many
    implementations report the last name/value pair only. Other implementations report an error
    or fail to parse the object, and some implementations report all of the name/value pairs,
    including duplicates." The reference and the specification, whose section 5.2 says only "The
    manifest MUST be JSON", give no rule. Options: (a) it is read as a manifest that cannot be
    read as JSON, so no file of the plugin loads and a root `plugin.json` comes first, whichever
    value a reader keeps (chosen); (b) the last value counts, as `JSON.parse` keeps it, so the
    plugin loads by one reading of it. Under (a) a file can keep its location warning where the
    CLI's reader keeps a value and loads it.

## Not covered

- **Manifest checks beyond the field tables** ([Manifest checks](#manifest-checks)): that a
  legacy component path leaves the plugin (it is dropped, question 9), what an inline `hooks`,
  `mcpServers` or `lspServers` object holds, and that a manifest which resolves outside its
  plugin through a link rejects it.
- Hooks, LSP servers, commands, rules and extensions of a plugin. Its MCP servers, inline or in
  the file its manifest or a marketplace entry names, are checked as
  [docs/mcp-config.md](mcp-config.md) says.
- Plugins outside the lint root: those in `~/.copilot/installed-plugins` when a project is
  linted, `--plugin-dir`, `enabledPlugins` and marketplaces in `.github/copilot/settings.json`
  or user settings.
- Precedence: a plugin skill or agent with the name or ID of a project one "is silently
  ignored" (the reference, "Loading order and precedence"); no rule reports the shadowing.
- Whether a plugin is enabled, disabled, or blocked by policy.
- VS Code agent plugins: the `vscode` host documents its own format elsewhere.

## Delivery

1. This note.
2. The code, one pull request, test-first: the format split in `engine.Plugins`, the Copilot CLI
   format, `plugin-skills: copilot` and `plugin-agents: copilot` in the profile and meta schema,
   the README (`in-root`, the plugin model, Limitations) and CHANGELOG \[Unreleased\]
   "Upgrading from 0.12.1".
3. The manifest checks (#320), one pull request, test-first: the `plugin-manifest` kind, JSON
   files read as JSON, the schema that the profile and `engine.Plugins` share, the README and
   CHANGELOG \[Unreleased\] "Upgrading from 0.13.0".
