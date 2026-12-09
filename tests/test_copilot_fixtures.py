"""The Copilot CLI captures hold no text the CLI wrote.

The CLI is under its own license, so tests/fixtures/copilot-index/ keeps only what the probe
trees wrote (names, descriptions, paths) and the structure around it. Every string the CLI wrote
is a digest: the `skill` tool's descriptions, each built-in entry's description and the prefix of
the names line (as a `<cli-text>` placeholder in the section), and the load messages. The digests
the CLI pins are `CLI_TEXT` in tests/copilot_cases.py.
"""
import json
import re
from pathlib import Path

import pytest

import copilot_golden
from copilot_cases import CASES, CLI_TEXT

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "copilot-index"
PLACEHOLDER = r'<cli-text id="([^"]+)"/>'
# Probe text is XML-escaped in the section, so it holds no '<': a description is either plain
# probe text or one placeholder.
ENTRY = re.compile(r'<skill>\n  <name>([^<\n]+)</name>\n  <description>([^<]*|' + PLACEHOLDER
                   + r')</description>\n  <location>(project|user|builtin)</location>\n</skill>\n')
NAMES_LINE = re.compile(PLACEHOLDER + r'([^<\n]+)\n')
HEAD, TAIL = "<skill>\n<available_skills>\n", "</available_skills>\n</skill>"


def is_digest(value) -> bool:
    return (isinstance(value, dict) and set(value) == {"sha256", "utf16_len"}
            and isinstance(value["sha256"], str) and re.fullmatch(r"[0-9a-f]{64}", value["sha256"])
            is not None and type(value["utf16_len"]) is int and value["utf16_len"] >= 0)


def descriptions(value):
    """Every value under a `description` key, at any depth of a JSON value."""
    if isinstance(value, dict):
        for key, item in value.items():
            yield from ([item] if key == "description" else descriptions(item))
    elif isinstance(value, list):
        for item in value:
            yield from descriptions(item)


def placeholders(section: str) -> list[str]:
    """The ids of the section's placeholders; fails unless the section is the wrapper, entries
    and at most one names line, so no other text can hide in it."""
    assert section.startswith(HEAD) and section.endswith(TAIL), "unexpected section wrapper"
    body, pos, ids = section[len(HEAD):-len(TAIL)], 0, []
    while m := ENTRY.match(body, pos):
        name, description, cli_id, location = m.groups()
        if location == "builtin":
            assert cli_id == f"builtin/{name}/description", f"built-in {name} holds plain text"
        else:
            assert cli_id is None, f"{location} entry {name} holds a placeholder"
        ids += [cli_id] if cli_id else []
        pos = m.end()
    if m := NAMES_LINE.match(body, pos):
        assert m.group(1) == "names-line/prefix", m.group(1)
        ids.append(m.group(1))
        pos = m.end()
    assert pos == len(body), f"unparsed section text at offset {pos}"
    return ids


def test_one_fixture_per_case():
    assert sorted(p.stem for p in FIXTURES.glob("*.json")) == sorted(CASES)


def test_pinned_cli_text_is_digests_only():
    assert CLI_TEXT and all(is_digest(v) for v in CLI_TEXT.values())


@pytest.mark.parametrize("name", sorted(CASES))
def test_fixture_holds_cli_text_only_as_digests(name):
    doc = json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))
    tool = doc["skill_tool"]
    if tool is None:
        assert doc["section"] is None and doc["section_digest"] is None and doc["cli_text"] == {}
    else:
        assert set(tool) == {"name", "description", "parameters"} and tool["name"] == "skill"
        assert all(is_digest(d) for d in descriptions(tool)), "a tool description is plain text"
        assert tool["description"] == CLI_TEXT["skill/description"]
        param = tool["parameters"]["properties"]["skill"]
        assert param["description"] == CLI_TEXT["skill/parameters/properties/skill/description"]
        ids = placeholders(doc["section"])
        assert is_digest(doc["section_digest"])
        assert doc["cli_text"] == {i: CLI_TEXT[i] for i in sorted(set(ids))}
    for key in ("load_errors", "load_warnings"):
        for item in doc[key]:
            assert set(item) == {"path", "message"} and is_digest(item["message"]), item
            assert item["path"].endswith("SKILL.md") and "\n" not in item["path"], item


def entry(name: str, description: str, location: str) -> str:
    return (f"<skill>\n  <name>{name}</name>\n  <description>{description}</description>\n"
            f"  <location>{location}</location>\n</skill>\n")


def test_capture_keeps_probe_text_and_replaces_cli_text():
    section = (HEAD + entry("mine", "Probe &amp; text.", "project")
               + entry("pr-stack", "Text the CLI wrote.", "builtin")
               + "Prefix the CLI wrote: mine, pr-stack\n" + TAIL)
    template, texts = copilot_golden.redact_section("case", section)
    assert template == (HEAD + entry("mine", "Probe &amp; text.", "project")
                        + entry("pr-stack", '<cli-text id="builtin/pr-stack/description"/>',
                                "builtin")
                        + '<cli-text id="names-line/prefix"/>mine, pr-stack\n' + TAIL)
    assert texts == {"builtin/pr-stack/description": "Text the CLI wrote.",
                     "names-line/prefix": "Prefix the CLI wrote: "}
    assert placeholders(template) == ["builtin/pr-stack/description", "names-line/prefix"]


def test_capture_stops_on_section_text_it_cannot_place():
    section = HEAD + entry("mine", "d", "project") + "A second line.\nAnd a third.\n" + TAIL
    with pytest.raises(SystemExit):
        copilot_golden.redact_section("case", section)


def test_capture_stops_on_cli_text_that_is_not_pinned_and_does_not_print_it():
    with pytest.raises(SystemExit) as stop:
        copilot_golden.check_pinned("case", {"names-line/prefix": "Some new wording: "})
    assert "names-line/prefix" in str(stop.value) and "new wording" not in str(stop.value)
