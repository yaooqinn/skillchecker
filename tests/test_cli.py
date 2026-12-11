"""The command line: several roots, finding paths, --fail-on and exit codes."""
import json
import os
import subprocess
import sys
from importlib import metadata
from pathlib import Path

import pytest

from conftest import HAS_DIGIT_LIMIT
from helpers import TOO_LONG, needs_symlinks, skill, v2
from skillchecker.cli import main, run
from skillchecker.emit import EMITTERS


def _two_roots(tree):
    root = tree({"one/.agents/skills/a/SKILL.md": skill("a", "platforms: linux"),
                 "two/.agents/skills/b/SKILL.md": skill("b", body="x\n" * 497)})
    return root / "one", root / "two"


def test_each_path_is_a_root_and_paths_are_prefixed_with_it(tree, capsys, monkeypatch):
    one, two = _two_roots(tree)
    monkeypatch.chdir(one.parent)
    assert main(["lint", "one", "two", "--hosts", "spec", "--format", "json"]) == 1
    got = [(f["id"], f["path"]) for f in json.loads(capsys.readouterr().out)["findings"]]
    assert got == [("spec.unknown-key", "one/.agents/skills/a/SKILL.md"),
                   ("spec.skill-md-max-lines", "two/.agents/skills/b/SKILL.md")]


def test_fail_on_sets_the_severity_that_fails(tree, capsys):
    _, two = _two_roots(tree)  # one warning, no error
    assert main(["lint", str(two), "--hosts", "spec"]) == 0
    assert main(["lint", str(two), "--hosts", "spec", "--fail-on", "warning"]) == 1
    assert main(["lint", str(two), "--hosts", "spec", "--fail-on", "never"]) == 0


def test_a_path_that_is_not_a_directory_exits_2(tree, capsys):
    root = tree({"file.txt": "x\n"})
    assert main(["lint", str(root / "file.txt"), "--hosts", "spec"]) == 2
    assert main(["lint", str(root / "missing"), "--hosts", "spec"]) == 2
    assert "not a directory" in capsys.readouterr().err


# Alone, or with a root that is a directory: lint compares the roots before it lints either.
@pytest.mark.parametrize("name", TOO_LONG)
@pytest.mark.parametrize("command", [["lint"], ["baseline", "migrate"],
                                     ["baseline", "write", "--reason", "r"]],
                         ids=["lint", "migrate", "write"])
def test_a_path_too_long_to_look_up_exits_2(tree, capsys, command, name):
    root = tree({"a/.agents/skills/a/SKILL.md": skill("a")})
    assert main([*command, str(root / name), "--hosts", "spec"]) == 2
    assert f"{root / name}: not a directory" in capsys.readouterr().err
    assert main([*command, str(root / name), str(root / "a"), "--hosts", "spec"]) == 2
    assert f"{root / name}: not a directory" in capsys.readouterr().err


# A file in the other root, and a path the OS cannot open though realpath folds its '..' names
# to the other root: each is not a directory, which is the error, not an overlap.
@pytest.mark.parametrize("name", [pytest.param("a/.agents/skills/a/SKILL.md", id="file"),
                                  pytest.param("a/../" * 7000 + "a", id="too-long-to-open")])
@pytest.mark.parametrize("command", [["lint"], ["baseline", "migrate"],
                                     ["baseline", "write", "--reason", "r"]],
                         ids=["lint", "migrate", "write"])
def test_a_root_that_is_not_a_directory_is_named_before_roots_are_compared(tree, capsys,
                                                                           command, name):
    root = tree({"a/.agents/skills/a/SKILL.md": skill("a")})
    assert main([*command, str(root / "a"), str(root / name), "--hosts", "spec"]) == 2
    err = capsys.readouterr().err
    assert f"{root / name}: not a directory" in err and "overlap" not in err


@pytest.mark.skipif(sys.platform != "linux", reason="RLIMIT_AS bounds memory on Linux only")
def test_a_root_too_deep_to_look_up_exits_2_in_bounded_memory(tmp_path):
    # Comparing roots must look the root up before it builds each folder above it: a path
    # 17,000 names deep has 17,000 of them.
    root = str(tmp_path / ("a/" * 17000 + "b"))
    code = ("import resource, sys\nfrom skillchecker.cli import main\n"
            "resource.setrlimit(resource.RLIMIT_AS, (512 << 20, 512 << 20))\n"
            f"sys.exit(main(['lint', {root!r}, '--hosts', 'spec']))\n")
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                          timeout=120)
    assert proc.returncode == 2, proc.stderr[-300:]
    assert ": not a directory" in proc.stderr


def test_version_prints_the_installed_version_and_exits_0(capsys, monkeypatch):
    monkeypatch.setattr(metadata, "version",
                        lambda name: "9.8.7" if name == "skillchecker" else None)
    with pytest.raises(SystemExit) as exc:
        main(["--version"])
    assert exc.value.code == 0
    assert capsys.readouterr().out == "skillchecker 9.8.7\n"


def test_lint_and_help_do_not_need_the_package_metadata(tree, capsys, monkeypatch):
    # A source checkout run with PYTHONPATH=src has no installed distribution.
    def not_installed(name):
        raise metadata.PackageNotFoundError(name)
    monkeypatch.setattr(metadata, "version", not_installed)
    _, two = _two_roots(tree)
    assert main(["lint", str(two), "--hosts", "spec"]) == 0
    with pytest.raises(SystemExit) as exc:
        main(["--help"])
    assert exc.value.code == 0
    assert "--version" in capsys.readouterr().out


@pytest.mark.parametrize("paths", [[".", "pkg"], ["pkg", "."], [".", "."],
                                   pytest.param(["pkg", "link"], marks=needs_symlinks)])
def test_roots_that_overlap_exit_2(tree, capsys, monkeypatch, paths):
    # Each root applies its own config, so a file under two roots would get two verdicts.
    root = tree({"pkg/.agents/skills/a/SKILL.md": skill("a", "platforms: linux")})
    if "link" in paths:
        (root / "link").symlink_to(root / "pkg")
    monkeypatch.chdir(root)
    assert main(["lint", *paths, "--hosts", "spec"]) == 2
    captured = capsys.readouterr()
    assert "overlap" in captured.err and captured.out == ""


@pytest.mark.parametrize("paths", [["pkg", "PKG"], ["PKG", "pkg/.agents"]])
def test_two_names_for_one_directory_overlap(tree, capsys, monkeypatch, paths):
    # On a case-insensitive volume pkg and PKG are one directory, but os.path.realpath keeps
    # the case it is given. On a case-sensitive volume, a link that realpath leaves alone
    # names the directory the same way.
    root = tree({"pkg/.agents/skills/a/SKILL.md": skill("a", "platforms: linux")})
    if not (root / "PKG").exists():
        (root / "PKG").symlink_to(root / "pkg")
        monkeypatch.setattr(os.path, "realpath", lambda path, **_: os.path.abspath(path))
    monkeypatch.chdir(root)
    assert main(["lint", *paths, "--hosts", "spec"]) == 2
    captured = capsys.readouterr()
    assert "overlap" in captured.err and captured.out == ""


def test_a_deeply_nested_frontmatter_does_not_stop_the_run(tree, capsys, monkeypatch):
    root = tree({".agents/skills/a/SKILL.md": "---\nname: a\nx: " + "[" * 5000 + "]" * 5000 + "\n---\n",
                 ".agents/skills/b/SKILL.md": skill("c")})
    monkeypatch.chdir(root)
    assert main(["lint", ".", "--hosts", "codex,hermes", "--fail-on", "never",
                 "--format", "json"]) == 0
    got = {(f["id"], f["path"]) for f in json.loads(capsys.readouterr().out)["findings"]}
    assert ("host.hermes.frontmatter-yaml", ".agents/skills/a/SKILL.md") in got
    assert ("host.hermes.name-matches-dir", ".agents/skills/b/SKILL.md") in got


def _lint_bytes(root, fmt, env=None):
    return subprocess.run([sys.executable, "-m", "skillchecker", "lint", str(root), "--hosts", "spec",
                           "--format", fmt], capture_output=True, env=env, timeout=60)


@pytest.mark.skipif(sys.platform != "linux", reason="needs a file system that takes any bytes in a name")
@pytest.mark.parametrize("fmt", ["text", "json", "sarif", "github", "azure"])
def test_a_file_name_that_is_not_utf8_is_reported_not_a_crash(tree, fmt):
    skill_dir = tree({}) / ".agents/skills" / os.fsdecode(b"a\xff")
    skill_dir.mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text("no frontmatter\n")
    proc = _lint_bytes(skill_dir.parent.parent.parent, fmt)
    assert proc.returncode == 1, proc.stderr.decode(errors="replace")
    assert b"spec.missing-frontmatter" in proc.stdout


@pytest.mark.parametrize("fmt", ["text", "json", "sarif", "github", "azure"])
def test_a_finding_inside_a_map_does_not_quote_the_keys_the_file_chose(tree, capsys, fmt):
    # A key under a map of names, such as a malformed header written as one string, may hold a
    # credential; the finding masks the field, and its line points at the key.
    secret = "Bearer canary-0123456789abcdef"
    root = tree({".github/agents/a.agent.md": (
        "---\ndescription: d\ntarget: github-copilot\nmcp-servers:\n"
        f"  '{secret}': 5\n"
        f"  s: {{type: http, url: 'https://example.com', tools: [a], headers: {{'Authorization: {secret}': [x]}}}}\n"
        f"  t: {{command: x, args: [], tools: [a], env: {{'KEY={secret}': {{}}}}}}\n"
        f"hooks:\n  '{secret}': 5\n---\nx\n")})
    assert main(["lint", str(root), "--hosts", "vscode", "--format", fmt]) == 0
    out = capsys.readouterr().out
    assert out.count("agent-mcp-server") >= 3 and "agent-hook" in out
    assert "canary" not in out


def test_output_is_utf8_whatever_the_stream_encoding(tree):
    # A runner on a non-UTF-8 code page captures stdout through a pipe in that encoding.
    name = "\u6280\u80fd"
    root = tree({f".agents/skills/{name}/SKILL.md": "no frontmatter\n"})
    proc = _lint_bytes(root, "github", {**os.environ, "PYTHONIOENCODING": "ascii"})
    assert proc.returncode == 1, proc.stderr.decode(errors="replace")
    assert name.encode() in proc.stdout


def test_a_shared_config_resolves_its_paths_from_its_own_directory(tree, capsys, monkeypatch):
    acme = ("host: acme\ntitle: Acme\nkinds:\n  skill:\n    rules:\n      - id: host.acme.lines\n"
            "        severity: warning\n        message: long\n"
            "        source: https://example.test\n"
            "        check: {type: max-lines, max: 100}\n")
    base = tree({"ci/.skillchecker.yaml": "version: 1\nhost-dirs: [hosts]\nbaseline: baseline.yaml\n",
                 "ci/hosts/acme/profile.yaml": acme,
                 "ci/baseline.yaml": "entries:\n  - fingerprint: 0123456789abcdef-1\n",
                 "one/.agents/skills/a/SKILL.md": skill("a"),
                 "two/.agents/skills/b/SKILL.md": skill("b")})
    monkeypatch.chdir(base)
    assert main(["lint", "one", "two", "--config", "ci/.skillchecker.yaml", "--hosts", "spec,acme",
                 "--format", "json"]) == 1
    got = [(f["id"], f["path"], f["line"]) for f in json.loads(capsys.readouterr().out)["findings"]]
    assert got == [("repo.baseline-reason", "ci/baseline.yaml", 2)]


def test_finding_paths_and_sarif_uris_are_slash_separated(tree, capsys, monkeypatch):
    # A root given with the OS separator, 'x\\one' on Windows.
    root = tree({"x/one/.agents/skills/a/SKILL.md": skill("a", "platforms: linux")})
    monkeypatch.chdir(root)
    lint = ["lint", os.path.join("x", "one"), "--hosts", "spec", "--fail-on", "never", "--format"]
    assert main([*lint, "json"]) == 0
    paths = [f["path"] for f in json.loads(capsys.readouterr().out)["findings"]]
    assert main([*lint, "sarif"]) == 0
    results = json.loads(capsys.readouterr().out)["runs"][0]["results"]
    uris = [r["locations"][0]["physicalLocation"]["artifactLocation"]["uri"] for r in results]
    assert paths == uris == ["x/one/.agents/skills/a/SKILL.md"]


def test_a_baseline_with_no_path_from_the_root_is_reported_by_its_absolute_path(tree, capsys,
                                                                                 monkeypatch):
    # On Windows a baseline on another drive than the root has no relative path from it.
    base = tree({"ci/.skillchecker.yaml": "version: 1\nbaseline: baseline.yaml\n",
                 "ci/baseline.yaml": "entries:\n  - fingerprint: 0123456789abcdef-1\n",
                 "one/.agents/skills/a/SKILL.md": skill("a")})
    monkeypatch.chdir(base)

    def relpath(path, start=None):
        raise ValueError("path is on mount 'D:', start on mount 'C:'")

    monkeypatch.setattr(os.path, "relpath", relpath)
    lint = ["lint", "one", "--config", "ci/.skillchecker.yaml", "--hosts", "spec", "--format"]
    assert main([*lint, "json"]) == 1
    got = [(f["id"], f["path"], f["line"]) for f in json.loads(capsys.readouterr().out)["findings"]]
    baseline = Path.cwd() / "ci/baseline.yaml"
    assert got == [("repo.baseline-reason", baseline.as_posix(), 2)]
    # In SARIF an absolute URI, not one relative to the source root.
    assert main([*lint, "sarif"]) == 1
    result, = json.loads(capsys.readouterr().out)["runs"][0]["results"]
    assert result["locations"][0]["physicalLocation"]["artifactLocation"] == {
        "uri": baseline.as_uri()}


@pytest.mark.parametrize("fmt, start", [("text", "skillchecker: "), ("json", "skillchecker: "),
                                        ("github", "::error title=skillchecker::"),
                                        ("azure", "##vso[task.logissue type=error]")])
def test_a_config_error_is_one_line_of_escaped_text(tree, capsys, fmt, start):
    root = tree({".skillchecker.yaml": "version: 1\nhost-dirs: [\"h\\n::warning::injected\"]\n"})
    assert main(["lint", str(root), "--hosts", "spec", "--format", fmt]) == 2
    err = capsys.readouterr().err
    assert err.startswith(start) and err.count("\n") == 1, err


# Token-shaped, but no real credential format: secret scanners must not flag the test itself.
FAKE_TOKEN = "skc_FAKE_0123456789abcdefABCDEF"


def _token_rule(tree, body=f"key = {FAKE_TOKEN}\n", **check):
    rules = [{"id": "repo.token", "kinds": ["skill"], "severity": "error", "message": "token",
              "source": "https://example.test",
              "check": {"type": "text-absent", "pattern": "skc_[A-Za-z0-9_]+", **check}}]
    return tree({".agents/skills/a/SKILL.md": skill("a", body=body),
                 ".skillchecker.yaml": {"version": 1, "rules": rules}})


@pytest.mark.parametrize("token", [FAKE_TOKEN, "skc_FAKE_012"])  # 12: the shortest with a prefix
@pytest.mark.parametrize("fmt", list(EMITTERS))
def test_a_redacted_match_is_never_printed(tree, capsys, fmt, token):
    root = _token_rule(tree, body=f"key = {token}\n", redact=True)
    assert main(["lint", str(root), "--hosts", "spec", "--format", fmt]) == 1
    out, err = capsys.readouterr()
    assert token[4:] not in out + err  # the hidden part, not only the whole token
    assert f"token: 'skc_***' ({len(token)} characters)" in out


@pytest.mark.parametrize("token", ["skc_Q7", "skc_FAKE_01"])
@pytest.mark.parametrize("fmt", list(EMITTERS))
def test_a_short_redacted_match_shows_no_characters(tree, capsys, fmt, token):
    # Four characters of a match shorter than 12 would reveal too much of it.
    root = _token_rule(tree, body=f"key = {token}\n", redact=True)
    assert main(["lint", str(root), "--hosts", "spec", "--format", fmt]) == 1
    out, err = capsys.readouterr()
    assert "skc_" not in out + err and token[4:] not in out + err
    assert f"token: '***' ({len(token)} characters)" in out


@pytest.mark.parametrize("fmt", list(EMITTERS))
def test_a_match_is_printed_in_full_without_redact(tree, capsys, fmt):
    root = _token_rule(tree)
    assert main(["lint", str(root), "--hosts", "spec", "--format", fmt]) == 1
    assert f"token: '{FAKE_TOKEN}'" in capsys.readouterr().out


def _finding(tree, body=f"key = {FAKE_TOKEN}\n", **check):
    [finding] = run(_token_rule(tree, body, **check), ["spec"])
    return finding


def test_a_text_absent_fingerprint_is_unchanged(tree):
    # v1 entries store this fingerprint: it was reviewed before redact existed.
    finding = _finding(tree)
    assert finding.v1 == "4ba91a4f3d9db2bb"
    assert finding.fingerprint == v2("repo.token", ".agents/skills/a/SKILL.md", "repo",
                                     f"'{FAKE_TOKEN}'")


def test_redacting_a_match_keeps_its_v1_fingerprint_and_changes_its_v2(tree):
    # v2 hashes what the message shows, and redacting changes that; v1 hashed the match.
    redacted, shown = _finding(tree, redact=True), _finding(tree)
    assert redacted.v1 == shown.v1 and redacted.fingerprint != shown.fingerprint


def test_a_redacted_fingerprint_survives_reruns_and_a_line_shift(tree):
    first = _finding(tree, redact=True)
    assert _finding(tree, redact=True) == first
    shifted = _finding(tree, body=f"intro\n\nkey = {FAKE_TOKEN}\n", redact=True)
    assert (shifted.fingerprint, shifted.v1) == (first.fingerprint, first.v1)


def test_redacted_matches_that_show_alike_share_a_v2_fingerprint(tree):
    # Both show as 'skc_***' (13 characters), each alone in its run: v2 cannot tell them apart,
    # since it hashes only what a report shows. v1 hashed the matches themselves.
    body = "key = skc_FAKE_AAAA skc_FAKE_BBBB\n"
    one = _finding(tree, body, pattern="skc_FAKE_AAAA", redact=True)
    other = _finding(tree, body, pattern="skc_FAKE_BBBB", redact=True)
    assert one.fingerprint == other.fingerprint and one.v1 != other.v1


# A credential in each place where a finding quoted file text, or might.
_KEY_RULE = {"id": "repo.key-case", "kinds": ["skill"], "severity": "error", "message": "key case",
             "source": "https://example.test", "check": {"type": "schema",
                                         "schema": {"propertyNames": {"pattern": "^[a-z-]+$"}}}}
_VALUE_RULE = {"id": "repo.value", "kinds": ["skill"], "severity": "error", "message": "value",
               "source": "https://example.test", "check": {"type": "schema", "schema": {
                   "properties": {"license": {"enum": ["MIT"]},
                                  "compatibility": {"pattern": "^[a-z]+$"},
                                  "version": {"const": "1"}, "argument-hint": {"maxLength": 4},
                                  "model": {"type": "integer"},
                                  "allowed-tools": {"not": {"pattern": "skc"}}}}}}
_LINK_RULE = {"id": "repo.links", "kinds": ["skill"], "severity": "error", "message": "link",
              "source": "https://example.test", "check": {"type": "links-exist"}}
_OUTSIDE = "link leaves the lint root and is not checked: "
_HIDDEN = "link 1 on its line (target not shown)"
_MASKED = f"'skc_***' ({len(FAKE_TOKEN)} characters)"
_REJECTED = "frontmatter is not a YAML mapping; rejected on write: "
# (hosts, text, rule, message, fingerprint). The fingerprint each finding had before this text
# was masked: v1 baseline entries store fingerprints.
QUOTED = [
    ("spec", skill(FAKE_TOKEN), "spec.name-matches-dir",
     f"name differs from the parent directory: {_MASKED} vs directory 'a'", "fbfb0cb5bc8c4efb"),
    ("hermes", skill(FAKE_TOKEN), "host.hermes.name-format",
     f"name must be lowercase letters, digits, hyphens and underscores: {_MASKED}",
     "8da997ea8cd8d609"),
    ("spec", skill("a", f"{FAKE_TOKEN}: x"), "spec.unknown-key",
     f"key not in the specification field table: {_MASKED}", "5e88684cfe8f7bb8"),
    ("spec", skill("a", f"{FAKE_TOKEN}: x"), "repo.key-case", f"key case: {_MASKED}",
     "674e726516303cf3"),
    ("spec", skill("a", f"{FAKE_TOKEN}: x", f"{FAKE_TOKEN}: y"), "spec.duplicate-key",
     f"frontmatter repeats a key: {_MASKED} repeated", "060f156ce140b190"),
    ("spec", skill("a", "metadata:", f"  {FAKE_TOKEN}:", "    - x"), "spec.metadata-string-map",
     f"metadata must map string keys to string values: 'meta***' ({9 + len(FAKE_TOKEN)} "
     "characters) (type)", "dff6fcff23bedebb"),
    ("hermes", skill("a", f"license: *{FAKE_TOKEN}"), "host.hermes.frontmatter-yaml",
     f"{_REJECTED}YAML error at line 4, column 10", "100b373039423bae"),
    ("hermes", skill("a", f"license: !{FAKE_TOKEN} x"), "host.hermes.frontmatter-yaml",
     f"{_REJECTED}YAML error at line 4, column 10", "f2050723c7f26ded"),
    ("codex", skill("a", f"license: *{FAKE_TOKEN}"), "repo.frontmatter-unchecked",
     "frontmatter does not parse, so these checks did not run: YAML error at line 4, column 10 "
     "(codex)", "6d9849e88b1880fc"),
    ("spec", skill("a", f"license: {FAKE_TOKEN}"), "repo.value", "value: license (enum)",
     "fe90605445925079"),
    ("spec", skill("a", f"compatibility: {FAKE_TOKEN}"), "repo.value",
     "value: compatibility (pattern)", "b3fb820047d26128"),
    ("spec", skill("a", f"version: {FAKE_TOKEN}"), "repo.value", "value: version (const)",
     "75aea3131d84ac9b"),
    ("spec", skill("a", f"argument-hint: {FAKE_TOKEN}"), "repo.value",
     "value: argument-hint (maxLength)", "cb862fe3510754ff"),
    ("spec", skill("a", f"model: {FAKE_TOKEN}"), "repo.value", "value: model (type)",
     "5b8962adc4b1f085"),
    ("spec", skill("a", f"allowed-tools: {FAKE_TOKEN}"), "repo.value",
     "value: allowed-tools (not)", "6a0ac9895a904c37"),
    ("spec", skill("a", body=f"[a](missing.md?token={FAKE_TOKEN})\n"), "repo.links",
     "link: 'missing.md'", "adc206875cd5b999"),
    ("spec", skill("a", body=f"[a](missing.md#{FAKE_TOKEN})\n"), "repo.links",
     "link: 'missing.md'", "3a250682517be5cb"),
    ("spec", skill("a", body=f"[a](missing.md\\?k={FAKE_TOKEN})\n"), "repo.links",
     "link: 'missing.md'", "688b132d875a3606"),
    ("spec", skill("a", body=f"[a](missing.md\\#{FAKE_TOKEN})\n"), "repo.links",
     "link: 'missing.md'", "4b44eabed0fa6fae"),
    ("spec", skill("a", body=f"[a](missing.md&quest;k={FAKE_TOKEN})\n"), "repo.links",
     f"link: {_HIDDEN}", "e8a2454404489b52"),
    ("spec", skill("a", body=f"[a](missing.md&#35;{FAKE_TOKEN})\n"), "repo.links",
     f"link: {_HIDDEN}", "4dc6a131b57c0485"),
    ("spec", skill("a", body=f"[a](<missing file.md?k={FAKE_TOKEN}>)\n"), "repo.links",
     "link: 'missing file.md'", "8e7a57c0c48f03f3"),
    ("spec", skill("a", body=f"[a](//user:{FAKE_TOKEN}@example.test/x)\n"),
     "repo.link-outside-root", f"{_OUTSIDE}{_HIDDEN}", "d993fcd6c9327dfe"),
    ("spec", skill("a", body=f"[a](\\/\\/user:{FAKE_TOKEN}@example.test/x)\n"),
     "repo.link-outside-root", f"{_OUTSIDE}{_HIDDEN}", "71e031b25dd43165"),
    ("spec", skill("a", body=f"[a](%2F%2Fuser:{FAKE_TOKEN}@example.test/x)\n"),
     "repo.link-outside-root", f"{_OUTSIDE}{_HIDDEN}", "0a4d726be8145962"),
    ("spec", skill("a", body=f"[a](<\\\\user:{FAKE_TOKEN}@example.test\\x>)\n"),
     "repo.link-outside-root", f"{_OUTSIDE}{_HIDDEN}", "0773aa5d8a56beff"),
    ("spec", skill("a", body=f"[a](/user:{FAKE_TOKEN}@example.test/x)\n"),
     "repo.link-outside-root", f"{_OUTSIDE}{_HIDDEN}", "d0ff5ea1576d5949"),
    ("spec", skill("a", body=f"[a](///user:{FAKE_TOKEN}@example.test/x)\n"),
     "repo.link-outside-root", f"{_OUTSIDE}{_HIDDEN}", "645d256baaea114e"),
    ("spec", skill("a", body=f"[a](&sol;&sol;user:{FAKE_TOKEN}&commat;example.test/x)\n"),
     "repo.links", f"link: {_HIDDEN}", "692559210881fb76"),
    ("spec", skill("a", body=f"[a](//{FAKE_TOKEN}%2Fx@example.test/y)\n"),
     "repo.link-outside-root", f"{_OUTSIDE}{_HIDDEN}", "fe40128bdb53cae4"),
    ("spec", skill("a", body=f"[a](//hooks.example.test/services/{FAKE_TOKEN})\n"),
     "repo.link-outside-root", f"{_OUTSIDE}{_HIDDEN}", "32bc4ac81e85399c"),
]
QUOTED_IDS = ["name-value", "name-pattern", "unknown-key", "repo-schema-key", "repeated-key",
              "map-key", "yaml-alias", "yaml-tag", "unchecked-yaml-alias", "enum-value",
              "pattern-value", "const-value", "max-length-value", "type-value", "not-value",
              "link-query", "link-fragment", "escaped-link-query", "escaped-link-fragment",
              "entity-link-query", "entity-link-fragment",
              "angle-link-query", "link-user",
              "escaped-link-user", "encoded-link-user", "backslash-link-user",
              "rooted-link-user", "three-slash-link-user", "entity-link-user",
              "encoded-slash-in-link-user", "link-to-another-host"]
_CONFIG_RULES = {rule["id"]: rule for rule in (_KEY_RULE, _VALUE_RULE, _LINK_RULE)}
_CONFIG_RULES["repo.link-outside-root"] = _LINK_RULE


def _quoted_tree(tree, text, rule):
    files = {".agents/skills/a/SKILL.md": text}
    if rule in _CONFIG_RULES:
        files[".skillchecker.yaml"] = {"version": 1, "rules": [_CONFIG_RULES[rule]]}
    return tree(files)


@pytest.mark.parametrize("hosts, text, rule, message, _", QUOTED, ids=QUOTED_IDS)
@pytest.mark.parametrize("fmt", list(EMITTERS))
def test_no_finding_quotes_file_text(tree, capsys, monkeypatch, fmt, hosts, text, rule, message,
                                     _):
    # From the root: the report then holds no part of the temporary directory's path.
    monkeypatch.chdir(_quoted_tree(tree, text, rule))
    main(["lint", ".", "--hosts", hosts, "--format", fmt, "--fail-on", "never"])
    out, err = capsys.readouterr()
    # Any 5 characters of the token: the 4 a masked text may show are not enough to find.
    shown = [FAKE_TOKEN[i:i + 5] for i in range(len(FAKE_TOKEN) - 4)
             if FAKE_TOKEN[i:i + 5] in out + err]
    assert rule in out and shown == []


@pytest.mark.parametrize("hosts, text, rule, message, fingerprint", QUOTED, ids=QUOTED_IDS)
def test_masking_file_text_keeps_its_v1_fingerprint(tree, hosts, text, rule, message, fingerprint):
    findings = run(_quoted_tree(tree, text, rule), [hosts])
    assert [(f.message, f.v1) for f in findings if f.id == rule] == [(message, fingerprint)]


@pytest.mark.parametrize("hosts, text, rule, message, _", QUOTED, ids=QUOTED_IDS)
def test_a_v2_fingerprint_hashes_the_detail_as_shown(tree, hosts, text, rule, message, _):
    [finding] = [f for f in run(_quoted_tree(tree, text, rule), [hosts]) if f.id == rule]
    shown = message.split(": ", 1)[1]  # no rule message here holds ": "
    assert finding.fingerprint == v2(rule, ".agents/skills/a/SKILL.md", finding.host, shown)


def test_findings_that_show_the_same_message_on_one_line_are_all_reported(tree, capsys):
    # Leaving out what may hold a credential makes their messages equal.
    body = "[a](x.md?k=A) [b](x.md?k=B) [c](//host.test/A) [d](//host.test/B)\n"
    root = tree({".agents/skills/a/SKILL.md": skill("a", body=body),
                 ".skillchecker.yaml": {"version": 1, "rules": [_LINK_RULE]}})
    main(["lint", str(root), "--hosts", "spec", "--format", "json"])
    found = json.loads(capsys.readouterr().out)["findings"]
    assert sorted((f["id"], f["message"]) for f in found) == [
        ("repo.link-outside-root", f"{_OUTSIDE}link 3 on its line (target not shown)"),
        ("repo.link-outside-root", f"{_OUTSIDE}link 4 on its line (target not shown)"),
        *[("repo.links", "link: 'x.md'")] * 2]
    assert len({f["fingerprint"] for f in found}) == 4


def test_a_host_selected_twice_reports_each_finding_once(tree, capsys):
    root = tree({".agents/skills/a/SKILL.md": skill("b")})
    main(["lint", str(root), "--hosts", "spec,spec", "--format", "json", "--fail-on", "never"])
    found = json.loads(capsys.readouterr().out)["findings"]
    assert [f["id"] for f in found] == ["spec.name-matches-dir"]


@pytest.mark.skipif(os.name == "nt", reason="Windows reads '..' before a link: one directory")
def test_two_roots_shown_at_one_path_keep_their_own_findings(tree, capsys, monkeypatch):
    # 'jump/../actual' is alt/actual, but shows as 'actual': an error of one root must not be
    # dropped for an info finding of the other that shows the same message.
    def rules(severity):
        return {"version": 1, "rules": [{**_LINK_RULE, "severity": severity}]}
    base = tree({"actual/.agents/skills/a/SKILL.md": skill("a", body="[x](missing.md?v=A)\n"),
                 "actual/.skillchecker.yaml": rules("error"),
                 "alt/actual/.agents/skills/a/SKILL.md": skill("a", body="[x](missing.md?v=B)\n"),
                 "alt/actual/.skillchecker.yaml": rules("info"),
                 "alt/child/.keep": ""})
    os.symlink(base / "alt" / "child", base / "jump", target_is_directory=True)
    monkeypatch.chdir(base)
    assert main(["lint", "actual", "jump/../actual", "--hosts", "spec", "--format", "json"]) == 1
    found = json.loads(capsys.readouterr().out)["findings"]
    assert sorted(f["severity"] for f in found) == ["error", "info"]


# Each target is hidden for one reason, or shown though it looks close to one.
@pytest.mark.parametrize("target, shown", [
    ("name@x.md", None), ("sub/d:x.md", None), ("name;x.md", None), ("name=x.md", None),
    ("name&x.md", None), ("name%x.md", None), ("name%40x.md", None), ("name%3Ax.md", None),
    ("name%E2%80%8Bx.md", None), ("%2F%2Fhost/x.md", None), ("//host/x.md", None),
    ("sub%2Fname.md", "'sub%2Fname.md'"), ("my%20file.md", "'my%20file.md'"),
    ("C:", "'C:'"), ("c:x.md", "'c:x.md'"), ("docs\\?k=x", "'docs'"),
    ("docs\\\\?k=x", "'docs\\\\'"), ("docs\\\\\\?k=x", "'docs\\\\'"),
    ("<docs\\\\#part>", "'docs\\\\'")])
def test_a_link_target_is_shown_only_when_plain(tree, target, shown):
    root = tree({".agents/skills/a/SKILL.md": skill("a", body=f"[x]({target})\n"),
                 ".skillchecker.yaml": {"version": 1, "rules": [_LINK_RULE]}})
    [finding] = [f for f in run(root, ["spec"]) if f.id.startswith("repo.link")]
    assert finding.message.split(": ", 1)[1] == (shown or "link 1 on its line (target not shown)")


def _agent(*extra: str) -> str:
    return "---\n" + "\n".join(["name: a", "description: An agent.", *extra]) + "\n---\nBody\n"


_CLAUDE_VALUE = "value not one the Claude Code subagent frontmatter reference documents: "


@pytest.mark.parametrize("hosts, path, text, message", [
    # A key the schema names under `properties`, and an array index, are shown.
    ("spec", ".agents/skills/a/SKILL.md", skill("a", "metadata: x"),
     "metadata must map string keys to string values: metadata (type)"),
    ("claude-code", ".claude/agents/a.md", _agent("mcpServers:", "  - 1"),
     f"{_CLAUDE_VALUE}mcpServers.0 (type)"),
    ("vscode", ".github/agents/a.agent.md", _agent("target: github-copilot", "handoffs: []"),
     "the schema this file's target selects does not accept this field: handoffs (not)"),
    # A key the file chose is masked, whatever its type and even when the schema names a key
    # of that spelling at another depth.
    ("claude-code", ".claude/agents/a.md", _agent("mcpServers:", "  - 738291: x"),
     f"{_CLAUDE_VALUE}'mcpS***' (19 characters) (type)"),
    ("spec", ".agents/skills/a/SKILL.md", skill("a", "metadata:", "  metadata:", "    - x"),
     "metadata must map string keys to string values: 'meta***' (17 characters) (type)"),
], ids=["named-key", "array-index", "named-key-under-then", "number-key",
        "key-spelled-as-a-named-key"])
def test_a_schema_finding_shows_only_the_keys_the_schema_names(tree, hosts, path, text, message):
    assert [f.message for f in run(tree({path: text}), [hosts])] == [message]


# PyYAML builds an int with more digits than Python prints by default.
_LONG_HEX = "0x" + "f" * 3650
_NO_LIMIT = pytest.mark.skipif(not HAS_DIGIT_LIMIT, reason="Python prints any int before 3.10.7")


@pytest.mark.parametrize("hosts, extra, found", [
    ("claude-code", ['"\\uD800": {x: 1}'],
     ("host.claude-code.unknown-key", "'***' (1 characters)")),
    pytest.param("claude-code", [f"? {_LONG_HEX}", ": x"],
                 ("host.claude-code.unknown-key", "'0xff***' (3652 characters)"), marks=_NO_LIMIT),
    pytest.param("vscode", [f"name: {_LONG_HEX}"], ("host.vscode.required-field", "name (type)"),
                 marks=_NO_LIMIT),
    # PyYAML builds an !!int from a mapping's '=' entry too.
    pytest.param("vscode", [f"name: !!int {{=: {_LONG_HEX}}}"],
                 ("host.vscode.required-field", "name (type)"), marks=_NO_LIMIT),
    ("spec", ['"\\uD800": 1', '"\\uD800": 2'],
     ("spec.duplicate-key", "'***' (1 characters) repeated")),
], ids=["lone-surrogate-key", "long-int-key", "long-int-value", "long-int-value-entry",
        "repeated-lone-surrogate-key"])
def test_a_key_or_value_python_cannot_encode_or_print_is_reported_not_a_crash(
        tree, capsys, default_int_digit_limit, hosts, extra, found):
    root = tree({".claude/skills/a/SKILL.md": skill("a", *extra)})
    main(["lint", str(root), "--hosts", hosts, "--format", "json"])
    rule, detail = found
    assert [(f["id"], f["message"].rsplit(": ", 1)[-1])
            for f in json.loads(capsys.readouterr().out)["findings"] if f["id"] == rule] == [
        (rule, detail)]


def test_a_lone_surrogate_key_and_the_bytes_it_encodes_to_differ_in_fingerprint(tree):
    # As UTF-8 with surrogatepass, "\uD800" is the 3 bytes surrogateescape gives for the other;
    # on one line, the two findings' fingerprints hash the same line text.
    line = '{name: a, description: ok, "\\uD800": x, "\\uDCED\\uDCA0\\uDC80": y}'
    root = tree({".claude/skills/a/SKILL.md": f"---\n{line}\n---\nBody\n"})
    prints = {f.fingerprint for f in run(root, ["claude-code"])
              if f.id == "host.claude-code.unknown-key"}
    assert len(prints) == 2


@pytest.mark.parametrize("value, message", [
    ("license: x", "value: license (enum)"),
    ("metadata: {k: 1}", "value: '***' (10 characters) (type)")], ids=["named", "map-key"])
def test_a_field_checked_under_else_is_shown_when_the_schema_names_it(tree, value, message):
    rule = {**_VALUE_RULE, "check": {"type": "schema", "schema": {
        "if": {"required": ["compatibility"]},
        "else": {"properties": {"license": {"enum": ["MIT"]},
                                "metadata": {"additionalProperties": {"type": "string"}}}}}}}
    root = tree({".agents/skills/a/SKILL.md": skill("a", value),
                 ".skillchecker.yaml": {"version": 1, "rules": [rule]}})
    assert [f.message for f in run(root, ["spec"]) if f.id == "repo.value"] == [message]


@pytest.mark.parametrize("line, message", [
    # One character, a token name or the reader's error holds no text worth hiding.
    ("license: \"a\\q\"", "found unknown escape character 'q'"),
    ("license: [a, b", "expected ',' or ']', but got '<stream end>'"),
    ("license: a\x01b", "unacceptable character #x0001: special characters are not allowed\n"
                        "  in \"<unicode string>\", position 56"),
    # Any other message: the parser's text may hold the file's, in full or cut short.
    (f"license: *{FAKE_TOKEN}", "YAML error at line 4, column 10"),
    ("license: !<tag:a'b> x", "YAML error at line 4, column 10"),
    ("license: !<%3Cscalar%3E> x", "YAML error at line 4, column 10"),
    ("license: !!int SyntheticValue" + "x" * 210, "YAML error at line 4, column 10"),
    ("license: !!binary \u00e4", "YAML error at line 4, column 10"),
    ("license: !!int second occurrence", "YAML error at line 4, column 10"),
    # PyYAML fails with a KeyError that quotes the value, in a traceback before this was caught.
    (f"license: !!bool {FAKE_TOKEN}", "YAML error at line 4, column 10"),
], ids=["one-character", "token-name", "reader", "alias", "tag", "tag-spelled-as-a-token",
        "value-cut-short", "binary", "holds-a-safe-message", "bool-tag"])
def test_a_yaml_error_shows_only_a_message_of_a_safe_shape(tree, line, message):
    [finding] = run(tree({".agents/skills/a/SKILL.md": skill("a", line)}), ["hermes"])
    assert finding.message == f"{_REJECTED}{message}"


def test_a_fixed_yaml_error_message_is_not_masked(tree):
    root = tree({".claude/skills/a/SKILL.md": "---\nname: a\n"})
    assert [f.message for f in run(root, ["claude-code"])] == [
        "frontmatter does not parse, so these checks did not run: frontmatter has no closing "
        "'---' (claude-code)"]


@pytest.mark.parametrize("absolute", [False, True])
def test_a_shared_baseline_entry_is_unused_only_if_no_root_matches_it(tree, capsys, monkeypatch,
                                                                      absolute):
    # The first entry matches a finding in root one only, the second one in root two only.
    prints = []
    for name in ("one", "two"):
        root = tree({f"{name}/.agents/skills/{name}/SKILL.md": skill(name, "platforms: linux")})
        [finding] = run(root / name, ["spec"])
        prints.append(finding.fingerprint)
    base = tree({"ci/.skillchecker.yaml": "version: 1\nbaseline: baseline.yaml\n",
                 "ci/baseline.yaml": "entries:\n" + "".join(
                     f"  - fingerprint: {fp}\n    reason: r\n"
                     for fp in [*prints, "0123456789abcdef-1"])})
    monkeypatch.chdir(base)
    # The roots are spelled differently, so each gives the baseline another path.
    one = str(base / "one") if absolute else "one"
    assert main(["lint", one, "two", "--config", "ci/.skillchecker.yaml", "--hosts", "spec",
                 "--format", "json"]) == 0
    got = [(f["id"], f["path"], f["line"]) for f in json.loads(capsys.readouterr().out)["findings"]]
    assert got == [("repo.baseline-unused", "ci/baseline.yaml", 6)]


def test_each_entry_of_a_shared_baseline_is_reported_once_per_entry(tree, capsys, monkeypatch):
    base = tree({"ci/.skillchecker.yaml": "version: 1\nbaseline: baseline.yaml\n",
                 "ci/baseline.yaml": "entries: [{fingerprint: 0123456789abcdef-1, reason: r}, "
                                     "{fingerprint: 0123456789abcdef-1, reason: r},\n"
                                     "  {fingerprint: 0123456789abcdef-1}]\n",
                 "one/.agents/skills/a/SKILL.md": skill("a"),
                 "two/.agents/skills/b/SKILL.md": skill("b")})
    monkeypatch.chdir(base)
    assert main(["lint", str(base / "one"), "two", "--config", "ci/.skillchecker.yaml",
                 "--hosts", "spec", "--format", "json"]) == 1
    got = [(f["id"], f["path"], f["line"]) for f in json.loads(capsys.readouterr().out)["findings"]]
    assert got == [("repo.baseline-unused", "ci/baseline.yaml", 1),
                   ("repo.baseline-unused", "ci/baseline.yaml", 1),
                   ("repo.baseline-reason", "ci/baseline.yaml", 2)]


@pytest.mark.parametrize("absolute", ["one", "two"])
def test_a_shared_baseline_entry_is_reported_once_however_the_roots_are_spelled(tree, capsys,
                                                                             monkeypatch,
                                                                             absolute):
    # A relative and an absolute root give the baseline two paths from the roots.
    base = tree({"config.yaml": "version: 1\nbaseline: b.yaml\n",
                 "b.yaml": "entries:\n- fingerprint: 0123456789abcdef-1\n",
                 "one/.agents/skills/a/SKILL.md": skill("a"),
                 "two/.agents/skills/b/SKILL.md": skill("b")})
    monkeypatch.chdir(base)
    roots = [str(base / r) if r == absolute else r for r in ("one", "two")]
    lint = ["--config", "config.yaml", "--hosts", "spec", "--format", "json"]
    assert main(["lint", *roots, *lint]) == 1
    got = [(f["id"], f["line"]) for f in json.loads(capsys.readouterr().out)["findings"]]
    assert got == [("repo.baseline-reason", 2)]
    # One root spelled two ways is one directory: refused as any overlap.
    assert main(["lint", "one", str(base / "one"), *lint]) == 2
    assert "overlap" in capsys.readouterr().err


def test_a_shared_baseline_report_has_one_fingerprint_whatever_the_roots(tree, capsys,
                                                                        monkeypatch):
    # Roots at different depths have different paths to the baseline. Its reports hash the
    # path from the config's directory, as for a root that holds its config: here 'b.yaml'.
    entries = ("entries:\n- fingerprint: 0123456789abcdef-1\n"
               "- fingerprint: fedcba9876543210-1\n  reason: r\n")
    base = tree({"ci/cfg.yaml": "version: 1\nbaseline: b.yaml\n", "ci/b.yaml": entries,
                 "one/.agents/skills/a/SKILL.md": skill("a"),
                 "sub/two/.agents/skills/b/SKILL.md": skill("b"),
                 "own/.skillchecker.yaml": "version: 1\nbaseline: b.yaml\n", "own/b.yaml": entries})
    monkeypatch.chdir(base)
    own = [(f.id, f.fingerprint) for f in run(base / "own", ["spec"])]
    assert [i for i, _ in own] == ["repo.baseline-reason", "repo.baseline-unused"]
    for roots in (["one", "sub/two"], ["sub/two", "one"]):
        assert main(["lint", *roots, "--config", "ci/cfg.yaml", "--hosts", "spec",
                     "--format", "json"]) == 1
        found = json.loads(capsys.readouterr().out)["findings"]
        assert [(f["id"], f["fingerprint"]) for f in found] == own


@pytest.mark.parametrize("order", [("a", "b"), ("b", "a")])
def test_a_root_config_cannot_use_another_roots_baseline(tree, capsys, monkeypatch, order):
    base = tree({"a/.skillchecker.yaml": "version: 1\nbaseline: base.yml\n",
                 "a/base.yml": "entries: []\n",
                 "b/.skillchecker.yaml": "version: 1\nbaseline: ../a/base.yml\n"})
    monkeypatch.chdir(base)
    assert main(["lint", *order, "--hosts", "spec"]) == 2
    assert "outside the lint root" in capsys.readouterr().err


def test_a_host_named_twice_reports_each_finding_once_with_its_fingerprint(tree, capsys):
    root = tree({"one/.agents/skills/a/SKILL.md": skill("a", "platforms: linux"),
                 "two/.claude/skills/a/SKILL.md": "---\nname: a\n"})
    assert main(["lint", str(root / "one"), "--hosts", "spec,spec", "--format", "json"]) == 1
    assert [f["id"] for f in json.loads(capsys.readouterr().out)["findings"]] == [
        "spec.unknown-key"]
    # f63cdc3c780aafc5 is the v1 fingerprint this finding has always had with the host named
    # twice. Its message names the host twice, as it always has, and v2 hashes that.
    assert [f.v1 for f in run(root / "two", ["claude-code", "claude-code"])] == [
        "f63cdc3c780aafc5"]
    main(["lint", str(root / "two"), "--hosts", "claude-code,claude-code", "--format", "json"])
    [finding] = json.loads(capsys.readouterr().out)["findings"]
    shown = "frontmatter has no closing '---' (claude-code, claude-code)"
    assert (finding["id"], finding["message"].split(": ", 1)[1], finding["fingerprint"]) == (
        "repo.frontmatter-unchecked", shown,
        v2("repo.frontmatter-unchecked", ".claude/skills/a/SKILL.md", "repo", shown))


def test_two_findings_with_one_message_on_one_line_are_both_reported(tree, capsys):
    root = tree({".github/agents/a.agent.md": "---\ndescription: d\ntarget: github-copilot\n"
                 "mcp-servers:\n  s: {command: x, args: [], tools: [a], env: {A: [1], B: [2]}}\n"
                 "---\nx\n"})
    main(["lint", str(root), "--hosts", "vscode", "--format", "json"])
    prints = [f["fingerprint"] for f in json.loads(capsys.readouterr().out)["findings"]]
    assert len(prints) == len(set(prints)) == 2
