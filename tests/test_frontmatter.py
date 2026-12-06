from skillchecker.frontmatter import parse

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
    assert doc.key_lines[("list", "1")] == 8
    assert doc.frontmatter["metadata"]["hermes"]["tags"] == ["a", "b"]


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
