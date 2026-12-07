"""The Hermes skill index: skillchecker's port against what the pinned Hermes code renders.

The golden files in tests/fixtures/hermes-index/ come from Hermes itself (tests/hermes_golden.py)
and are compared on every run. Tests that run Hermes's scanner or regenerate the golden files
need a clean Hermes checkout at the pin, named by SKILLCHECKER_HERMES_SRC; without it they are
skipped. Regenerating also needs an interpreter with Hermes's dependencies, named by
SKILLCHECKER_HERMES_PYTHON.
"""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import FIXTURES
from hermes_cases import CASES, HERMES_COMMIT, ROOT_NAME, build, skill
from skillchecker.llm import hermes_index
from skillchecker.llm.hermes_index import HermesIndexError, HermesSource

GOLDEN = FIXTURES / "hermes-index"
HERMES_SRC = os.environ.get("SKILLCHECKER_HERMES_SRC", "")
HERMES_PYTHON = os.environ.get("SKILLCHECKER_HERMES_PYTHON", "")
PROFILE = Path(hermes_index.__file__).parent.parent / "data" / "hosts" / "hermes" / "profile.yaml"

needs_hermes = pytest.mark.skipif(
    not HERMES_SRC or sys.version_info < (3, 11),
    reason="needs SKILLCHECKER_HERMES_SRC (a clean Hermes checkout at the pin) and Python 3.11+")


def golden(case: str) -> dict:
    return json.loads((GOLDEN / f"{case}.json").read_text(encoding="utf-8"))


def make(tmp_path: Path, files: dict) -> Path:
    return build(files, tmp_path / ROOT_NAME)


def test_the_port_and_the_golden_files_are_pinned_to_the_profile_commit():
    assert hermes_index.HERMES_COMMIT == HERMES_COMMIT
    assert HERMES_COMMIT in PROFILE.read_text(encoding="utf-8")
    assert {golden(case)["hermes_commit"] for case in CASES} == {HERMES_COMMIT}


@pytest.mark.parametrize("case", CASES)
def test_walk_finds_the_files_hermes_finds(case, tmp_path):
    root = make(tmp_path, CASES[case])
    assert hermes_index.skill_files(root) == golden(case)["index_files"]


@pytest.mark.parametrize("case", CASES)
def test_index_matches_hermes_byte_for_byte(case, tmp_path):
    expected = golden(case)
    root = make(tmp_path, CASES[case])
    hidden = set(expected["index_files"]) - set(expected["project_files"])
    visible = [s for s in hermes_index.read_skills(root) if s.path not in hidden]
    assert [s.path for s in visible] == expected["project_files"]
    assert hermes_index.render_index(visible) == expected["prompt"]


def test_the_golden_cases_cover_what_the_design_lists():
    layout = golden("layout")
    hidden = set(layout["index_files"]) - set(layout["project_files"])
    assert hidden == {"evil/SKILL.md"}  # quarantined by the scanner
    assert "  data:\n    - csv-clean: [project] Clean a CSV file\n" in layout["prompt"]  # nested category
    assert "\n  - deploy: [project] Deploy the service to staging\n" in layout["prompt"]  # one-skill category
    assert "  lang/py:\n" in layout["prompt"]
    assert "scripts/bump/SKILL.md" in layout["index_files"]
    assert not any("/references/" in p or "/scripts/" in p or "hidden" in p for p in layout["index_files"])
    clip = golden("clip")["prompt"]
    assert "- word-cut: [project] Draft the release notes for a version from the merged...\n" in clip
    assert "- long-word: [project] Supercalifragilisticexpialidocious-and-even-longer-hyphen...\n" in clip


def test_skill_fields(tmp_path):
    root = make(tmp_path, {"data/csv-clean/SKILL.md": skill("csv", "Clean a CSV file"),
                           "solo/SKILL.md": skill("solo", "One of a kind")})
    assert hermes_index.read_skills(root) == [
        hermes_index.Skill("data/csv-clean/SKILL.md", "csv", "data", "Clean a CSV file"),
        hermes_index.Skill("solo/SKILL.md", "solo", "solo", "One of a kind"),
    ]


def test_no_skills_render_no_index(tmp_path):
    assert hermes_index.render_index(hermes_index.read_skills(make(tmp_path, {}))) == ""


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
    ("---\nname: x\ndescription: [a, b]\n---\n", "description"),
    ("---\nname: {a: 1}\ndescription: x\n---\n", "name"),
    ("---\nname: x\nplatforms: [linux]\n---\n", "platforms"),
    ("---\nname: x\nenvironments: [docker]\n---\n", "environments"),
    ("---\nname: x\nrequires_apps: [mail]\n---\n", "requires_apps"),
    ("---\nname: x\nmetadata:\n  hermes:\n    requires_tools: [web_search]\n---\n", "requires_tools"),
    ("---\nname: x\nmetadata:\n  hermes:\n    session_platforms: [cli]\n---\n", "session_platforms"),
])
def test_input_hermes_would_not_render_the_same_way_is_refused(tmp_path, text, problem):
    root = make(tmp_path, {"a/SKILL.md": text})
    with pytest.raises(HermesIndexError, match=problem) as error:
        hermes_index.read_skills(root)
    assert "a/SKILL.md" in str(error.value)


def test_a_file_that_is_not_utf8_is_refused(tmp_path):
    root = make(tmp_path, {"a/SKILL.md": b"---\nname: a\ndescription: caf\xe9\n---\n"})
    with pytest.raises(HermesIndexError, match="UTF-8"):
        hermes_index.read_skills(root)


def test_quoted_values_that_look_like_other_types_are_kept(tmp_path):
    root = make(tmp_path, {"a/SKILL.md": "---\nname: a\ndescription: 'y'\nother: \"._\"\n---\n"})
    assert hermes_index.read_skills(root)[0].description == "y"


@pytest.mark.parametrize("files", [
    {"a/SKILL.md": skill("same", "One"), "b/SKILL.md": skill("same", "Two")},
    {"a/SKILL.md": skill("b", "Named like the other's folder"), "b/SKILL.md": skill("c", "Two")},
    {"a/SKILL.md": skill("x/b", "Named like the other's path"), "x/b/SKILL.md": skill("other", "Two")},
])
def test_a_name_another_skill_answers_to_is_refused(tmp_path, files):
    # Hermes would then list one of them under its path, or hide it as a duplicate. Two skills
    # that share only a folder name are listed by name (the layout case).
    with pytest.raises(HermesIndexError, match="share"):
        hermes_index.read_skills(make(tmp_path, files))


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


@pytest.mark.parametrize("target", ["outside", "up"])
def test_a_link_out_of_the_tree_or_back_up_it_is_refused(tmp_path, target):
    root = make(tmp_path, {"a/SKILL.md": skill("a", "A")})
    (tmp_path / "outside").mkdir()
    _symlink(root / "a" / "loop", tmp_path / "outside" if target == "outside" else root)
    with pytest.raises(HermesIndexError, match="link"):
        hermes_index.skill_files(root)


def test_hermes_source_must_exist(tmp_path):
    with pytest.raises(HermesIndexError, match="Hermes"):
        HermesSource.at_pin(tmp_path / "missing")


@pytest.mark.skipif(shutil.which("git") is None, reason="needs git")
def test_hermes_source_must_be_at_the_pinned_commit(tmp_path):
    git = ["git", "-C", str(tmp_path), "-c", "user.name=t", "-c", "user.email=t@example.com"]
    subprocess.run([*git, "init", "-q"], check=True)
    (tmp_path / "f").write_text("x")
    subprocess.run([*git, "add", "f"], check=True)
    subprocess.run([*git, "commit", "-q", "-m", "x"], check=True)
    with pytest.raises(HermesIndexError, match=HERMES_COMMIT):
        HermesSource.at_pin(tmp_path)


def _fake_scanner(tmp_path: Path, body: str) -> HermesSource:
    """A directory shaped like a Hermes checkout whose tools.skills_guard is `body`."""
    src = tmp_path / "fake-hermes"
    (src / "tools").mkdir(parents=True)
    (src / "tools" / "__init__.py").write_text("")
    (src / "tools" / "skills_guard.py").write_text(body)
    return HermesSource(src)


@pytest.mark.skipif(sys.version_info >= (3, 11), reason="checks the refusal below Python 3.11")
def test_the_scan_needs_python_311(tmp_path):
    root = make(tmp_path, {"a/SKILL.md": skill("a", "A")})
    with pytest.raises(HermesIndexError, match="3.11"):
        hermes_index.quarantined(root, ["a/SKILL.md"], _fake_scanner(tmp_path, ""))


@pytest.mark.skipif(sys.version_info < (3, 11), reason="the scan needs Python 3.11+")
def test_the_scan_child_sees_no_environment_variable(tmp_path, monkeypatch):
    monkeypatch.setenv("SOME_API_KEY", "not-a-real-key")
    fake = _fake_scanner(tmp_path, (
        "import os\n"
        "class R:\n"
        "    def __init__(self, verdict): self.verdict = verdict\n"
        "def scan_skill(path, source):\n"
        "    assert source == 'project-local'\n"
        "    names = set(os.environ) - {'SYSTEMROOT', 'LC_CTYPE', '__CF_USER_TEXT_ENCODING'}\n"
        "    return R('dangerous' if names or path.name == 'bad' else 'safe')\n"))
    root = make(tmp_path, {"ok/SKILL.md": skill("ok", "A"), "bad/SKILL.md": skill("bad", "B")})
    assert hermes_index.quarantined(root, ["bad/SKILL.md", "ok/SKILL.md"], fake) == {"bad/SKILL.md"}


@pytest.mark.skipif(sys.version_info < (3, 11), reason="the scan needs Python 3.11+")
@pytest.mark.parametrize("body", [
    "raise RuntimeError('broken scanner')\n",
    "def scan_skill(path, source):\n    raise ValueError('scan failed')\n",
    "class R:\n    verdict = 'unsure'\ndef scan_skill(path, source):\n    return R()\n",
])
def test_a_scan_error_is_an_error(tmp_path, body):
    root = make(tmp_path, {"a/SKILL.md": skill("a", "A")})
    with pytest.raises(HermesIndexError, match="scan"):
        hermes_index.quarantined(root, ["a/SKILL.md"], _fake_scanner(tmp_path, body))


@needs_hermes
@pytest.mark.parametrize("case", CASES)
def test_hermes_scanner_quarantines_what_hermes_hid(case, tmp_path):
    expected = golden(case)
    root = make(tmp_path, CASES[case])
    hermes = HermesSource.at_pin(Path(HERMES_SRC))
    hidden = hermes_index.quarantined(root, hermes_index.skill_files(root), hermes)
    assert hidden == set(expected["index_files"]) - set(expected["project_files"])


@needs_hermes
def test_a_checkout_with_local_changes_is_refused(tmp_path):
    copy = tmp_path / "hermes"
    subprocess.run(["git", "clone", "-q", "--shared", HERMES_SRC, str(copy)], check=True)
    HermesSource.at_pin(copy)
    (copy / "tools" / "skills_guard.py").write_text("# changed\n")
    with pytest.raises(HermesIndexError, match="local changes"):
        HermesSource.at_pin(copy)


@needs_hermes
@pytest.mark.skipif(not HERMES_PYTHON, reason="needs SKILLCHECKER_HERMES_PYTHON")
def test_the_golden_files_are_what_hermes_renders_today(tmp_path):
    subprocess.run([HERMES_PYTHON, str(Path(__file__).parent / "hermes_golden.py"),
                    "--hermes-src", HERMES_SRC, "--out", str(tmp_path)], check=True)
    for case in CASES:
        assert (tmp_path / f"{case}.json").read_bytes() == (GOLDEN / f"{case}.json").read_bytes()
