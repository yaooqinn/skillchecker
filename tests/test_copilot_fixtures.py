"""The Copilot CLI captures hold no text the CLI wrote, only its digests (see
tests/copilot_golden.py)."""
import json
import re
from pathlib import Path

import pytest

import copilot_golden
from helpers import needs_symlinks
from skillchecker.llm import copilot_cli
from skillchecker.llm.copilot_cli import CopilotCliError
from copilot_cases import CASES, CLI_TEXT, Link

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "copilot-index"
PLACEHOLDER = r'<cli-text id="([^"]+)"/>'
# Probe text is XML-escaped in the section, so it holds no '<': a description is either plain
# probe text or one placeholder.
ENTRY = re.compile(r'<skill>\n  <name>([^<\n]+)</name>\n  <description>([^<]*|' + PLACEHOLDER
                   + r')</description>\n  <location>(project|user|builtin)</location>\n</skill>\n')
# The names line: the placeholder, then names, which hold no space, joined by ", ".
NAME = r"[A-Za-z0-9][A-Za-z0-9._:-]*"
NAMES_LINE = re.compile(PLACEHOLDER + f"{NAME}(?:, {NAME})*\n")
HEAD, TAIL = "<skill>\n<available_skills>\n", "</available_skills>\n</skill>"
# The `skill` tool as a fixture holds it: the shape of the tool, and the pinned digests.
TOOL = {"name": "skill", "description": CLI_TEXT["skill/description"],
        "parameters": {"type": "object", "properties": {"skill": {
            "type": "string",
            "description": CLI_TEXT["skill/parameters/properties/skill/description"]}},
            "required": ["skill"]}}


def is_digest(value) -> bool:
    return (isinstance(value, dict) and set(value) == {"sha256", "utf16_len"}
            and isinstance(value["sha256"], str) and re.fullmatch(r"[0-9a-f]{64}", value["sha256"])
            is not None and type(value["utf16_len"]) is int and value["utf16_len"] >= 0)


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
    case, doc = CASES[name], json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))
    assert set(doc) == {"cli", "cwd", "env", "renderer", "refusals", "request", "section",
                        "section_digest", "cli_text", "skill_tool", "load_errors",
                        "load_warnings"}
    if not case.section:
        assert doc["section"] is None and doc["section_digest"] is None and doc["cli_text"] == {}
        assert doc["skill_tool"] is None
    else:
        assert doc["skill_tool"] == TOOL, "the skill tool holds text that is not a pinned digest"
        ids = placeholders(doc["section"])
        assert is_digest(doc["section_digest"])
        assert doc["cli_text"] == {i: CLI_TEXT[i] for i in sorted(set(ids))}
    paths = {p[len(case.cwd) + 1:] for p in case.files
             if p.startswith(case.cwd + "/") and p.endswith("/SKILL.md")}
    for key in ("load_errors", "load_warnings"):
        for item in doc[key]:
            assert set(item) == {"path", "message"} and is_digest(item["message"]), item
            assert item["path"] in paths, f"{item['path']!r} is not a SKILL.md of the case"


@pytest.mark.parametrize("name", [
    # check_kept reads a case's tree with its links, as the CLI does.
    pytest.param(name, marks=needs_symlinks if any(isinstance(c, Link) for c in case.files.values())
                 else ()) for name, case in sorted(CASES.items())])
def test_fixture_keeps_only_probe_text_and_names(name):
    doc = json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))
    copilot_golden.check_kept(name, CASES[name], doc)


def entry(name: str, description: str, location: str) -> str:
    return (f"<skill>\n  <name>{name}</name>\n  <description>{description}</description>\n"
            f"  <location>{location}</location>\n</skill>\n")


def test_capture_keeps_probe_text_and_replaces_cli_text():
    section = (HEAD + entry("mine", "Probe &amp; text.", "project")
               + entry("pr-stack", "Text the CLI wrote.", "builtin")
               + "Prefix the CLI wrote: mine, pr-stack\n" + TAIL)
    template, texts = copilot_cli.redact_section(section)
    assert template == (HEAD + entry("mine", "Probe &amp; text.", "project")
                        + entry("pr-stack", '<cli-text id="builtin/pr-stack/description"/>',
                                "builtin")
                        + '<cli-text id="names-line/prefix"/>mine, pr-stack\n' + TAIL)
    assert texts == {"builtin/pr-stack/description": "Text the CLI wrote.",
                     "names-line/prefix": "Prefix the CLI wrote: "}
    assert placeholders(template) == ["builtin/pr-stack/description", "names-line/prefix"]


def test_capture_stops_on_section_text_it_cannot_place():
    section = HEAD + entry("mine", "d", "project") + "A second line.\nAnd a third.\n" + TAIL
    with pytest.raises(CopilotCliError):
        copilot_cli.redact_section(section)


def test_capture_stops_on_cli_text_that_is_not_pinned_and_does_not_print_it():
    with pytest.raises(CopilotCliError) as stop:
        copilot_cli.check_pinned({"names-line/prefix": "Some new wording: "})
    assert "names-line/prefix" in str(stop.value) and "new wording" not in str(stop.value)


def test_capture_stops_on_prose_after_the_names():
    section = (HEAD + entry("mine", "d", "project")
               + "Prefix the CLI wrote: mine, pr-stack. And a note.\n" + TAIL)
    with pytest.raises(CopilotCliError):
        copilot_cli.redact_section(section)


def test_capture_stops_on_a_tool_of_another_shape():
    tool = {"name": "skill", "description": "d", "parameters": {
        "type": "object", "properties": {"skill": {"type": "string", "description": "p",
                                                   "title": "A field the CLI added."}},
        "required": ["skill"]}}
    with pytest.raises(CopilotCliError):
        copilot_cli.redact_tool(tool)
    del tool["parameters"]["properties"]["skill"]["title"]
    redacted, texts = copilot_cli.redact_tool(tool)
    assert redacted["parameters"]["properties"]["skill"]["description"] == \
        copilot_golden.digest("p")
    assert texts == {"skill/description": "d", "skill/parameters/properties/skill/description": "p"}


def test_load_messages_keep_the_case_path_and_a_digest():
    paths = {".github/skills/a/SKILL.md"}
    errors = copilot_golden.load_messages(
        "case", [".github/skills/a/SKILL.md: Some reason."], copilot_golden.LOAD_ERROR, paths)
    assert errors == [{"path": ".github/skills/a/SKILL.md",
                       "message": copilot_golden.digest("Some reason.")}]
    with pytest.raises(SystemExit) as stop:
        copilot_golden.load_messages("case", ["Words first .github/skills/a/SKILL.md: Why."],
                                     copilot_golden.LOAD_ERROR, paths)
    assert "Words first" not in str(stop.value)


def test_digest_counts_utf16_code_units():
    assert copilot_golden.digest("a\u00e9\U0001F600")["utf16_len"] == 4
