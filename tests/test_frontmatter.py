import sys

import pytest
import strictyaml

from conftest import HAS_DIGIT_LIMIT
from cpu_timing import cpu_ratio
from skillchecker.frontmatter import PARSERS, loads_json, parse, parse_bytes, position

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
    # The text parser reads the header again without the directive line, as VS Code does.
    assert (doc.frontmatter, doc.error) == (
        ({}, None) if parser == "text" else ({}, ("YAML error at line 2, column 9", 2)))


@pytest.mark.parametrize("text, value", [("9" * 5000, 10 ** 5000 - 1),
                                         ("-1" + "0" * 4999, -10 ** 4999)],
                         ids=["positive", "negative"])
def test_a_json_integer_past_the_digit_limit_keeps_its_value_and_text(
        default_int_digit_limit, text, value):
    read = loads_json(text)
    assert type(read) is not float and read == value and str(read) == text


@pytest.mark.parametrize("text, last", [('{"a": 1, "a": 2}', {"a": 2}),
                                        ('{"a": 1, "\\u0061": 2}', {"a": 2}),
                                        ('{"x": [{"b": 1, "b": 2}]}', {"x": [{"b": 2}]}),
                                        ('{"x": {"y": {"c": 1, "c": 3}}}', {"x": {"y": {"c": 3}}})],
                         ids=["top", "escaped", "in-a-list", "nested"])
def test_a_json_object_that_repeats_a_name_keeps_its_last_value_unless_names_must_be_unique(
        text, last):
    assert loads_json(text) == last
    with pytest.raises(ValueError):
        loads_json(text, unique=True)


def test_unique_json_names_read_as_without_the_check():
    text = '{"a": 1, "b": {"a": 2}, "c": [{"a": 3}, {"a": 4}]}'
    assert loads_json(text, unique=True) == loads_json(text)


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
    unacceptable = ('unacceptable character #x0000: special characters are not allowed\n'
                    '  in "<unicode string>", position 7')
    assert parse_bytes(b"---\rname: a\x00\r---\r").error == (unacceptable, 2)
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


def test_text_mode_skips_the_directive_lines_vscode_skips_where_yaml_stops():
    # As VS Code's scanner: a line whose first character after spaces and tabs is '%' is skipped
    # anywhere, as a blank line, also in a plain scalar over lines; in a quoted or block scalar
    # it is text. PyYAML reads a directive only before a '---'.
    text = "---\n%YAML 1.1\na: |\n  %x\nb: \"y\n%z\"\nc: d\n  %e\n  f\n---\n"
    doc = parse(text, "text")
    assert (doc.frontmatter, doc.error) == ({"a": "%x\n", "b": "y %z", "c": "d\nf"}, None)
    assert doc.line_of(("c",)) == 7
    assert parse(text).error is not None


@pytest.mark.parametrize("text, frontmatter", [
    # A header YAML loads is read as YAML reads it, its directives and all.
    ("---\n%TAG !e! tag:example.com,2026:\n--- # document\nname: !e!kind Python\n---\n",
     {"name": "Python"}),
    ("---\nc: d\n  %e\n  f\n---\n", {"c": "d %e f"}),
])
def test_text_mode_reads_a_header_yaml_loads_with_its_directives(text, frontmatter):
    assert (parse(text, "text").frontmatter, parse(text, "text").error) == (frontmatter, None)


@pytest.mark.parametrize("text", [
    "---\n%YAML 1.1\nname: [unclosed\n---\n", "---\n%YAML 1.1\nname: a\x07b\n---\n",
    # Nor does one that loads without them as no mapping.
    "---\n%YAML 1.1\n- Python\n---\n"])
def test_text_mode_keeps_the_error_of_a_header_that_needs_more_than_its_directives(text):
    doc, as_written = parse(text, "text"), parse(text)
    assert (doc.frontmatter, doc.error, doc.error_text) == (
        {}, as_written.error, as_written.error_text)
    assert doc.error is not None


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


def test_key_lines_are_found_in_time_linear_in_the_frontmatter():
    # 8,000 keys parsed once against 1,000 keys parsed eight times, in the same process: the
    # same work when each key's line is found in constant time. It took 1.0 to 1.4 times as
    # long; with each search counting the lines before the key, 3.1 to 3.9 times.
    def parses(size: int, count: int):
        text = "---\nm:\n" + "".join(f"  k{i:06d}: {'v' * 80}\n" for i in range(size)) + "---\n"

        def work():
            for _ in range(count):
                doc = parse(text)
            assert doc.key_lines[("m", f"k{size - 1:06d}")] == size + 2
        return work
    ratio, tick = cpu_ratio(parses(8000, 1), parses(1000, 8))
    assert ratio < 2, (ratio, tick)


# Each TOML form whose text can hide or look like a key, a table or an array item.
TOML = ('# a Codex config\n'                       # 1
        'model = "m" # comment [x]\n'              # 2
        'when = 1979-05-27 07:32:00Z\n'            # 3
        'note = """\n'                             # 4
        '[not.a.table]\n'                          # 5
        'two quotes at the end """""\n'            # 6
        "lit = '''\n"                              # 7
        "a = ['''''\n"                             # 8
        '"quoted key" = \'x\'\n'                   # 9
        'site."google.com".v = true\n'             # 10
        'arr = [\n'                                # 11
        '  1, # one ]\n'                           # 12
        '  [2, 3],\n'                              # 13
        '  { k = "}" },\n'                         # 14
        ']\n'                                      # 15
        '[t]\n'                                    # 16
        'x.y = 1\n'                                # 17
        '[[t.list]]\n'                             # 18
        'n = 1\n'                                  # 19
        '[t.list.sub]\n'                           # 20
        'm = 1\n'                                  # 21
        '[[t.list]]\n'                             # 22
        'n = 2\n'                                  # 23
        '[[t.list.inner]]\n'                       # 24
        'z = 1\n'                                  # 25
        '[ mcp_servers . "my.server" ]\n'          # 26
        'args = ["--from", "s"]\n')                # 27


def _paths(value, path=()):
    """Every key path of a parsed TOML value: each table member and array item."""
    items = (value.items() if isinstance(value, dict)
             else enumerate(value) if isinstance(value, list) else ())
    for key, item in items:
        yield (*path, key)
        yield from _paths(item, (*path, key))


def test_a_toml_file_has_the_line_of_each_key_table_and_array_item():
    doc = parse_bytes(TOML.encode(), "toml")
    assert doc.error is None
    assert doc.frontmatter["note"] == '[not.a.table]\ntwo quotes at the end ""'
    assert {path: doc.key_lines[path] for path in [
        ("model",), ("when",), ("note",), ("lit",), ("quoted key",), ("site", "google.com", "v"),
        ("arr", 0), ("arr", 1, 1), ("arr", 2, "k"), ("t", "x", "y"), ("t", "list", 0, "n"),
        ("t", "list", 0, "sub", "m"), ("t", "list", 1, "n"), ("t", "list", 1, "inner", 0, "z"),
        ("mcp_servers", "my.server", "args", 1)]} == {
        ("model",): 2, ("when",): 3, ("note",): 4, ("lit",): 7, ("quoted key",): 9,
        ("site", "google.com", "v"): 10, ("arr", 0): 12, ("arr", 1, 1): 13, ("arr", 2, "k"): 14,
        ("t", "x", "y"): 17, ("t", "list", 0, "n"): 19, ("t", "list", 0, "sub", "m"): 21,
        ("t", "list", 1, "n"): 23, ("t", "list", 1, "inner", 0, "z"): 25,
        ("mcp_servers", "my.server", "args", 1): 27}
    assert set(_paths(doc.frontmatter)) <= set(doc.key_lines)


def test_a_bom_before_a_toml_file_is_skipped():
    doc = parse_bytes(b'\xef\xbb\xbfa = 1\nb = [\n  "x"]\n', "toml")
    assert (doc.error, doc.frontmatter, doc.key_lines[("b", 0)]) == (None, {"a": 1, "b": ["x"]}, 3)


@pytest.mark.parametrize("text, line", [
    ("a = 1\nb = \n", 2),
    ("a = [1,\n", 2),  # at the end of the document
    # The reader's message quotes the names, which the error does not show.
    ("[mcp_servers.secret-name]\n[mcp_servers.secret-name]\n", 2),
    ("a = 1\nb = \"\x01\"\n", 2),
])
def test_a_file_that_is_not_toml_is_an_error_at_its_line_that_shows_no_text_of_it(text, line):
    doc = parse_bytes(text.encode(), "toml")
    assert (doc.frontmatter, doc.error) == ({}, ("not TOML", line))


@pytest.mark.parametrize("text, error", [
    # Past what one reader reads (a RecursionError, or Tomli's limit of 400 levels), and past
    # what the line walk keeps, which every reader reads: one error, whatever the Python.
    ("a = " + "[" * 3000 + "]" * 3000, ("TOML nests deeper than 100 levels", 1)),
    ("a = " + "[" * 405 + "]" * 405, ("TOML nests deeper than 100 levels", 1)),
    ("\n\na = " + "[" * 101 + "]" * 101, ("TOML nests deeper than 100 levels", 1)),
    # A dotted key or a header of 101 parts: the reader's memory grows by its parts squared.
    ("x = 1\n" + "k." * 100 + "x = 1\n", ("TOML nests deeper than 100 levels", 1)),
    ("[" + "k . " * 100 + "x]\n", ("TOML nests deeper than 100 levels", 1)),
    # A small file of deep arrays: each item's key path is a tuple of its own.
    ("x = 1\na = " + "[" * 99 + "0," * 10_000 + "]" * 99,
     ("TOML has over 1,000,000 key path parts", 2)),
    # Past both: the depth, whichever the reader stops at first.
    ("a = " + "[" * 99 + "0," * 10_000 + "]" * 99 + "\nb = " + "[" * 405 + "]" * 405,
     ("TOML nests deeper than 100 levels", 1)),
    # An integer outside 64 bits is found as the walk reads it, the key path parts at its end.
    ("x = 1\na = 99999999999999999999\nb = " + "[" * 99 + "0," * 10_000 + "]" * 99,
     ("not TOML: an integer outside 64 bits", 2)),
    ("x = 1\nb = " + "[" * 99 + "0," * 10_000 + "]" * 99 + "\na = 99999999999999999999",
     ("not TOML: an integer outside 64 bits", 3)),
    # A key of 101 parts is found before the walk.
    ("x = 1\na = 99999999999999999999\n[" + "k." * 100 + "x]\n",
     ("TOML nests deeper than 100 levels", 1)),
])
def test_a_toml_file_too_deep_or_large_to_walk_is_an_error(text, error):
    doc = parse_bytes(text.encode(), "toml")
    assert (doc.frontmatter, doc.error) == ({}, error)


@pytest.mark.parametrize("text", [
    "a = " + "[" * 99 + "0," * 9_000 + "]" * 99,
    # Dots in strings, comments and numbers are not a key's.
    "k." * 98 + "x = 1\n" + 'y = "' + "." * 200 + '"  # ' + "." * 200 + "\n"
    + "z = [" + "1.5, " * 200 + "]\n" + "w = '''\n" + "." * 200 + "\n'''\n",
    # Many keys of a few parts each, such as the projects a user trusts.
    '[mcp_servers.docs]\ncommand = "npx"\nargs = ["pkg"]\n'
    + "".join(f'[projects."/src/p{i}"]\ntrust_level = "trusted"\n' for i in range(5000)),
    # Floats whose digits before the point or the exponent would be an integer outside 64 bits.
    "a = " + "1" * 30 + ".5\nb = " + "1" * 30 + "e5\nc = -" + "1_1" * 10 + "E+5\n",
])
def test_a_toml_file_within_the_limits_is_read(text):
    assert parse_bytes(text.encode(), "toml").error is None


@pytest.mark.skipif(not HAS_DIGIT_LIMIT, reason="this Python converts an int of any length")
@pytest.mark.parametrize("text, line", [
    ("a = 1\nb = " + "1" * 5000 + "\n", 2),
    # In an array and an inline table, after digits a string holds and digits of a key (#451).
    ('a = "' + "1" * 5000 + '"\nb = [\n  1,\n  -' + "1_1" * 2500 + "]\n", 4),
    ("a = 1\n" + "1" * 5000 + " = 1\nb = {c = 1, d = +" + "1" * 5000 + "}\n", 3),
    # The reader converts the digits before it reads what follows them.
    ("a = [\n  " + "1" * 5000 + "abc", 2),
    ("b = " + "1" * 5000 + "abc\n= 1\n", 1),
    ("a = 1\nb = " + "1" * 5000 + ".x\n", 2),
    ("a = 1\nb = " + "1" * 5000 + "_\n= 1\n", 2),
    ("a = [" + "1" * 5000 + "_x", 1),
])
def test_an_integer_longer_than_python_converts_is_outside_64_bits_at_its_line(
        default_int_digit_limit, text, line):
    doc = parse_bytes(text.encode(), "toml")
    assert (doc.frontmatter, doc.error) == ({}, ("not TOML: an integer outside 64 bits", line))


@pytest.mark.skipif(not HAS_DIGIT_LIMIT, reason="this Python converts an int of any length")
@pytest.mark.parametrize("limit", [0, 4300])
@pytest.mark.parametrize("text, line", [
    # The reader builds table b before a, and stops at the long integer when it cannot convert it.
    ("[b]\nx = 1\n[a]\ny = 99999999999999999999\n[b.c]\nz = " + "1" * 5000 + "\n", 4),
    # Past the long integer, arrays nested deeper than the reader recurses.
    ("a = 1\nb = " + "1" * 5000 + "\nc = " + "[" * 3000 + "]" * 3000 + "\n", 2),
])
def test_the_first_integer_outside_64_bits_in_the_file_is_reported_whatever_python_converts(
        default_int_digit_limit, limit, text, line):
    sys.set_int_max_str_digits(limit)
    assert parse_bytes(text.encode(), "toml").error == ("not TOML: an integer outside 64 bits",
                                                        line)


def test_a_key_of_more_digits_than_python_converts_is_toml(default_int_digit_limit):
    assert parse_bytes(("1" * 5000 + " = 1\n").encode(), "toml").error is None


@pytest.mark.parametrize("text, error", [
    ("a = 9223372036854775807\nb = -9223372036854775808\n", None),
    ("a = 1\nb = [\n  9223372036854775808]\n", ("not TOML: an integer outside 64 bits", 3)),
    # Read in another base, it passes the digits Python prints (a schema check's message).
    ("x = 0x" + "f" * 3600 + "\n", ("not TOML: an integer outside 64 bits", 1)),
    # At and past the range in base 8 and 2, which TOML writes without a sign.
    ("a = 0x7fff_ffff_ffff_ffff\nb = 0o777777777777777777777\nc = 0b" + "1" * 63 + "\n", None),
    ("a = 1\nb = 0o1000000000000000000000\n", ("not TOML: an integer outside 64 bits", 2)),
    ("a = 1\nb = 0b1" + "0" * 63 + "\n", ("not TOML: an integer outside 64 bits", 2)),
])
def test_an_integer_outside_64_bits_is_not_toml_as_codex_reads_it(text, error):
    assert parse_bytes(text.encode(), "toml").error == error
