"""The `eval trigger` CI recipe of docs/llm-layer.md, checked on the example workflows users copy
(docs/examples/eval-trigger.yml for --host hermes, docs/examples/eval-trigger-copilot.yml for
--host copilot), and on the self-test jobs in ci.yml that run their commands."""
import json
import re
import shlex
from pathlib import Path

import pytest
import yaml

import copilot_log_check

ROOT = Path(__file__).resolve().parent.parent
EXAMPLE = ROOT / "docs" / "examples" / "eval-trigger.yml"
COPILOT_EXAMPLE = ROOT / "docs" / "examples" / "eval-trigger-copilot.yml"
CI = ROOT / ".github" / "workflows" / "ci.yml"
SELF_TEST = "eval-trigger-recipe"
COPILOT_SELF_TEST = "eval-trigger-copilot-recipe"
LOG_CHECK = "eval-trigger-copilot-log"
# The path filters that run the copilot recipe for every pull request that changes a project root
# Copilot CLI reads: a file below one, or the entry of a root, or of `.agents` or `.claude`, that
# is a link. (For hermes the arm is a skills directory, which may not be a link: `<dir>/**`.)
COPILOT_PATHS = (".github/skills", ".github/skills/**", ".agents", ".agents/**", ".claude", ".claude/**")
# The one line the self-test adds to the example's command: the built-in openai endpoint,
# pointed at the local stand-in router.
LOCAL_ENDPOINT = '  --endpoint "openai=openai-responses,$ROUTER_URL,key=OPENAI_API_KEY" \\\n'
PINNED = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_./-]+@[0-9a-f]{40}")
HEAD_REPO = "${{ github.event.pull_request.head.repo.full_name }}"
HEAD_SHA = "${{ github.event.pull_request.head.sha }}"
# (repository, ref, path) of each checkout, in order: this repository at the commit the event
# gives, then the pull-request head, from whichever repository holds it.
CHECKOUTS = [(None, None, "base"), (HEAD_REPO, HEAD_SHA, "pr")]
OPT_IN = "allow-unsafe-pr-checkout"
# The only actions an example runs. Any other could store a file of the runner where others can
# read it: the report is the one file that may leave.
ACTIONS = {"actions/checkout", "actions/setup-python", "actions/upload-artifact", "astral-sh/setup-uv"}
LIFT = ["sudo", "sysctl", "-w", "kernel.apparmor_restrict_unprivileged_userns=0"]


def action(step: dict) -> str:
    return step["uses"].split("@")[0]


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


def copilot_fetched(job: dict, copilot: str) -> bool:
    """Whether a step before the pull-request checkout writes the --copilot file as the
    `package/copilot` of the tarball whose URL and integrity the installed skillchecker pins,
    extracting it only after the tarball's SHA-512 matched that integrity: a failed check exits
    the step whatever the shell's options. (The run then checks the executable's SHA-256 itself.)"""
    steps = job["steps"]
    folder, sep, _ = copilot.rpartition("/package/copilot")
    prs = [i for i, s in enumerate(steps) if is_pr_checkout(s)]
    if not sep or _ or not prs:
        return False
    for step in steps[:prs[0]]:
        lines = commands(step.get("run", ""))
        text = [" ".join(c) for c in lines]
        tar = [n for n, c in enumerate(lines)
               if c[:2] == ["tar", "-xzf"] and option(c, "-C") == folder and c[-1] == "package/copilot"]
        if not tar:
            continue
        archive = lines[tar[0]][2]
        pins = [n for n, t in enumerate(text) if t.startswith('pins=$($RUNNER_TEMP/skillchecker/bin/python -I -c')
                and "from skillchecker.llm.copilot_cli import" in t]
        read = [n for n, c in enumerate(lines) if c == ["read", "-r", "tarball", "integrity", "<<<", "$pins"]]
        curl = [n for n, c in enumerate(lines)
                if c[:1] == ["curl"] and option(c, "-o") == archive and c[-1] == "$tarball"]
        found = [n for n, t in enumerate(text) if t.startswith("found=sha512-$(openssl dgst -sha512 -binary "
                                                              + archive + " |")]
        check = [n for n, c in enumerate(lines) if c == ["test", "$found", "=", "$integrity", "||", "exit", "1"]]
        if (pins and read and curl and found and check
                and pins[0] < read[0] < curl[0] < found[0] < check[0] < tar[0]):
            return True
    return False


def paths_cover(workflow: dict, patterns) -> bool:
    """Whether the workflow's path filter holds each of `patterns`, and takes nothing out."""
    event = workflow.get("on", workflow.get(True))
    event = (event.get("pull_request_target") if isinstance(event, dict) else None) or {}
    paths = event.get("paths")
    # A pattern with `!` takes out what an earlier one matched.
    return "paths-ignore" not in event and (paths is None or (
        all(p in paths for p in patterns) and not any(str(p).startswith("!") for p in paths)))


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


def binary_only(command: list[str]) -> bool:
    """Whether pip may install wheels only: an approved sdist would fetch and run its build
    requirements, which no hash covers."""
    return "--only-binary=:all:" in command or option(command, "--only-binary") == ":all:"


def secret_uses(node, at: tuple = ()) -> list[tuple]:
    """The path of each key or string in `node` that names a secret."""
    if isinstance(node, dict):
        return [p for k, v in node.items() for p in secret_uses(k, at) + secret_uses(v, at + (k,))]
    if isinstance(node, list):
        return [p for i, v in enumerate(node) for p in secret_uses(v, at + (i,))]
    return [at] if isinstance(node, str) and re.search(r"\bsecrets\b", node) else []


def default_branch_only(workflow: dict) -> bool:
    """Whether the workflow runs only for pull requests into one branch, named without a pattern.
    On pull_request_target, `base/` holds the default branch whatever the pull request targets."""
    event = workflow.get("on", workflow.get(True))
    event = event.get("pull_request_target") if isinstance(event, dict) else None
    branches = (event or {}).get("branches")
    return ("branches-ignore" not in (event or {}) and isinstance(branches, list)
            and len(branches) == 1 and re.fullmatch(r"[A-Za-z0-9._/-]+", str(branches[0])) is not None)


def is_eval(step: dict) -> bool:
    return "eval trigger" in " ".join(words(step.get("run", "")))


def is_checkout(step: dict) -> bool:
    return step.get("uses", "").startswith("actions/checkout@")


def is_pr_checkout(step: dict) -> bool:
    return is_checkout(step) and "github.event.pull_request.head" in str(step.get("with", {}).get("ref", ""))


def under_pr(path: str) -> bool:
    return re.search(r"(^|/)pr(/|$)", path.removeprefix("./")) is not None


def violations(workflow: dict, host: str) -> set[str]:
    """The recipe rules `workflow`, an example for `host`, breaks, by name."""
    broken = set()
    if triggers(workflow) != {"pull_request_target"}:
        broken.add("trigger")
    elif not default_branch_only(workflow):
        broken.add("default-branch")
    perms = [workflow.get("permissions")] + [job.get("permissions") for job in workflow["jobs"].values()]
    if perms[0] != {"contents": "read"} or any(p not in (None, {"contents": "read"}) for p in perms[1:]):
        broken.add("permissions")
    for job_id, job in workflow["jobs"].items():
        steps = job["steps"]
        if not job.get("environment"):
            broken.add("environment")
        installs = [(i, c) for i, s in enumerate(steps) for c in commands(s.get("run", "")) if is_pip_install(c)]
        pr_checkouts = [i for i, s in enumerate(steps) if is_pr_checkout(s)]
        if (not installs or not pr_checkouts or any(i > pr_checkouts[0] for i, _ in installs)
                or any("--require-hashes" not in c for _, c in installs)):
            broken.add("install-before-pr")
        if any(not binary_only(c) for _, c in installs):
            broken.add("binary-only")
        checkouts = [s for s in steps if is_checkout(s)]
        if [tuple(s.get("with", {}).get(k) for k in ("repository", "ref", "path")) for s in checkouts] != CHECKOUTS:
            broken.add("checkouts")
        # actions/checkout refuses a fork's head on pull_request_target unless the step opts in.
        if any((s.get("with", {}).get(OPT_IN) is True) != is_pr_checkout(s) for s in checkouts):
            broken.add("fork-opt-in")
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
        # Evaluation can be neither skipped nor ignored: a skipped or failed run is a red job.
        if any(k in node for node in (job, step) for k in ("if", "continue-on-error")):
            broken.add("eval-unconditional")
        # The key reaches the eval step's environment and nothing else.
        if secret_uses(workflow) != [("jobs", job_id, "steps", steps.index(step), "env", "OPENAI_API_KEY")]:
            broken.add("secret-scope")
        # The upload, on every outcome, holds the report only. The run directory holds every reply
        # as received, and with --host copilot a reply can quote the CLI's texts; the log and the
        # cache of those texts are private too. So nothing else leaves the runner: no action but
        # the few the recipe needs (no local one), none of them keeping a cache, one upload of
        # one path after the run, and nothing in the job summary.
        out = opts.get("--out", "")
        report = "${{ runner.temp }}" + out.removeprefix("$RUNNER_TEMP") + "/trigger.json"
        uploads = [s for s in steps if s.get("uses", "").startswith("actions/upload-artifact@")]
        if ([(s.get("if"), s.get("with", {}).get("path")) for s in uploads] != [("always()", report)]
                or steps.index(uploads[0]) < steps.index(step)
                or any(action(s) not in ACTIONS for s in steps if "uses" in s)
                or any("cache" in s.get("with", {}) or s.get("with", {}).get("enable-cache", "false") != "false"
                       for s in steps if "uses" in s)
                or any("GITHUB_STEP_SUMMARY" in s.get("run", "") for s in steps)):
            broken.add("artifact")
        if opts.get("--trusted-root") != "$GITHUB_WORKSPACE" or "working-directory" in step or dirs[0]:
            broken.add("trusted-root")
        # The run is of the host the example is for, and compares the base checkout with the pull
        # request's: for copilot each arm is a checkout's root, for hermes one skills directory.
        if opts.get("--host") != host:
            broken.add("host")
        baseline, candidate = opts.get("--baseline", ""), opts.get("--candidate", "")
        if not ((baseline, candidate) == ("base", "pr") if host == "copilot" else
                baseline.startswith("base/") and candidate == "pr/" + baseline.removeprefix("base/")):
            broken.add("arms")
        if host == "copilot":
            copilot = opts.get("--copilot", "")
            # The copilot host needs no Hermes: neither its flags nor a step that fetches it.
            if (not copilot.startswith("$RUNNER_TEMP/") or {"--hermes-src", "--hermes-python"} & set(opts)
                    or any("hermes" in s.get("run", "").lower() for s in steps)):
                broken.add("copilot")
            if not copilot_fetched(job, copilot):
                broken.add("copilot-fetch")
            # The capture's namespaces, which the hosted runner blocks until a step lifts the block.
            lift = [i for i, s in enumerate(steps) for c in commands(s.get("run", "")) if c == LIFT]
            if not lift or lift[0] > steps.index(step):
                broken.add("namespace")
            patterns = COPILOT_PATHS
        else:
            if not (opts.get("--hermes-src", "").startswith("$RUNNER_TEMP/")
                    and opts.get("--hermes-python", "").startswith("$RUNNER_TEMP/")):
                broken.add("hermes")
            if not hermes_deps_locked(steps, opts):
                broken.add("hermes-deps")
            patterns = (baseline.removeprefix("base/") + "/**",)
        if not paths_cover(workflow, patterns):
            broken.add("paths")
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
HERMES_PIP = '"$RUNNER_TEMP/hermes-python/bin/python" -m pip install -q --require-hashes --only-binary=:all: --no-deps -r "$RUNNER_TEMP/hermes-requirements.txt"\n'
BASE_CHECKOUT, PR_CHECKOUT, EVAL = "Check out the base branch", "Check out the pull request", "Run eval trigger"
UPLOAD = "Upload the report"
KEY = {"OPENAI_API_KEY": "${{ secrets.OPENAI_API_KEY }}"}


def add_step(step: dict):
    def mutate(workflow):
        steps_of(workflow).insert(-1, step)
    return mutate


def edit_event(key: str, value):
    def mutate(workflow):
        event = workflow[True]["pull_request_target"]
        if value is None:
            del event[key]
        else:
            event[key] = value
    return mutate


def move_key(scope: str):
    """The key moved from the eval step's env into the env of the workflow or of the job."""
    def mutate(workflow):
        del step_named(workflow, EVAL)["env"]
        [job] = workflow["jobs"].values()
        (workflow if scope == "workflow" else job).setdefault("env", {}).update(KEY)
    return mutate


def pr_checkout_first(workflow):
    steps = steps_of(workflow)
    step = step_named(workflow, PR_CHECKOUT)
    steps.remove(step)
    steps.insert(0, step)


def also(*mutations):
    def mutate(workflow):
        for m in mutations:
            m(workflow)
    return mutate


# Mutations that break the same rules in both examples.
MUTATIONS = {
    "pull_request too": ("trigger", lambda w: w[True].update({"pull_request": None})),
    "pull_request instead": ("trigger", set_on(True, "pull_request")),
    "every target branch": ("default-branch", edit_event("branches", None)),
    "a branch pattern": ("default-branch", edit_event("branches", ["**"])),
    "two target branches": ("default-branch", edit_event("branches", ["main", "release"])),
    "branches-ignore": ("default-branch", also(edit_event("branches", None), edit_event("branches-ignore", ["dev"]))),
    "paths-ignore": ("paths", edit_event("paths-ignore", ["docs/**"])),
    "a path excluded again": ("paths", lambda w: w[True]["pull_request_target"]["paths"].append("!.agents/skills/**")),
    "write permission": ("permissions", set_on("permissions", {"contents": "write"})),
    "job widens permissions": ("permissions", edit_job("permissions", "write-all")),
    "no environment": ("environment", edit_job("environment", None)),
    "install after the PR checkout": ("install-before-pr", move_after_pr("Install skillchecker")),
    "install without hashes": ("install-before-pr", edit_run("Install skillchecker", "--require-hashes ", "")),
    "install takes sdists": ("binary-only", edit_run("Install skillchecker", "--only-binary=:all: ", "")),
    "base from the head repository": ("checkouts", edit_with(BASE_CHECKOUT, "repository", HEAD_REPO)),
    "PR head from the base repository": ("checkouts", edit_with(PR_CHECKOUT, "repository", None)),
    "PR head by branch name": ("checkouts", edit_with(PR_CHECKOUT, "ref", "${{ github.event.pull_request.head.ref }}")),
    "PR checkout without the fork opt-in": ("fork-opt-in", edit_with(PR_CHECKOUT, OPT_IN, None)),
    "base checkout opts in": ("fork-opt-in", edit_with(BASE_CHECKOUT, OPT_IN, True)),
    "base keeps credentials": ("persist-credentials", edit_with(BASE_CHECKOUT, "persist-credentials", True)),
    "PR checkout keeps credentials": ("persist-credentials", edit_with(PR_CHECKOUT, "persist-credentials", None)),
    "step runs in pr/": ("pr-as-data", edit_step("Install skillchecker", "working-directory", "pr")),
    "step runs a PR script": ("pr-as-data", add_step({"name": "Build", "run": "bash ./pr/build.sh"})),
    "step enters pr/": ("pr-as-data", add_step({"name": "Build", "run": "cd pr\nmake"})),
    "local action from pr/": ("pr-as-data artifact", add_step({"uses": "./pr/.github/actions/setup"})),
    "tag instead of SHA": ("pinned-actions", edit_step(BASE_CHECKOUT, "uses", "actions/checkout@v7")),
    "eval skipped": ("eval-unconditional", edit_step(EVAL, "if", False)),
    "eval failure ignored": ("eval-unconditional", edit_step(EVAL, "continue-on-error", True)),
    "job failure ignored": ("eval-unconditional", edit_job("continue-on-error", True)),
    "key in the job env": ("secret-scope", move_key("job")),
    "key in the workflow env": ("secret-scope", move_key("workflow")),
    "key in another step too": ("secret-scope", edit_step("Install skillchecker", "env", KEY)),
    "trusted root is base/": ("trusted-root", edit_run(EVAL, '--trusted-root "$GITHUB_WORKSPACE"', "--trusted-root base")),
    "eval runs in base/": ("trusted-root", edit_step(EVAL, "working-directory", "base")),
    "no trusted root": ("trusted-root", edit_run(EVAL, '--trusted-root "$GITHUB_WORKSPACE" ', "")),
    "requests from the workspace": ("requests-from-base", edit_run(EVAL, "--requests base/", "--requests ")),
    "requests from pr/": ("requests-from-base pr-as-data", edit_run(EVAL, "--requests base/", "--requests pr/")),
    # The upload still names the old report, so nothing would be uploaded.
    "out in the workspace": ("out artifact", edit_run(EVAL, '--out "$RUNNER_TEMP/trigger"', "--out trigger")),
    "no request ceiling": ("max-requests", drop_flag("--max-requests")),
    "no deadline": ("deadline", drop_flag("--deadline")),
    "no job timeout": ("timeout", edit_job("timeout-minutes", None)),
    "job timeout before the deadline": ("timeout", edit_job("timeout-minutes", 10)),
    "another host": ("host", edit_run(EVAL, "eval trigger --host ", "eval trigger --host other-")),
    "candidate is the base": ("arms", edit_run(EVAL, "--candidate pr", "--candidate base")),
}

RUN_DIR = "${{ runner.temp }}/trigger"
UPLOAD_ACTION = "actions/upload-artifact@cf430e030ddbb5b0abf93d22962f4752f3646cd9"
# Each way of letting more than trigger.json leave the runner: the run directory, which holds every
# reply as received, its calls/, the --log file, and the cache of the CLI's texts.
UPLOADS = {
    "upload of the run directory": edit_with(UPLOAD, "path", RUN_DIR),
    "upload of calls/": edit_with(UPLOAD, "path", RUN_DIR + "/calls"),
    "upload of the report and calls/": edit_with(UPLOAD, "path", f"{RUN_DIR}/trigger.json\n{RUN_DIR}/calls\n"),
    "upload by a glob": edit_with(UPLOAD, "path", RUN_DIR + "/*.json"),
    "upload on success only": edit_step(UPLOAD, "if", None),
    "a second upload of the log": also(
        edit_run(EVAL, '--out "$RUNNER_TEMP/trigger"', '--log "$RUNNER_TEMP/trigger.log" --out "$RUNNER_TEMP/trigger"'),
        lambda w: steps_of(w).append({"if": "always()", "uses": UPLOAD_ACTION,
                                      "with": {"name": "log", "path": "${{ runner.temp }}/trigger.log"}})),
    "a second upload of the cache": lambda w: steps_of(w).append(
        {"uses": UPLOAD_ACTION, "with": {"name": "cache", "path": "~/.cache/skillchecker"}}),
    "the cache kept by actions/cache": lambda w: steps_of(w).insert(1, {
        "uses": "actions/cache@" + "0" * 40, "with": {"path": "~/.cache/skillchecker", "key": "copilot"}}),
    "an upload by another action": lambda w: steps_of(w).append(
        {"uses": "someone/publish@" + "0" * 40, "with": {"files": RUN_DIR}}),
    "the run directory in the job summary": add_step(
        {"name": "Summary", "run": 'cat "$RUNNER_TEMP"/trigger/calls/* >> "$GITHUB_STEP_SUMMARY"\n'}),
    "a local action of the base branch": add_step({"uses": "./base/.github/actions/publish"}),
    "a cache kept by setup-python": lambda w: next(
        s for s in steps_of(w) if s.get("uses", "").startswith("actions/setup-python@"))["with"].update(cache="pip"),
    # The report does not exist yet, and the upload ignores a missing file.
    "the upload before the run": lambda w: steps_of(w).insert(0, steps_of(w).pop(steps_of(w).index(step_named(w, UPLOAD)))),
}

HERMES_MUTATIONS = {
    "Hermes deps take sdists": ("binary-only", edit_run(HERMES_DEPS, "--only-binary=:all: ", "")),
    "PR checkout first": ("checkouts install-before-pr", pr_checkout_first),
    "Hermes in the workspace": ("hermes hermes-deps", edit_run(EVAL, '--hermes-src "$RUNNER_TEMP/hermes"', "--hermes-src hermes")),
    "Hermes from pr/": ("hermes hermes-deps pr-as-data", edit_run(EVAL, '--hermes-src "$RUNNER_TEMP/hermes"', "--hermes-src pr/hermes")),
    "bare Hermes venv": ("hermes-deps", edit_run(HERMES_DEPS, "\n" + HERMES_PIP, "\n")),
    "Hermes deps without hashes": ("hermes-deps install-before-pr", edit_run(HERMES_DEPS, "--require-hashes ", "")),
    "Hermes lock re-resolved": ("hermes-deps", edit_run(HERMES_DEPS, "--frozen ", "")),
    "Hermes lock from the workspace": ("hermes-deps", edit_run(HERMES_DEPS, 'git -C "$RUNNER_TEMP/hermes" show pin:uv.lock', "cat base/uv.lock")),
    "Hermes deps after the PR checkout": ("install-before-pr", move_after_pr(HERMES_DEPS)),
    "arms of two skill folders": ("arms", edit_run(EVAL, "--candidate pr/.agents/skills", "--candidate pr/.claude/skills")),
    "paths miss the arm": ("paths", edit_event("paths", [".github/skills/**"])),
}

FETCH = "Fetch the Copilot CLI that skillchecker pins, by integrity"
CHECK = 'test "$found" = "$integrity" || exit 1\n'
TAR = 'tar -xzf "$RUNNER_TEMP/copilot.tgz" -C "$RUNNER_TEMP" package/copilot\n'
NAMESPACE = "Allow an unprivileged network namespace"


def swap_lines(name: str, first: str, second: str):
    """`second` moved before `first` in the step's script."""
    return edit_run(name, first + second, second + first)


COPILOT_MUTATIONS = {
    "PR checkout first": ("checkouts install-before-pr copilot-fetch", pr_checkout_first),
    "CLI in the workspace": ("copilot copilot-fetch", edit_run(EVAL, '--copilot "$RUNNER_TEMP/package/copilot"', "--copilot package/copilot")),
    "CLI from pr/": ("copilot copilot-fetch pr-as-data", edit_run(EVAL, '--copilot "$RUNNER_TEMP/package/copilot"', "--copilot pr/package/copilot")),
    "Hermes flags too": ("copilot", edit_run(EVAL, "--trusted-root", '--hermes-src "$RUNNER_TEMP/hermes" --trusted-root')),
    "a Hermes checkout": ("copilot", add_step({"name": "Hermes", "run": "git init -q \"$RUNNER_TEMP/hermes\"\n"})),
    "CLI not checked": ("copilot-fetch", edit_run(FETCH, CHECK, "")),
    "CLI extracted before the check": ("copilot-fetch", swap_lines(FETCH, CHECK, TAR)),
    "digest of another file": ("copilot-fetch", edit_run(FETCH, '-binary "$RUNNER_TEMP/copilot.tgz"', '-binary "$RUNNER_TEMP/other.tgz"')),
    "pins not from the installed skillchecker": ("copilot-fetch", edit_run(FETCH, '$("$RUNNER_TEMP/skillchecker/bin/python" -I', "$(python -I")),
    "CLI fetched after the PR checkout": ("copilot-fetch", move_after_pr(FETCH)),
    # Without `|| exit 1`, a failed check stops the step only under `bash -e`, which the step can
    # turn off.
    "a check that relies on bash -e": ("copilot-fetch", edit_run(FETCH, " || exit 1", "")),
    "pins never read": ("copilot-fetch", edit_run(FETCH, 'read -r tarball integrity <<< "$pins"\n', "")),
    "tarball from another URL": ("copilot-fetch", edit_run(FETCH, '"$tarball"', "https://example.com/copilot.tgz")),
    "no namespace step": ("namespace", lambda w: steps_of(w).remove(step_named(w, NAMESPACE))),
    "namespace step after the run": ("namespace", lambda w: steps_of(w).append(steps_of(w).pop(steps_of(w).index(step_named(w, NAMESPACE))))),
    "a skill root without a run": ("paths", edit_event("paths", list(COPILOT_PATHS[:-1]))),
    "a root's link without a run": ("paths", edit_event("paths", [p for p in COPILOT_PATHS if p != ".agents"])),
}

EXAMPLES = {"hermes": (EXAMPLE, HERMES_MUTATIONS), "copilot": (COPILOT_EXAMPLE, COPILOT_MUTATIONS)}


@pytest.mark.parametrize("host", EXAMPLES)
def test_the_example_follows_the_recipe(host):
    assert violations(load(EXAMPLES[host][0]), host) == set()


@pytest.mark.parametrize("host, mutation", [(h, m) for h, (_, own) in EXAMPLES.items()
                                            for m in {**MUTATIONS, **own}])
def test_each_rule_catches_its_violation(host, mutation):
    path, own = EXAMPLES[host]
    rules, mutate = {**MUTATIONS, **own}[mutation]
    workflow = load(path)
    mutate(workflow)
    assert violations(workflow, host) == set(rules.split())


@pytest.mark.parametrize("host, mutation", [(h, m) for h in EXAMPLES for m in UPLOADS])
def test_an_upload_of_anything_but_the_report_breaks_the_recipe(host, mutation):
    workflow = load(EXAMPLES[host][0])
    UPLOADS[mutation](workflow)
    assert violations(workflow, host) == {"artifact"}


SELF_TESTS = {"hermes": (EXAMPLE, SELF_TEST), "copilot": (COPILOT_EXAMPLE, COPILOT_SELF_TEST)}


@pytest.mark.parametrize("job_id", [SELF_TEST, COPILOT_SELF_TEST])
def test_the_self_test_fails_unless_the_run_passed(job_id):
    """The eval step may fail without stopping the job, so the last step turns its outcome and
    the report's verdict into the job's result."""
    steps = load(CI)["jobs"][job_id]["steps"]
    [eval_step] = [s for s in steps if s.get("id") == "eval"]
    last = steps[-1]
    assert steps.index(eval_step) < len(steps) - 1 and not {"if", "continue-on-error"} & set(last)
    assert last["env"] == {"OUTCOME": "${{ steps.eval.outcome }}"}
    assert ["test", "$OUTCOME", "=", "success"] in commands(last["run"])
    assert 'assert report["complete"] is True and report["verdict"] == "pass", report' in last["run"]


@pytest.mark.parametrize("host", SELF_TESTS)
def test_the_self_test_runs_the_example_commands(host):
    path, job_id = SELF_TESTS[host]
    example, ci = load(path), load(CI)
    job = ci["jobs"][job_id]
    assert "pull_request" in triggers(ci) and "secrets." not in yaml.safe_dump(job)
    assert job["runs-on"] == "ubuntu-latest"
    # The run directory stays on the runner here too: no upload, and no other action.
    assert {action(s) for s in job["steps"] if "uses" in s} <= ACTIONS - {"actions/upload-artifact"}
    ran = {s["name"]: s["run"] for s in job["steps"] if "run" in s}
    for step in steps_of(example):
        if "run" in step:
            expected = step["run"]
            got = ran.get(step["name"], "")
            if is_eval(step):
                assert LOCAL_ENDPOINT in got
                got = got.replace(LOCAL_ENDPOINT, "")
            assert got == expected, step["name"]


def pip_downloads(steps: list[dict]) -> list[list[str]]:
    """Each pip command in `steps` that may fetch a package: those without --no-index."""
    return [c for s in steps for c in commands(s.get("run", ""))
            if any(a == "pip" and b in ("install", "download", "wheel") for a, b in zip(c, c[1:]))
            and "--no-index" not in c]


@pytest.mark.parametrize("job_id", [SELF_TEST, COPILOT_SELF_TEST])
def test_the_self_test_fetches_only_pinned_code(job_id):
    """Every action by commit, and every package a hash-checked wheel."""
    steps = load(CI)["jobs"][job_id]["steps"]
    assert [s["uses"] for s in steps if "uses" in s and not PINNED.fullmatch(s["uses"])] == []
    fetches = pip_downloads(steps)
    assert fetches and [c for c in fetches if "--require-hashes" not in c or not binary_only(c)] == []


def test_the_copilot_self_test_log_is_checked_for_cli_text():
    """A job after the self-test reads its log and fails if a run of the CLI's texts is in it."""
    job = load(CI)["jobs"][LOG_CHECK]
    assert job["needs"] == COPILOT_SELF_TEST and job["if"] == "always()"
    assert job["permissions"] == {"actions": "read", "contents": "read"}
    assert {action(s) for s in job["steps"] if "uses" in s} <= ACTIONS - {"actions/upload-artifact"}
    runs = [c for s in job["steps"] for c in commands(s.get("run", ""))]
    [check] = [c for c in runs if c[:2] == ["python", "tests/copilot_log_check.py"]]
    # The log must show what the recipe's run prints, which no command line holds, so a log of
    # another job, or an error body in its place, fails.
    assert check[2:6] == ["--copilot", "$RUNNER_TEMP/copilot", "--expect", "Copilot CLI: @github/copilot-linux-x64@"]


TEXTS = {"tool": "Use this tool to load a skill when the request matches it.",
         # Every run of 24 characters holds a quote, which JSON escapes.
         "builtin": 'Pick "a" or "b" or "c" or "d" or "e" or "f" or "g" & <h>.'}


def test_the_log_check_finds_a_run_of_24_characters_and_not_23():
    assert copilot_log_check.leaked(TEXTS, "x" + TEXTS["tool"][5:29] + "y") == ["tool"]
    assert copilot_log_check.leaked(TEXTS, "x" + TEXTS["tool"][5:28] + "y") == []


def test_the_log_check_counts_characters_of_the_text_not_of_its_json_escapes():
    """Four letters escaped as `\\u00e9` take 24 characters of JSON: 4 of the text, no leak."""
    text = "abc" + "\u00e9\u00e8\u00e0\u00f9" + "defghijklmnopqrstuvwxyz"
    assert copilot_log_check.leaked({"t": text}, json.dumps(text[3:7])) == []
    assert copilot_log_check.leaked({"t": text}, json.dumps(text[:24])) == ["t"]


# Every run of 24 characters of each holds a quote, which JSON escapes, and an accented letter or
# a `#`.
ACCENTED = 'Pick "\u00e9" or "\u00e8" or "\u00e0" or "\u00f9" or "\u00ea" or "\u00f4".'
HASHED = 'Pick "#a" or "#b" or "#c" or "#d" or "#e".'


@pytest.mark.parametrize("texts, shown", [
    # A line of the job log, behind the timestamp GitHub puts before each line.
    (TEXTS, "2026-12-10T08:00:00.0000000Z " + TEXTS["builtin"][:30]),
    # The text as a JSON string: as json.dumps writes it by default, with non-ASCII characters
    # kept, and as skillchecker's own JSON writer does, `#` escaped too.
    (TEXTS, json.dumps({"text": TEXTS["builtin"]})),
    ({"builtin": ACCENTED}, json.dumps({"text": ACCENTED}, ensure_ascii=False)),
    ({"builtin": ACCENTED}, json.dumps({"text": ACCENTED})),
    ({"builtin": HASHED}, json.dumps({"text": HASHED}).replace("#", "\\u0023")),
])
def test_the_log_check_finds_a_text_as_logged_or_as_json(texts, shown):
    assert copilot_log_check.leaked(texts, shown) == ["builtin"]


def test_the_log_check_ignores_the_timestamps_github_puts_before_each_line():
    """A text whose lines are each shorter than 24 characters is found across the timestamps."""
    lines = ["Use this tool", "to load a skill", "when it matches."]
    log = "".join(f"2026-12-10T08:00:00.000000{n}Z {line}\n" for n, line in enumerate(lines))
    assert copilot_log_check.leaked({"tool": "\n".join(lines)}, log) == ["tool"]


def test_the_log_check_ignores_terminal_colour_codes():
    """The job log keeps the escape sequences that colour its lines; a text they split is found."""
    text = "Use this tool to load a skill."
    log = f"\x1b[36;1m{text[:12]}\x1b[0m{text[12:]}"
    assert copilot_log_check.leaked({"tool": text}, log) == ["tool"]


@pytest.mark.parametrize("log, code, says", [
    ("2026-12-10T08:00:00.0000000Z verdict: pass\n", 0, "no run of 24 characters"),
    ("verdict: pass\nprefix " + TEXTS["builtin"] + " suffix", 1, "builtin"),
    ("", 1, "is empty"),
    # An error body in place of the log, or the log of another job.
    ('{"message": "Not Found", "status": "404"}', 1, "does not show"),
    # A leak is reported even in a log that is not the one expected.
    ("prefix " + TEXTS["builtin"], 1, "builtin"),
])
def test_the_log_check_exits_by_what_the_log_holds_and_shows_only_ids(
        tmp_path, monkeypatch, capsys, log, code, says):
    monkeypatch.setattr(copilot_log_check, "read_texts", lambda copilot, write_cache: TEXTS)
    (tmp_path / "job.log").write_text(log, encoding="utf-8")
    args = ["--copilot", "copilot", "--expect", "verdict:", str(tmp_path / "job.log")]
    assert copilot_log_check.main(args) == code
    out = capsys.readouterr()
    shown = out.out + out.err
    assert says in shown and copilot_log_check.leaked(TEXTS, shown) == []


def test_the_hermes_scan_job_installs_the_locked_dependencies_as_wheels():
    """The golden and scan tests run under the dependency set the recipe installs."""
    steps = load(CI)["jobs"]["hermes-scan"]["steps"]
    [env] = [s["env"] for s in steps if "SKILLCHECKER_HERMES_PYTHON" in s.get("env", {})]
    opts = {flag: env[var].replace("${{ runner.temp }}", "$RUNNER_TEMP")
            for flag, var in (("--hermes-src", "SKILLCHECKER_HERMES_SRC"),
                              ("--hermes-python", "SKILLCHECKER_HERMES_PYTHON"))}
    assert hermes_deps_locked(steps, opts)
    installs = [c for s in steps for c in commands(s.get("run", "")) if c[:1] == [opts["--hermes-python"]]]
    assert installs and all(binary_only(c) for c in installs)


def changelog_releases() -> list[tuple[str, str]]:
    """(version, text) of each CHANGELOG section, newest first; `Unreleased` first of all."""
    sections = re.split(r"^## \[", (ROOT / "CHANGELOG.md").read_text(encoding="utf-8"), flags=re.M)[1:]
    return [(s.split("]", 1)[0], s) for s in sections]


def first_release(mentions: str) -> str:
    """The oldest release whose CHANGELOG section mentions `mentions`. While only `Unreleased`
    does, the next minor release after the newest one: the release that will add it."""
    sections = changelog_releases()
    releases = [v for v, s in sections if mentions in s]
    assert releases
    if releases[-1] != "Unreleased":
        return releases[-1]
    major, minor, _ = next(v for v, _ in sections if v != "Unreleased").split(".")
    return f"{major}.{int(minor) + 1}.0"


def section(text: str, heading: str) -> str:
    """The text below `heading`, up to the next heading, its lines joined."""
    return re.split(r"\n#+ ", text.split(heading + "\n", 1)[1], maxsplit=1)[0].replace("\n", " ")


@pytest.mark.parametrize("host, mentions, heading", [
    ("hermes", "`skillchecker eval trigger`", "### Run eval trigger in CI"),
    ("copilot", "`eval trigger --host copilot`", "### Run eval trigger for Copilot CLI in CI"),
])
def test_the_example_names_the_first_release_with_its_host(host, mentions, heading):
    """The release the example and the README tell users to pin: the oldest CHANGELOG release
    that adds the command, or for the copilot host, `--host copilot`."""
    first = f"skillchecker {first_release(mentions)}"
    header = [line for line in EXAMPLES[host][0].read_text(encoding="utf-8").splitlines() if line.startswith("#")]
    assert first in " ".join(line.lstrip("# ") for line in header)
    assert first in section((ROOT / "README.md").read_text(encoding="utf-8"), heading)
