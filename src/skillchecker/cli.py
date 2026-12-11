"""Command line: skillchecker lint PATH... [--hosts h1,h2] [--format FORMAT] [--fail-on LEVEL],
skillchecker baseline migrate PATH... [--hosts h1,h2] [--config FILE],
skillchecker baseline write PATH... --reason TEXT [--hosts h1,h2] [--config FILE] [--force],
skillchecker eval trigger ... (see skillchecker eval trigger --help), and
skillchecker security --judge ... (see skillchecker security --help)."""
import argparse
import itertools
import os
import posixpath
import sys
from collections import Counter
from collections.abc import Callable
from dataclasses import replace
from functools import partial
from importlib import metadata
from pathlib import Path

from . import baseline
from .config import CONFIG_NAME, ConfigError, load_config, load_profiles
from .emit import EMITTERS, azure_error, github_error, plain
from .engine import lint
from .model import Finding, RepoConfig, Severity, Summary

# --fail-on LEVEL: the severities that make the exit code 1.
FAIL_ON = {
    "error": frozenset({Severity.ERROR}),
    "warning": frozenset({Severity.ERROR, Severity.WARNING}),
    "info": frozenset(Severity),
    "never": frozenset(),
}


class _Version(argparse.Action):
    """--version, reading the package metadata only when given: lint and --help do not need it."""

    def __init__(self, option_strings, dest, **kwargs):
        super().__init__(option_strings, dest, nargs=0, default=argparse.SUPPRESS,
                         help="show the installed version and exit")

    def __call__(self, parser, namespace, values, option_string=None):
        print(f"{parser.prog} {metadata.version('skillchecker')}")
        parser.exit()


def run(root: Path, hosts: list[str] | None = None, config: Path | None = None) -> list[Finding]:
    """Lint `root` for the selected hosts (default: the config's), after the baseline.
    Finding paths are relative to `root`."""
    findings, cfg, _ = _lint(root, hosts, config)
    if cfg.baseline is None:
        return findings
    return baseline.apply(findings, root, (config or root / CONFIG_NAME).parent, cfg.baseline,
                          cfg.data_root)


def _lint(root: Path, hosts: list[str] | None,
          config: Path | None) -> tuple[list[Finding], RepoConfig, Counter[str]]:
    """Lint `root` as run() does, before the baseline; the config it applied; and the files of
    each kind it checked."""
    _check_directory(root)
    cfg = load_config(root, config)
    if hosts:
        cfg = replace(cfg, hosts=tuple(hosts))
    if not cfg.hosts:
        raise ConfigError("no hosts selected: pass --hosts or set 'hosts' in the config")
    profiles = load_profiles(list(cfg.host_dirs), cfg.data_root)
    unknown = [h for h in cfg.hosts if h not in profiles]
    if unknown:
        raise ConfigError(f"unknown hosts {unknown}; known: {sorted(profiles)}")
    unknown = [h for h in cfg.host_roots if h not in profiles]
    if unknown:
        raise ConfigError(f"{config or root / CONFIG_NAME}: host-roots: unknown host "
                          f"{unknown[0]!r}; known: {sorted(profiles)}")
    findings, checked = lint(root, cfg, profiles)
    return findings, cfg, checked


def _check_directory(root: Path) -> None:
    # Not Path.is_dir, which before Python 3.14 raises for a name too long for the OS.
    if not os.path.isdir(root):
        raise ConfigError(f"{root}: not a directory")


def _identities(path: Path) -> list[tuple[int, int]]:
    """(device, inode) of the directory and of each directory above it; empty if it cannot be
    read, as when a root changes after _no_overlap checked it. Not path strings: on a
    case-insensitive volume pkg and PKG are one directory."""
    try:
        real = Path(os.path.realpath(path))
    except ValueError:  # a path longer than Windows allows
        return []
    try:
        # One at a time: for a path too deep for the OS the root's own lookup fails first.
        stats = map(os.stat, itertools.chain((real,), real.parents))
        return [(st.st_dev, st.st_ino) for st in stats]
    except (OSError, ValueError):
        return []


def _under(root: Path, finding: Finding) -> Finding:
    """Prefix the root as given, so the path is relative to the working directory, as CI
    annotations need. The fingerprint stays as made, so a baseline does not depend on it.
    A baseline next to a shared config is '../' from the root; normpath folds that away. One
    with no path from the root is absolute and stays so."""
    return replace(finding, path=posixpath.normpath((root / finding.path).as_posix()))


def _no_overlap(paths: list[Path]) -> None:
    """Each root applies its own config: a file under two roots would get two verdicts. A root
    that is not a directory is named as such first: realpath, which the comparison uses, folds
    '..' names the OS may not open, and a file is in the directory that holds it."""
    for path in paths:
        _check_directory(path)
    for (a, ids_a), (b, ids_b) in itertools.combinations([(p, _identities(p)) for p in paths], 2):
        if ids_a and ids_b and (ids_a[0] in ids_b or ids_b[0] in ids_a):
            raise ConfigError(f"{a} and {b} overlap; lint each directory once")


Runs = list[tuple[Path, list[Finding]]]  # each root and its findings before the baseline


def _by_baseline(paths: list[Path], hosts: list[str] | None, config: Path | None,
                 need: bool) -> list[tuple[Path, Path, Path | None, Runs]]:
    """For each baseline, keyed as lint keys them (a shared config's baseline once for all
    roots, a root's own apart): the last root that reads it, its path, where it must be (as
    config.read_text's `within`), and the roots that read it. With `need`, a root whose config
    names no baseline is an error."""
    _no_overlap(paths)
    baselines: dict[tuple, tuple[Path, Path, Path | None, Runs]] = {}
    for root in paths:
        found, cfg, _ = _lint(root, hosts, config)
        if cfg.baseline is None and need:
            raise ConfigError(f"{config or root / CONFIG_NAME}: names no baseline; add "
                              "'baseline: FILE' to it")
        if cfg.baseline is not None:
            key = (os.path.abspath(cfg.baseline), cfg.data_root)
            runs = baselines[key][3] if key in baselines else []
            baselines[key] = (root, cfg.baseline, cfg.data_root, runs)
            runs.append((root, found))
    return list(baselines.values())


def _shown(root: Path, path: Path) -> str:
    """The baseline's path as the command's output names it: from the working directory."""
    return posixpath.normpath((root / baseline._relative(path, root)).as_posix())


def _put_back(done: list[tuple[str, Callable[[], None]]], exc: BaseException) -> str:
    """Undo each write in `done`, (name, undo) in the order written: the last first, and every
    one tried. Returns the files not put back, as "not put back: name (why), ...", or "" when
    each was. `exc` stopped the command: unless it is a ConfigError, whose message the caller
    extends, they are printed here, since `exc` is raised as it is."""
    kept = []
    for shown, undo in reversed(done):
        try:
            undo()
        except (ConfigError, OSError) as undone:
            why = undone if isinstance(undone, ConfigError) else \
                undone.strerror or type(undone).__name__
            kept.append(f"{shown} ({why})")
    if not kept:
        return ""
    names = f"not put back: {', '.join(kept)}"
    if not isinstance(exc, ConfigError):
        print(plain(f"skillchecker: {names}"), file=sys.stderr)
    return names


def _migrate(paths: list[Path], hosts: list[str] | None, config: Path | None) -> int:
    """skillchecker baseline migrate: each baseline is rewritten once, from the findings of
    every root that reads it, after every baseline is checked. Then lint runs again: a
    baseline that a linted file, a link or the config reads can change their findings. On any
    failure each file is put back as it was. Exit 1 while a v1 entry is left."""
    from . import migrate  # only this command needs it

    before = _by_baseline(paths, hosts, config, need=False)
    plans = [(root, path, *migrate.migrate(root, path, within, [
                 [_under(r, f) for f in found] for r, found in runs]))
             for root, path, within, runs in before]
    done: list[tuple[str, migrate.Plan]] = []
    try:
        for root, path, _, plan in plans:
            if plan is not None:
                try:
                    migrate.write(plan)
                except OSError as exc:
                    raise ConfigError(f"{baseline._relative(path, root)}: cannot write it "
                                      f"({exc.strerror or type(exc).__name__})") from None
                done.append((_shown(root, path), plan))
        if done:
            try:
                after = _by_baseline(paths, hosts, config, need=False)
            except ConfigError as exc:
                raise ConfigError(f"with the rewritten baseline, lint fails: {exc}") from None
            old, new = (Counter((r, f) for *_, runs in run for r, found in runs for f in found)
                        for run in (before, after))
            if old != new:
                added = new - old
                root, f = next(iter(added or old - new))
                f = _under(root, f)
                where = f"{f.path}:{f.line}" if f.line is not None else f.path
                raise ConfigError(f"with the rewritten baseline, lint reports other findings: "
                                  f"{'now' if added else 'no longer'} {f.id} at {where}; a "
                                  "linted file, a link or the config reads the baseline, or the "
                                  "tree changed while migrate ran")
    except BaseException as exc:
        kept = _put_back([(shown, partial(migrate.undo, plan)) for shown, plan in done], exc)
        if not isinstance(exc, ConfigError):
            raise
        if kept:
            raise ConfigError(f"{exc}; and {kept}") from None
        raise ConfigError(f"{exc}; left as it was") from None
    left = False
    for root, path, outcomes, _ in plans:
        for o in outcomes:
            print(plain(f"{_shown(root, path)}:{o.entry.line}: entry {o.entry.position}: "
                        f"{o.text}"))
            left = left or o.left
    return 1 if left else 0


def _write(paths: list[Path], hosts: list[str] | None, config: Path | None, reason: str,
           force: bool) -> int:
    """skillchecker baseline write: each baseline gets an entry for each finding of every
    root that reads it, after every baseline is checked. Then lint runs again: the new files
    change the tree, so a baseline that a linted file, a link or the config reads can give
    findings of its own. On any failure each file is put back as it was, unless it changed
    since it was written."""
    from . import writer  # only this command needs it

    if not reason.strip():
        raise ConfigError("--reason is blank; say why the findings are accepted")
    plans = [writer.plan(_shown(root, path), path, within, runs, reason, force)
             for root, path, within, runs in _by_baseline(paths, hosts, config, need=True)]
    done = []
    try:
        for plan in plans:
            try:
                writer.write(plan)
            except OSError as exc:
                raise ConfigError(f"{plan.rel}: cannot write it "
                                  f"({exc.strerror or type(exc).__name__})") from None
            done.append(plan)
        try:
            left, _ = _lint_all(paths, hosts, config)
        except ConfigError as exc:
            raise ConfigError(f"with the new baseline, lint fails: {exc}") from None
        if left:
            f = left[0]
            where = f"{f.path}:{f.line}" if f.line is not None else f.path
            raise ConfigError(f"with the new baseline, lint still reports {len(left)} "
                              f"finding{'s' * (len(left) > 1)}, such as {f.id} at {where}: a "
                              "linted file, a link or the config reads the baseline; name "
                              "another file")
    except BaseException as exc:
        kept = _put_back([(plan.rel, partial(writer.undo, plan)) for plan in done], exc)
        if not isinstance(exc, ConfigError):
            raise
        if kept:
            raise ConfigError(f"{exc}; and {kept}") from None
        raise ConfigError(f"{exc}; nothing written" if done else str(exc)) from None
    for plan in plans:
        count = f"{plan.count} entr{'y' if plan.count == 1 else 'ies'}"
        print(plain(f"{plan.rel}: {'unchanged, ' if plan.unchanged else 'wrote '}{count}"))
    return 0


def _lint_all(paths: list[Path], hosts: list[str] | None,
              config: Path | None) -> tuple[list[Finding], Summary]:
    """The findings `lint` reports for `paths`, after each baseline, sorted; and what it
    checked."""
    _no_overlap(paths)
    findings: list[Finding] = []
    # Over every root: files per kind, and hosts and packs as ordered sets.
    files: dict[str, int] = {}
    hosts_run: dict[str, None] = {}
    packs: dict[str, None] = {}
    accepted = 0
    # A shared config's baseline (--config) holds entries for the findings of every root.
    # It is read once, and its entries are reported once, with a path from the last root:
    # an entry is unused only if no root has its finding. A root's own
    # config names a baseline in that root (data_root), which no other root reads.
    baselines: dict[tuple, tuple[Path, baseline.Baseline, dict[str, int | None]]] = {}
    for root in paths:
        found, cfg, checked = _lint(root, hosts, config)
        for kind in cfg.kinds:  # YAML may read a kind name as a number or a date
            files[str(kind)] = files.get(str(kind), 0) + checked[kind]
        hosts_run.update(dict.fromkeys(cfg.hosts))
        packs.update(dict.fromkeys(cfg.packs))
        if cfg.baseline is not None:
            key = (os.path.abspath(cfg.baseline), cfg.data_root)
            if key not in baselines:
                baselines[key] = (root, baseline.read(root, cfg.baseline, cfg.data_root), {})
            _, base, matched = baselines[key]
            baselines[key] = (root, base, matched)
            baseline.measure(found, matched)
            kept = base.hide(found)
            accepted += len(found) - len(kept)
            found = kept
        findings += [_under(root, f) for f in found]
    for root, base, matched in baselines.values():
        home = (config or root / CONFIG_NAME).parent
        findings += [_under(root, f) for f in base.reports(root, home, matched)]
    findings.sort(key=Finding.sort_key)
    return findings, Summary(files, tuple(hosts_run), tuple(packs), accepted)


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    for stream in (sys.stdout, sys.stderr):
        # CI logs are UTF-8 whatever the code page; a byte of a non-UTF-8 file name prints
        # as an escape.
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    if argv[:1] == ["eval"]:
        # Imported only here: lint never loads the model-call layer, reads no key, calls no model.
        from .llm.trigger import main as eval_main
        return eval_main(argv[1:])
    if argv[:1] == ["security"]:
        from .llm.judge import main as security_main
        return security_main(argv[1:])
    parser = argparse.ArgumentParser(prog="skillchecker", description=__doc__)
    parser.add_argument("--version", action=_Version)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("eval", help="evaluate skills with a model; see skillchecker eval "
                                     "trigger --help")
    commands.add_parser("security", help="ask a model whether each SKILL.md is malicious "
                                         "(preview); see skillchecker security --help")
    cmd = commands.add_parser("lint", help="lint one or more directory trees")
    cmd.add_argument("paths", nargs="+", type=Path, metavar="PATH",
                     help=f"directory to lint; each one is a root with its own {CONFIG_NAME}")
    cmd.add_argument("--hosts", help="comma-separated host profiles, e.g. spec,claude-code")
    cmd.add_argument("--format", choices=list(EMITTERS), default="text")
    cmd.add_argument("--config", type=Path,
                     help=f"config file for every PATH (default: PATH/{CONFIG_NAME} if present)")
    cmd.add_argument("--fail-on", choices=list(FAIL_ON), default="error",
                     help="exit 1 when a finding has this severity or a higher one "
                          "(default: error)")
    base_cmd = commands.add_parser("baseline", help="work on the baseline the config names")
    base_cmds = base_cmd.add_subparsers(dest="action", required=True)
    migrate_cmd = base_cmds.add_parser(
        "migrate", help="rewrite entries with a fingerprint of 0.8.0 or before to the new "
                        "fingerprints, when those hide the same findings; list the rest")
    migrate_cmd.add_argument("paths", nargs="+", type=Path, metavar="PATH",
                             help="each root that lint reads, as for lint")
    migrate_cmd.add_argument("--hosts", help="as for lint")
    migrate_cmd.add_argument("--config", type=Path, help="as for lint")
    write_cmd = base_cmds.add_parser(
        "write", help="write a baseline that hides every finding the run has now, one entry "
                      "per finding")
    write_cmd.add_argument("paths", nargs="+", type=Path, metavar="PATH",
                           help="each root that lint reads, as for lint")
    write_cmd.add_argument("--hosts", help="as for lint")
    write_cmd.add_argument("--config", type=Path, help="as for lint")
    write_cmd.add_argument("--reason", required=True,
                           help="the reason every entry gets: why these findings are accepted")
    write_cmd.add_argument("--force", action="store_true",
                           help="replace a baseline that holds other entries, and their reasons")
    args = parser.parse_args(argv)
    hosts = [h.strip() for h in args.hosts.split(",") if h.strip()] if args.hosts else None
    if args.command == "baseline":
        try:
            if args.action == "write":
                return _write(args.paths, hosts, args.config, args.reason, args.force)
            return _migrate(args.paths, hosts, args.config)
        except ConfigError as exc:
            print(plain(f"skillchecker: {exc}"), file=sys.stderr)
            return 2
    try:
        findings, summary = _lint_all(args.paths, hosts, args.config)
    except ConfigError as exc:
        # The message can quote file names and config text from the checkout.
        error = {"github": github_error, "azure": azure_error}.get(args.format)
        print(error(f"skillchecker: {exc}") if error else plain(f"skillchecker: {exc}"),
              file=sys.stderr)
        return 2
    sys.stdout.write(EMITTERS[args.format](findings, summary))
    return 1 if any(f.severity in FAIL_ON[args.fail_on] for f in findings) else 0
