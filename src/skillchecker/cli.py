"""Command line: skillchecker lint PATH... [--hosts h1,h2] [--format FORMAT] [--fail-on LEVEL]."""
import argparse
import itertools
import os
import posixpath
import sys
from dataclasses import replace
from pathlib import Path

from . import baseline
from .config import CONFIG_NAME, ConfigError, load_config, load_profiles
from .emit import EMITTERS, azure_error, github_error, plain
from .engine import lint
from .files import inside
from .model import Finding, Severity

# --fail-on LEVEL: the severities that make the exit code 1.
FAIL_ON = {
    "error": frozenset({Severity.ERROR}),
    "warning": frozenset({Severity.ERROR, Severity.WARNING}),
    "info": frozenset(Severity),
    "never": frozenset(),
}


def run(root: Path, hosts: list[str] | None = None, config: Path | None = None) -> list[Finding]:
    """Lint `root` for the selected hosts (default: the config's), after the baseline.
    Finding paths are relative to `root`."""
    if not root.is_dir():
        raise ConfigError(f"{root}: not a directory")
    cfg = load_config(root, config)
    if hosts:
        cfg = replace(cfg, hosts=tuple(hosts))
    if not cfg.hosts:
        raise ConfigError("no hosts selected: pass --hosts or set 'hosts' in the config")
    profiles = load_profiles(list(cfg.host_dirs), cfg.data_root)
    unknown = [h for h in cfg.hosts if h not in profiles]
    if unknown:
        raise ConfigError(f"unknown hosts {unknown}; known: {sorted(profiles)}")
    findings = lint(root, cfg, profiles)
    if cfg.baseline is None:
        return findings
    return baseline.apply(findings, root, cfg.baseline, cfg.data_root)


def _under(root: Path, finding: Finding) -> Finding:
    """Prefix the root as given, so the path is relative to the working directory, as CI
    annotations need. The fingerprint stays root-relative, so a baseline does not depend on it.
    A baseline next to a shared config is '../' from the root; normpath folds that away."""
    return replace(finding, path=posixpath.normpath(f"{root.as_posix()}/{finding.path}"))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="skillchecker", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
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
    args = parser.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        # CI logs are UTF-8 whatever the code page; a byte of a non-UTF-8 file name prints
        # as an escape.
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    hosts = [h.strip() for h in args.hosts.split(",") if h.strip()] if args.hosts else None
    findings: list[Finding] = []
    try:
        # Each root applies its own config: a file under two roots would get two verdicts.
        for (a, real_a), (b, real_b) in itertools.combinations(
                [(p, os.path.realpath(p)) for p in args.paths], 2):
            if inside(real_a, real_b) or inside(real_b, real_a):
                raise ConfigError(f"{a} and {b} overlap; lint each directory once")
        for root in args.paths:
            findings += [_under(root, f) for f in run(root, hosts, args.config)]
    except ConfigError as exc:
        # The message can quote file names and config text from the checkout.
        error = {"github": github_error, "azure": azure_error}.get(args.format)
        print(error(f"skillchecker: {exc}") if error else plain(f"skillchecker: {exc}"),
              file=sys.stderr)
        return 2
    # A shared config's baseline is read once per root; report each of its findings once.
    # Roots do not overlap, so no other two findings share a path.
    findings = sorted({f.sort_key(): f for f in findings}.values(), key=Finding.sort_key)
    sys.stdout.write(EMITTERS[args.format](findings))
    return 1 if any(f.severity in FAIL_ON[args.fail_on] for f in findings) else 0
