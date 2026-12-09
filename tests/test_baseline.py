import gc
import hashlib
import json
import tracemalloc
from types import SimpleNamespace

import pytest

from helpers import skill
from skillchecker import baseline, engine, frontmatter, model
from skillchecker.cli import main, run


def _tree_with_baseline(tree, entries_yaml: str):
    return tree({".agents/skills/a/SKILL.md": skill("a", "platforms: linux"),
                 ".skillchecker.yaml": {"version": 1, "baseline": "baseline.yaml"},
                 "baseline.yaml": "entries:\n" + entries_yaml})


def _fingerprint(tree) -> str:
    root = tree({".agents/skills/a/SKILL.md": skill("a", "platforms: linux")})
    [finding] = run(root, ["spec"])
    return finding.fingerprint


def test_entry_with_reason_suppresses_the_finding(tree):
    fp = _fingerprint(tree)
    root = _tree_with_baseline(tree, f"  - fingerprint: {fp}\n    reason: Hermes key, reviewed\n")
    assert run(root, ["spec"]) == []
    assert main(["lint", str(root), "--hosts", "spec"]) == 0


def test_entry_without_reason_is_an_error_and_suppresses_nothing(tree, capsys):
    fp = _fingerprint(tree)
    root = _tree_with_baseline(tree, f"  - fingerprint: {fp}\n  - fingerprint: {fp}\n    reason: \"  \"\n")
    got = sorted((f.id, f.path, f.line) for f in run(root, ["spec"]))
    assert got == [("repo.baseline-reason", "baseline.yaml", 2),
                   ("repo.baseline-reason", "baseline.yaml", 3),
                   ("spec.unknown-key", ".agents/skills/a/SKILL.md", 4)]
    assert main(["lint", str(root), "--hosts", "spec"]) == 1


def test_fingerprint_survives_a_line_shift(tree):
    fp = _fingerprint(tree)
    root = tree({".agents/skills/a/SKILL.md": skill("a", "license: MIT", "platforms: linux")})
    [finding] = run(root, ["spec"])
    assert finding.line == 5 and finding.fingerprint == fp


def test_an_entry_for_one_missing_field_does_not_hide_another(tree):
    no_description = tree({".agents/skills/a/SKILL.md": "---\nname: a\n---\n# A\n"})
    [finding] = run(no_description, ["spec"])
    root = tree({".agents/skills/a/SKILL.md": "---\ndescription: Use when x.\n---\n# A\n",
                 ".skillchecker.yaml": {"version": 1, "baseline": "baseline.yaml"},
                 "baseline.yaml": f"entries:\n  - fingerprint: {finding.fingerprint}\n"
                                  "    reason: reviewed\n"})
    assert [(f.id, f.message) for f in run(root, ["spec"])] == [
        ("spec.required-field", "required field missing: 'name' is a required property"),
        ("repo.baseline-unused", f"baseline entry matches no finding: {finding.fingerprint}")]


def test_findings_on_one_line_have_distinct_fingerprints(tree):
    root = tree({".claude/skills/a/SKILL.md":
                 "---\n{name: a, description: Use when x., foo: 1, bar: 2}\n---\n# A\n"})
    findings = run(root, ["claude-code"])
    assert [f.id for f in findings] == ["host.claude-code.unknown-key"] * 2
    assert findings[0].fingerprint != findings[1].fingerprint


def test_a_key_the_file_chose_is_masked_in_the_message_but_not_the_fingerprint(tree):
    # efa648545a5bf9f4 is the fingerprint this finding had while its message quoted the key, so
    # a baseline entry written then still matches.
    root = tree({".claude/agents/a.md": "---\nname: a\ndescription: Reviews.\nmcpServers:\n"
                                        "  - sk-canary: 5\n---\nx\n"})
    [finding] = run(root, ["claude-code"])
    assert finding.message.endswith(": 'mcpS***' (22 characters) (type)") \
        and finding.fingerprint == "efa648545a5bf9f4"


def test_findings_under_one_map_on_one_line_have_distinct_fingerprints(tree):
    root = tree({".github/agents/a.agent.md": "---\ndescription: d\ntarget: github-copilot\nmcp-servers:\n"
                 "  s: {command: x, args: [], tools: [a], env: {A: [1], B: [2]}}\n---\nx\n"})
    first, second = run(root, ["vscode"])
    assert first.message == second.message and first.fingerprint != second.fingerprint


class _CountingSha256:
    """hashlib.sha256 that adds the bytes it hashes to `counted`."""

    def __init__(self, counted: list[int], data: bytes = b"", state=None):
        self.counted, self.state = counted, state or hashlib.sha256()
        self.update(data)

    def update(self, data: bytes) -> None:
        self.counted[0] += len(data)
        self.state.update(data)

    def copy(self) -> "_CountingSha256":
        return _CountingSha256(self.counted, state=self.state.copy())

    def hexdigest(self) -> str:
        return self.state.hexdigest()


def _long_tools_line(tree, items: int, padding: int):
    # Each integer is a finding on the tools line, which ends with a long string, then spaces
    # that the fingerprint strips.
    return tree({".github/agents/a.agent.md": "---\ndescription: d\ntools: ["
                 + "1, " * items + "x" * padding + "]  \n---\nx\n"})


def test_findings_on_one_long_line_hash_the_line_once(tree, monkeypatch):
    counted = [0]
    monkeypatch.setattr(model, "hashlib", SimpleNamespace(
        sha256=lambda data=b"": _CountingSha256(counted, data)))
    padding = 100_000
    for items in (100, 200):
        root = _long_tools_line(tree, items, padding)
        counted[0] = 0
        findings = run(root, ["vscode"])
        assert len(findings) == items
        assert padding < counted[0] < 2 * padding, (items, counted[0])
    # The fingerprints the findings had when each whole key was hashed at once, so baselines
    # match: the first, which hashes the line, and two that reuse its hash.
    assert [findings[i].fingerprint for i in (0, 1, -1)] == [
        "94a5b3593ed4404f", "d1c7f882149d9dfa", "aad8ee05a2dc3bfe"]


def _long_baseline_line(tree, padding: int):
    return tree({".agents/skills/a/SKILL.md": skill("a"),
                 ".skillchecker.yaml": {"version": 1, "baseline": "baseline.yaml"},
                 "baseline.yaml": "entries:\n  - {fingerprint: 0123456789abcdef} # "
                                  + "x" * padding + "\n"})


def _stop_after_the_schema(rules, ctx, reported):
    raise RuntimeError("stopped")


@pytest.mark.parametrize("make, hosts, stop", [
    (lambda tree, padding: _long_tools_line(tree, 1, padding), ["vscode"], False),
    (_long_baseline_line, ["spec"], False),
    # The vscode schema finding is made before the checks, which raise.
    (lambda tree, padding: _long_tools_line(tree, 1, padding), ["vscode"], True),
], ids=["lint", "baseline", "lint-raises"])
def test_a_run_keeps_no_line_after_it_returns(tree, monkeypatch, make, hosts, stop):
    run(make(tree, 10), hosts)  # what a first run loads and keeps
    root = make(tree, 500_000)
    if stop:
        monkeypatch.setattr(engine, "_run_checks", _stop_after_the_schema)
    tracing = tracemalloc.is_tracing()  # as PYTHONTRACEMALLOC starts it
    if not tracing:
        tracemalloc.start()
    try:
        gc.collect()
        before, _ = tracemalloc.get_traced_memory()
        if stop:
            with pytest.raises(RuntimeError, match="stopped"):
                run(root, hosts)
        else:
            assert len(run(root, hosts)) == 1
        gc.collect()
        kept = tracemalloc.get_traced_memory()[0] - before
    finally:
        if not tracing:
            tracemalloc.stop()
    assert kept < 250_000, kept


def test_a_line_limit_fingerprint_survives_edits_to_the_text(tree):
    prints = []
    for body in ("x\n" * 497, "intro\n" + "y\n" * 520):
        root = tree({".agents/skills/a/SKILL.md": skill("a", body=body)})
        [finding] = run(root, ["spec"])
        prints.append(finding.fingerprint)
    assert prints[0] == prints[1]


def test_a_large_baseline_applies(tree):
    fp = _fingerprint(tree)
    entries = "".join(f"  - fingerprint: '{i:016x}'\n    reason: r\n" for i in range(4000))
    root = _tree_with_baseline(tree, entries + f"  - fingerprint: {fp}\n    reason: r\n")
    assert [(f.id, f.line) for f in run(root, ["spec"])] == [
        ("repo.baseline-unused", line) for line in range(2, 8002, 2)]


@pytest.mark.parametrize("text, line", [
    ("<<: {entries: []}\n", None),
    ("<<:\n  entries:\n    - fingerprint: 0123456789abcdef\n", 3),
    # YAML keeps the last of two keys: its entries are the ones that count and get reported.
    ("entries: []\nentries:\n  - fingerprint: 0123456789abcdef\n", 3),
    ("entries:\n  - fingerprint: 0123456789abcdef\nentries:\n  - fingerprint: 0123456789abcdef\n", 4),
    # An entry that starts a line belongs to that line, not to the one before.
    ("entries: [\n{fingerprint: 0123456789abcdef}]\n", 2),
])
def test_entries_are_read_and_reported_as_yaml_builds_them(tree, text, line):
    root = tree({".agents/skills/a/SKILL.md": skill("a"),
                 ".skillchecker.yaml": {"version": 1, "baseline": "baseline.yaml"},
                 "baseline.yaml": text})
    got = [(f.id, f.line) for f in run(root, ["spec"])]
    assert got == ([] if line is None else [("repo.baseline-reason", line)])


class _CountingPattern:
    """A compiled pattern that counts the matches it finds."""

    def __init__(self, pattern):
        self.pattern, self.matches = pattern, 0

    def findall(self, *args):
        found = self.pattern.findall(*args)
        self.matches += len(found)
        return found

    def finditer(self, *args):
        for match in self.pattern.finditer(*args):
            self.matches += 1
            yield match

    def split(self, *args):
        parts = self.pattern.split(*args)
        self.matches += len(parts) - 1
        return parts


def test_entry_lines_are_found_in_time_linear_in_the_baseline(tmp_path, monkeypatch):
    counted = []
    for size in (500, 1000):
        entries = "".join(f"  - fingerprint: '{i:016x}'\n    reason: r\n" for i in range(size))
        path = tmp_path / f"{size}.yaml"
        path.write_text(f"entries:\n{entries}  - fingerprint: 0123456789abcdef\n", encoding="utf-8")
        pattern = _CountingPattern(frontmatter._LINE_BREAK)
        monkeypatch.setattr(frontmatter, "_LINE_BREAK", pattern)
        *unused, finding = baseline.apply([], tmp_path, path, tmp_path)
        assert [f.line for f in unused] == list(range(2, 2 * size + 2, 2))
        assert (finding.id, finding.line) == ("repo.baseline-reason", 2 * size + 2)
        counted.append(pattern.matches)
    # Twice the entries, at most twice the line breaks matched: not once per entry.
    assert 0 < counted[1] <= 2 * counted[0], counted


def test_an_entry_that_matches_no_finding_is_reported_at_its_line(tree):
    fp = _fingerprint(tree)
    root = _tree_with_baseline(tree, f"  - fingerprint: {fp}\n    reason: r\n"
                                     "  - fingerprint: 0123456789abcdef\n    reason: file deleted\n")
    [finding] = run(root, ["spec"])
    assert (finding.id, finding.path, finding.line, finding.severity.value) == (
        "repo.baseline-unused", "baseline.yaml", 4, "info")
    assert "0123456789abcdef" in finding.message
    assert main(["lint", str(root), "--hosts", "spec"]) == 0
    assert main(["lint", str(root), "--hosts", "spec", "--fail-on", "info"]) == 1


def test_stale_entries_on_one_line_are_reported_in_time_linear_in_the_line(tmp_path,
                                                                          monkeypatch):
    hashed = []
    for size in (100, 200):
        entries = ", ".join(f"{{fingerprint: '{i:016x}', reason: r}}" for i in range(size))
        path = tmp_path / f"{size}.yaml"
        path.write_text(f"entries: [{entries}]\n", encoding="utf-8")
        counted = [0]
        real = hashlib.sha256

        def sha256(data, counted=counted, real=real):
            counted[0] += len(data)
            return real(data)

        monkeypatch.setattr(model.hashlib, "sha256", sha256)
        assert len(baseline.apply([], tmp_path, path, tmp_path)) == size
        monkeypatch.undo()
        hashed.append(counted[0])
    # Twice the entries, at most about twice the bytes hashed: not the whole line per entry.
    assert hashed[1] <= 2.2 * hashed[0], hashed


def _long_skill(tree, lines: int, entries_yaml: str = "", folder: str = ""):
    """A SKILL.md of `lines` lines, over the spec's limit of 499, and a baseline."""
    files = {f"{folder}.agents/skills/a/SKILL.md": skill("a", body="x\n" * (lines - 4))}
    if entries_yaml:
        files.update({".skillchecker.yaml": {"version": 1, "baseline": "baseline.yaml"},
                      "baseline.yaml": "entries:\n" + entries_yaml})
    return tree(files)


# The fingerprints these findings had before entries took a size: existing entries hold them.
SKILL_MD_LINES, AGENTS_MD_BYTES = "06c2ed87a3b48dac", "e927248a0298e51b"


def test_an_entry_with_a_size_accepts_a_line_limit_finding_only_up_to_that_size(tree):
    [finding] = run(_long_skill(tree, 648), ["spec"])
    assert (finding.message, finding.fingerprint) == (
        "SKILL.md is not under 500 lines: 648 lines, limit 499", SKILL_MD_LINES)
    entry = f"  - fingerprint: {SKILL_MD_LINES}\n    reason: r\n    size: 648\n"
    for lines in (648, 600):
        assert run(_long_skill(tree, lines, entry), ["spec"]) == []
    [grown] = run(_long_skill(tree, 948, entry), ["spec"])
    assert (grown.id, grown.fingerprint, grown.message) == (
        "spec.skill-md-max-lines", SKILL_MD_LINES,
        "SKILL.md is not under 500 lines: 948 lines, limit 499 (baseline size 648)")


def test_an_entry_with_a_size_accepts_a_byte_limit_finding_only_up_to_that_size(tree):
    def agents_md(size: int, entries_yaml: str = ""):
        files = {"AGENTS.md": "x" * size}
        if entries_yaml:
            files.update({".skillchecker.yaml": {"version": 1, "baseline": "baseline.yaml"},
                          "baseline.yaml": "entries:\n" + entries_yaml})
        return run(tree(files), ["codex"])

    [finding] = agents_md(40000)
    assert finding.fingerprint == AGENTS_MD_BYTES
    entry = f"  - fingerprint: {AGENTS_MD_BYTES}\n    reason: r\n    size: 40000\n"
    assert agents_md(40000, entry) == []
    [grown] = agents_md(40001, entry)
    assert grown.fingerprint == AGENTS_MD_BYTES


def test_an_entry_without_a_size_still_hides_a_size_finding_and_asks_for_its_size(tree):
    asks = []
    for lines in (648, 948):
        root = _long_skill(tree, lines, f"  - fingerprint: {SKILL_MD_LINES}\n    reason: r\n")
        [ask] = run(root, ["spec"])
        assert (ask.id, ask.path, ask.line, ask.severity.value) == (
            "repo.baseline-size", "baseline.yaml", 2, "info")
        assert ask.message.endswith(f": {SKILL_MD_LINES}; add 'size: {lines}'")
        asks.append(ask.fingerprint)
        assert main(["lint", str(root), "--hosts", "spec"]) == 0
    assert asks[0] == asks[1]


def test_of_several_entries_for_one_finding_the_largest_size_or_none_counts(tree):
    def entries(*sizes):
        return "".join(f"  - fingerprint: {SKILL_MD_LINES}\n    reason: r\n"
                       + ("" if size is None else f"    size: {size}\n") for size in sizes)

    for order in (1, -1):
        assert run(_long_skill(tree, 948, entries(*[600, 948][::order])), ["spec"]) == []
        [grown] = run(_long_skill(tree, 948, entries(*[600, 947][::order])), ["spec"])
        assert grown.message.endswith(" (baseline size 947)")
        [ask] = run(_long_skill(tree, 948, entries(*[600, None][::order])), ["spec"])
        assert ask.id == "repo.baseline-size"


def test_a_shared_entry_without_a_size_asks_once_for_the_largest_size(tree, capsys, monkeypatch):
    for folder, lines in (("one/", 948), ("two/", 648)):
        _long_skill(tree, lines, folder=folder)
    base = tree({"ci/.skillchecker.yaml": "version: 1\nbaseline: baseline.yaml\n",
                 "ci/baseline.yaml": f"entries:\n  - fingerprint: {SKILL_MD_LINES}\n"
                                     "    reason: r\n"})
    monkeypatch.chdir(base)
    for roots in (["one", "two"], ["two", "one"]):
        assert main(["lint", *roots, "--config", "ci/.skillchecker.yaml", "--hosts", "spec",
                     "--format", "json"]) == 0
        [ask] = json.loads(capsys.readouterr().out)["findings"]
        assert (ask["id"], ask["path"], ask["line"]) == ("repo.baseline-size", "ci/baseline.yaml", 2)
        assert ask["message"].endswith("add 'size: 948'")


def test_an_entry_with_a_size_hides_no_finding_that_has_no_size(tree):
    fp = _fingerprint(tree)
    root = _tree_with_baseline(tree, f"  - fingerprint: {fp}\n    reason: r\n    size: 9\n")
    [finding] = run(root, ["spec"])
    assert (finding.id, finding.fingerprint) == ("spec.unknown-key", fp)
    assert "baseline size" not in finding.message
