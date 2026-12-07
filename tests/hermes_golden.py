"""Record what the pinned Hermes Agent renders for the trees in tests/hermes_cases.py.

Run it with an interpreter that has Hermes's dependencies installed, on a git repository of
NousResearch/hermes-agent that holds HERMES_COMMIT:

    python tests/hermes_golden.py --hermes-src ../hermes-agent

It writes one JSON file per case to tests/fixtures/hermes-index/: the SKILL.md files that
agent.skill_utils.iter_skill_index_files and iter_project_skill_files yield (paths below the
skills root), and the text agent.prompt_builder.build_skills_system_prompt returns. Hermes runs
from a fresh export of the pinned commit, made by the same code as the quarantine scan's
(src/skillchecker/llm/hermes_source.py, loaded by its path), so no working-tree change or stale
bytecode in the repository can change the output. Each case runs in its own process, with a
fresh HERMES_HOME and HOME, from a project directory whose .agents/skills holds the tree and
which the config trusts. The Hermes process imports nothing from skillchecker: the files record
Hermes's own output, which tests/test_hermes_index.py compares with ours.
"""
import argparse
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from hermes_cases import CASES, HERMES_COMMIT, ROOT_NAME, build  # noqa: E402

OUT = HERE / "fixtures" / "hermes-index"


def _load_hermes_source():
    path = HERE.parent / "src" / "skillchecker" / "llm" / "hermes_source.py"
    spec = importlib.util.spec_from_file_location("hermes_source", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# Runs in the child process, from the project directory, with the export first on sys.path. It
# refuses to run when any Hermes module it loaded comes from somewhere else, such as an
# installed copy of Hermes.
_CHILD = r"""
import json, os, sys
from pathlib import Path
src = os.path.realpath(sys.argv[1])
sys.path.insert(0, src)
from agent.prompt_builder import build_skills_system_prompt
from agent.skill_utils import get_project_skills_dirs, iter_project_skill_files, iter_skill_index_files
import agent.prompt_builder, agent.skill_utils, tools.skills_guard
for module in (agent.prompt_builder, agent.skill_utils, tools.skills_guard):
    if not os.path.realpath(module.__file__).startswith(src + os.sep):
        sys.exit(f"{module.__name__} was loaded from {module.__file__}, not from {src}")
if any(name == "skillchecker" or name.startswith("skillchecker.") for name in sys.modules):
    sys.exit("skillchecker was imported")
roots = get_project_skills_dirs()
if len(roots) != 1:
    sys.exit(f"expected one trusted project skills directory, found {roots}")
root = roots[0]
rel = lambda paths: [p.relative_to(root).as_posix() for p in paths]
json.dump({"index_files": rel(iter_skill_index_files(root, "SKILL.md")),
           "project_files": rel(iter_project_skill_files(root)),
           "prompt": build_skills_system_prompt()}, sys.stdout)
"""


def _hermes_code(path: str) -> bool:
    """The files of the pinned commit Hermes runs from: all but its tests and its website."""
    return not path.startswith(("tests/", "website/"))


def record(src: Path, files: dict) -> dict:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        project, home = tmp / "project", tmp / "home"
        (project / ".git").mkdir(parents=True)
        build(files, project / ".agents" / ROOT_NAME)
        (home / ".hermes").mkdir(parents=True)
        (home / ".hermes" / "config.yaml").write_text(
            f"skills:\n  trusted_project_dirs: [{json.dumps(str(project.resolve()))}]\n", encoding="utf-8")
        env = {"PATH": os.environ.get("PATH", ""), "HOME": str(home), "HERMES_HOME": str(home / ".hermes"),
               "PYTHONDONTWRITEBYTECODE": "1"}
        if os.name == "nt":
            env["SYSTEMROOT"] = os.environ.get("SYSTEMROOT", "")
        done = subprocess.run([sys.executable, "-I", "-B", "-c", _CHILD, str(src)], cwd=project,
                              env=env, capture_output=True, text=True, encoding="utf-8")
        if done.returncode != 0:
            sys.exit(f"Hermes failed:\n{done.stderr}")
        return json.loads(done.stdout)


def main() -> None:
    parser = argparse.ArgumentParser(description="Record the pinned Hermes skill index for each case.")
    parser.add_argument("--hermes-src", type=Path, required=True,
                        help=f"a NousResearch/hermes-agent git repository that holds {HERMES_COMMIT}")
    parser.add_argument("--out", type=Path, default=OUT)
    args = parser.parse_args()
    hermes_source = _load_hermes_source()
    if hermes_source.HERMES_COMMIT != HERMES_COMMIT:
        sys.exit(f"the scan is pinned to {hermes_source.HERMES_COMMIT}, the cases to {HERMES_COMMIT}")
    try:
        hermes = hermes_source.HermesSource.at_pin(args.hermes_src)
    except hermes_source.HermesIndexError as exc:
        sys.exit(str(exc))
    args.out.mkdir(parents=True, exist_ok=True)
    with hermes.exported(_hermes_code) as src:
        for name, files in CASES.items():
            golden = {"hermes_commit": HERMES_COMMIT, **record(src, files)}
            path = args.out / f"{name}.json"
            path.write_text(json.dumps(golden, indent=2, ensure_ascii=True) + "\n", encoding="utf-8")
            print(f"{path}: {len(golden['project_files'])} of {len(golden['index_files'])} skills listed")


if __name__ == "__main__":
    main()
