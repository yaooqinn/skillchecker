import time

import pytest
import strictyaml

from conftest import HAS_DIGIT_LIMIT
from skillchecker.frontmatter import PARSERS, parse, parse_bytes, position

TEXT = """---
name: demo
metadata:
  hermes:
    tags: [a, b]
list:
  - one
  - two
---
body
"""


def test_every_key_and_item_has_its_file_line():
    doc = parse(TEXT)
    assert doc.error is None
    assert doc.key_lines[("name",)] == 2
    assert doc.key_lines[("metadata",)] == 3
    assert doc.key_lines[("metadata", "hermes")] == 4
    assert doc.key_lines[("metadata", "hermes", "tags")] == 5
    assert doc.key_lines[("list", 1)] == 8
    assert doc.frontmatter["metadata"]["hermes"]["tags"] == ["a", "b"]


@pytest.mark.parametrize("text, index, at", [
    ("ab\r\ncd", 3, (1, 4)),  # the LF of a CRLF ends line 1
    ("ab\r\ncd", 4, (2, 1)),
    ("ab\rcd\ne", 6, (3, 1)),
    ("a\u2028\x85\u2029b", 4, (1, 5)),  # not line breaks in a file
])
def test_position_counts_only_cr_lf_and_crlf_as_line_breaks(text, index, at):
    assert position(text, index) == at


def test_line_of_falls_back_to_the_nearest_parent_then_line_1():
    doc = parse(TEXT)
    assert doc.line_of(("metadata", "hermes", "missing")) == 4
    assert doc.line_of(()) == 1


def test_values_keep_yaml_types():
    assert parse("---\nname: 42\n---\n").frontmatter == {"name": 42}


def test_yaml_error_reports_the_file_line():
    doc = parse("---\nname: ok\ndescription: [unclosed\n---\n")
    assert doc.frontmatter == {}
    assert doc.error is not None and doc.error[1] == 3  # the 'description' line


def test_unclosed_frontmatter_and_no_frontmatter():
    assert parse("---\nname: x\n").error == ("frontmatter has no closing '---'", 1)
    plain = parse("# Title\n")
    assert plain.error is None and plain.frontmatter == {} and plain.lines == ["# Title"]


def test_a_repeated_parent_does_not_make_its_children_repeats():
    doc = parse("---\nmetadata:\n  author: alice\nmetadata:\n  author: bob\n---\n")
    assert doc.duplicate_keys == ((("metadata",), 4),)


def test_a_merge_key_is_not_a_repeat_of_a_quoted_merge_key_and_its_keys_join_the_parent():
    # PyYAML: unquoted << merges the mapping into its parent; quoted "<<" is an ordinary key.
    doc = parse('---\n"<<":\n  inner: 1\n<<: {name: a, description: b}\n---\n')
    assert doc.frontmatter == {"<<": {"inner": 1}, "name": "a", "description": "b"}
    assert doc.duplicate_keys == ()
    assert (doc.line_of(("<<", "inner")), doc.line_of(("name",))) == (3, 4)


def test_a_key_points_at_the_value_yaml_keeps():
    # PyYAML keeps the last of two equal keys, so a finding on the value belongs there.
    doc = parse("---\nname: a\nname: []\n---\n")
    assert doc.frontmatter == {"name": []}
    assert doc.line_of(("name",)) == 3


def test_yaml_that_pyyaml_cannot_construct_is_an_error_not_a_crash():
    cases = {
        "invalid date": ("---\nname: a\ndescription: 2024-02-31\n---\n", 3),
        "NUL character": ("---\nname: a\x00\n---\n", 2),
        "recursive alias": ("---\na: &a\n  b: *a\n---\n", 3),
        "bool tag on a word": ("---\nname: a\nlicense: !!bool x\n---\n", 3),
        "int tag on a bare prefix": ("---\nname: a\nlicense: !!int 0x\n---\n", 3),
        "timestamp tag on a word": ("---\nname: a\nlicense: !!timestamp x\n---\n", 3),
    }
    for label, (text, line) in cases.items():
        doc = parse(text)
        assert doc.frontmatter == {}, label
        assert doc.error is not None and doc.error[1] == line, label


@pytest.mark.parametrize("escape", ["\\U00110000", "\\UFFFFFFFF"])
@pytest.mark.parametrize("parser", list(PARSERS))
def test_an_escape_past_the_last_code_point_is_an_error_at_its_line(parser, escape):
    doc = parse(f'---\nname: a\ndescription: "{escape}"\n---\n', parser)
    assert (doc.frontmatter, doc.error) == ({}, ("YAML error at line 3, column 17", 3))


@pytest.mark.skipif(not HAS_DIGIT_LIMIT, reason="no digit limit")
@pytest.mark.parametrize("parser", list(PARSERS))
def test_a_yaml_version_past_the_digit_limit_is_an_error_at_its_line(
        default_int_digit_limit, parser):
    doc = parse("---\n%YAML 1." + "0" * 4301 + "\n---\n", parser)
    assert (doc.frontmatter, doc.error) == ({}, ("YAML error at line 2, column 9", 2))


def test_an_alias_bomb_is_an_error():
    rows = ["a0: &a0 [x, x, x, x, x, x, x, x, x, x]"]
    rows += [f"a{i}: &a{i} [" + ", ".join([f"*a{i - 1}"] * 10) + "]" for i in range(1, 5)]
    doc = parse("---\n" + "\n".join(rows) + "\n---\n")
    assert doc.frontmatter == {}
    assert doc.error is not None and "alias" in doc.error[0]


@pytest.mark.parametrize("key", ["x", "description"])
def test_a_key_merged_from_a_sequence_is_on_the_line_of_the_value_kept(key):
    # PyYAML 6.0.3 keeps the earlier mapping's value; 6.0.4 keeps the later one unless the
    # key is a single character.
    doc = parse(f"---\n<<:\n  - {{{key}: first}}\n  - {{{key}: second}}\n---\n")
    assert doc.line_of((key,)) == {"first": 3, "second": 4}[doc.frontmatter[key]]


def test_a_repeat_in_an_aliased_mapping_is_reported_once_where_it_is_written():
    doc = parse("---\nbase: &b\n  x: 1\n  x: 2\n<<: *b\nother: *b\nlist: [*b]\n---\n")
    assert doc.duplicate_keys == ((("base", "x"), 4),)


def test_a_merge_key_override_is_not_a_repeat():
    doc = parse("---\nd: &d\n  author: alice\nmetadata:\n  <<: *d\n  author: bob\n---\n")
    assert doc.error is None and doc.duplicate_keys == ()
    assert doc.frontmatter["metadata"] == {"author": "bob"}
    assert doc.line_of(("metadata", "author")) == 6


def test_only_cr_and_lf_break_lines():
    # U+2028, NEL and form feed are text, not line breaks, for editors and CI annotations.
    doc = parse("---\nname: a\ndescription: \"x\u2028y\x85z\"\nlicense: MIT\n---\nbody\x0cmore\u2029\n")
    assert doc.error is None
    assert doc.frontmatter["license"] == "MIT"
    assert doc.line_of(("license",)) == 4
    assert doc.lines[-1] == "body\x0cmore\u2029" and len(doc.lines) == 6


def test_a_bare_cr_ends_a_line():
    doc = parse("---\rname: a\rlicense: MIT\r---\rbody\r")
    assert doc.error is None and doc.frontmatter == {"name": "a", "license": "MIT"}
    assert doc.line_of(("license",)) == 3 and doc.body_line == 5
    assert parse_bytes(b"---\rname: a\x00\r---\r").error == ("not text: NUL byte", 2)
    assert parse_bytes(b"---\rname: a\x00\r---\r").present


def test_deep_nesting_is_an_error_not_a_crash():
    nested = "---\nname: a\nx: " + "[" * 5000 + "]" * 5000 + "\n---\n"
    # Each alias adds a level without adding text nesting.
    chain = ["a0: &a0 [x]"] + [f"a{i}: &a{i} [*a{i - 1}]" for i in range(1, 3000)]
    for text in (nested, "---\n" + "\n".join(chain) + "\n---\n"):
        doc = parse(text)
        assert doc.frontmatter == {}
        assert doc.error is not None and "levels" in doc.error[0]


def test_keys_are_the_values_the_parser_builds():
    doc = parse("---\nname: a\n2: x\n\"2\": y\ntrue: 1\nTrue: 2\n---\n")
    assert doc.frontmatter == {"name": "a", 2: "x", "2": "y", True: 2}
    assert doc.duplicate_keys == (((True,), 6),)
    assert (doc.line_of((2,)), doc.line_of(("2",)), doc.line_of((True,))) == (3, 4, 6)
    # Every scalar is a string to strictyaml, so there 1 and "1" are the same key.
    assert parse("---\n1: x\n\"1\": y\n---\n", "strictyaml").duplicate_keys == ((("1",), 3),)


def test_a_key_that_builds_into_a_list_map_or_set_is_a_parse_error():
    for tag in ("!!seq", "!!map", "!!set"):
        doc = parse(f"---\nname: a\n{tag} abc: value\n---\n")
        assert (doc.frontmatter, doc.error) == ({}, ("found unhashable key", 3)), tag


# --- strictyaml mode, checked against strictyaml 1.7.3 itself --------------------------------

def strict_parse(block: str):
    return parse(f"---\n{block}\n---\n", "strictyaml")


@pytest.mark.parametrize("block, line", [
    ("a:\n  x: y\nb:\n    x: y", 5),
    ("a:\n  p:\n    x: y\n  q:\n      x: y", 6),
    ("a:\n  - k:\n      x: y\n    j:\n        x: y", 6),  # a mapping in a sequence
    ("a:\nb:\n    x: y\nc:\n  x: y", 6),  # the first mapping sets the column; '' is no mapping
])
def test_strictyaml_rejects_sibling_mappings_indented_differently(block, line):
    with pytest.raises(strictyaml.exceptions.InconsistentIndentationDisallowed):
        strictyaml.load(block)
    assert parse(f"---\n{block}\n---\n").error is None
    doc = strict_parse(block)
    assert (doc.frontmatter, doc.error) == (
        {}, ("strictyaml does not allow sibling mappings indented differently", line))


@pytest.mark.parametrize("block", [
    "a:\n  - x\nb:\n    - y",  # sequences are not compared
    "a:\n  x: y\nc: z\nb:\n  x: y",  # nor are scalars
    "a:\n  x: y\nc:\n  d:\n      x: y",  # only the values of one mapping are compared
])
def test_strictyaml_compares_only_the_mapping_values_of_one_mapping(block):
    doc = strict_parse(block)
    assert doc.error is None and doc.frontmatter == strictyaml.load(block).data


@pytest.mark.parametrize("block, line", [
    ("<<: x", 2),
    ("<<:", 2),
    ("metadata:\n  <<: x", 3),
    ("<<:\n  - a: b\n  - c", 4),
    ("<<:\n  - - a", 3),
])
def test_strictyaml_merges_a_plain_merge_key_and_rejects_a_value_it_cannot_merge(block, line):
    with pytest.raises(strictyaml.YAMLError, match="for merging"):
        strictyaml.load(block)
    doc = strict_parse(block)
    assert (doc.frontmatter, doc.error) == (
        {}, ("strictyaml merges only a mapping or a list of mappings ('<<')", line))


@pytest.mark.parametrize("block, value, lines", [
    # strictyaml builds the root's merged mapping after it merges it, so it merges nothing.
    ("name: a\n<<:\n  description: x", {"name": "a"}, {("name",): 2}),
    ("<<:\n  - a: b\n  - c: d\n'<<': quoted", {"<<": "quoted"}, {("<<",): 5}),  # a quoted '<<'
    ("a:\n  x: y\n<<:\n    b: c", {"a": {"x": "y"}}, {("a",): 2, ("a", "x"): 3}),  # no column check
    ("<<:\n  a:\n    <<:\n      c: d", {}, {}),
])
def test_strictyaml_drops_a_merge_key_of_the_root_and_what_it_merges(block, value, lines):
    assert strictyaml.load(block).data == value
    doc = strict_parse(block)
    assert (doc.frontmatter, doc.error, doc.duplicate_keys, doc.key_lines) == (
        value, None, (), lines)


@pytest.mark.parametrize("block, value, lines", [
    # Below the root, strictyaml builds a merged mapping before it merges it: the mapping's own
    # keys win, then the first mapping merged.
    ("metadata:\n  <<:\n    a: x\n  b: y", {"metadata": {"a": "x", "b": "y"}},
     {("metadata", "a"): 4, ("metadata", "b"): 5}),
    ("metadata:\n  <<:\n    a: x\n  a: y", {"metadata": {"a": "y"}}, {("metadata", "a"): 5}),
    ("metadata:\n  <<:\n    - a: x\n    - a: y\n      b: z", {"metadata": {"a": "x", "b": "z"}},
     {("metadata", "a"): 4, ("metadata", "b"): 6}),
    ("a:\n  - <<:\n      c: d\n    e: f", {"a": [{"c": "d", "e": "f"}]},
     {("a", 0, "c"): 4, ("a", 0, "e"): 5}),
    ("a:\n  <<:\n    <<:\n      c: d\n    e: f", {"a": {"c": "d", "e": "f"}},
     {("a", "c"): 5, ("a", "e"): 6}),
    ("a:\n  x:\n    k: v\n  <<:\n      y:\n        k: v",  # its column is not compared
     {"a": {"x": {"k": "v"}, "y": {"k": "v"}}}, {("a", "y"): 6, ("a", "y", "k"): 7}),
])
def test_strictyaml_merges_a_merge_key_below_the_root(block, value, lines):
    assert strictyaml.load(block).data == value
    doc = strict_parse(block)
    assert (doc.frontmatter, doc.error, doc.duplicate_keys) == (value, None, ())
    assert {path: doc.line_of(path) for path in lines} == lines


def test_strictyaml_still_checks_what_a_merge_key_merges():
    block = "<<:\n  a:\n    x: y\n  b:\n      x: y"
    with pytest.raises(strictyaml.exceptions.InconsistentIndentationDisallowed):
        strictyaml.load(block)
    assert strict_parse(block).error == (
        "strictyaml does not allow sibling mappings indented differently", 6)


@pytest.mark.parametrize("block, path", [
    ("description: <<", ("description",)),
    ("metadata:\n  k: <<", ("metadata", "k")),
    ("a:\n  - <<", ("a", 0)),
])
def test_strictyaml_builds_a_plain_merge_value_as_no_string(block, path):
    # A plain '<<' resolves to the merge tag, so strictyaml builds a TaggedScalar, not a str.
    def at(data):
        for key in path:
            data = data[key]
        return data
    assert not isinstance(at(strictyaml.load(block).data), str)
    doc = strict_parse(block)
    assert doc.error is None and not isinstance(at(doc.frontmatter), str)
    quoted = block.replace("<<", "'<<'")
    assert at(strictyaml.load(quoted).data) == at(strict_parse(quoted).frontmatter) == "<<"


@pytest.mark.parametrize("text", ["---\n---\n", "---\n\n---\n", "---\n# a comment\n---\n"])
def test_text_mode_reads_an_empty_frontmatter_as_an_empty_mapping(text):
    doc = parse(text, "text")
    assert (doc.frontmatter, doc.error) == ({}, None)


@pytest.mark.parametrize("text", ["---\n---\n", "---\n\n---\n", "---\n# a comment\n---\n"])
def test_strictyaml_reads_an_empty_frontmatter_as_text_not_a_mapping(text):
    assert isinstance(strictyaml.load(text.split("---", 2)[1]).data, str)
    assert parse(text).error is None  # PyYAML's None is an empty mapping
    assert parse(text, "strictyaml").error == ("frontmatter is not a mapping", 2)


@pytest.mark.parametrize("block, line", [
    ("a: b\n...\n...", 4),
    ("a: b\n...\n# c\n\n...", 6),
    ("a: b\n... # c\n...", 4),
    ("--- # c\na: b\n...\n...", 5),
    ("%YAML 1.2\n--- # c\na: b\n...\n...", 6),
])
def test_strictyaml_reads_a_second_document_end_marker_as_another_document(block, line):
    with pytest.raises(strictyaml.YAMLError, match="expected a single document"):
        strictyaml.load(block)
    assert parse(f"---\n{block}\n---\n").error is None  # PyYAML skips the extra marker
    doc = strict_parse(block)
    assert (doc.frontmatter, doc.error) == ({}, ("but found another document", line))


@pytest.mark.parametrize("block", ["a: b\n...", "%YAML 1.1\n--- # c\na: b\n...\n..."])
def test_strictyaml_accepts_one_document_end_marker_or_more_in_yaml_1_1(block):
    doc = strict_parse(block)
    assert doc.error is None and doc.frontmatter == strictyaml.load(block).data == {"a": "b"}


# strictyaml's YAML 1.2 reader ends a line only at LF and CR; PyYAML's also at NEL, U+2028 and
# U+2029. The scanners otherwise read these characters alike.
@pytest.mark.parametrize("block, line", [
    ("name: separator\u2028description: Use when testing.", 2),
    ("a: x\u2029b: y", 2),
    ("a: x\x85b: y", 2),
    ("a: b # c\u2028d: e", 2),
])
def test_strictyaml_does_not_end_a_line_at_nel_or_a_unicode_separator(block, line):
    with pytest.raises(strictyaml.YAMLError):
        strictyaml.load(block)
    doc = strict_parse(block)
    assert doc.frontmatter == {} and doc.error is not None and doc.error[1] == line


@pytest.mark.parametrize("block", [
    "a: x\u2028y", "a: x\x85y", "a: x\u2028  y", "a: x\u2028\u2028y", "# c\u2028a: b",
    "a:\u2028  b: c", "a: 'x\u2028y'", "a: \"x\x85y\"", "a:\n  - x\u2028  - y",
])
def test_strictyaml_reads_nel_and_unicode_separators_in_text(block):
    doc = strict_parse(block)
    assert doc.error is None and doc.frontmatter == strictyaml.load(block).data


@pytest.mark.parametrize("block", [": x", "a: b\n: c", "metadata:\n  : x", "a:\n  :", "a:\n  - : x"])
def test_strictyaml_reads_a_value_without_a_key_as_an_empty_key(block):
    assert parse(f"---\n{block}\n---\n").error[0] == "expected <block end>, but found ':'"
    doc = strict_parse(block)
    assert doc.error is None and doc.frontmatter == strictyaml.load(block).data


def test_strictyaml_needs_a_key_in_yaml_1_1():
    block = "%YAML 1.1\n--- # c\n: x"
    with pytest.raises(strictyaml.YAMLError, match="block mapping"):
        strictyaml.load(block)
    assert strict_parse(block).error == ("expected <block end>, but found ':'", 4)


def _cpu_clock_tick() -> float:
    """The step `time.process_time()` moves in here. `time.get_clock_info()` does not say: on
    Windows it reports 1e-07, the unit of GetProcessTimes, while the clock moves in steps of
    15.6 ms."""
    steps = []
    for _ in range(5):
        start = time.process_time()
        while (now := time.process_time()) == start:
            pass
        steps.append(now - start)
    return max(steps)


def test_key_lines_are_found_in_time_linear_in_the_frontmatter():
    # Each sample repeats its parses until it spans 50 steps of the CPU clock, so a step moves
    # it by 2% at most. Timed once on Windows, where the clock moves in 15.6 ms steps, the
    # ratio of 8,000 to 1,000 keys came out as 13.0, a ratio of whole steps.
    tick = _cpu_clock_tick()

    def cpu_seconds(size: int, parses: int) -> float:
        text = "---\nm:\n" + "".join(f"  k{i:06d}: {'v' * 80}\n" for i in range(size)) + "---\n"
        best = float("inf")
        for _ in range(3):
            runs, start = 0, time.process_time()
            while (seconds := time.process_time() - start) < 50 * tick or not runs:
                for _ in range(parses):
                    doc = parse(text)
                runs += 1
            best = min(best, seconds / runs)
        assert doc.key_lines[("m", f"k{size - 1:06d}")] == size + 2
        return best
    # 8,000 keys parsed once against 1,000 keys parsed eight times, in the same process: the
    # same work when each key's line is found in constant time, so a slower machine slows both.
    # It took 1.0 to 1.4 times as long; with each search counting the lines before the key,
    # 3.1 to 3.9 times.
    ratio = cpu_seconds(8000, 1) / cpu_seconds(1000, 8)
    assert ratio < 2, (ratio, tick)
