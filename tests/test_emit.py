import json

from skillchecker.emit import to_azure, to_github, to_json, to_sarif, to_text
from skillchecker.model import Finding, Rule, Severity


def _finding(severity: Severity, line, message="bad key", path="a b/SKILL.md") -> Finding:
    rule = Rule("spec.unknown-key", "spec", severity, "https://example.test/spec", message, None)
    return Finding.make(rule, path, line, ["x"] * 10)


def test_json_has_every_finding_field():
    data = json.loads(to_json([_finding(Severity.ERROR, 4)]))
    assert data["findings"][0] | {"fingerprint": None} == {
        "id": "spec.unknown-key", "path": "a b/SKILL.md", "line": 4, "host": "spec",
        "severity": "error", "source": "https://example.test/spec", "message": "bad key",
        "fingerprint": None}


def test_sarif_2_1_0_with_region_only_when_a_line_exists():
    sarif = json.loads(to_sarif([_finding(Severity.INFO, 4), _finding(Severity.WARNING, None)]))
    assert sarif["version"] == "2.1.0"
    run = sarif["runs"][0]
    assert run["tool"]["driver"]["rules"][0]["id"] == "spec.unknown-key"
    first, second = run["results"]
    assert first["level"] == "note"
    assert first["locations"][0]["physicalLocation"]["region"] == {"startLine": 4}
    assert first["locations"][0]["physicalLocation"]["artifactLocation"]["uri"] == "a%20b/SKILL.md"
    assert "region" not in second["locations"][0]["physicalLocation"]


def test_github_workflow_commands_escape_properties_and_data():
    out = to_github([_finding(Severity.ERROR, 4, "50% bad\nkey", path="a,b:c/SKILL.md"),
                     _finding(Severity.INFO, None)])
    assert out.splitlines() == [
        "::error file=a%2Cb%3Ac/SKILL.md,line=4,title=spec.unknown-key::[spec] 50%25 bad%0Akey",
        "::notice file=a b/SKILL.md,title=spec.unknown-key::[spec] bad key"]


def test_azure_logissue_escapes_and_keeps_info_out_of_issues():
    out = to_azure([_finding(Severity.WARNING, 4, path="x;y]/SKILL.md"), _finding(Severity.INFO, 2),
                    _finding(Severity.INFO, None)])
    assert out.splitlines() == [
        "##vso[task.logissue type=warning;sourcepath=x%3By%5D/SKILL.md;linenumber=4;columnnumber=1;"
        "code=spec.unknown-key][spec] bad key",
        "a b/SKILL.md:2: info [spec] spec.unknown-key: bad key",
        "a b/SKILL.md: info [spec] spec.unknown-key: bad key"]


def test_azure_logissue_gives_every_part_of_the_position_the_run_shows():
    # The agent shows an issue that has a sourcepath as 'path(line,column): type code: message',
    # and a property not given as empty text: 'path(,)'. Azure has no issue for a whole file,
    # so a finding without a line points at its start; the id is shown once, from code.
    out = to_azure([_finding(Severity.WARNING, None), _finding(Severity.ERROR, 4)])
    assert out.splitlines() == [
        "##vso[task.logissue type=warning;sourcepath=a b/SKILL.md;linenumber=1;columnnumber=1;"
        "code=spec.unknown-key][spec] bad key",
        "##vso[task.logissue type=error;sourcepath=a b/SKILL.md;linenumber=4;columnnumber=1;"
        "code=spec.unknown-key][spec] bad key"]


def test_text_is_one_line_per_finding_with_the_line_when_known():
    out = to_text([_finding(Severity.ERROR, 4), _finding(Severity.WARNING, None)])
    assert out.splitlines() == [
        "a b/SKILL.md:4: error spec.unknown-key [spec] bad key",
        "a b/SKILL.md: warning spec.unknown-key [spec] bad key"]


def test_sarif_uri_escapes_characters_that_are_not_part_of_a_path():
    sarif = json.loads(to_sarif([_finding(Severity.ERROR, 1, path="a#b/c d%/SKILL.md")]))
    location = sarif["runs"][0]["results"][0]["locations"][0]["physicalLocation"]
    assert location["artifactLocation"]["uri"] == "a%23b/c%20d%25/SKILL.md"


def test_text_and_azure_info_lines_cannot_carry_a_runner_command():
    # File names and frontmatter text are untrusted: a CI runner reads a line that starts with
    # '::', or holds '##[' (GitHub) or '##vso[' (Azure) anywhere, as a command.
    evil = "a\n::error::x\r\x1b[31m ##[warning]y ##vso[task.setvariable variable=v]z"
    text = to_text([_finding(Severity.ERROR, 4, evil, path="::warning::p/SKILL.md"),
                    _finding(Severity.WARNING, 1, evil, path=" ::notice::q/SKILL.md")])
    info = to_azure([_finding(Severity.INFO, 2, evil, path="r##vso[task.complete]/SKILL.md")])
    assert len(text.splitlines()) == 2 and len(info.splitlines()) == 1
    for line in (text + info).splitlines():
        assert not line.lstrip().startswith("::")
        assert "##[" not in line and "##vso[" not in line and "\x1b" not in line
