"""Open, update or close the issue that tracks the failed scheduled runs of a workflow.

GitHub tells only the user who last changed a workflow's schedule that a scheduled run failed,
and macOS runs only in the scheduled and manual runs of CI, so such a failure can go unseen. The
last job of each scheduled workflow runs this script with the workflow's token, once every other
job of the run is done. It reads their conclusions:

- one did not succeed (a failure, a cancellation or a time-out): it comments on the open issue
  titled "Scheduled <workflow> failed on <branch>", labelled `scheduled-ci`, or opens that
  issue, with the run, the commit and those jobs;
- each succeeded or was skipped: it closes that issue, if one is open, with a comment naming
  the run, unless a later run reported the failure there. Runs are ordered by their run
  number, which GitHub documents as growing by one with each new run of a workflow and kept by
  a re-run; a run's id is unique but not documented as ordered. So a passed re-run of the run
  that failed last closes the issue, and one of an older run leaves it open.

A scheduled run is on main; a manual run that asks for it reports on its own branch's issue.
Two runs of one branch that report at the same moment can open two issues: the job has no
concurrency group, which would cancel a waiting report.

It reads the run from the variables GitHub Actions sets (GITHUB_REPOSITORY, GITHUB_RUN_ID,
GITHUB_RUN_NUMBER, GITHUB_SHA, GITHUB_REF_NAME, GITHUB_SERVER_URL, GITHUB_WORKFLOW and
GITHUB_JOB, its own job), and calls `gh`, which reads the token from GH_TOKEN.

Usage: python scripts/scheduled_issue.py
"""
import json
import os
import re
import subprocess
from collections.abc import Callable, Mapping

LABEL = "scheduled-ci"
PASSED = frozenset({"success", "skipped"})
# Ends each failure report this script writes, with the run's number. Hidden on the page, so a
# comment that quotes a report does not carry it.
MARK = "<!-- scheduled-issue: run number {} failed -->"
REPORTED = re.compile(r"^<!-- scheduled-issue: run number (\d+) failed -->\r?$", re.M)
# The mark with the run's id that this script wrote before it ordered runs by number. A re-run
# of a run from then reads only that mark, so each report keeps it: such a re-run then still
# sees the report and compares run ids, as it did before.
ID_MARK = "<!-- scheduled-issue: run {} failed -->"

Gh = Callable[..., str]


def run_gh(*args: str, stdin: str | None = None) -> str:
    return subprocess.run(["gh", *args], input=stdin, stdout=subprocess.PIPE, text=True,
                          check=True).stdout


def failed_jobs(env: Mapping[str, str], gh: Gh) -> list[tuple[str, str]]:
    """The name and conclusion of each job of the run, but this one, that did not pass.
    `filter=latest` reads the last attempt of each job, so a re-run that passes counts."""
    lines = gh("api", "--paginate",
               f"repos/{env['GITHUB_REPOSITORY']}/actions/runs/{env['GITHUB_RUN_ID']}"
               "/jobs?filter=latest&per_page=100",
               "--jq", ".jobs[] | {name, status, conclusion}").splitlines()
    jobs = [json.loads(line) for line in lines if line.strip()]
    return [(job["name"], job["conclusion"] or job["status"]) for job in jobs
            if job["name"] != env["GITHUB_JOB"] and job["conclusion"] not in PASSED]


def open_issues(title: str, gh: Gh) -> list[int]:
    found = json.loads(gh("issue", "list", "--state", "open", "--label", LABEL,
                          "--json", "number,title", "--limit", "100"))
    return sorted(issue["number"] for issue in found if issue["title"] == title)


def last_reported_run(number: int, gh: Gh) -> int:
    """The number of the last run whose failure the issue reports, in its text or a comment."""
    issue = json.loads(gh("issue", "view", str(number), "--json", "body,comments"))
    texts = [issue["body"], *(comment["body"] for comment in issue["comments"])]
    return max((int(run) for text in texts for run in REPORTED.findall(text)), default=0)


def main(env: Mapping[str, str] = os.environ, gh: Gh = run_gh) -> None:
    run_id = int(env["GITHUB_RUN_ID"])
    run_number = int(env["GITHUB_RUN_NUMBER"])
    title = f"Scheduled {env['GITHUB_WORKFLOW']} failed on {env['GITHUB_REF_NAME']}"
    run_url = f"{env['GITHUB_SERVER_URL']}/{env['GITHUB_REPOSITORY']}/actions/runs/{run_id}"
    where = f"`{env['GITHUB_REF_NAME']}` at {env['GITHUB_SHA']}"
    failed = failed_jobs(env, gh)
    issues = open_issues(title, gh)
    if failed:
        body = "\n".join([f"The run {run_url} failed on {where}.", "", "Jobs that did not succeed:",
                          *(f"- `{name}`: {conclusion}" for name, conclusion in failed),
                          "", ID_MARK.format(run_id), MARK.format(run_number)]) + "\n"
        if issues:
            gh("issue", "comment", str(issues[0]), "--body-file", "-", stdin=body)
            print(f"commented on #{issues[0]}: {len(failed)} job(s) did not succeed")
        else:
            gh("label", "create", LABEL, "--force", "--color", "d73a4a",
               "--description", "A scheduled workflow run failed")
            url = gh("issue", "create", "--title", title, "--label", LABEL, "--body-file", "-",
                     stdin=body).strip()
            print(f"opened {url}: {len(failed)} job(s) did not succeed")
        return
    for number in issues:
        if (later := last_reported_run(number, gh)) > run_number:
            print(f"left #{number} open: the later run number {later} failed")
            continue
        gh("issue", "close", str(number), "--comment", f"The run {run_url} passed on {where}.")
        print(f"closed #{number}")
    if not issues:
        print("every job passed; no issue is open")


if __name__ == "__main__":
    main()
