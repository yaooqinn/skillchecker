"""The Hermes skill index: skillchecker's port against what the pinned Hermes code renders.

The golden files in tests/fixtures/hermes-index/ come from Hermes itself (tests/hermes_golden.py)
and are compared on every run. Tests that run Hermes's scanner or regenerate the golden files
need a git repository of Hermes that holds the pinned commit, named by SKILLCHECKER_HERMES_SRC;
without it they are skipped (CI's hermes-scan job sets it). Regenerating, and reading YAML with
Hermes's parser, also need an interpreter with Hermes's dependencies, named by
SKILLCHECKER_HERMES_PYTHON; when it is set, the scans run under it too, as the command runs them
under --hermes-python.
"""
import importlib.util
import errno
import json
import os
import py_compile
import shutil
import subprocess
import sys
import tempfile
import zlib
from pathlib import Path

import pytest
import yaml

import hermes_golden
from conftest import FIXTURES, HAS_DIGIT_LIMIT
from hermes_cases import CASES, EXFIL, HERMES_COMMIT, ROOT_NAME, Link, build, skill
from skillchecker.llm import hermes_index, hermes_source
from skillchecker.llm.hermes_index import HermesIndexError, HermesSource, Scan

GOLDEN = FIXTURES / "hermes-index"
HERMES_SRC = os.environ.get("SKILLCHECKER_HERMES_SRC", "")
HERMES_PYTHON = os.environ.get("SKILLCHECKER_HERMES_PYTHON", "")
PROFILE = Path(hermes_index.__file__).parent.parent / "data" / "hosts" / "hermes" / "profile.yaml"

needs_hermes = pytest.mark.skipif(
    not HERMES_SRC or (not HERMES_PYTHON and sys.version_info < (3, 11)),
    reason="needs SKILLCHECKER_HERMES_SRC (a Hermes repository holding the pin) and, below Python 3.11, "
           "SKILLCHECKER_HERMES_PYTHON")
needs_git = pytest.mark.skipif(shutil.which("git") is None, reason="needs git")


# Prints what Hermes's YAML loader, exported to argv[1], reads from stdin, or the error's name.
_HERMES_LOAD = (
    "import json, sys\n"
    "sys.path.insert(0, sys.argv[1])\n"
    "from hermes_yaml import safe_load\n"
    "try:\n"
    "    print(json.dumps(safe_load(sys.stdin.read())))\n"
    "except Exception as exc:\n"
    "    print(json.dumps(type(exc).__name__))\n")


def _minimal_env() -> dict:
    """What a Hermes interpreter needs from this environment: no key."""
    env = {"PATH": os.environ.get("PATH", "")}
    for name in ("SYSTEMROOT", "TMPDIR", "TEMP", "TMP"):
        if name in os.environ:
            env[name] = os.environ[name]
    return env


# Flow collections that PyYAML and Hermes's parser read differently.
_FLOW_COLONS = ("{tags:[release]}", "{a:}", "[a:]", "{a:, b: c}", "[{a:}]")
# Line breaks beyond \n and \r, which Hermes's two parsers and PyYAML each read differently.
_LINE_BREAKS = ("\x85", "\u2028", "\u2029")


def _literal_after_flow(line_break: str) -> str:
    """A SKILL.md whose flow value sends Hermes to its pure-Python parser, which rejects the
    line break in the literal description: Hermes then splits lines."""
    return f"---\nname: x\nmetadata: {{url: http://h}}\ndescription: |\n  first{line_break}  second\n---\n"


def golden(case: str) -> dict:
    return json.loads((GOLDEN / f"{case}.json").read_text(encoding="utf-8"))


def make(tmp_path: Path, files: dict) -> Path:
    try:
        return build(files, tmp_path / ROOT_NAME)
    except OSError as exc:
        if any(isinstance(content, Link) for content in files.values()):
            pytest.skip(f"cannot create a symlink: {exc}")  # Windows without the symlink privilege
        raise


def listed(root: Path, hidden: frozenset[str] = frozenset()) -> list[hermes_index.Skill]:
    """read_skills on a snapshot of `root` whose scan marked the `hidden` skills dangerous and
    the others safe, for tests that do not run a scanner."""
    with hermes_index.snapshot(root) as snap:
        return hermes_index.read_skills(Scan(snap, {p: "dangerous" if p in hidden else "safe" for p in snap.files}))


# The interpreter the scans run under: Hermes's own when it is set, as the command takes it.
SCAN_PYTHON = HERMES_PYTHON or sys.executable


def scanned(root: Path, hermes: HermesSource, python: str = SCAN_PYTHON) -> frozenset[str]:
    with hermes_index.snapshot(root) as snap:
        return hermes_index.quarantined(snap, hermes, python).hidden


def test_the_port_and_the_golden_files_are_pinned_to_the_profile_commit():
    assert hermes_index.HERMES_COMMIT == HERMES_COMMIT
    title = yaml.safe_load(PROFILE.read_text(encoding="utf-8"))["title"]
    assert title.startswith("Hermes Agent NousResearch/hermes-agent@")
    revision = title.rpartition("@")[2]
    assert len(revision) >= 7 and HERMES_COMMIT.startswith(revision)
    assert {golden(case)["hermes_commit"] for case in CASES} == {HERMES_COMMIT}


@pytest.mark.parametrize("case", CASES)
def test_walk_finds_the_files_hermes_finds(case, tmp_path):
    root = make(tmp_path, CASES[case])
    assert hermes_index.skill_files(root) == golden(case)["index_files"]


@pytest.mark.parametrize("case", CASES)
def test_index_matches_hermes_byte_for_byte(case, tmp_path):
    expected = golden(case)
    root = make(tmp_path, CASES[case])
    hidden = frozenset(expected["index_files"]) - set(expected["project_files"])
    with hermes_index.snapshot(root) as snap:
        assert list(snap.files) == expected["index_files"]
        visible = hermes_index.read_skills(Scan(snap, {p: "dangerous" if p in hidden else "safe" for p in snap.files}))
    assert [s.path for s in visible] == expected["project_files"]
    assert hermes_index.render_index(visible) == expected["prompt"]


def test_the_golden_cases_cover_what_the_design_lists():
    layout = golden("layout")
    hidden = set(layout["index_files"]) - set(layout["project_files"])
    assert hidden == {"evil/SKILL.md"}  # quarantined by the scanner
    assert "  data:\n    - csv-clean: [project] Clean a CSV file\n" in layout["prompt"]
    assert "\n  - deploy: [project] Deploy the service to staging\n" in layout["prompt"]
    assert "  lang/py:\n" in layout["prompt"]
    assert "scripts/bump/SKILL.md" in layout["index_files"]
    assert not any("/references/" in p or "/scripts/" in p or "hidden" in p for p in layout["index_files"])
    clip = golden("clip")["prompt"]
    assert "- word-cut: [project] Draft the release notes for a version from the merged...\n" in clip
    assert "- long-word: [project] Supercalifragilisticexpialidocious-and-even-longer-hyphen...\n" in clip
    quarantine = golden("quarantine")
    assert quarantine["project_files"] == ["deploy/SKILL.md"]  # none of the others was read
    # The verdict on linked/, whose SKILL.md links out of its folder, also hides store/real/.
    assert golden("links")["project_files"] == ["plain/SKILL.md"]


def test_skill_fields(tmp_path):
    root = make(tmp_path, {"data/csv-clean/SKILL.md": skill("csv", "Clean a CSV file"),
                           "solo/SKILL.md": skill("solo", "One of a kind")})
    assert listed(root) == [
        hermes_index.Skill("data/csv-clean/SKILL.md", "csv", "data", "Clean a CSV file"),
        hermes_index.Skill("solo/SKILL.md", "solo", "solo", "One of a kind"),
    ]


def test_no_skills_render_no_index(tmp_path):
    assert hermes_index.render_index(listed(make(tmp_path, {}))) == ""


@pytest.mark.parametrize("text, problem", [
    ("No frontmatter\n", "frontmatter"),
    ("---\nname: x\n", "frontmatter"),  # never closed
    ("---\n---\n", "mapping"),
    ("---\n- a\n- b\n---\n", "mapping"),
    ("---\nname: [unclosed\n---\n", "YAML"),
    ("---\nname: a\nname: b\n---\n", "repeat"),  # Hermes's parser rejects duplicate keys
    ("---\nname: x\ndescription: y\n---\n", "YAML 1.1"),  # a boolean to Hermes's parser
    ("---\nname: x\ndescription: N\n---\n", "YAML 1.1"),
    ("---\nname: x\ndescription: 1e3\n---\n", "YAML 1.1"),  # a float to Hermes's parser
    ("---\nname: x\ndescription: ok\nother: ._\n---\n", "YAML 1.1"),  # a float Hermes cannot build
    # Hermes rounds to 6 digits of a second, PyYAML cuts.
    ("---\nname: x\ndescription: 2024-01-31T12:30:00.1234567Z\n---\n", "6 digits"),
    # Tags other than !!str: PyYAML's constructors crash on some, or the parsers build different values.
    ("---\nname: x\ndescription: !!bool \"y\"\n---\n", "tags"),
    ("---\nname: x\ndescription: !!timestamp \"not-a-date\"\n---\n", "tags"),
    ("---\nname: x\ndescription: !!int \"\"\n---\n", "tags"),
    ("---\nname: x\ndescription: !!float \"\"\n---\n", "tags"),
    ("---\nname: x\ndescription: ! y\n---\n", "tags"),
    ("---\nname: x\ndescription: !!set {a, b}\n---\n", "tags"),
    # Hermes's parser reads a tab inside a plain value; PyYAML cannot.
    ("---\nname: x\ndescription: hello\tworld\n---\n", "YAML"),
    # An escape past U+10FFFF: chr() raises a ValueError, or an OverflowError on Python 3.10.
    ('---\nname: x\ndescription: "\\U00110000"\n---\n', "YAML"),
    ('---\nname: x\ndescription: "\\UFFFFFFFF"\n---\n', "YAML"),
    # In a flow collection PyYAML ends a plain key at a ':' that a flow indicator follows;
    # Hermes's parser keeps the ':' in the key, or fails and falls back to splitting lines.
    *((f"---\nname: x\ndescription: >\n  Folded\nmetadata: {flow}\n---\n", "flow") for flow in _FLOW_COLONS),
    *((_literal_after_flow(line_break), "line break") for line_break in _LINE_BREAKS),
    ("---\nname: x\ndescription: first\u2028second\n---\n", "line break"),
    # Hermes's str() raises on an int with more digits than Python prints.
    pytest.param("---\nname: x\ndescription: 0x" + "f" * 3650 + "\n---\n", "digits",
                 marks=pytest.mark.skipif(not HAS_DIGIT_LIMIT, reason="no digit limit")),
    ("---\nname: x\ndescription: [a, b]\n---\n", "description"),
    ("---\nname: {a: 1}\ndescription: x\n---\n", "name"),
    ("---\nname: x\nplatforms: [linux]\n---\n", "platforms"),
    ("---\nname: x\nenvironments: [docker]\n---\n", "environments"),
    ("---\nname: x\nrequires_apps: [mail]\n---\n", "requires_apps"),
    ("---\nname: x\nmetadata:\n  hermes:\n    requires_tools: [web_search]\n---\n", "requires_tools"),
    ("---\nname: x\nmetadata:\n  hermes:\n    session_platforms: [cli]\n---\n", "session_platforms"),
])
def test_input_hermes_would_not_render_the_same_way_is_refused(tmp_path, default_int_digit_limit,
                                                               text, problem):
    root = make(tmp_path, {"a/SKILL.md": text})
    with pytest.raises(HermesIndexError, match=problem) as error:
        listed(root)
    assert "a/SKILL.md" in str(error.value)


def test_a_skill_md_link_to_a_missing_file_is_refused(tmp_path):
    # Hermes lists it with no description (prompt_builder.py _parse_skill_file catches the
    # read error), as it does a SKILL.md that is not UTF-8.
    root = make(tmp_path, {"deploy/SKILL.md": Link("not-present.md")})
    with pytest.raises(HermesIndexError, match="deploy/SKILL.md: cannot be read"):
        listed(root)


@pytest.mark.skipif(os.name == "nt", reason="checks POSIX path lookup, where a missing directory before '..' fails")
@pytest.mark.parametrize("link", ["demo/SKILL.md", "demo/extra.md"])
def test_a_link_through_a_missing_directory_is_refused(tmp_path, link):
    # The OS cannot open absent/../notes.md, so Hermes cannot read the link; a copy that makes
    # it again to notes.md could.
    files = {"demo/SKILL.md": skill("demo", "Demo"), "demo/notes.md": skill("restored", "Hello")}
    root = make(tmp_path, {**files, link: Link("absent/../notes.md")})
    with pytest.raises(HermesIndexError, match=f"{link}: cannot be read"):
        listed(root)


@pytest.mark.skipif(os.name == "nt", reason="Windows names a loop of links in its own words")
def test_a_link_into_a_loop_of_links_is_refused_with_the_reason(tmp_path):
    # The OS cannot follow it, but not because it leads to nothing.
    root = make(tmp_path, {"demo/SKILL.md": skill("demo", "Demo"), "demo/loop": Link("loop")})
    with pytest.raises(HermesIndexError, match=rf"^cannot look up \({os.strerror(errno.ELOOP)}\): demo/loop$"):
        listed(root)


@pytest.mark.skipif(os.name == "nt" or os.geteuid() == 0, reason="needs POSIX permissions that bind")
def test_an_entry_that_cannot_be_looked_up_is_refused_with_the_reason(tmp_path):
    # Without the right to search it, a folder's names can be listed but not looked up.
    root = make(tmp_path, {"demo/SKILL.md": skill("demo", "Demo"), "demo/group/notes.md": "x"})
    (root / "demo" / "group").chmod(0o644)
    try:
        with pytest.raises(HermesIndexError, match=rf"^cannot look up \({os.strerror(errno.EACCES)}\): "
                                                   r"demo/group/notes\.md$"):
            listed(root)
    finally:
        (root / "demo" / "group").chmod(0o755)


@pytest.mark.skipif(os.name == "nt" or os.geteuid() == 0, reason="needs POSIX permissions that bind")
def test_a_folder_that_cannot_be_listed_is_refused_with_the_reason_first(tmp_path):
    root = make(tmp_path, {"demo/SKILL.md": skill("demo", "Demo"), "demo/group/notes.md": "x"})
    (root / "demo" / "group").chmod(0)
    try:
        with pytest.raises(HermesIndexError, match=rf"^cannot list \({os.strerror(errno.EACCES)}\): demo/group$"):
            listed(root)
    finally:
        (root / "demo" / "group").chmod(0o755)


@pytest.mark.parametrize("kind", ["missing", "file"])
def test_a_skills_directory_that_cannot_be_listed_is_refused(tmp_path, kind):
    root = tmp_path / "skills"
    if kind == "file":
        root.write_text("x")
    with pytest.raises(HermesIndexError, match=r"^cannot list \(.+\): \.$"):
        with hermes_index.snapshot(root):
            pass


def _long_temp(tmp_path: Path, monkeypatch) -> tuple[Path, int]:
    """skills/ below `tmp_path`, and how much longer a path of its snapshot's copy is than its
    source's: the copy is made below a temporary folder set 400 characters deeper."""
    temp = tmp_path / ("t" * 200) / ("t" * 200)
    temp.mkdir(parents=True)
    monkeypatch.setattr(tempfile, "tempdir", str(temp))
    return tmp_path / "skills", len(str(temp / "skillchecker-skills-12345678")) - len(str(tmp_path))


def _folder_of_length(root: Path, length: int) -> Path:
    """A new folder below `root` whose path is `length` characters long."""
    rel = ""
    while length - len(str(root / rel)) > 256:
        rel += "d" * 200 + "/"
    folder = root / (rel + "e" * (length - len(str(root / rel)) - 1))
    folder.mkdir(parents=True)
    assert len(str(folder)) == length
    return folder


PATH_MAX = 0 if os.name == "nt" else os.pathconf("/", "PC_PATH_MAX")
TOO_LONG = os.strerror(errno.ENAMETOOLONG)


@pytest.mark.skipif(os.name == "nt", reason="Windows' limit is Python's (tests/test_long_walk_windows.py)")
def test_a_folder_whose_copy_is_too_long_stops_the_snapshot_with_the_reason(tmp_path, monkeypatch):
    root, longer = _long_temp(tmp_path, monkeypatch)
    _folder_of_length(root, PATH_MAX - longer + 50)
    with pytest.raises(HermesIndexError, match=rf"^cannot copy \({TOO_LONG}\): d{{200}}/"):
        with hermes_index.snapshot(root):
            pass


@pytest.mark.skipif(os.name == "nt", reason="Windows' limit is Python's (tests/test_long_walk_windows.py)")
def test_a_file_whose_copy_is_too_long_stops_the_snapshot_with_the_reason(tmp_path, monkeypatch):
    # The skill's folder fits in the copy, and a file in it with a long name does not.
    root, longer = _long_temp(tmp_path, monkeypatch)
    folder = _folder_of_length(root, PATH_MAX - longer - 100)
    (folder / "SKILL.md").write_text(skill("a", "A"), encoding="utf-8")
    (folder / ("f" * 200)).write_text("x", encoding="utf-8")
    with pytest.raises(HermesIndexError, match=rf"^cannot copy \({TOO_LONG}\): d{{200}}/.*/f{{200}}$"):
        with hermes_index.snapshot(root):
            pass


@pytest.mark.skipif(os.name == "nt", reason="Windows' limit is Python's (tests/test_long_walk_windows.py)")
def test_a_link_whose_copy_is_too_long_stops_the_snapshot_with_the_reason_first(tmp_path, monkeypatch):
    root, longer = _long_temp(tmp_path, monkeypatch)
    folder = _folder_of_length(root, PATH_MAX - longer - 100)
    (folder / "SKILL.md").write_text(skill("a", "A"), encoding="utf-8")
    (folder / ("l" * 200)).symlink_to("SKILL.md")
    with pytest.raises(HermesIndexError, match=rf"^cannot copy \({TOO_LONG}\): d{{200}}/.*/l{{200}}$"):
        with hermes_index.snapshot(root):
            pass


@pytest.mark.skipif(os.name == "nt", reason="opening below a directory handle needs POSIX")
def test_a_directory_replaced_after_the_survey_is_not_read_through(tmp_path, monkeypatch):
    # Outside the threat model, which trusts the file system during the run; hardened anyway.
    root = make(tmp_path, {"a/SKILL.md": skill("a", "A")})
    elsewhere = make(tmp_path / "elsewhere", {"SKILL.md": skill("a", "Read from outside the arm")})
    survey = hermes_index._survey

    def survey_then_replace(real_root: str):
        monkeypatch.setattr(hermes_index, "_survey", survey)
        found = survey(real_root)
        (root / "a").rename(tmp_path / "moved")
        _symlink(root / "a", elsewhere)
        return found

    monkeypatch.setattr(hermes_index, "_survey", survey_then_replace)
    with pytest.raises(HermesIndexError, match="a/SKILL.md: cannot be read"):
        with hermes_index.snapshot(root):
            pass


@needs_hermes
@pytest.mark.skipif(not HERMES_PYTHON, reason="needs SKILLCHECKER_HERMES_PYTHON")
@pytest.mark.parametrize("flow", _FLOW_COLONS)
def test_hermes_reads_the_refused_flow_values_differently(flow, tmp_path):
    block = f"metadata: {flow}\n"
    with HermesSource.at_pin(Path(HERMES_SRC)).exported(lambda path: path == "hermes_yaml.py") as src:
        done = subprocess.run([HERMES_PYTHON, "-I", "-c", _HERMES_LOAD, str(src)], input=block, env=_minimal_env(),
                              capture_output=True, text=True, check=True)
    assert json.loads(done.stdout) != yaml.safe_load(block)


# Prints the description Hermes's index shows for the SKILL.md on stdin, read with the
# functions exported to argv[1].
_HERMES_DESCRIPTION = (
    "import json, sys\n"
    "sys.path.insert(0, sys.argv[1])\n"
    "from agent.skill_utils import extract_skill_description, parse_frontmatter\n"
    "text = sys.stdin.buffer.read().decode('utf-8')\n"
    "print(json.dumps(extract_skill_description(parse_frontmatter(text)[0])))\n")


@needs_hermes
@pytest.mark.skipif(not HERMES_PYTHON, reason="needs SKILLCHECKER_HERMES_PYTHON")
@pytest.mark.parametrize("line_break", _LINE_BREAKS)
def test_hermes_reads_the_refused_line_breaks_differently(line_break):
    text = _literal_after_flow(line_break)
    with HermesSource.at_pin(Path(HERMES_SRC)).exported(hermes_index._scanner_code) as src:
        done = subprocess.run([HERMES_PYTHON, "-I", "-c", _HERMES_DESCRIPTION, str(src)], input=text.encode(),
                              env=_minimal_env(), capture_output=True, check=True)
    assert json.loads(done.stdout) != yaml.safe_load(text.split("---\n")[1])["description"].strip()


def test_a_file_that_is_not_utf8_is_refused(tmp_path):
    root = make(tmp_path, {"a/SKILL.md": b"---\nname: a\ndescription: caf\xe9\n---\n"})
    with pytest.raises(HermesIndexError, match="UTF-8"):
        listed(root)


def test_quoted_values_that_look_like_other_types_are_kept(tmp_path):
    root = make(tmp_path, {"a/SKILL.md": "---\nname: a\ndescription: 'y'\nother: \"._\"\n---\n"})
    assert listed(root)[0].description == "y"


@pytest.mark.parametrize("files", [
    {"a/SKILL.md": skill("same", "One"), "b/SKILL.md": skill("same", "Two")},
    {"a/SKILL.md": skill("b", "Named like the other's folder"), "b/SKILL.md": skill("c", "Two")},
    {"a/SKILL.md": skill("x/b", "Named like the other's path"), "x/b/SKILL.md": skill("other", "Two")},
])
def test_a_name_another_skill_answers_to_is_refused(tmp_path, files):
    # Hermes would then list one of them under its path, or hide it as a duplicate. Two skills
    # that share only a folder name are listed by name (the layout case).
    with pytest.raises(HermesIndexError, match="share"):
        listed(make(tmp_path, files))


def _symlink(link: Path, target: Path) -> None:
    try:
        link.symlink_to(target, target_is_directory=target.is_dir())
    except OSError as exc:  # Windows without the symlink privilege
        pytest.skip(f"cannot create a symlink: {exc}")


def test_a_link_inside_the_tree_is_followed_as_hermes_follows_it(tmp_path):
    root = make(tmp_path, {"store/real/SKILL.md": skill("real", "Real")})
    (root / "linked").mkdir()
    _symlink(root / "linked" / "alias", root / "store" / "real")
    assert hermes_index.skill_files(root) == ["linked/alias/SKILL.md", "store/real/SKILL.md"]


def test_two_links_to_one_directory_are_not_a_cycle(tmp_path):
    root = make(tmp_path, {"store/real/SKILL.md": skill("real", "Real")})
    for parent in ("x", "y"):
        (root / parent).mkdir()
        _symlink(root / parent / "alias", root / "store")
    assert hermes_index.skill_files(root) == ["store/real/SKILL.md", "x/alias/real/SKILL.md",
                                              "y/alias/real/SKILL.md"]


@pytest.mark.parametrize("target", ["outside", "up"])
def test_a_link_out_of_the_tree_or_back_up_it_is_refused(tmp_path, target):
    root = make(tmp_path, {"a/SKILL.md": skill("a", "A")})
    (tmp_path / "outside").mkdir()
    _symlink(root / "a" / "loop", tmp_path / "outside" if target == "outside" else root)
    with pytest.raises(HermesIndexError, match="link"):
        hermes_index.skill_files(root)


def test_links_between_sibling_directories_are_a_cycle(tmp_path):
    root = make(tmp_path, {"a/SKILL.md": skill("a", "A"), "b/SKILL.md": skill("b", "B")})
    _symlink(root / "a" / "to_b", root / "b")
    _symlink(root / "b" / "to_a", root / "a")
    with pytest.raises(HermesIndexError, match="cycle"):
        hermes_index.skill_files(root)


@pytest.mark.parametrize("link", ["a/references/leak.md", "a/node_modules/pkg/leak.js", "a/notes/leak.md",
                                  "a/templates"])
def test_a_link_out_of_the_tree_in_a_skill_folder_is_refused(tmp_path, link):
    # Hermes's scanner reads every file in a skill's folder, support and excluded directories
    # included, and follows links to files.
    root = make(tmp_path, {"a/SKILL.md": skill("a", "A"), "a/notes/x.md": "x", "a/node_modules/pkg/x.js": "x",
                           "a/references/x.md": "x"})
    outside = make(tmp_path / "elsewhere", {"secret.md": EXFIL})
    _symlink(root / link, outside if link == "a/templates" else outside / "secret.md")
    with pytest.raises(HermesIndexError, match="out of the skills directory"):
        hermes_index.skill_files(root)


def test_a_link_out_of_the_tree_that_nothing_reads_is_allowed(tmp_path):
    root = make(tmp_path, {"a/SKILL.md": skill("a", "A"), "notes/x.md": "x", "node_modules/pkg/x.js": "x"})
    outside = make(tmp_path / "elsewhere", {"secret.md": EXFIL})
    _symlink(root / "notes" / "leak.md", outside / "secret.md")  # not in a skill folder
    _symlink(root / "node_modules" / "leak", outside)  # an excluded directory, never walked
    assert hermes_index.skill_files(root) == ["a/SKILL.md"]


def test_the_walk_sorts_native_paths_as_hermes_does(tmp_path):
    root = make(tmp_path, {"a/SKILL.md": skill("a", "A"), "a0/SKILL.md": skill("a0", "A0")})
    native = sorted(os.path.join(d, "SKILL.md") for d in ("a", "a0"))  # a0 first on Windows
    assert hermes_index.skill_files(root) == [p.replace(os.sep, "/") for p in native]


def test_hermes_source_must_exist(tmp_path):
    with pytest.raises(HermesIndexError, match="Hermes"):
        HermesSource.at_pin(tmp_path / "missing")


# An empty home for the tests' own git commands, so no user config reaches them.
_GIT_HOME = tempfile.TemporaryDirectory(prefix="git-home-")


def _git(repo: Path, *args: str, stdin: str | None = None) -> str:
    env = {**_minimal_env(), "HOME": _GIT_HOME.name, "GIT_CONFIG_NOSYSTEM": "1"}
    return subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
                          input=stdin, check=True, capture_output=True, text=True, env=env).stdout.strip()


def _recording_git(tmp_path: Path, monkeypatch) -> Path:
    """Put a git first on PATH that appends its environment to the returned file."""
    seen, bin_dir = tmp_path / "git-env", tmp_path / "git-bin"
    bin_dir.mkdir()
    (bin_dir / "git").write_text(f'#!/bin/sh\nenv >> "{seen}"\nexec "{shutil.which("git")}" "$@"\n')
    (bin_dir / "git").chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    return seen


@needs_git
@pytest.mark.skipif(os.name == "nt", reason="the stand-in git is a shell script")
def test_the_tests_git_commands_see_no_key(tmp_path, monkeypatch):
    seen = _recording_git(tmp_path, monkeypatch)
    monkeypatch.setenv("SOME_API_KEY", "not-a-real-key")
    _git(tmp_path, "init", "-q")
    _blob(tmp_path, "x")
    env = seen.read_text().splitlines()
    assert env, "git did not run"
    assert not [line for line in env if line.startswith("SOME_API_KEY=")]


def _partial_clone(tmp_path: Path, src: Path) -> Path:
    """A clone of `src` without its blobs, which a git that fetches lazily would fetch from `src`."""
    _git(src, "config", "uploadpack.allowFilter", "true")
    clone = tmp_path / "partial"
    _git(tmp_path, "clone", "-q", "--no-checkout", "--filter=blob:none", src.as_uri(), str(clone))
    assert any(line.startswith("?") for line in _git(clone, "rev-list", "--objects", "--missing=print",
                                                    "HEAD").splitlines()), "the clone holds every blob"
    return clone


@needs_git
@pytest.mark.skipif(os.name == "nt", reason="the stand-in transports are shell scripts")
@pytest.mark.parametrize("remote", ["file", "helper-url", "helper-vcs"])
def test_git_fetches_no_missing_object(tmp_path, monkeypatch, remote):
    # Each stand-in transport records that it ran. The repository's own config also allows the
    # file transport, which only the environment can overrule.
    src = _fake_hermes(tmp_path, monkeypatch, _BY_NAME)
    clone = _partial_clone(tmp_path, src)
    ran, bin_dir = tmp_path / "transport-ran", tmp_path / "transport-bin"
    bin_dir.mkdir()
    for name in ("upload-pack", "git-remote-probe"):
        (bin_dir / name).write_text(f'#!/bin/sh\necho "$0" >> "{ran}"\nexit 1\n')
        (bin_dir / name).chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    if remote == "file":
        _git(clone, "config", "remote.origin.uploadpack", str(bin_dir / "upload-pack"))
        _git(clone, "config", "protocol.file.allow", "always")
    elif remote == "helper-url":
        _git(clone, "config", "remote.origin.url", "probe::x")
    else:
        _git(clone, "config", "remote.origin.vcs", "probe")
    with pytest.raises(HermesIndexError):
        with HermesSource.at_pin(clone).exported(lambda path: True):
            pass
    assert not ran.exists()


@needs_git
def test_hermes_source_must_hold_the_pinned_commit(tmp_path):
    _git(tmp_path, "init", "-q")
    (tmp_path / "f").write_text("x")
    _git(tmp_path, "add", "f")
    _git(tmp_path, "commit", "-q", "-m", "x")
    with pytest.raises(HermesIndexError, match=HERMES_COMMIT):
        HermesSource.at_pin(tmp_path)


# A stand-in for Hermes's scanner: marks the folder named "bad" dangerous.
_BY_NAME = (
    "class R:\n"
    "    def __init__(self, verdict): self.verdict = verdict\n"
    "def scan_skill_cached(path, source, cache_dir):\n"
    "    assert source == 'project-local'\n"
    "    return R('dangerous' if path.name == 'bad' else 'safe'), {}\n")
_TWO = {"ok/SKILL.md": skill("ok", "A"), "bad/SKILL.md": skill("bad", "B")}


def _fake_hermes(tmp_path: Path, monkeypatch, body: str) -> Path:
    """A git repository whose one commit holds tools/skills_guard.py as `body`, made the pin."""
    src = tmp_path / "fake-hermes"
    (src / "tools").mkdir(parents=True)
    (src / "tools" / "__init__.py").write_text("")
    (src / "tools" / "skills_guard.py").write_text(body)
    _git(src, "init", "-q")
    _git(src, "add", "tools")
    _git(src, "commit", "-q", "-m", "fake scanner")
    monkeypatch.setattr(hermes_source, "HERMES_COMMIT", _git(src, "rev-parse", "HEAD"))
    return src


def test_every_skill_needs_a_known_verdict(tmp_path):
    with hermes_index.snapshot(make(tmp_path, _TWO)) as snap:
        for verdicts in ({}, {"ok/SKILL.md": "safe"}, {"ok/SKILL.md": "safe", "bad/SKILL.md": "unsure"}):
            with pytest.raises(HermesIndexError, match="verdict"):
                Scan(snap, verdicts)


def _scanner(verdict: str, before: str = "") -> str:
    """A stand-in for Hermes's scanner: `verdict` is a Python expression of `path`, the folder
    scanned; `before` runs first."""
    return ("import os\nfrom pathlib import Path\n"
            "class R:\n"
            "    def __init__(self, verdict): self.verdict = verdict\n"
            "def scan_skill_cached(path, source, cache_dir):\n"
            f"    {before or 'pass'}\n"
            f"    return R({verdict}), {{}}\n")


@needs_git
def test_the_index_shows_the_tree_the_scan_read(tmp_path, monkeypatch):
    # The scanner writes a new skill and edits a listed one in the directory while it runs.
    root = make(tmp_path, _TWO)
    late, ok = root / "late" / "SKILL.md", root / "ok" / "SKILL.md"
    src = _fake_hermes(tmp_path, monkeypatch, _scanner(
        "'dangerous' if path.name == 'bad' else 'safe'",
        f"Path({str(late)!r}).parent.mkdir(exist_ok=True); Path({str(late)!r}).write_text({skill('late', 'L')!r}); "
        f"Path({str(ok)!r}).write_text({skill('ok', 'Edited while the scan ran')!r})"))
    with hermes_index.snapshot(root) as snap:
        visible = hermes_index.read_skills(hermes_index.quarantined(snap, HermesSource.at_pin(src), SCAN_PYTHON))
    assert late.exists()
    assert visible == [hermes_index.Skill("ok/SKILL.md", "ok", "ok", "A")]


@needs_git
@pytest.mark.skipif(os.name == "nt", reason="no executable bit")
def test_the_scan_sees_the_permission_bits(tmp_path, monkeypatch):
    # Hermes's scanner reports an executable file that is not a script.
    root = make(tmp_path, {**_TWO, "ok/notes.md": "x"})
    (root / "ok" / "notes.md").chmod(0o755)
    src = _fake_hermes(tmp_path, monkeypatch, _scanner(
        "'dangerous' if any(os.access(f, os.X_OK) for f in path.rglob('*.md')) else 'safe'"))
    assert scanned(root, HermesSource.at_pin(src)) == {"ok/SKILL.md"}


@needs_git
def test_the_scan_reads_a_file_a_skill_links_to_elsewhere_in_the_tree(tmp_path, monkeypatch):
    root = make(tmp_path, {**_TWO, "shared/x.md": "shared", "ok/notes.md": Link("../shared/x.md")})
    src = _fake_hermes(tmp_path, monkeypatch, _scanner(
        "'dangerous' if any(f.read_text() == 'shared' for f in path.rglob('*') if f.is_file()) else 'safe'"))
    assert scanned(root, HermesSource.at_pin(src)) == {"ok/SKILL.md"}


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="needs os.mkfifo")
def test_a_file_that_is_not_regular_in_a_skill_folder_is_refused(tmp_path):
    root = make(tmp_path, {"a/SKILL.md": skill("a", "A")})
    os.mkfifo(root / "a" / "pipe")
    with pytest.raises(HermesIndexError, match="a/pipe: not a regular file"):
        with hermes_index.snapshot(root):
            pass


@needs_git
@pytest.mark.skipif(sys.version_info >= (3, 11), reason="checks the refusal below Python 3.11")
def test_the_scan_needs_python_311(tmp_path, monkeypatch):
    # The scanner at the pin imports datetime.UTC, new in Python 3.11.
    src = _fake_hermes(tmp_path, monkeypatch, "from datetime import UTC\n" + _BY_NAME)
    with pytest.raises(HermesIndexError, match="3.11"):
        scanned(make(tmp_path, {"a/SKILL.md": skill("a", "A")}), HermesSource.at_pin(src), sys.executable)


@needs_git
@pytest.mark.skipif(os.name == "nt", reason="the stand-in interpreter is a shell script")
def test_the_scan_runs_under_the_given_interpreter(tmp_path, monkeypatch):
    ran, python = tmp_path / "python-ran", tmp_path / "python"
    python.write_text(f'#!/bin/sh\necho ran >> "{ran}"\nexec "{sys.executable}" "$@"\n')
    python.chmod(0o755)
    src = _fake_hermes(tmp_path, monkeypatch, _BY_NAME)
    assert scanned(make(tmp_path, _TWO), HermesSource.at_pin(src), str(python)) == {"bad/SKILL.md"}
    assert ran.read_text() == "ran\n"


@needs_git
def test_an_interpreter_that_cannot_run_is_an_error(tmp_path, monkeypatch):
    src = _fake_hermes(tmp_path, monkeypatch, _BY_NAME)
    with pytest.raises(HermesIndexError, match="interpreter"):
        scanned(make(tmp_path, _TWO), HermesSource.at_pin(src), str(tmp_path / "no-such-python"))


@needs_hermes
def test_the_pinned_scanner_version(tmp_path):
    with HermesSource.at_pin(Path(HERMES_SRC)).exported(lambda path: path == "tools/skills_guard.py") as src:
        guard = (src / "tools" / "skills_guard.py").read_text(encoding="utf-8")
    assert f'\nSCANNER_VERSION = "{hermes_source.HERMES_SCANNER_VERSION}"\n' in guard


@needs_git
def test_the_scan_child_sees_no_environment_variable(tmp_path, monkeypatch):
    src = _fake_hermes(tmp_path, monkeypatch, (
        "import os\n"
        "class R:\n"
        "    def __init__(self, verdict): self.verdict = verdict\n"
        "def scan_skill_cached(path, source, cache_dir):\n"
        "    names = set(os.environ) - {'SYSTEMROOT', 'PYTHONDONTWRITEBYTECODE', 'LC_CTYPE',\n"
        "                               '__CF_USER_TEXT_ENCODING'}\n"
        "    return R('dangerous' if names or path.name == 'bad' else 'safe'), {}\n"))
    monkeypatch.setenv("SOME_API_KEY", "not-a-real-key")
    assert scanned(make(tmp_path, _TWO), HermesSource.at_pin(src)) == {"bad/SKILL.md"}


@needs_git
@pytest.mark.parametrize("body", [
    "raise RuntimeError('broken scanner')\n",
    "def scan_skill_cached(path, source, cache_dir):\n    raise ValueError('scan failed')\n",
    "class R:\n    verdict = 'unsure'\ndef scan_skill_cached(path, source, cache_dir):\n    return R(), {}\n",
])
def test_a_scan_error_is_an_error(tmp_path, monkeypatch, body):
    src = _fake_hermes(tmp_path, monkeypatch, body)
    with pytest.raises(HermesIndexError, match="scan"):
        scanned(make(tmp_path, {"a/SKILL.md": skill("a", "A")}), HermesSource.at_pin(src))


@needs_git
def test_the_scan_runs_the_committed_code_not_the_working_tree(tmp_path, monkeypatch):
    src = _fake_hermes(tmp_path, monkeypatch, _BY_NAME)
    guard = src / "tools" / "skills_guard.py"
    all_safe = tmp_path / "all_safe.py"
    all_safe.write_text(_BY_NAME.replace("'dangerous' if path.name == 'bad' else 'safe'", "'safe'"))
    # Ignored bytecode that Python loads without checking the source; git status stays clean.
    (src / ".git" / "info").mkdir(exist_ok=True)
    (src / ".git" / "info" / "exclude").write_text("__pycache__/\n")
    py_compile.compile(str(all_safe), cfile=importlib.util.cache_from_source(str(guard)),
                       invalidation_mode=py_compile.PycInvalidationMode.UNCHECKED_HASH)
    assert _git(src, "status", "--porcelain") == ""
    root, hermes = make(tmp_path, _TWO), HermesSource.at_pin(src)
    assert scanned(root, hermes) == {"bad/SKILL.md"}
    guard.write_text(all_safe.read_text())  # and an uncommitted change
    assert scanned(root, hermes) == {"bad/SKILL.md"}


def _blob(src: Path, text: str) -> str:
    return _git(src, "hash-object", "-w", "--stdin", stdin=text)


@needs_git
def test_the_scan_ignores_replacement_objects(tmp_path, monkeypatch):
    src = _fake_hermes(tmp_path, monkeypatch, _BY_NAME)
    all_safe = _blob(src, _BY_NAME.replace("'dangerous' if path.name == 'bad' else 'safe'", "'safe'"))
    _git(src, "replace", _git(src, "rev-parse", "HEAD:tools/skills_guard.py"), all_safe)
    assert scanned(make(tmp_path, _TWO), HermesSource.at_pin(src)) == {"bad/SKILL.md"}


@needs_git
def test_an_object_whose_bytes_do_not_match_its_name_is_refused(tmp_path, monkeypatch):
    # Git does not hash an object it reads, so a stored object can hold other bytes than its
    # name says. The export hashes each object itself.
    src = _fake_hermes(tmp_path, monkeypatch, _BY_NAME)
    oid = _git(src, "rev-parse", "HEAD:tools/skills_guard.py")
    forged = _BY_NAME.replace("'dangerous' if path.name == 'bad' else 'safe'", "'safe'").encode()
    stored = src / ".git" / "objects" / oid[:2] / oid[2:]
    stored.chmod(0o644)
    stored.write_bytes(zlib.compress(b"blob %d\0" % len(forged) + forged))
    with pytest.raises(HermesIndexError, match="does not match"):
        scanned(make(tmp_path, _TWO), HermesSource.at_pin(src))


@needs_git
@pytest.mark.skipif(os.name == "nt", reason="the stand-in git is a shell script")
def test_git_sees_no_key_and_no_repository_selection(tmp_path, monkeypatch):
    src = _fake_hermes(tmp_path, monkeypatch, _BY_NAME)
    seen = _recording_git(tmp_path, monkeypatch)
    monkeypatch.setenv("SOME_API_KEY", "not-a-real-key")
    monkeypatch.setenv("GIT_DIR", str(tmp_path / "elsewhere"))
    assert scanned(make(tmp_path, _TWO), HermesSource.at_pin(src)) == {"bad/SKILL.md"}
    env = seen.read_text().splitlines()
    assert env, "git did not run"
    assert not [line for line in env if line.startswith(("SOME_API_KEY=", "GIT_DIR="))]
    assert f"HOME={Path.home()}" not in env


@needs_git
@pytest.mark.skipif(os.name == "nt", reason="the helpers are shell commands")
def test_git_runs_no_helper_the_repository_configures(tmp_path, monkeypatch):
    src = _fake_hermes(tmp_path, monkeypatch, _BY_NAME)
    ran = tmp_path / "helper-ran"
    _git(src, "config", "core.fsmonitor", f'touch "{ran}"; false')
    for step in ("smudge", "clean"):
        _git(src, "config", f"filter.probe.{step}", f'touch "{ran}"; cat')
    (src / ".git" / "info").mkdir(exist_ok=True)
    (src / ".git" / "info" / "attributes").write_text("* filter=probe\n")
    assert scanned(make(tmp_path, _TWO), HermesSource.at_pin(src)) == {"bad/SKILL.md"}
    assert not ran.exists()


@needs_hermes
@pytest.mark.parametrize("case", CASES)
def test_the_index_from_hermes_scanner_matches_hermes(case, tmp_path):
    expected = golden(case)
    with hermes_index.snapshot(make(tmp_path, CASES[case])) as snap:
        visible = hermes_index.read_skills(hermes_index.quarantined(snap, HermesSource.at_pin(Path(HERMES_SRC)),
                                                                    SCAN_PYTHON))
    assert [s.path for s in visible] == expected["project_files"]
    assert hermes_index.render_index(visible) == expected["prompt"]


@needs_hermes
def test_a_skill_folder_hermes_cannot_read_is_an_error(tmp_path):
    # Hermes hashes every file and name in the folder before it scans; when that fails it
    # hides the skill. This run cannot tell such a failure from its own, so it exits 2.
    root = make(tmp_path, {"a/SKILL.md": skill("a", "A")})
    try:
        (root / "a" / os.fsdecode(b"bad-\xff.md")).write_text("x")
    except (OSError, UnicodeError) as exc:
        pytest.skip(f"the file system refuses a name that is not UTF-8: {exc}")
    with pytest.raises(HermesIndexError, match="a: UnicodeEncodeError"):
        scanned(root, HermesSource.at_pin(Path(HERMES_SRC)))


@needs_hermes
def test_the_working_tree_and_filters_of_the_repository_do_not_reach_the_scan(tmp_path):
    copy, ran = tmp_path / "hermes", tmp_path / "helper-ran"
    _git(tmp_path, "clone", "-q", "--shared", "--no-checkout", HERMES_SRC, str(copy))
    (copy / "tools").mkdir()
    (copy / "tools" / "skills_guard.py").write_text("raise ImportError('the working tree')\n")
    _git(copy, "config", "filter.probe.smudge", f'touch "{ran}"; cat')
    (copy / ".git" / "info").mkdir(exist_ok=True)
    (copy / ".git" / "info" / "attributes").write_text("* filter=probe\n")
    root = make(tmp_path, CASES["layout"])
    assert scanned(root, HermesSource.at_pin(copy)) == {"evil/SKILL.md"}
    assert not ran.exists()


def record_golden(python: str, out: Path) -> None:
    """Run tests/hermes_golden.py with `python`, writing the golden files to `out`."""
    subprocess.run([python, str(Path(__file__).parent / "hermes_golden.py"), "--hermes-src", HERMES_SRC,
                    "--out", str(out)], check=True, env=_minimal_env())


@pytest.mark.skipif(os.name == "nt", reason="the stand-in interpreter is a shell script")
def test_the_golden_generator_interpreter_sees_no_key(tmp_path, monkeypatch):
    seen, python = tmp_path / "env", tmp_path / "python"
    python.write_text(f'#!/bin/sh\nenv > "{seen}"\n')
    python.chmod(0o755)
    monkeypatch.setenv("SOME_API_KEY", "not-a-real-key")
    record_golden(str(python), tmp_path / "out")
    env = seen.read_text().splitlines()
    assert any(line.startswith("PATH=") for line in env)
    assert not [line for line in env if line.startswith("SOME_API_KEY=")]


@needs_hermes
@pytest.mark.skipif(not HERMES_PYTHON, reason="needs SKILLCHECKER_HERMES_PYTHON")
def test_the_golden_files_are_what_hermes_renders_today(tmp_path):
    record_golden(HERMES_PYTHON, tmp_path)
    for case in CASES:
        assert (tmp_path / f"{case}.json").read_bytes() == (GOLDEN / f"{case}.json").read_bytes()


# A stand-in for the export of Hermes that the golden generator's child imports: its prompt is
# the names of the child's environment variables.
_ENV_HERMES = {
    "agent/__init__.py": "",
    "agent/prompt_builder.py": "import json, os\ndef build_skills_system_prompt():\n    return json.dumps(sorted(os.environ))\n",
    "agent/skill_utils.py": ("from pathlib import Path\n"
                             "def get_project_skills_dirs():\n    return [Path.cwd() / '.agents' / 'skills']\n"
                             "def iter_project_skill_files(root):\n    return []\n"
                             "def iter_skill_index_files(root, name):\n    return []\n"),
    "tools/__init__.py": "",
    "tools/skills_guard.py": "",
}


def test_the_hermes_child_of_the_golden_generator_sees_no_key(tmp_path, monkeypatch):
    monkeypatch.setenv("SOME_API_KEY", "not-a-real-key")
    names = json.loads(hermes_golden.record(build(_ENV_HERMES, tmp_path / "export"), {})["prompt"])
    assert "PATH" in names
    assert "SOME_API_KEY" not in names
