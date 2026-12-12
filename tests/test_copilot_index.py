"""The Copilot CLI skill list: skillchecker's renderer against the captures of the pinned CLI.

The golden files in tests/fixtures/copilot-index/ were recorded from the CLI itself
(tests/copilot_golden.py). They hold no text the CLI wrote: the built-in skills' descriptions and
the names line's prefix are placeholders, pinned by digest in CLI_TEXT. The renderer takes those
texts as input, so here each is a stand-in of its pinned length, one private-use character
repeated, which escaping leaves alone and no probe text holds: the budget sees the CLI's lengths.
After rendering, each stand-in is turned back into its placeholder.
"""
import difflib
import errno
import json
import os
import re
import sys
from pathlib import Path

import pytest

import copilot_golden
from conftest import FIXTURES
import copilot_cases
from copilot_cases import CASES, CLI_TEXT, Link, skill
from skillchecker.llm import copilot_index
from skillchecker.llm.copilot_index import CopilotIndexError, LoadError, NotLoaded, Refusal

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
    assert "<cli-text" not in section, "the renderer wrote a placeholder, not the text it was given"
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
    for rel, content in files.items():
        if isinstance(content, bytes):
            (tmp_path / f"{base}{rel}").parent.mkdir(parents=True, exist_ok=True)
            (tmp_path / f"{base}{rel}").write_bytes(content)
    copilot_golden.write_tree(tmp_path, {f"{base}{rel}": content for rel, content in files.items()
                                         if isinstance(content, str)})
    # Links last, so each target exists: Windows makes a link to a directory only then.
    for rel, content in files.items():
        if isinstance(content, Link):
            try:
                copilot_golden.write_tree(tmp_path, {f"{base}{rel}": content})
            except OSError as exc:
                if getattr(exc, "winerror", None) != 1314:  # ERROR_PRIVILEGE_NOT_HELD
                    raise
                pytest.skip(f"cannot create a symlink: {exc}")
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


@pytest.mark.parametrize("case,listed", [("parse-error", ["ok"]), ("yaml-1.2", []),
                                         ("body-description", [])])
def test_the_rest_of_a_refused_case_renders(case, listed, tmp_path):
    files = {p: text for p, text in CASES[case].files.items() if p not in CASES[case].refusals}
    assert names(make(tmp_path, files)) == [*listed, *BUILTINS]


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
             f"{GH}/tilde/SKILL.md": skill("tilde", "~")}  # null to both: not loaded
    out = section(arm(tmp_path, files))
    assert "<name>y</name>\n  <description>y</description>" in out and "<name>flag</name>" in out
    errors = {s.path: s.error for s in copilot_index.read_arm(arm(tmp_path, files)).skills
              if isinstance(s, NotLoaded)}
    assert errors == {f"{GH}/hex/SKILL.md": LoadError.DESCRIPTION_NOT_STRING,
                      f"{GH}/tilde/SKILL.md": LoadError.DESCRIPTION_NOT_STRING}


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


@pytest.mark.parametrize("keys", ["1: a\ntrue: b\n", "yes: a\ntrue: b\n",
                                  '"on": a\non: b\n', "metadata: {on: a, yes: b}\n",
                                  'metadata: {on: a, "on": b}\n', "0o10: a\n8: b\n", "010: a\n10: b\n",
                                  "1: a\n1.0: b\n", "metadata: {1.0000000000000001: a, 1.0: b}\n", '! 1: a\n"1": b\n', "metadata: {!!float 1000: 1, 1e3: 2}\n",
                                  "metadata: {!!int 010: a, 10: b}\n",
                                  "metadata: {1: a, true: b, x: c, x: d}\n"])
def test_keys_only_one_of_pyyaml_and_yaml12_reads_as_repeated_are_refused(keys, tmp_path):
    # PyYAML reads 1 and true as one Python key, `on` as true and 010 as 8; YAML 1.2 compares
    # keys by type and value, `on` a string, 0o10 an int and 010 ten.
    files = {f"{GH}/a/SKILL.md": skill("a", "d.", keys)}
    assert refused(arm(tmp_path, files)) == (f"{GH}/a/SKILL.md", Refusal.KEYS_COMPARED_DIFFERENTLY)


@pytest.mark.parametrize("keys", ["foo: 1\n\"foo\": 2\n", "metadata: {7: a, 7: b}\n",
                                  "metadata: {1: a, 0x1: b}\n", "metadata: {!!int 1: a, 1: b}\n",
                                  "metadata: {!!float 1: a, 1.0: b}\n"])
def test_a_key_both_read_as_repeated_fails_to_load(keys, tmp_path):
    files = {f"{GH}/a/SKILL.md": skill("a", "d.", keys)}
    [skill_] = copilot_index.read_arm(arm(tmp_path, files)).skills
    assert isinstance(skill_, NotLoaded) and skill_.error is LoadError.KEY_TWICE


def test_the_renderer_follows_the_cli_version_of_the_captures():
    assert copilot_index.CLI_VERSION == copilot_cases.CLI_VERSION
    assert {golden(case)["cli"]["version"] for case in CASES} == {copilot_index.CLI_VERSION}


@pytest.mark.parametrize("extra,error", [
    ("", LoadError.BAD_NAME), ("user-invocable: 1\n", LoadError.FLAG_NOT_BOOLEAN),
    ("allowed-tools: [1]\n", LoadError.ALLOWED_TOOLS), ("argument-hint: [a]\n", LoadError.ARGUMENT_HINT),
    ("x: 1\nx: 2\n", LoadError.KEY_TWICE)])
def test_a_skill_that_fails_to_load_says_why(extra, error, tmp_path):
    name = "-a" if error is LoadError.BAD_NAME else "a"
    [skill_] = copilot_index.read_arm(arm(tmp_path, {f"{GH}/a/SKILL.md": skill(name, "d.", extra)})).skills
    assert skill_ == NotLoaded(f"{GH}/a/SKILL.md", GH, error)


@pytest.mark.parametrize("description,error", [
    ("x" * 1025, LoadError.DESCRIPTION_TOO_LONG), ("12", LoadError.DESCRIPTION_NOT_STRING)])
def test_a_description_that_fails_to_load_says_why(description, error, tmp_path):
    [skill_] = copilot_index.read_arm(arm(tmp_path, {f"{GH}/a/SKILL.md": skill("a", description)})).skills
    assert skill_ == NotLoaded(f"{GH}/a/SKILL.md", GH, error)


@pytest.mark.parametrize("name", ["12", "null"])
def test_a_name_that_is_not_a_string_says_why(name, tmp_path):
    # Only a missing name key falls back to the folder's name, not a null one.
    [skill_] = copilot_index.read_arm(arm(tmp_path, {f"{GH}/a/SKILL.md": skill(name, "d.")})).skills
    assert skill_ == NotLoaded(f"{GH}/a/SKILL.md", GH, LoadError.NAME_NOT_STRING)


def test_the_budget_can_end_among_the_builtins(tmp_path):
    # 13 entries of 1,098 units leave 726: customize-cloud-agent's entry (94 + 21 + 329 units)
    # fits, github-pr-media's (94 + 15 + 211) does not.
    files = {f"{GH}/s{i:03d}/SKILL.md": skill(f"s{i:03d}", (f"s{i:03d} " + "x" * 1100)[:1000])
             for i in range(13)}
    out = section(arm(tmp_path, files))
    assert names(arm(tmp_path, files))[-1] == "customize-cloud-agent"
    assert out.endswith('<cli-text id="names-line/prefix"/>github-pr-media, pr-stack\n'
                        "</available_skills>\n</skill>")


@pytest.mark.parametrize("extra", ["x: a\x00b\n", 'x: "\\U00110000"\n'])
def test_yaml_pyyaml_rejects_while_reading_is_refused(extra, tmp_path):
    files = {f"{GH}/a/SKILL.md": skill("a", "d.", extra)}
    assert refused(arm(tmp_path, files)) == (f"{GH}/a/SKILL.md", Refusal.UNREADABLE_YAML)


def test_a_parse_error_does_not_quote_the_file(tmp_path):
    files = {f"{GH}/a/SKILL.md": skill("a", "d.", "x: *private_alias\n")}
    with pytest.raises(CopilotIndexError) as stop:
        copilot_index.render(arm(tmp_path, files), STAND_INS)
    assert stop.value.reason is Refusal.UNREADABLE_YAML and "private_alias" not in str(stop.value)


@pytest.mark.parametrize("line_break", ["\x85", "\u2028", "\u2029"])
def test_a_unicode_line_break_in_the_frontmatter_is_refused(line_break, tmp_path):
    # PyYAML (YAML 1.1) reads it as a line break and folds it; YAML 1.2 keeps it as text.
    files = {f"{GH}/a/SKILL.md": skill("a", f'"foo{line_break}bar"')}
    assert refused(arm(tmp_path, files)) == (f"{GH}/a/SKILL.md", Refusal.UNICODE_LINE_BREAK)


def test_a_closing_fence_ended_by_a_lone_carriage_return_is_no_fence(tmp_path):
    files = {f"{GH}/a/SKILL.md": "---\nname: a\ndescription: d.\n---\r"}
    [skill_] = copilot_index.read_arm(arm(tmp_path, files)).skills
    assert skill_ == NotLoaded(f"{GH}/a/SKILL.md", GH, LoadError.NO_FRONTMATTER)


def test_a_link_to_nothing_met_by_the_walk_is_refused(tmp_path):
    files = {f"{GH}/group/gone": Link("absent"), f"{GH}/k/SKILL.md": skill("k", "d.")}
    assert refused(arm(tmp_path, files)) == (f"{GH}/group/gone", Refusal.LINK_BROKEN)


def test_a_file_link_out_of_the_arm_met_by_the_walk_is_refused(tmp_path):
    (tmp_path / "secret.md").write_text("outside\n", encoding="utf-8")
    files = {f"{GH}/group/notes.md": Link("../../../../secret.md")}
    assert refused(arm(tmp_path, files)) == (f"{GH}/group/notes.md", Refusal.LINK_OUTSIDE)


def test_a_link_to_a_directory_elsewhere_on_the_machine_is_refused(tmp_path):
    # The fixtures are on the checkout's drive; on Windows CI that differs from tmp_path's.
    files = {f"{GH}/far": Link(str(GOLDEN))}
    assert refused(arm(tmp_path, files)) == (f"{GH}/far", Refusal.LINK_OUTSIDE)


@pytest.mark.skipif(os.name != "nt", reason="directory junctions are Windows only")
def test_a_junction_out_of_the_arm_is_refused(tmp_path):
    import _winapi
    (tmp_path / "elsewhere" / "k").mkdir(parents=True)
    (tmp_path / "elsewhere" / "k" / "SKILL.md").write_text(skill("k", "outside."), encoding="utf-8")
    root = arm(tmp_path, {"README.md": "x\n"}) / ".github" / "skills"
    root.mkdir(parents=True)
    _winapi.CreateJunction(str(tmp_path / "elsewhere"), str(root / "out"))
    assert refused(root.parent.parent) == (f"{GH}/out", Refusal.LINK_OUTSIDE)


@pytest.mark.skipif(os.name != "nt", reason="directory junctions are Windows only")
def test_a_junction_to_nothing_is_a_link_to_nothing(tmp_path):
    import _winapi
    root = arm(tmp_path, {f"{GH}/k/SKILL.md": skill("k", "d.")})
    (tmp_path / "gone").mkdir()
    _winapi.CreateJunction(str(tmp_path / "gone"), str(root / GH / "out"))
    (tmp_path / "gone").rmdir()
    assert refused(root) == (f"{GH}/out", Refusal.LINK_BROKEN)


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="needs a FIFO")
def test_a_skill_file_that_is_not_a_regular_file_is_refused(tmp_path):
    root = arm(tmp_path, {f"{GH}/a/README.md": "x\n"})
    os.mkfifo(root / GH / "a" / "SKILL.md")  # no writer: reading it would wait forever
    assert refused(root) == (f"{GH}/a/SKILL.md", Refusal.UNREADABLE)


@pytest.mark.skipif(os.name == "nt" or os.geteuid() == 0, reason="needs POSIX permissions that bind")
def test_a_root_that_cannot_be_read_is_refused_not_empty(tmp_path):
    root = arm(tmp_path, {f"{GH}/a/SKILL.md": skill("a", "d.")})
    (root / ".github").chmod(0)
    try:
        assert refused(root) == (".github", Refusal.UNLISTABLE)
    finally:
        (root / ".github").chmod(0o755)


def _cannot_look_up(arm_root: Path) -> tuple[str, str, str]:
    with pytest.raises(CopilotIndexError) as stop:
        copilot_index.render(arm_root, STAND_INS)
    return stop.value.path, stop.value.reason.value, stop.value.detail


@pytest.mark.skipif(os.name == "nt" or os.geteuid() == 0, reason="needs POSIX permissions that bind")
def test_a_folder_whose_entries_cannot_be_looked_up_is_refused_with_the_reason(tmp_path):
    # Without the right to search it, a folder's names can be listed but not looked up.
    root = arm(tmp_path, {f"{GH}/group/k/SKILL.md": skill("k", "d.")})
    (root / GH / "group").chmod(0o644)
    try:
        assert _cannot_look_up(root) == (f"{GH}/group/k", "a path that cannot be looked up",
                                         os.strerror(errno.EACCES))
    finally:
        (root / GH / "group").chmod(0o755)


@pytest.mark.skipif(os.name == "nt", reason="Windows names a loop of links in its own words")
def test_a_link_into_a_loop_of_links_is_refused_with_the_reason(tmp_path):
    files = {f"{GH}/loop": Link("loop"), f"{GH}/k/SKILL.md": skill("k", "d.")}
    assert _cannot_look_up(arm(tmp_path, files)) == (f"{GH}/loop", "a path that cannot be looked up",
                                                     os.strerror(errno.ELOOP))


@pytest.mark.skipif(os.name == "nt", reason="Windows' limit is Python's (tests/test_long_walk_windows.py)")
def test_a_folder_whose_path_the_walk_makes_too_long_is_refused_with_the_reason(tmp_path):
    root = Path(os.path.realpath(arm(tmp_path, {f"{GH}/k/SKILL.md": skill("k", "d.")})))
    # Each folder made from the one before, as the OS takes no path this long; `rel` ends
    # with the first folder whose path is too long.
    rel, name, fd = GH, "group", os.open(root / GH, os.O_RDONLY)
    try:
        while len(str(root / rel)) < os.pathconf(root, "PC_PATH_MAX"):
            os.mkdir(name, dir_fd=fd)
            child = os.open(name, os.O_RDONLY, dir_fd=fd)
            os.close(fd)
            fd, rel, name = child, f"{rel}/{name}", "d" * 200
    finally:
        os.close(fd)
    assert _cannot_look_up(root) == (rel, "a path that cannot be looked up",
                                     os.strerror(errno.ENAMETOOLONG))


def test_a_root_is_found_by_its_exact_spelling(tmp_path):
    # The CLI runs on Linux: on a case-insensitive volume `.GITHUB` must not pass for `.github`.
    root = arm(tmp_path, {".GITHUB/skills/a/SKILL.md": skill("a", "d.")})
    assert names(root) == BUILTINS


@pytest.mark.parametrize("target", ["../..", ".."])
def test_a_link_to_a_folder_above_it_in_the_arm_is_a_cycle(target, tmp_path):
    # `../..` is the arm, `..` is .github: walking either would come back to this root.
    files = {f"{GH}/loop": Link(target), "docs/ex/SKILL.md": skill("leaked", "outside the roots.")}
    assert refused(arm(tmp_path, files)) == (f"{GH}/loop", Refusal.LINK_CYCLE)


def test_a_root_that_is_a_file_is_empty(tmp_path):
    assert names(arm(tmp_path, {GH: "not a folder\n"})) == BUILTINS


@pytest.mark.parametrize("front,reason", [
    ("---\nname: a\nx: 1\nx: 2\n---\n", Refusal.NO_DESCRIPTION),  # and a key given twice
    (skill("has space", "x" * 1025), Refusal.SPACE_IN_NAME)])  # and a description too long
def test_refusals_come_before_load_errors(front, reason, tmp_path):
    assert refused(arm(tmp_path, {f"{GH}/a/SKILL.md": front})) == (f"{GH}/a/SKILL.md", reason)


def test_a_root_linked_to_a_folder_above_it_is_a_cycle(tmp_path):
    files = {GH: Link(".."), "docs/k/SKILL.md": skill("k", "outside the roots.")}
    assert refused(arm(tmp_path, files)) == (GH, Refusal.LINK_CYCLE)


def test_a_deep_grouping_tree_is_walked(tmp_path):
    # os.walk recurses once per level before Python 3.12; the walk must not.
    root = arm(tmp_path, {f"{GH}/{'d/' * 300}SKILL.md": skill("deep", "d.")})
    limit = sys.getrecursionlimit()
    sys.setrecursionlimit(250)  # below the depth, above what the test itself needs
    try:
        listed = names(root)
    finally:
        sys.setrecursionlimit(limit)
    assert listed == ["deep", *BUILTINS]


@pytest.mark.skipif(os.name == "nt", reason="Windows removes `absent\\..` from a path before it looks")
def test_a_missing_arm_is_not_read_through_its_dotdot(tmp_path):
    root = arm(tmp_path, {f"{GH}/a/SKILL.md": skill("a", "d.")})
    with pytest.raises(CopilotIndexError) as stop:
        copilot_index.render(tmp_path / "absent" / ".." / root.name, STAND_INS)
    assert (stop.value.path, stop.value.reason) == (".", Refusal.UNLISTABLE)


def test_a_refusal_names_the_line_of_the_file(tmp_path):
    files = {f"{GH}/a/SKILL.md": "---\nname: k\ndescription: yes\n---\n"}
    with pytest.raises(CopilotIndexError) as stop:
        copilot_index.render(arm(tmp_path, files), STAND_INS)
    assert str(stop.value).endswith("(line 3 of the file)")


# Why each skill the CLI logged a load error for fails to load, as the renderer classifies it.
LOAD_ERRORS = {
    "project-roots": {
        "_bad-folder": LoadError.BAD_NAME, "astral1024": LoadError.DESCRIPTION_TOO_LONG,
        "blank-first": LoadError.NO_FRONTMATTER, "blank-name": LoadError.BAD_NAME,
        "d1025": LoadError.DESCRIPTION_TOO_LONG, "dash": LoadError.BAD_NAME,
        "desc-null": LoadError.DESCRIPTION_NOT_STRING, "desc-number": LoadError.DESCRIPTION_NOT_STRING,
        "dmi-string": LoadError.FLAG_NOT_BOOLEAN, "dup-key": LoadError.KEY_TWICE,
        "four-dashes": LoadError.NO_FRONTMATTER, "hint-list": LoadError.ARGUMENT_HINT,
        "hint-number": LoadError.ARGUMENT_HINT, "long-name": LoadError.BAD_NAME,
        "name-number": LoadError.NAME_NOT_STRING, "no-frontmatter": LoadError.NO_FRONTMATTER,
        "tools-int": LoadError.ALLOWED_TOOLS, "tools-number": LoadError.ALLOWED_TOOLS,
        "ui-string": LoadError.FLAG_NOT_BOOLEAN, "under": LoadError.BAD_NAME,
        "unterminated": LoadError.NO_FRONTMATTER},
    "shadow": {"broken": LoadError.DESCRIPTION_TOO_LONG, "github-pr-media": LoadError.DESCRIPTION_TOO_LONG,
               "hidbad": LoadError.DESCRIPTION_TOO_LONG},
}


@pytest.mark.parametrize("case", sorted(LOAD_ERRORS))
def test_each_captured_load_error_has_its_reason(case, tmp_path):
    skills = copilot_index.read_arm(make(tmp_path, CASES[case].files)).skills
    assert {s.path: s.error for s in skills if isinstance(s, NotLoaded)} == \
        {f"{GH}/{folder}/SKILL.md": error for folder, error in LOAD_ERRORS[case].items()}


def test_shadowed_copies_stay_in_the_arm(tmp_path):
    skills = copilot_index.read_arm(make(tmp_path, CASES["shadow"].files)).skills
    loaded = {(s.path, s.hidden) for s in skills if not isinstance(s, NotLoaded)}
    assert loaded == {(f"{GH}/hid/SKILL.md", True), (f"{GH}/pr-stack/SKILL.md", True),
                      (".agents/skills/hid/SKILL.md", False), (".agents/skills/broken/SKILL.md", False),
                      (".agents/skills/hidbad/SKILL.md", False)}


def test_a_failure_while_pyyaml_builds_a_value_is_refused(tmp_path):
    files = {f"{GH}/a/SKILL.md": skill("a", "d.", "metadata: !!timestamp {=: x}\n")}
    assert refused(arm(tmp_path, files)) == (f"{GH}/a/SKILL.md", Refusal.UNREADABLE_YAML)


def test_a_root_linked_to_a_physical_ancestor_is_a_cycle(tmp_path):
    files = {"data/holder/README.md": "x\n", "data/SKILL.md": skill("k", "d."),
             ".github": Link("data/holder"), "data/holder/skills": Link("..")}
    assert refused(arm(tmp_path, files)) == (GH, Refusal.LINK_CYCLE)


def test_a_dot_folder_link_out_of_the_arm_is_refused(tmp_path):
    (tmp_path / "elsewhere").mkdir()
    files = {f"{GH}/.dot": Link("../../../elsewhere")}
    assert refused(arm(tmp_path, files)) == (f"{GH}/.dot", Refusal.LINK_OUTSIDE)


@pytest.mark.parametrize("names_", [("has space", "k"), ("k", "has space")])
def test_every_name_given_is_checked_for_refusals(names_, tmp_path):
    files = {f"{GH}/a/SKILL.md": f"---\nname: {names_[0]}\nname: {names_[1]}\ndescription: d.\n---\n"}
    assert refused(arm(tmp_path, files)) == (f"{GH}/a/SKILL.md", Refusal.SPACE_IN_NAME)


def test_a_colon_before_a_flow_indicator_is_refused(tmp_path):
    # PyYAML reads `{tags:[release]}` as tags: [release]; libyaml and others do not.
    files = {f"{GH}/a/SKILL.md": skill("a", "d.", "metadata: {tags:[release]}\n")}
    assert refused(arm(tmp_path, files)) == (f"{GH}/a/SKILL.md", Refusal.FLOW_COLON)


@pytest.mark.parametrize("extra,line", [("<<: {a: b}\n", 4), ("x: 1\n1: a\ntrue: b\n", 6)])
def test_a_key_refusal_names_the_line_of_the_key(extra, line, tmp_path):
    files = {f"{GH}/a/SKILL.md": skill("a", "d.", extra)}
    with pytest.raises(CopilotIndexError) as stop:
        copilot_index.render(arm(tmp_path, files), STAND_INS)
    assert str(stop.value).endswith(f"(line {line} of the file)")


@pytest.mark.parametrize("extra,reason", [
    ("!!value user-invocable: yes\n", Refusal.EXPLICIT_TAG),
    ("!!str user-invocable: yes\n", Refusal.YAML11_BOOLEAN),
    ("? !!value allowed-tools\n: [read]\n", Refusal.EXPLICIT_TAG)])
def test_a_checked_key_is_checked_whatever_its_tag(extra, reason, tmp_path):
    files = {f"{GH}/a/SKILL.md": skill("a", "d.", extra)}
    assert refused(arm(tmp_path, files)) == (f"{GH}/a/SKILL.md", reason)


def test_a_dot_folder_link_to_a_folder_above_it_is_a_cycle(tmp_path):
    assert refused(arm(tmp_path, {f"{GH}/a/.dot": Link(".."), f"{GH}/a/x.md": "x\n"})) == \
        (f"{GH}/a/.dot", Refusal.LINK_CYCLE)


@pytest.mark.parametrize("extra", ["!!bool yes: v\n", "foo: !!int 0b1\n", "metadata: [!!null ~x]\n",
                                   "metadata: !!bool {=: yes}\n"])
def test_a_core_tag_on_a_spelling_yaml12_cannot_build_is_refused(extra, tmp_path):
    # PyYAML builds `!!bool yes` as true; the YAML 1.2 core schema has no such boolean.
    files = {f"{GH}/a/SKILL.md": skill("a", "d.", extra)}
    assert refused(arm(tmp_path, files)) == (f"{GH}/a/SKILL.md", Refusal.EXPLICIT_TAG)


@pytest.mark.parametrize("directive", ["%YAML 1.1", "%YAML 1.3", "%TAG !e! tag:example.com,2000:",
                                       "%TAG !! tag:yaml.org,2002:"])
def test_a_directive_is_refused(directive, tmp_path):
    # `--- {...}` starts the YAML document; it is not the closing fence.
    files = {f"{GH}/a/SKILL.md": f"---\n{directive}\n--- {{name: a, description: d.}}\n---\n"}
    assert refused(arm(tmp_path, files)) == (f"{GH}/a/SKILL.md", Refusal.DIRECTIVE)


def test_a_name_of_64_characters_is_listed(tmp_path):
    assert names(arm(tmp_path, {f"{GH}/a/SKILL.md": skill("n" * 64, "d.")})) == ["n" * 64, *BUILTINS]


def test_many_repeated_keys_are_compared_in_linear_space(tmp_path):
    import tracemalloc
    files = {f"{GH}/a/SKILL.md": skill("a", "d.", "x: 1\n" * 2000)}
    root = arm(tmp_path, files)
    tracing = tracemalloc.is_tracing()  # PYTHONTRACEMALLOC may have started it
    if tracing:
        tracemalloc.reset_peak()
    else:
        tracemalloc.start()
    try:
        before = tracemalloc.get_traced_memory()[0]
        [skill_] = copilot_index.read_arm(root).skills
        grown = tracemalloc.get_traced_memory()[1] - before
    finally:
        if not tracing:
            tracemalloc.stop()
    assert skill_.error is LoadError.KEY_TWICE and grown < 20_000_000, grown


def test_a_float_key_beyond_decimal_range_renders(tmp_path):
    files = {f"{GH}/a/SKILL.md": skill("a", "d.", "metadata: {1.0e+9999999999999999999: a}\n")}
    assert names(arm(tmp_path, files)) == ["a", *BUILTINS]
