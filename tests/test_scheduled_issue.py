"""scripts/scheduled_issue.py and the job that runs it last in each scheduled workflow."""
import importlib.util
import json
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "scheduled_issue.py"
WORKFLOWS = sorted((ROOT / ".github" / "workflows").glob("*.yml"))
RUN = "python3 scripts/scheduled_issue.py"


@pytest.fixture(scope="module")
def scheduled_issue():
    spec = importlib.util.spec_from_file_location("scheduled_issue", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


ENV = {"GITHUB_REPOSITORY": "o/r", "GITHUB_RUN_ID": "7", "GITHUB_SHA": "abc123",
       "GITHUB_REF_NAME": "main", "GITHUB_SERVER_URL": "https://github.com",
       "GITHUB_WORKFLOW": "CI", "GITHUB_JOB": "scheduled-issue"}
RUN_URL = "https://github.com/o/r/actions/runs/7"
OWN_JOB = {"name": "scheduled-issue", "status": "in_progress", "conclusion": None}
PASSED = [{"name": "test (3.13)", "status": "completed", "conclusion": "success"},
          {"name": "bench-judge", "status": "completed", "conclusion": "skipped"}, OWN_JOB]
FAILED = PASSED + [{"name": "test (3.10, macos-latest)", "status": "completed", "conclusion": "failure"},
                   {"name": "action (macos-latest)", "status": "completed", "conclusion": "cancelled"}]


class FakeGh:
    """`gh` for one run: the run's jobs and the open issues it lists; the writes it records."""

    def __init__(self, jobs, issues):
        self.jobs, self.issues, self.writes = jobs, issues, []

    def __call__(self, *args, stdin=None):
        if args[:2] == ("api", "--paginate"):
            assert args[2] == "repos/o/r/actions/runs/7/jobs?filter=latest&per_page=100"
            return "".join(json.dumps(job) + "\n" for job in self.jobs)
        if args[:2] == ("issue", "list"):
            assert args[2:6] == ("--state", "open", "--label", "scheduled-ci")
            return json.dumps(self.issues)
        self.writes.append((args, stdin))
        return "https://github.com/o/r/issues/9\n" if args[:2] == ("issue", "create") else ""


FAILED_BODY = (f"The run {RUN_URL} failed on `main` at abc123.\n\nJobs that did not succeed:\n"
               "- `test (3.10, macos-latest)`: failure\n- `action (macos-latest)`: cancelled\n")


def test_a_failed_run_opens_the_issue_with_the_jobs_that_did_not_succeed(scheduled_issue):
    gh = FakeGh(FAILED, [{"number": 3, "title": "Scheduled Rule sources failed on main"}])
    scheduled_issue.main(ENV, gh)
    assert [args[:3] for args, _ in gh.writes] == [("label", "create", "scheduled-ci"),
                                                    ("issue", "create", "--title")]
    args, body = gh.writes[1]
    assert args[3:6] == ("Scheduled CI failed on main", "--label", "scheduled-ci")
    assert body == FAILED_BODY


def test_a_failed_run_comments_on_the_open_issue(scheduled_issue):
    gh = FakeGh(FAILED, [{"number": 5, "title": "Scheduled CI failed on main"}])
    scheduled_issue.main(ENV, gh)
    assert gh.writes == [(("issue", "comment", "5", "--body-file", "-"), FAILED_BODY)]


def test_a_passed_run_closes_the_open_issue(scheduled_issue):
    gh = FakeGh(PASSED, [{"number": 5, "title": "Scheduled CI failed on main"},
                         {"number": 6, "title": "Scheduled CI failed on main (old)"}])
    scheduled_issue.main(ENV, gh)
    assert gh.writes == [(("issue", "close", "5", "--comment",
                           f"The run {RUN_URL} passed on `main` at abc123."), None)]


def test_a_passed_run_with_no_open_issue_writes_nothing(scheduled_issue):
    gh = FakeGh(PASSED, [])
    scheduled_issue.main(ENV, gh)
    assert gh.writes == []


def scheduled_workflows():
    for path in WORKFLOWS:
        workflow = yaml.safe_load(path.read_text("utf-8"))
        if "schedule" in workflow.get("on", workflow.get(True)):
            yield path.name, workflow


def test_ci_and_rule_sources_are_the_scheduled_workflows():
    assert sorted(name for name, _ in scheduled_workflows()) == ["ci.yml", "sources.yml"]


@pytest.mark.parametrize("name,workflow", list(scheduled_workflows()))
def test_a_scheduled_workflow_reports_to_the_issue_after_every_other_job(name, workflow):
    reporters = [job_id for job_id, job in workflow["jobs"].items()
                 if any(step.get("run") == RUN for step in job["steps"])]
    assert reporters == ["scheduled-issue"]
    job = workflow["jobs"]["scheduled-issue"]
    # It waits for every other job, and runs whatever they concluded, in a scheduled run and in
    # a manual run that asks for it.
    assert sorted(job["needs"]) == sorted(set(workflow["jobs"]) - {"scheduled-issue"})
    assert job["if"] == "always() && (github.event_name == 'schedule' || inputs.tracking-issue)"
    on = workflow.get("on", workflow.get(True))
    assert on["workflow_dispatch"]["inputs"]["tracking-issue"]["default"] is False
    # Only this job may write issues.
    assert job["permissions"] == {"actions": "read", "contents": "read", "issues": "write"}
    others = [workflow.get("permissions", {})] + [
        other.get("permissions", {}) for job_id, other in workflow["jobs"].items()
        if job_id != "scheduled-issue"]
    assert all("issues" not in permissions for permissions in others)
