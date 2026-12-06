# Changelog

All notable changes to this project are listed here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- Claude Code rules for subagent files in `.claude/agents` and its subfolders, from the
  subagents docs: location, the files Claude Code skips (no `name`, a `name` without a
  `description`, a `name` that starts with `-`, contains `:` or is over 256 characters, and
  YAML that does not parse), fields it ignores and field values outside the reference (#16).
- Codex rules for `AGENTS.md`, from the Codex source and its AGENTS.md guide: a file over the
  32 KiB default `project_doc_max_bytes` budget, an empty file, and an `AGENTS.md` next to an
  `AGENTS.override.md`.
- Check types `text-present`, `max-bytes` and `sibling-absent`.

### Changed

- With the `claude-code` host, agent files outside `.claude/agents`, such as
  `.github/agents/*.agent.md`, now get a location warning.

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

[Unreleased]: https://github.com/yaooqinn/skillchecker/compare/v0.2.0...HEAD
[0.2.0]: https://github.com/yaooqinn/skillchecker/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/yaooqinn/skillchecker/releases/tag/v0.1.0
