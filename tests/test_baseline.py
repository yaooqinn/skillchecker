import hashlib
import json
from types import SimpleNamespace

import pytest

from helpers import skill, v2
from skillchecker import baseline, frontmatter, model
from skillchecker.cli import main, run
from skillchecker.model import Finding, Rule, Severity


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


def test_a_key_the_file_chose_is_masked_in_the_message_and_its_fingerprint(tree):
    # The fingerprint hashes the key as the message shows it.
    root = tree({".claude/agents/a.md": "---\nname: a\ndescription: Reviews.\nmcpServers:\n"
                                        "  - sk-canary: 5\n---\nx\n"})
    [finding] = run(root, ["claude-code"])
    shown = "'mcpS***' (22 characters) (type)"
    assert finding.message.endswith(f": {shown}")
    assert finding.fingerprint == v2(finding.id, ".claude/agents/a.md", "claude-code", shown)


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


def _long_tools_line(tree, items: int, padding: int, name: str = "a"):
    return tree({f".github/agents/{name}.agent.md": "---\ndescription: d\ntools: ["
                 + "1, " * items + "x" * padding + "]  \n---\nx\n"})


def test_findings_on_one_long_line_never_hash_it(tree, monkeypatch):
    # A fingerprint hashes what the finding shows, never the line, which may hold thousands of
    # findings.
    counted = [0]
    monkeypatch.setattr(model, "hashlib", SimpleNamespace(
        sha256=lambda data=b"": _CountingSha256(counted, data)))
    padding = 100_000
    for items in (100, 200):
        root = _long_tools_line(tree, items, padding)
        counted[0] = 0
        findings = run(root, ["vscode"])
        assert len(findings) == items
        assert counted[0] < padding, (items, counted[0])


def test_reasonless_entries_on_one_long_baseline_line_never_hash_it(tree, monkeypatch):
    counted = [0]
    monkeypatch.setattr(model, "hashlib", SimpleNamespace(
        sha256=lambda data=b"": _CountingSha256(counted, data)))
    padding = 100_000
    entries = ", ".join(f"{{fingerprint: '{i:016x}{suffix}'}}" for i in range(100)
                        for suffix in ("-1", "-2"))
    root = tree({".agents/skills/a/SKILL.md": skill("a"),
                 ".skillchecker.yaml": {"version": 1, "baseline": "baseline.yaml"},
                 "baseline.yaml": f"entries: [{entries}] # {'x' * padding}\n"})
    assert [f.line for f in run(root, ["spec"])] == [1] * 200
    assert counted[0] < padding, counted[0]


def test_unused_and_sizeless_entries_on_one_long_baseline_line_never_hash_it(tree,
                                                                            monkeypatch):
    root = _long_skill(tree, 600)
    fp = run(root, ["spec"])[0].fingerprint
    counted = [0]
    monkeypatch.setattr(model, "hashlib", SimpleNamespace(
        sha256=lambda data=b"": _CountingSha256(counted, data)))
    padding = 100_000
    entries = ", ".join([f"{{fingerprint: '{i:016x}-1', reason: r}}" for i in range(100)]
                        + [f"{{fingerprint: {fp}, reason: r{i}}}" for i in range(100)])
    (root / ".skillchecker.yaml").write_text("version: 1\nbaseline: baseline.yaml\n",
                                             encoding="utf-8")
    (root / "baseline.yaml").write_text(f"entries: [{entries}] # {'x' * padding}\n",
                                        encoding="utf-8")
    counted[0] = 0
    assert sorted({(f.id, f.line) for f in run(root, ["spec"])}) == [
        ("repo.baseline-size", 1), ("repo.baseline-unused", 1)]
    assert counted[0] < padding, counted[0]


@pytest.mark.parametrize("text", [
    "entries: [&e {fingerprint: 0123456789abcdef-1}, *e]\n",
    "entries: [{fingerprint: 0123456789abcdef-1}, {fingerprint: 0123456789abcdef-1}]\n",
    "entries: [&e {fingerprint: 0123456789abcdef-1, reason: r}, *e]\n",
], ids=["alias", "copy", "unused-alias"])
def test_entries_with_one_value_on_one_line_are_reported_apart(tree, text):
    root = tree({".agents/skills/a/SKILL.md": skill("a"),
                 ".skillchecker.yaml": {"version": 1, "baseline": "baseline.yaml"},
                 "baseline.yaml": text})
    rule = baseline.UNUSED if "reason" in text else baseline.MISSING_REASON
    assert [(f.id, f.line, f.message, f.fingerprint) for f in run(root, ["spec"])] == [
        (rule.id, 1, f"{rule.message}: 0123456789abcdef-1 (entry {n})",
         v2(rule.id, "baseline.yaml", "repo", "0123456789abcdef-1", n)) for n in (1, 2)]


@pytest.mark.parametrize("detail", ["d", Severity.ERROR])
def test_a_fingerprint_hashes_the_detail_as_the_message_shows_it(detail):
    # A str enum formats as its name, not as its value.
    rule = Rule("repo.x", "repo", Severity.ERROR, "https://example.test", "x", None)
    found = Finding.make(rule, "a.md", 1, detail)
    assert found.message == f"x: {detail}"
    assert found.fingerprint + "-1" == v2("repo.x", "a.md", "repo", found.message[len("x: "):])


def test_a_line_limit_fingerprint_survives_edits_to_the_text(tree):
    prints = []
    for body in ("x\n" * 497, "intro\n" + "y\n" * 520):
        root = tree({".agents/skills/a/SKILL.md": skill("a", body=body)})
        [finding] = run(root, ["spec"])
        prints.append(finding.fingerprint)
    assert prints[0] == prints[1]


def test_a_large_baseline_applies(tree):
    fp = _fingerprint(tree)
    entries = "".join(f"  - fingerprint: '{i:016x}-1'\n    reason: r\n" for i in range(4000))
    root = _tree_with_baseline(tree, entries + f"  - fingerprint: {fp}\n    reason: r\n")
    assert [(f.id, f.line) for f in run(root, ["spec"])] == [
        ("repo.baseline-unused", line) for line in range(2, 8002, 2)]


@pytest.mark.parametrize("text, line", [
    ("<<: {entries: []}\n", None),
    ("<<:\n  entries:\n    - fingerprint: 0123456789abcdef-1\n", 3),
    # YAML keeps the last of two keys: its entries are the ones that count and get reported.
    ("entries: []\nentries:\n  - fingerprint: 0123456789abcdef-1\n", 3),
    ("entries:\n  - fingerprint: 0123456789abcdef-1\nentries:\n  - fingerprint: 0123456789abcdef-1\n",
     4),
    # An entry that starts a line belongs to that line, not to the one before.
    ("entries: [\n{fingerprint: 0123456789abcdef-1}]\n", 2),
    # An alias counts where it is written, not where its anchor is.
    ("entries: [&e {fingerprint: 0123456789abcdef-1}]\nentries:\n - *e\n", 3),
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
        entries = "".join(f"  - fingerprint: '{i:016x}-1'\n    reason: r\n" for i in range(size))
        path = tmp_path / f"{size}.yaml"
        path.write_text(f"entries:\n{entries}  - fingerprint: 0123456789abcdef-1\n",
                        encoding="utf-8")
        pattern = _CountingPattern(frontmatter._LINE_BREAK)
        monkeypatch.setattr(frontmatter, "_LINE_BREAK", pattern)
        *unused, finding = baseline.apply([], tmp_path, tmp_path, path, tmp_path)
        assert [f.line for f in unused] == list(range(2, 2 * size + 2, 2))
        assert (finding.id, finding.line) == ("repo.baseline-reason", 2 * size + 2)
        counted.append(pattern.matches)
    # Twice the entries, at most twice the line breaks matched: not once per entry.
    assert 0 < counted[1] <= 2 * counted[0], counted


def test_an_entry_that_matches_no_finding_is_reported_at_its_line(tree):
    fp = _fingerprint(tree)
    root = _tree_with_baseline(tree, f"  - fingerprint: {fp}\n    reason: r\n"
                                     "  - fingerprint: 0123456789abcdef-1\n"
                                     "    reason: file deleted\n")
    [finding] = run(root, ["spec"])
    assert (finding.id, finding.path, finding.line, finding.severity.value) == (
        "repo.baseline-unused", "baseline.yaml", 4, "info")
    assert "0123456789abcdef-1" in finding.message
    assert main(["lint", str(root), "--hosts", "spec"]) == 0
    assert main(["lint", str(root), "--hosts", "spec", "--fail-on", "info"]) == 1


def test_stale_entries_on_one_line_are_reported_in_time_linear_in_the_line(tmp_path,
                                                                          monkeypatch):
    hashed = []
    for size in (100, 200):
        entries = ", ".join(f"{{fingerprint: '{i:016x}-1', reason: r}}" for i in range(size))
        path = tmp_path / f"{size}.yaml"
        path.write_text(f"entries: [{entries}]\n", encoding="utf-8")
        counted = [0]
        real = hashlib.sha256

        def sha256(data, counted=counted, real=real):
            counted[0] += len(data)
            return real(data)

        monkeypatch.setattr(model.hashlib, "sha256", sha256)
        assert len(baseline.apply([], tmp_path, tmp_path, path, tmp_path)) == size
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


# The fingerprints of these findings: a size limit hashes no detail, since its count moves.
SKILL_MD_LINES = v2("spec.skill-md-max-lines", ".agents/skills/a/SKILL.md", "spec", "")
AGENTS_MD_BYTES = v2("host.codex.agents-md-max-bytes", "AGENTS.md", "codex", "")


def test_a_line_limit_finding_hashes_no_count(tree):
    [finding] = run(_long_skill(tree, 648), ["spec"])
    assert (finding.message, finding.fingerprint) == (
        "SKILL.md is not under 500 lines: 648 lines, limit 499", SKILL_MD_LINES)


def test_an_entry_with_a_size_accepts_a_line_limit_finding_only_up_to_that_size(tree):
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
    prints = set()
    for roots in (["one", "two"], ["two", "one"]):
        assert main(["lint", *roots, "--config", "ci/.skillchecker.yaml", "--hosts", "spec",
                     "--format", "json"]) == 0
        [ask] = json.loads(capsys.readouterr().out)["findings"]
        assert (ask["id"], ask["path"], ask["line"]) == ("repo.baseline-size", "ci/baseline.yaml", 2)
        assert ask["message"].endswith(f"{SKILL_MD_LINES}; add 'size: 948'")
        prints.add(ask["fingerprint"])
    assert len(prints) == 1


def test_an_entry_with_a_size_hides_no_finding_that_has_no_size(tree):
    fp = _fingerprint(tree)
    root = _tree_with_baseline(tree, f"  - fingerprint: {fp}\n    reason: r\n    size: 9\n")
    [finding] = run(root, ["spec"])
    assert (finding.id, finding.fingerprint) == ("spec.unknown-key", fp)
    assert "baseline size" not in finding.message
