# Changelog

All notable changes to this project are listed here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- Contributing guide, security policy and this changelog.
- Issue and pull request templates, and Dependabot updates for GitHub Actions and pip.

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
