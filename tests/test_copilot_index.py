"""The Copilot CLI skill list: skillchecker's renderer against the captures of the pinned CLI.

The golden files in tests/fixtures/copilot-index/ were recorded from the CLI itself
(tests/copilot_golden.py). They hold no text the CLI wrote: the built-in skills' descriptions and
the names line's prefix are placeholders, pinned by digest in CLI_TEXT. The renderer takes those
texts as input, so here each is a stand-in of its pinned length, one private-use character
repeated, which escaping leaves alone and no probe text holds: the budget sees the CLI's lengths.
After rendering, each stand-in is turned back into its placeholder.
"""
import difflib
import json
import re
from pathlib import Path

import pytest

import copilot_golden
from conftest import FIXTURES
from copilot_cases import CASES, CLI_TEXT, Link, skill
from skillchecker.llm import copilot_index
from skillchecker.llm.copilot_index import CopilotIndexError, NotLoaded, Refusal

GOLDEN = FIXTURES / "copilot-index"
STAND_INS = {cli_id: chr(0xE000 + i) * pin["utf16_len"]
             for i, (cli_id, pin) in enumerate(sorted(CLI_TEXT.items()))}
PRIVATE_USE = re.compile("[\ue000-\uf8ff]")
GH = ".github/skills"

RENDER = sorted(name for name, case in CASES.items() if case.renderer == "render")
REFUSE = [(name, path, reason) for name, case in sorted(CASES.items()) if case.renderer == "refuse"
          for path, reason in sorted(case.refusals.items())]


def golden(case: str) -> dict:
    return json.loads((GOLDEN / f"{case}.json").read_text(encoding="utf-8"))


def with_placeholders(section: str) -> str:
    for cli_id, stand_in in STAND_INS.items():
        section = section.replace(stand_in, copilot_golden.placeholder(cli_id))
    assert not PRIVATE_USE.search(section), "a stand-in was cut short or run into another"
    return section


def line_diff(expected: str, actual: str) -> str:
    return "\n".join(difflib.unified_diff(expected.splitlines(), actual.splitlines(), "capture",
                                          "rendered", lineterm="", n=1))


def make(tmp_path: Path, files: dict, base: str = "") -> Path:
    """Write `files` below tmp_path/base and return the arm, tmp_path/repo. A value is text
    (written as UTF-8, line ends as given), bytes, or a Link."""
    texts = {f"{base}{rel}": content for rel, content in files.items()
             if not isinstance(content, bytes)}
    try:
        copilot_golden.write_tree(tmp_path, texts)
    except OSError as exc:
        if any(isinstance(content, Link) for content in files.values()):
            pytest.skip(f"cannot create a symlink: {exc}")  # Windows without the privilege
        raise
    for rel, content in files.items():
        if isinstance(content, bytes):
            (tmp_path / f"{base}{rel}").parent.mkdir(parents=True, exist_ok=True)
            (tmp_path / f"{base}{rel}").write_bytes(content)
    (tmp_path / "repo").mkdir(exist_ok=True)
    return tmp_path / "repo"


def arm(tmp_path: Path, files: dict) -> Path:
    """An arm holding `files`, given by their paths below it."""
    return make(tmp_path, files, base="repo/")


def refused(arm_root: Path) -> tuple[str, Refusal]:
    with pytest.raises(CopilotIndexError) as stop:
        copilot_index.render(arm_root, STAND_INS)
    return stop.value.path, stop.value.reason


def section(arm_root: Path) -> str:
    return with_placeholders(copilot_index.render(arm_root, STAND_INS))


def names(arm_root: Path) -> list[str]:
    """The names the section lists, built-ins included, in order."""
    return re.findall(r"<name>([^<]*)</name>", section(arm_root))


BUILTINS = ["customize-cloud-agent", "github-pr-media", "pr-stack"]


# --- Golden: the captured cases ---

def test_every_case_says_what_the_renderer_does_with_it():
    for name, case in CASES.items():
        assert case.renderer in ("render", "refuse", "outside"), name
        assert golden(name)["renderer"] == case.renderer and golden(name)["refusals"] == case.refusals
        assert bool(case.refusals) == (case.renderer == "refuse"), name


@pytest.mark.parametrize("case", RENDER)
def test_section_matches_the_capture_byte_for_byte(case, tmp_path):
    expected = golden(case)["section"]
    actual = section(make(tmp_path, CASES[case].files))
    assert actual == expected, line_diff(expected, actual)


@pytest.mark.parametrize("case", RENDER)
def test_skills_that_fail_to_load_are_the_ones_the_cli_logged(case, tmp_path):
    skills = copilot_index.read_arm(make(tmp_path, CASES[case].files)).skills
    assert sorted(s.path for s in skills if isinstance(s, NotLoaded)) == \
        sorted(e["path"] for e in golden(case)["load_errors"])
    # The CLI warns about a SKILL.md at the top of a root, which makes the root one skill.
    tops = {f"{root}/SKILL.md" for root in copilot_index.ROOTS}
    assert sorted(s.path for s in skills if s.path in tops) == \
        sorted(w["path"] for w in golden(case)["load_warnings"])


@pytest.mark.parametrize("case,path,reason", REFUSE)
def test_refused_input_names_its_path_and_reason(case, path, reason, tmp_path):
    """Each refused file alone, with the case's files that are not refused; '.' is the arm."""
    files = {p: text for p, text in CASES[case].files.items()
             if p not in CASES[case].refusals or p == path}
    expected = path if path == "." else path.removeprefix(CASES[case].cwd + "/")
    assert refused(make(tmp_path, files)) == (expected, Refusal(reason))


@pytest.mark.parametrize("case", sorted({case for case, path, _ in REFUSE if path != "."}))
def test_the_rest_of_a_refused_case_renders(case, tmp_path):
    files = {p: text for p, text in CASES[case].files.items() if p not in CASES[case].refusals}
    assert names(make(tmp_path, files))[-3:] == BUILTINS


# --- Refusals no capture holds ---

def test_a_space_inside_a_name_is_refused(tmp_path):
    # The CLI was seen to list `has space` as `has-space`, which is not ported.
    assert refused(arm(tmp_path, {f"{GH}/a/SKILL.md": skill("has space", "d.")})) == \
        (f"{GH}/a/SKILL.md", Refusal.SPACE_IN_NAME)


def test_a_space_inside_a_folder_name_used_as_the_name_is_refused(tmp_path):
    assert refused(arm(tmp_path, {f"{GH}/has space/SKILL.md": skill(None, "d.")})) == \
        (f"{GH}/has space/SKILL.md", Refusal.SPACE_IN_NAME)


@pytest.mark.parametrize("name", ['"\\x1cname"', '"name\\x1f"', '"na\\x01me"', '"\\x7fname"',
                                  '"\\x85name"', '"\\vname"'])
def test_a_control_character_in_a_name_is_refused(name, tmp_path):
    # Python's str.strip and the CLI's trimming need not agree on these (U+001C to U+001F are
    # whitespace to Python only).
    assert refused(arm(tmp_path, {f"{GH}/a/SKILL.md": skill(name, "d.")})) == \
        (f"{GH}/a/SKILL.md", Refusal.CONTROL_IN_NAME)


def test_a_file_that_is_not_utf8_is_refused(tmp_path):
    files = {f"{GH}/a/SKILL.md": b"---\nname: a\ndescription: caf\xe9\n---\n"}
    assert refused(arm(tmp_path, files)) == (f"{GH}/a/SKILL.md", Refusal.NOT_UTF8)


def test_two_skills_with_one_name_in_one_root_are_refused(tmp_path):
    files = {f"{GH}/a/SKILL.md": skill("same", "first."), f"{GH}/b/SKILL.md": skill("same", "second.")}
    assert refused(arm(tmp_path, files)) == (f"{GH}/b/SKILL.md", Refusal.SHARED_NAME)


def test_a_hidden_skill_and_a_listed_one_with_one_name_in_one_root_are_refused(tmp_path):
    files = {f"{GH}/a/SKILL.md": skill("same", "d.", "disable-model-invocation: true\n"),
             f"{GH}/b/SKILL.md": skill("same", "d.")}
    assert refused(arm(tmp_path, files)) == (f"{GH}/b/SKILL.md", Refusal.SHARED_NAME)


def test_a_name_shared_with_a_skill_that_fails_to_load_is_not_refused(tmp_path):
    files = {f"{GH}/a/SKILL.md": skill("same", "x" * 1025), f"{GH}/b/SKILL.md": skill("same", "ok.")}
    assert "<description>ok.</description>" in section(arm(tmp_path, files))


# Plain scalars PyYAML (YAML 1.1) types differently from the YAML 1.2 core schema, and the
# refusal each gets: a boolean to PyYAML, or another type to either.
YAML11 = {"yes": Refusal.YAML11_BOOLEAN, "No": Refusal.YAML11_BOOLEAN, "ON": Refusal.YAML11_BOOLEAN,
          "off": Refusal.YAML11_BOOLEAN, "0o17": Refusal.YAML11_TYPE, "1_000": Refusal.YAML11_TYPE,
          "1:20": Refusal.YAML11_TYPE, "09": Refusal.YAML11_TYPE, "-0x1F": Refusal.YAML11_TYPE,
          "1e3": Refusal.YAML11_TYPE, "0b101": Refusal.YAML11_TYPE,
          "2001-12-14": Refusal.YAML11_TYPE, "=": Refusal.YAML11_TYPE}


@pytest.mark.parametrize("spelling", YAML11)
def test_each_yaml11_spelling_in_a_checked_value_is_refused(spelling, tmp_path):
    files = {f"{GH}/a/SKILL.md": skill("a", spelling)}
    assert refused(arm(tmp_path, files)) == (f"{GH}/a/SKILL.md", YAML11[spelling])


@pytest.mark.parametrize("extra", ["disable-model-invocation: on\n", "user-invocable: off\n",
                                   "allowed-tools: [read, yes]\n", "allowed-tools: {a: [[on]]}\n",
                                   "argument-hint: no\n", "allowed-tools: Yes\n"])
def test_each_checked_key_is_checked_at_any_depth(extra, tmp_path):
    files = {f"{GH}/a/SKILL.md": skill("a", "d.", extra)}
    assert refused(arm(tmp_path, files)) == (f"{GH}/a/SKILL.md", Refusal.YAML11_BOOLEAN)


def test_a_checked_value_reached_through_an_alias_is_checked(tmp_path):
    files = {f"{GH}/a/SKILL.md": "---\nname: a\nx: &flag yes\nuser-invocable: *flag\ndescription: d.\n---\n"}
    assert refused(arm(tmp_path, files)) == (f"{GH}/a/SKILL.md", Refusal.YAML11_BOOLEAN)


@pytest.mark.parametrize("extra", ["metadata: {a: yes, b: 0o17}\n", "foo: on\n", "license: 1_000\n",
                                   "x: &flag yes\n"])
def test_yaml11_spellings_outside_the_checked_keys_render(extra, tmp_path):
    assert names(arm(tmp_path, {f"{GH}/a/SKILL.md": skill("a", "d.", extra)})) == ["a", *BUILTINS]


def test_spellings_both_yaml_versions_type_alike_render_as_typed(tmp_path):
    files = {f"{GH}/y/SKILL.md": skill("y", "y"),  # a string to both
             f"{GH}/flag/SKILL.md": skill("flag", "d.", "user-invocable: true\n"),
             f"{GH}/hex/SKILL.md": skill("hex", "0x1F"),  # a number to both: not loaded
             f"{GH}/null/SKILL.md": skill("null", "~")}  # null to both: not loaded
    out = section(arm(tmp_path, files))
    assert "<name>y</name>\n  <description>y</description>" in out and "<name>flag</name>" in out
    assert "<name>hex</name>" not in out and "<name>null</name>" not in out


@pytest.mark.parametrize("extra", ["user-invocable: !!bool true\n", "allowed-tools: !!seq [a]\n",
                                   "argument-hint: ! text\n", "allowed-tools: [!!binary aGk=]\n"])
def test_an_explicit_tag_other_than_str_in_a_checked_value_is_refused(extra, tmp_path):
    files = {f"{GH}/a/SKILL.md": skill("a", "d.", extra)}
    assert refused(arm(tmp_path, files)) == (f"{GH}/a/SKILL.md", Refusal.EXPLICIT_TAG)


def test_tags_outside_the_checked_keys_and_str_tags_render(tmp_path):
    files = {f"{GH}/a/SKILL.md": skill("a", "d.", "metadata: !!map {a: !!int 1}\n"
                                       "allowed-tools: [!!str read]\n")}
    assert names(arm(tmp_path, files)) == ["a", *BUILTINS]


def test_a_merge_key_at_any_depth_is_refused(tmp_path):
    files = {f"{GH}/a/SKILL.md": skill("a", "d.", "metadata: {<<: {a: b}}\n")}
    assert refused(arm(tmp_path, files)) == (f"{GH}/a/SKILL.md", Refusal.MERGE_KEY)


def test_a_quoted_merge_key_is_a_plain_key(tmp_path):
    files = {f"{GH}/a/SKILL.md": skill("a", "d.", "metadata: {'<<': b}\n")}
    assert names(arm(tmp_path, files)) == ["a", *BUILTINS]


@pytest.mark.parametrize("value", ['"\\uDC00"', '"pair \\uD83D\\uDE00"'])
def test_a_surrogate_escape_anywhere_is_refused(value, tmp_path):
    # The CLI's parser rejects the file, so a surrogate in a key it does not check counts too.
    files = {f"{GH}/a/SKILL.md": skill("a", "d.", f"foo: {value}\n")}
    assert refused(arm(tmp_path, files)) == (f"{GH}/a/SKILL.md", Refusal.SURROGATE)


def test_a_link_out_of_the_arm_is_refused(tmp_path):
    (tmp_path / "elsewhere" / "k").mkdir(parents=True)
    (tmp_path / "elsewhere" / "k" / "SKILL.md").write_text(skill("k", "outside."), encoding="utf-8")
    files = {f"{GH}/out": Link("../../../elsewhere/k")}
    assert refused(arm(tmp_path, files)) == (f"{GH}/out", Refusal.LINK_OUTSIDE)


def test_a_root_linked_out_of_the_arm_is_refused(tmp_path):
    (tmp_path / "elsewhere" / "skills").mkdir(parents=True)
    assert refused(arm(tmp_path, {".claude": Link("../elsewhere")})) == (".claude", Refusal.LINK_OUTSIDE)


def test_a_link_into_its_own_path_is_refused(tmp_path):
    files = {f"{GH}/group/loop": Link(".."), f"{GH}/k/SKILL.md": skill("k", "d.")}
    assert refused(arm(tmp_path, files)) == (f"{GH}/group/loop", Refusal.LINK_CYCLE)


def test_a_skill_file_link_to_nothing_is_refused(tmp_path):
    files = {f"{GH}/k/SKILL.md": Link("../../../absent.md")}
    assert refused(arm(tmp_path, files)) == (f"{GH}/k/SKILL.md", Refusal.LINK_BROKEN)


def test_a_missing_arm_is_refused(tmp_path):
    with pytest.raises(CopilotIndexError) as stop:
        copilot_index.render(tmp_path / "absent", STAND_INS)
    assert (stop.value.path, stop.value.reason) == (".", Refusal.UNLISTABLE)


# --- What the renderer adds to the captures ---

def test_an_arm_with_no_roots_lists_the_builtins_in_order(tmp_path):
    assert names(arm(tmp_path, {"README.md": "no skills\n"})) == BUILTINS


def test_builtin_texts_are_inserted_as_given_not_escaped_again(tmp_path):
    # The CLI's texts arrive already escaped: escaping them again would change them.
    texts = {**STAND_INS, "builtin/pr-stack/description": "a &amp; b",
             "names-line/prefix": "P&lt;: "}
    files = budget_over_files()
    out = copilot_index.render(arm(tmp_path, files), texts)
    assert "<description>a &amp; b</description>" not in out  # pr-stack is on the names line
    assert "P&lt;: s014, s015, customize-cloud-agent, github-pr-media, pr-stack\n" in out
    out = copilot_index.render(arm(tmp_path / "small", {f"{GH}/a/SKILL.md": skill("a", "d.")}),
                               texts)
    assert "<description>a &amp; b</description>" in out


def budget_over_files() -> dict:
    """The budget-over case's files, with paths below the arm."""
    return {p.removeprefix("repo/"): text for p, text in CASES["budget-over"].files.items()}
