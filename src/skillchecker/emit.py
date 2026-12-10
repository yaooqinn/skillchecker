"""Output formats: plain text, JSON, SARIF 2.1.0, GitHub Actions and Azure Pipelines commands."""
import json
import re
from pathlib import Path
from urllib.parse import quote

from .model import Finding, Severity, Summary

TOOL = "skillchecker"


# A CI runner reads '##[name ...]' (GitHub) and '##vso[name ...]' (Azure) anywhere in a line
# as a command, and a line that starts with '::' (GitHub).
_RUNNER_COMMAND = re.compile(r"##(?=\[|vso\[)")


def plain(text: str) -> str:
    """Untrusted text (file names, frontmatter) on one line that no CI runner reads as a
    command: unprintable characters, such as a newline, an escape sequence or a lone surrogate
    from a file name, become Python escapes, and so does the second '#' of a command marker."""
    text = "".join(c if c.isprintable() else c.encode("unicode_escape").decode("ascii")
                   for c in text)
    return _RUNNER_COMMAND.sub(lambda _: "#\\x23", text)


def _line(text: str) -> str:
    # Only a file name can start a line; './' keeps it a path and stops a '::' command.
    return "./" + text if text.lstrip().startswith("::") else text


def _count(n: int, noun: str) -> str:
    return f"{n} {noun}" if n == 1 else f"{n} {noun}s"


def _summary_line(findings: list[Finding], summary: Summary) -> str:
    """The line that ends the formats people read. It starts with the tool's name, so no CI
    runner reads it as a command; kind names come from the checkout's config, so it is
    plain."""
    kinds = ", ".join(f"{n} {kind}" for kind, n in summary.files.items() if n)
    files = _count(sum(summary.files.values()), "file") + " checked"
    if kinds:
        files += f" ({kinds})"
    return plain(f"{TOOL}: {files}; hosts: {', '.join(summary.hosts)}; "
                 f"rule packs: {', '.join(summary.packs) or 'none'}; "
                 f"{_count(len(findings), 'finding')}, {summary.accepted} accepted by the "
                 "baseline") + "\n"


def _counts(findings: list[Finding], summary: Summary) -> dict:
    """The summary line's counts, for json and sarif."""
    return {"files": summary.files, "hosts": list(summary.hosts), "packs": list(summary.packs),
            "findings": len(findings), "accepted": summary.accepted}


def to_text(findings: list[Finding], summary: Summary) -> str:
    out = []
    for f in findings:
        where = f"{f.path}:{f.line}" if f.line is not None else f.path
        out.append(_line(plain(f"{where}: {f.severity.value} {f.id} [{f.host}] {f.message}")))
    return "".join(line + "\n" for line in out) + _summary_line(findings, summary)


def to_json(findings: list[Finding], summary: Summary) -> str:
    return json.dumps({"tool": TOOL, "findings": [f.to_dict() for f in findings],
                       "summary": _counts(findings, summary)}, indent=1) + "\n"


_SARIF_LEVEL = {Severity.ERROR: "error", Severity.WARNING: "warning", Severity.INFO: "note"}


def to_sarif(findings: list[Finding], summary: Summary) -> str:
    rule_ids = sorted({f.id for f in findings})
    first = {rid: next(f for f in findings if f.id == rid) for rid in rule_ids}
    rules = [{"id": rid, "shortDescription": {"text": first[rid].message.split(": ")[0]},
              "defaultConfiguration": {"level": _SARIF_LEVEL[first[rid].severity]},
              "properties": {"host": first[rid].host, "source": first[rid].source}}
             for rid in rule_ids]
    results = []
    for f in findings:
        if Path(f.path).is_absolute():  # a baseline on another drive than the root, on Windows
            artifact = {"uri": Path(f.path).as_uri()}
        else:
            # A relative URI reference: '#', '?', '%' and spaces in a file name must be escaped.
            # surrogateescape: a byte of a non-UTF-8 file name is escaped as itself.
            artifact = {"uri": quote(f.path, errors="surrogateescape"), "uriBaseId": "%SRCROOT%"}
        physical: dict = {"artifactLocation": artifact}
        if f.line is not None:
            physical["region"] = {"startLine": f.line}
        results.append({"ruleId": f.id, "ruleIndex": rule_ids.index(f.id),
                        "level": _SARIF_LEVEL[f.severity],
                        "message": {"text": f"[{f.host}] {f.message}"},
                        "locations": [{"physicalLocation": physical}],
                        "partialFingerprints": {f"{TOOL}/v2": f.fingerprint},
                        "properties": {"host": f.host}})
    sarif = {"$schema": "https://json.schemastore.org/sarif-2.1.0.json", "version": "2.1.0",
             "runs": [{"tool": {"driver": {"name": TOOL, "rules": rules}}, "results": results,
                       "properties": _counts(findings, summary)}]}
    return json.dumps(sarif, indent=1) + "\n"


def _escape(text: str, prop: bool) -> str:
    # GitHub workflow-command escaping (actions/toolkit packages/core/src/command.ts
    # escapeData / escapeProperty).
    text = text.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
    return text.replace(":", "%3A").replace(",", "%2C") if prop else text


_GH_COMMAND = {Severity.ERROR: "error", Severity.WARNING: "warning", Severity.INFO: "notice"}


def github_error(message: str) -> str:
    return f"::error title={TOOL}::{_escape(message, False)}"


def to_github(findings: list[Finding], summary: Summary) -> str:
    out = []
    for f in findings:
        props = [f"file={_escape(f.path, True)}"]
        if f.line is not None:
            props.append(f"line={f.line}")
        props.append(f"title={_escape(f.id, True)}")
        out.append(f"::{_GH_COMMAND[f.severity]} {','.join(props)}::"
                   f"{_escape(f'[{f.host}] {f.message}', False)}")
    # A log line, not a notice: an annotation on every run would bury the findings' own.
    return "".join(line + "\n" for line in out) + _summary_line(findings, summary)


def _azure_escape(text: str, prop: bool) -> str:
    # Azure Pipelines logging-command escaping (azure-pipelines-task-lib taskcommand.ts
    # escapedata / escape).
    text = text.replace("%", "%AZP25").replace("\r", "%0D").replace("\n", "%0A")
    return text.replace("]", "%5D").replace(";", "%3B") if prop else text


def azure_error(message: str) -> str:
    return f"##vso[task.logissue type=error]{_azure_escape(message, False)}"


def to_azure(findings: list[Finding], summary: Summary) -> str:
    out = []
    for f in findings:
        if f.severity is Severity.INFO:
            # task.logissue takes only error or warning; info stays a plain log line.
            where = f"{f.path}:{f.line}" if f.line is not None else f.path
            out.append(_line(plain(f"{where}: info [{f.host}] {f.id}: {f.message}")))
            continue
        # The agent shows an issue with a sourcepath as 'path(line,column): type code: message',
        # with a part not given as empty text, as in 'path(,)'. So both are given, and a
        # finding without a line points at the file's start. The id is shown from code, so the
        # message does not repeat it.
        props = [f"type={f.severity.value}", f"sourcepath={_azure_escape(f.path, True)}",
                 f"linenumber={f.line or 1}", "columnnumber=1", f"code={_azure_escape(f.id, True)}"]
        out.append(f"##vso[task.logissue {';'.join(props)}]"
                   f"{_azure_escape(f'[{f.host}] {f.message}', False)}")
    return "".join(line + "\n" for line in out) + _summary_line(findings, summary)


EMITTERS = {"text": to_text, "json": to_json, "sarif": to_sarif, "github": to_github,
            "azure": to_azure}
