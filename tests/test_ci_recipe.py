"""The `eval trigger` CI recipe of docs/llm-layer.md, checked on the example workflow users copy
(docs/examples/eval-trigger.yml), and on the self-test job in ci.yml that runs its commands."""
import copy
import re
import shlex
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
EXAMPLE = ROOT / "docs" / "examples" / "eval-trigger.yml"
CI = ROOT / ".github" / "workflows" / "ci.yml"
SELF_TEST = "eval-trigger-recipe"
# The one line the self-test adds to the example's command: the built-in openai endpoint,
# pointed at the local stand-in router.
LOCAL_ENDPOINT = '  --endpoint "openai=openai-responses,$ROUTER_URL,key=OPENAI_API_KEY" \\\n'
PINNED = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_./-]+@[0-9a-f]{40}")


def load(path: Path) -> dict:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def triggers(workflow: dict) -> set[str]:
    # YAML 1.1, which PyYAML reads, takes the key `on` as the boolean true.
    on = workflow.get("on", workflow.get(True))
    return {on} if isinstance(on, str) else set(on or ())


def words(run: str) -> list[str]:
    """The shell words of a `run` script, line continuations joined. Variables stay unexpanded."""
    return shlex.split(run.replace("\\\n", " "), comments=True)


def commands(run: str) -> list[list[str]]:
    """The shell words of each command line of a `run` script."""
    return [shlex.split(line, comments=True) for line in run.replace("\\\n", " ").splitlines()]


def option(command: list[str], name: str) -> str:
    """The value that follows `name` in `command`, or ""."""
    return command[command.index(name) + 1] if name in command[:-1] else ""


def hermes_deps_locked(steps: list[dict], opts: dict[str, str]) -> bool:
    """Whether the --hermes-python interpreter gets the runtime dependencies that the --hermes-src
    commit's uv.lock pins, each checked by hash. At the pin, the scan imports Hermes modules that
    need them when a skill reads a provider key."""
    src, python = opts.get("--hermes-src"), opts.get("--hermes-python")
    lines = [c for s in steps for c in commands(s.get("run", ""))]
    locks = {c[-1].removesuffix("/uv.lock") for c in lines
             if c[:5] == ["git", "-C", src, "show", "pin:uv.lock"] and c[-2] == ">" and c[-1].endswith("/uv.lock")}
    exported = {option(c, "-o") for c in lines
                if c[:2] == ["uv", "export"] and "--frozen" in c and option(c, "--project") in locks}
    return any(c[:4] == [python, "-m", "pip", "install"] and "--require-hashes" in c
               and option(c, "-r") in exported for c in lines)


def flags(run: str) -> dict[str, str]:
    """Each `--flag value` of the `eval trigger` command in `run`."""
    tokens = words(run)
    found = {}
    for flag, value in zip(tokens, tokens[1:] + [""]):
        if flag.startswith("--"):
            name, eq, inline = flag.partition("=")
            found[name] = inline if eq else ("" if value.startswith("--") else value)
    return found


def is_pip_install(command: list[str]) -> bool:
    return any(a == "pip" and b == "install" for a, b in zip(command, command[1:]))


def is_eval(step: dict) -> bool:
    return "eval trigger" in " ".join(words(step.get("run", "")))


def is_checkout(step: dict) -> bool:
    return step.get("uses", "").startswith("actions/checkout@")


def is_pr_checkout(step: dict) -> bool:
    return is_checkout(step) and "github.event.pull_request.head" in str(step.get("with", {}).get("ref", ""))


def under_pr(path: str) -> bool:
    return re.search(r"(^|/)pr(/|$)", path.removeprefix("./")) is not None


def violations(workflow: dict) -> set[str]:
    """The recipe rules `workflow` breaks, by name."""
    broken = set()
    if triggers(workflow) != {"pull_request_target"}:
        broken.add("trigger")
    perms = [workflow.get("permissions")] + [job.get("permissions") for job in workflow["jobs"].values()]
    if perms[0] != {"contents": "read"} or any(p not in (None, {"contents": "read"}) for p in perms[1:]):
        broken.add("permissions")
    for job in workflow["jobs"].values():
        steps = job["steps"]
        if not job.get("environment"):
            broken.add("environment")
        installs = [(i, c) for i, s in enumerate(steps) for c in commands(s.get("run", "")) if is_pip_install(c)]
        pr_checkouts = [i for i, s in enumerate(steps) if is_pr_checkout(s)]
        if (not installs or not pr_checkouts or any(i > pr_checkouts[0] for i, _ in installs)
                or any("--require-hashes" not in c for _, c in installs)):
            broken.add("install-before-pr")
        if any(is_checkout(s) and s.get("with", {}).get("persist-credentials") is not False for s in steps):
            broken.add("persist-credentials")
        dirs = [job.get("defaults", {}).get("run", {}).get("working-directory", "")]
        dirs += [s.get("working-directory", "") for s in steps]
        local = [s["uses"] for s in steps if s.get("uses", "").startswith(".")]
        run_paths = []
        for s in steps:
            tokens = words(s.get("run", ""))
            run_paths += [t for before, t in zip([""] + tokens, tokens)
                          if under_pr(t) and before != "--candidate" and not t.startswith("--candidate=")]
        if any(under_pr(p) for p in dirs + local + run_paths):
            broken.add("pr-as-data")
        if any("uses" in s and not s["uses"].startswith(".") and not PINNED.fullmatch(s["uses"]) for s in steps):
            broken.add("pinned-actions")
        evals = [s for s in steps if is_eval(s)]
        if len(evals) != 1:
            broken.add("eval-step")
            continue
        step, opts = evals[0], flags(evals[0]["run"])
        if opts.get("--trusted-root") != "$GITHUB_WORKSPACE" or "working-directory" in step or dirs[0]:
            broken.add("trusted-root")
        if not (opts.get("--hermes-src", "").startswith("$RUNNER_TEMP/")
                and opts.get("--hermes-python", "").startswith("$RUNNER_TEMP/")):
            broken.add("hermes")
        if not hermes_deps_locked(steps, opts):
            broken.add("hermes-deps")
        if not opts.get("--requests", "").startswith("base/"):
            broken.add("requests-from-base")
        if not opts.get("--out", "").startswith("$RUNNER_TEMP/"):
            broken.add("out")
        if not opts.get("--max-requests", "").isdigit():
            broken.add("max-requests")
        if not opts.get("--deadline", "").isdigit():
            broken.add("deadline")
        # The job timeout must outlast the run deadline, so the run ends itself and writes its
        # report before the runner kills it.
        timeout, deadline = job.get("timeout-minutes"), opts.get("--deadline", "")
        if not isinstance(timeout, int) or (deadline.isdigit() and int(deadline) >= timeout * 60):
            broken.add("timeout")
    return broken


def test_the_example_follows_the_recipe():
    assert violations(load(EXAMPLE)) == set()


def steps_of(workflow: dict) -> list[dict]:
    [job] = workflow["jobs"].values()
    return job["steps"]


def step_named(workflow: dict, name: str) -> dict:
    [step] = [s for s in steps_of(workflow) if s.get("name") == name]
    return step


def edit_run(name: str, old: str, new: str):
    def mutate(workflow):
        step = step_named(workflow, name)
        assert old in step["run"]
        step["run"] = step["run"].replace(old, new)
    return mutate


def drop_flag(flag: str):
    def mutate(workflow):
        step = step_named(workflow, "Run eval trigger")
        step["run"], n = re.subn(rf"{flag} \S+ ?", "", step["run"])
        assert n == 1
    return mutate


def set_on(key: "str | bool", value):
    def mutate(workflow):
        workflow[key] = value
    return mutate


def edit_job(key: str, value):
    def mutate(workflow):
        [job] = workflow["jobs"].values()
        if value is None:
            del job[key]
        else:
            job[key] = value
    return mutate


def edit_step(name: str, key: str, value):
    def mutate(workflow):
        step = step_named(workflow, name)
        if value is None:
            del step[key]
        else:
            step[key] = value
    return mutate


def edit_with(name: str, key: str, value):
    def mutate(workflow):
        inputs = step_named(workflow, name)["with"]
        if value is None:
            del inputs[key]
        else:
            inputs[key] = value
    return mutate


def move_after_pr(name: str):
    def mutate(workflow):
        steps = steps_of(workflow)
        step = step_named(workflow, name)
        steps.remove(step)
        steps.insert(steps.index(step_named(workflow, "Check out the pull request")) + 1, step)
    return mutate


HERMES_DEPS = "Install the pinned Hermes Agent's dependencies from its lock file"
HERMES_PIP = '"$RUNNER_TEMP/hermes-python/bin/python" -m pip install -q --require-hashes --no-deps -r "$RUNNER_TEMP/hermes-requirements.txt"\n'


def add_step(step: dict):
    def mutate(workflow):
        steps_of(workflow).insert(-1, step)
    return mutate


MUTATIONS = {
    "pull_request too": ("trigger", set_on(True, {"pull_request_target": None, "pull_request": None})),
    "pull_request instead": ("trigger", set_on(True, "pull_request")),
    "write permission": ("permissions", set_on("permissions", {"contents": "write"})),
    "job widens permissions": ("permissions", edit_job("permissions", "write-all")),
    "no environment": ("environment", edit_job("environment", None)),
    "install after the PR checkout": ("install-before-pr", move_after_pr("Install skillchecker")),
    "install without hashes": ("install-before-pr", edit_run("Install skillchecker", "--require-hashes ", "")),
    "base keeps credentials": ("persist-credentials", edit_with("Check out the base branch", "persist-credentials", True)),
    "PR checkout keeps credentials": ("persist-credentials", edit_with("Check out the pull request", "persist-credentials", None)),
    "step runs in pr/": ("pr-as-data", edit_step("Install skillchecker", "working-directory", "pr")),
    "step runs a PR script": ("pr-as-data", add_step({"name": "Build", "run": "bash ./pr/build.sh"})),
    "step enters pr/": ("pr-as-data", add_step({"name": "Build", "run": "cd pr\nmake"})),
    "local action from pr/": ("pr-as-data", add_step({"uses": "./pr/.github/actions/setup"})),
    "tag instead of SHA": ("pinned-actions", edit_step("Check out the base branch", "uses", "actions/checkout@v7")),
    "trusted root is base/": ("trusted-root", edit_run("Run eval trigger", '--trusted-root "$GITHUB_WORKSPACE"', "--trusted-root base")),
    "eval runs in base/": ("trusted-root", edit_step("Run eval trigger", "working-directory", "base")),
    "no trusted root": ("trusted-root", edit_run("Run eval trigger", '--trusted-root "$GITHUB_WORKSPACE" ', "")),
    "Hermes in the workspace": ("hermes hermes-deps", edit_run("Run eval trigger", '--hermes-src "$RUNNER_TEMP/hermes"', "--hermes-src hermes")),
    "Hermes from pr/": ("hermes hermes-deps pr-as-data", edit_run("Run eval trigger", '--hermes-src "$RUNNER_TEMP/hermes"', "--hermes-src pr/hermes")),
    "bare Hermes venv": ("hermes-deps", edit_run(HERMES_DEPS, "\n" + HERMES_PIP, "\n")),
    "Hermes deps without hashes": ("hermes-deps install-before-pr", edit_run(HERMES_DEPS, "--require-hashes ", "")),
    "Hermes lock re-resolved": ("hermes-deps", edit_run(HERMES_DEPS, "--frozen ", "")),
    "Hermes lock from the workspace": ("hermes-deps", edit_run(HERMES_DEPS, 'git -C "$RUNNER_TEMP/hermes" show pin:uv.lock', "cat base/uv.lock")),
    "Hermes deps after the PR checkout": ("install-before-pr", move_after_pr(HERMES_DEPS)),
    "requests from the workspace": ("requests-from-base", edit_run("Run eval trigger", "--requests base/", "--requests ")),
    "requests from pr/": ("requests-from-base pr-as-data", edit_run("Run eval trigger", "--requests base/", "--requests pr/")),
    "out in the workspace": ("out", edit_run("Run eval trigger", '--out "$RUNNER_TEMP/trigger"', "--out trigger")),
    "no request ceiling": ("max-requests", drop_flag("--max-requests")),
    "no deadline": ("deadline", drop_flag("--deadline")),
    "no job timeout": ("timeout", edit_job("timeout-minutes", None)),
    "job timeout before the deadline": ("timeout", edit_job("timeout-minutes", 10)),
}


@pytest.mark.parametrize("mutation", MUTATIONS)
def test_each_rule_catches_its_violation(mutation):
    rules, mutate = MUTATIONS[mutation]
    workflow = copy.deepcopy(load(EXAMPLE))
    mutate(workflow)
    assert violations(workflow) == set(rules.split())


def test_the_self_test_runs_the_example_commands():
    """Every command the example runs, the self-test job runs as written, so the job proves the
    recipe on a real runner; its own steps only stand in for the base and PR checkouts and the
    provider."""
    example, ci = load(EXAMPLE), load(CI)
    job = ci["jobs"][SELF_TEST]
    assert "pull_request" in triggers(ci) and "secrets." not in yaml.safe_dump(job)
    assert job["runs-on"] == "ubuntu-latest"
    ran = {s["name"]: s["run"] for s in job["steps"] if "run" in s}
    for step in steps_of(example):
        if "run" in step:
            expected = step["run"]
            got = ran.get(step["name"], "")
            if is_eval(step):
                assert LOCAL_ENDPOINT in got
                got = got.replace(LOCAL_ENDPOINT, "")
            assert got == expected, step["name"]
