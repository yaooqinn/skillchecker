# Changelog

All notable changes to this project are listed here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- Internal: the model-call layer `skillchecker.llm`, on the standard library only, from
  `docs/llm-layer.md`: the `openai-responses`, `openai-chat` and `anthropic` wire formats and
  their call outcomes, and the transport rules (HTTPS except on loopback, verified TLS, no
  redirects, a proxy policy, deadlines, retries, a request ceiling, keys from environment
  variables kept out of every error). No command uses it yet, and `lint` never imports it
  (#54).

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

[Unreleased]: https://github.com/yaooqinn/skillchecker/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/yaooqinn/skillchecker/releases/tag/v0.1.0

[Unreleased]: https://github.com/yaooqinn/skillchecker/compare/v0.5.0...HEAD
[0.5.0]: https://github.com/yaooqinn/skillchecker/compare/v0.4.0...v0.5.0
[0.4.0]: https://github.com/yaooqinn/skillchecker/compare/v0.3.0...v0.4.0
[0.3.0]: https://github.com/yaooqinn/skillchecker/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/yaooqinn/skillchecker/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/yaooqinn/skillchecker/releases/tag/v0.1.0
