# Contributing

Thank you for helping. Issues and pull requests are welcome.

## Set up

```bash
python -m venv .venv
.venv/bin/pip install -e ".[test]"
.venv/bin/python -m pytest -q
```

It needs Python 3.10 or later on Linux, macOS or Windows; on Windows the venv's programs are in
`.venv\Scripts` instead of `.venv/bin`. All tests must pass before you open a pull request.

## Add a host profile or a rule

Rules are data. Read these README sections first:

- [Add a host](README.md#add-a-host): a host profile is a directory under
  [`src/skillchecker/data/hosts`](src/skillchecker/data/hosts) with `profile.yaml` and one
  JSON Schema per file kind.
- [Add a repository rule](README.md#add-a-repository-rule): the rule format and the check
  types.

A new check type is code: one function in `CHECKS` in
[`engine.py`](src/skillchecker/engine.py) and its shape in
[`meta.schema.json`](src/skillchecker/data/meta.schema.json).

Every rule needs a `source`: a public URL to the document or code line the rule comes from.
Pin it to a version or a commit where you can. A rule without a public source is not
accepted.

Add a test for each rule you add or change. If the sample tree in `tests/fixtures/repo`
gives a different set of findings, update `tests/fixtures/repo.expected.json`, and each
`tests/fixtures/repo.output.<format>`: in `tests/fixtures`, run `skillchecker lint repo --hosts
spec,claude-code,codex,copilot,hermes,vscode --format <format> --fail-on never` into it.

## Fix a bug

Write the test first. Show that it fails for the reason in the bug report, then fix the code
and show that it passes.

## Commit messages

Say what changed, in the imperative: "Reject a BOM before the frontmatter", not "Fixed BOM
handling". Keep the subject short. Use the body to say why.

## Report a security problem

Do not open a public issue. See [SECURITY.md](SECURITY.md).
