"""MCP server configurations: the security pack's unpinned launcher and literal credential
rules and the copilot host's all-tools rules (docs/mcp-config.md)."""
import base64
import json
import os
import posixpath

import pytest

from helpers import needs_symlinks
from skillchecker.cli import main, run
from skillchecker.config import ConfigError
from skillchecker.emit import EMITTERS

PACK = {"version": 1, "rule-packs": ["security"]}
UNPINNED = "security.mcp-unpinned-package"


def _servers(**servers) -> str:
    return json.dumps({"mcpServers": servers}, indent=2)


def _stdio(command: str, *args: str) -> dict:
    return {"command": command, "args": list(args)}


def _pack(root, hosts=("spec",)):
    return [(f.id, f.path, f.line, f.message) for f in run(root, list(hosts))
            if f.id == UNPINNED]


def _unpinned_details(tree, command, args):
    root = tree({".mcp.json": _servers(s=_stdio(command, *args)), ".skillchecker.yaml": PACK})
    return [message.split(": ", 1)[1] for *_, message in _pack(root)]


@pytest.mark.parametrize("command, args, shown", [
    ("npx", ["-y", "some-mcp"], "npx some-mcp"),
    ("npx", ["some-mcp@latest"], "npx some-mcp@latest"),
    ("npx", ["-y", "@scope/some-mcp@^1.2.0", "serve"], "npx @scope/some-mcp@^1.2.0"),
    ("npx", ["-y", "-p", "some-mcp", "some-bin"], "npx some-mcp"),
    ("npx", ["--yes", "--package=some-mcp@next", "--", "some-bin"], "npx some-mcp@next"),
    ("npx", ["--registry", "https://registry.example", "some-mcp"], "npx some-mcp"),
    ("npx", ["-y", "alias@npm:some-mcp@~1.0.0"], "npx alias@npm:some-mcp@~1.0.0"),
    ("npx", ["-y", "github:owner/some-mcp"], "npx github:owner/some-mcp"),
    ("npx", ["owner/some-mcp", "serve"], "npx owner/some-mcp"),
    ("/usr/local/bin/npx", ["-y", "some-mcp"], "npx some-mcp"),
    ("npx.cmd", ["-y", "some-mcp"], "npx some-mcp"),
    ("npm", ["exec", "--", "some-mcp"], "npm exec some-mcp"),
    ("npm", ["x", "some-mcp"], "npm x some-mcp"),
    # npm reads its options up to '--', also after the first positional argument.
    ("npm", ["exec", "some-bin", "--package=some-mcp"], "npm exec some-mcp"),
    ("uvx", ["some-mcp"], "uvx some-mcp"),
    ("uvx", ["some-mcp@latest", "serve"], "uvx some-mcp@latest"),
    ("uvx", ["--from", "some-mcp", "some-bin"], "uvx some-mcp"),
    ("uvx", ["--from", "some-mcp[extra]>=1.0", "some-bin"], "uvx some-mcp[extra]>=1.0"),
    ("uvx", ["--from", "some-mcp==1.*", "some-bin"], "uvx some-mcp==1.*"),
    ("uvx", ["--python", "3.12", "--with", "helper-lib", "some-mcp==1.0.0"], "uvx helper-lib"),
    ("uvx", ["-p", "3.12", "-w", "helper-lib~=2.1", "some-mcp@1.0.0"], "uvx helper-lib~=2.1"),
    ("uvx", ["--with=helper-lib", "some-mcp==1.0.0"], "uvx helper-lib"),
    ("uvx", ["--from", "git+https://github.com/owner/some-mcp", "some-bin"],
     "uvx git+https://github.com/owner/some-mcp"),
    ("uv", ["tool", "run", "some-mcp"], "uv tool run some-mcp"),
    # uv reads a short option's value attached, and --with as a list split at commas.
    ("uvx", ["-whelper-lib", "some-mcp==1.0.0"], "uvx helper-lib"),
    ("uvx", ["--with", "helper-lib==1.0,other-lib", "some-mcp==1.0.0"], "uvx other-lib"),
    # PEP 508 allows parentheses around the specifiers.
    ("uvx", ["--from", "some-mcp (>=1.0)", "some-bin"], "uvx some-mcp (>=1.0)"),
    ("uvx", ["--from", "some-mcp>=1.0,", "some-bin"], "uvx some-mcp>=1.0,"),
    ("npx", ["-y", "github:owner/some-mcp#path:/server"], "npx github:owner/some-mcp#***"),
    ("npx", ["-y", "github:owner/some-mcp#"], "npx github:owner/some-mcp#***"),
    ("npx", ["-y", "github:owner/some-mcp#semver:^1.0"], "npx github:owner/some-mcp#***"),
    ("npx", ["-y", "alias@github:owner/some-mcp"], "npx alias@github:owner/some-mcp"),
    # Options npx and npm read as flags before the package.
    ("npx", ["--yes", "--prefer-offline", "some-mcp"], "npx some-mcp"),
    # uv reads a list's requirement whose name starts with a digit too.
    ("uvx", ["--with", "helper-lib==1.0,3to2", "some-mcp==1.0.0"], "uvx 3to2"),
    # npm reads a version of four numbers as a tag, and an empty one as any version.
    ("npx", ["-y", "some-mcp@1.2.3.4"], "npx some-mcp@1.2.3.4"),
    ("npx", ["-y", "some-mcp@"], "npx some-mcp@"),
    ("npx", ["-y", "@scope/some-mcp@"], "npx @scope/some-mcp@"),
    # npm reads a documented option's value, also after '--' ends its options.
    ("npm", ["exec", "--allow-scripts", "esbuild", "--", "some-mcp"], "npm exec some-mcp"),
    # The user and password of a Git URL are not shown.
    ("uvx", ["--from", "git+https://user:secret@example.org/some-mcp.git", "some-bin"],
     "uvx git+https://***@example.org/some-mcp.git"),
    ("uvx", ["--from", "git+https://user:p@ss@example.org/some-mcp.git", "some-bin"],
     "uvx git+https://***@example.org/some-mcp.git"),
    # Nor are its query and a fragment, which can hold a token.
    ("uvx", ["--from", "git+https://example.org/some-mcp.git?access_token=secret", "some-bin"],
     "uvx git+https://example.org/some-mcp.git?***"),
    ("npx", ["-y", "git+https://example.org/some-mcp.git?a=secret#path:/token=secret"],
     "npx git+https://example.org/some-mcp.git?***#***"),
    ("npx", ["-y", "github:owner/some-mcp?access_token=secret"], "npx github:owner/some-mcp?***"),
    ("npx", ["-y", "alias@gitlab:owner/some-mcp?t=secret#path:/s"],
     "npx alias@gitlab:owner/some-mcp?***#***"),
    # A URL parser drops tabs and line breaks, so they do not end what is masked.
    ("uvx", ["--from", "git+https://example.org/some-mcp?access_\ntoken=secret", "some-bin"],
     "uvx git+https://example.org/some-mcp?***"),
    ("uvx", ["--from", "git+https://user:se\rcret@example.org/some-mcp.git", "some-bin"],
     "uvx git+https://***@example.org/some-mcp.git"),
    ("npx", ["-y", "git+https://example.org/some-mcp.git#path:/a\tsecret"],
     "npx git+https://example.org/some-mcp.git#***"),
    # uv reads a command as an interpreter only when a version request follows the name, and
    # by an implementation's long name only: these are packages.
    ("uvx", ["python-lsp-server"], "uvx python-lsp-server"),
    ("uvx", ["pypy-tools"], "uvx pypy-tools"),
    ("uvx", ["cp312"], "uvx cp312"),
    # uv refuses a pre-release of a major version alone, so this is a package too.
    ("uvx", ["python3rc1"], "uvx python3rc1"),
    ("uvx", ["--from", "python3rc1", "some-bin"], "uvx python3rc1"),
    # uv reads a variant only right after a digit, so these are packages.
    ("uvx", ["python3.13rct"], "uvx python3.13rct"),
    ("uvx", ["--from", "pypy3.10bt", "some-bin"], "uvx pypy3.10bt"),
    # uv refuses a post- or dev-release in a bare version, so this is a package too.
    ("uvx", ["python3.13.post1"], "uvx python3.13.post1"),
    # uv reads a `--from` value as an interpreter request too: only `--with` installs here.
    ("uvx", ["--from", "cpython3.12", "--with", "helper-lib", "some-bin"], "uvx helper-lib"),
    # npm reads a following false as a flag's value, and the last value of an option: usage
    # is off.
    ("npm", ["exec", "--usage", "false", "some-mcp"], "npm exec some-mcp"),
    ("npm", ["exec", "--usage", "--usage=false", "--package=some-mcp", "--", "some-bin"],
     "npm exec some-mcp"),
    # Its aliases set the same setting, and --no-<setting> turns it off.
    ("npm", ["exec", "-h", "--usage=false", "--package=some-mcp", "--", "some-bin"],
     "npm exec some-mcp"),
    ("npm", ["exec", "some-mcp", "--usage", "--no-usage"], "npm exec some-mcp"),
    ("npx", ["--version", "--no-version", "some-mcp"], "npx some-mcp"),
    # npx reads a value after each --no- option it does not know as Boolean, as after --no.
    ("npx", ["--usage", "--no-usage", "true", "some-mcp"], "npx some-mcp"),
    ("npx", ["--versions", "--no-versions", "true", "some-mcp"], "npx some-mcp"),
    # nopt drops each `no-` of an option's name and turns its value over for each one, so a
    # later `--no-no-usage=false` turns usage off.
    ("npm", ["exec", "--usage", "--no-no-usage=false", "--package=some-mcp", "--", "some-bin"],
     "npm exec some-mcp"),
    ("npx", ["-v", "--no-no-version=false", "some-mcp"], "npx some-mcp"),
    ("npm", ["exec", "--usage", "--no-no-no-usage", "some-mcp"], "npm exec some-mcp"),
    # npx reads the argument after any `--no-` option as its value, and nopt a `no-` in any case.
    ("npx", ["--package=some-mcp", "--no-no-usage", "false", "--", "some-bin"], "npx some-mcp"),
    ("npx", ["--no-no-usage", "false", "some-mcp"], "npx some-mcp"),
    ("npm", ["exec", "--usage", "--NO-no-usage=false", "--package=some-mcp", "--", "some-bin"],
     "npm exec some-mcp"),
    # After `--` an argument is no option, whatever it spells.
    ("npm", ["exec", "--", "--no-no-usage"], "npm exec --no-no-usage"),
    # nopt and npx read a long option after one dash too.
    ("npx", ["-no-usage", "some-mcp"], "npx some-mcp"),
    ("npm", ["exec", "-h", "-no-usage", "--package=some-mcp", "--", "some-bin"],
     "npm exec some-mcp"),
    ("npm", ["exec", "--no-no-usage", "-usage=false", "--package=some-mcp", "--", "some-bin"],
     "npm exec some-mcp"),
    ("npm", ["exec", "-usage", "false", "some-mcp"], "npm exec some-mcp"),
    # npx reads no value after a flag (npx-cli.js): `false` is the package, and the rest is its.
    ("npx", ["--yes", "false", "--package=some-mcp@1.2.3"], "npx false"),
    # npx expands --no to --no-yes, which it reads as an option with a value.
    ("npx", ["--no", "false", "some-mcp"], "npx some-mcp"),
    # npm's install-script switches, which the npm exec page lists as Boolean.
    ("npm", ["exec", "--strict-allow-scripts", "some-mcp"], "npm exec some-mcp"),
    ("npx", ["--dangerously-allow-all-scripts", "some-mcp"], "npx some-mcp"),
    ("npx", ["-y", "github:owner/some-mcp?t=se\ncret"], "npx github:owner/some-mcp?***"),
])
def test_an_unpinned_package_launcher_is_reported(tree, command, args, shown):
    assert _unpinned_details(tree, command, args) == [f"server 's': {shown}"]


@pytest.mark.parametrize("command, args", [
    ("npx", ["-y", "some-mcp@1.2.3"]),
    ("npx", ["-y", "@scope/some-mcp@1.2.3-rc.1", "serve"]),
    ("npx", ["-y", "-p", "some-mcp@1.2.3", "some-bin"]),
    ("npx", ["--yes", "--package=alias@npm:some-mcp@0.16.9", "--", "some-bin"]),
    ("npx", ["-y", "github:owner/some-mcp#v1.3.0"]),
    ("npx", ["-y", "./local-server"]),
    ("npx", ["-c", "some-bin --flag"]),
    ("npx", []),
    # npx passes what follows the package to it: this --package is the server's own option.
    ("npx", ["-y", "some-mcp@1.2.3", "--package=other"]),
    ("npm", ["exec", "some-bin", "--package=some-mcp@1.2.3", "--", "--package=other"]),
    ("uvx", ["some-mcp==1.0.0", "serve"]),
    ("uvx", ["some-mcp@1.0.0"]),
    ("uvx", ["--from", "some-mcp[extra]==1.0.0", "some-bin"]),
    ("uvx", ["--from", "some-mcp===1.0", "some-bin"]),
    ("uvx", ["--from", "git+https://github.com/owner/some-mcp@3a1b2c4", "some-bin"]),
    ("uvx", ["--from", "./tools/server", "some-bin"]),
    ("uvx", ["python", "-m", "server"]),
    ("uvx", ["python@3.12", "-m", "server"]),
    ("uv", ["run", "--with", "some-mcp", "server.py"]),
    ("node", ["server.js", "some-mcp"]),
    ("npx-wrapper", ["some-mcp"]),
    # npm takes any of its configuration options, most with a value: after one it does not
    # list, the next argument may be its value.
    ("npx", ["--script-shell", "bash", "some-mcp@1.2.3"]),
    ("npm", ["exec", "--allow-scripts", "esbuild", "--", "some-mcp@1.2.3"]),
    ("npm", ["exec", "--loglevel", "warn", "some-mcp@1.2.3"]),
    # Exact versions as npm reads them, loosely.
    ("npx", ["-y", "some-mcp@=v1.2.3"]),
    ("npx", ["-y", "some-mcp@= 1.2.3"]),
    ("npx", ["-y", "alias@npm:some-mcp@1.2.3 "]),
    # Not a registry package: a Git source with a ref, an archive, a folder.
    ("npx", ["-y", "alias@github:owner/some-mcp#v1"]),
    ("npx", ["-y", "github:owner/some-mcp#semver:1.2.3"]),
    ("npx", ["-y", "alias@https://example.org/some-mcp.tgz"]),
    ("npx", ["-y", "alias@file:./server"]),
    ("npx", ["-y", "some-mcp.tgz"]),
    ("uvx", ["--from", "some_mcp-1.0-py3-none-any.whl", "some-bin"]),
    # A host substitution: the version is not in the file.
    ("npx", ["-y", "some-mcp@${VERSION:-1.2.3}"]),
    ("uvx", ["some-mcp==${VERSION}"]),
    # npm reads true or false after a flag as its value.
    ("npm", ["exec", "--yes", "false", "--", "some-mcp@1.2.3"]),
    # uv reads a cluster of short options up to the one that takes a value.
    ("uvx", ["-vp", "3.12", "some-mcp@1.0.0"]),
    # A Python interpreter, and help, are no package.
    ("uvx", ["cpython", "-m", "server"]),
    ("uvx", ["python3.13t", "-m", "server"]),
    ("uvx", ["python3.13d", "-V"]),
    ("uvx", ["python3.13rc1"]),
    # PEP 440 spellings of a pre-release, which uv's version parser takes.
    ("uvx", ["python3.13-rc1"]),
    ("uvx", ["python312.alpha2"]),
    ("uvx", ["Python>=3.12,<3.13"]),
    ("uvx", ["--from", "python>=3.13rc1", "python"]),
    # A specifier's version takes PEP 440's post- and dev-release segments too.
    ("uvx", ["python>=3.13.dev0"]),
    ("uvx", ["--from", "python>=3.12.post1,<3.14", "python"]),
    ("uvx", ["python>=3.12-1"]),
    # A label with no number takes one separator, and the next segment another.
    ("uvx", ["python>=3.13rc..post1"]),
    ("uvx", ["python>=3.13.post..dev0"]),
    ("uvx", ["python>=3.13rc1.post2.dev3"]),
    # uv's specifier parser skips whitespace before an operator.
    ("uvx", ["--from", "python >=3.12", "python"]),
    # uv reads a `--from` value as an interpreter request too, and then runs the command in it.
    ("uvx", ["--from", "cpython3.12", "python"]),
    ("uvx", ["--help", "some-mcp"]),
    # Help or the version inside a cluster of short options prints it and runs nothing.
    ("uvx", ["-vh", "some-mcp"]),
    ("uvx", ["-qV", "some-mcp"]),
    ("uvx", ["-hp3.12", "some-mcp"]),
    # npm reads -h, -H, -?, --help and --usage as usage, which it prints in place of running,
    # and -v, --version and --versions as a request for its version (lib/npm.js).
    ("npm", ["exec", "-h", "--package=some-mcp"]),
    ("npm", ["exec", "-H", "--package=some-mcp"]),
    ("npm", ["exec", "some-mcp", "--help"]),
    ("npm", ["exec", "some-mcp", "-?"]),
    ("npm", ["exec", "some-mcp", "--usage"]),
    # nopt reads a Boolean option with any value but `false` as on.
    ("npm", ["exec", "--usage=1", "some-mcp"]),
    # Another setting turned off leaves usage on.
    ("npm", ["exec", "--usage", "--version=false", "some-mcp"]),
    # --no-usage false turns usage back on, as nopt negates the value.
    ("npx", ["--usage", "--no-usage", "false", "some-mcp"]),
    # Two `no-` cancel: `--no-no-usage` turns usage on.
    ("npm", ["exec", "--no-no-usage", "--package=some-mcp"]),
    ("npx", ["-h", "some-mcp"]),
    ("npm", ["exec", "some-mcp", "--version"]),
    ("npx", ["--package=some-mcp", "-v", "some-bin"]),
    ("npm", ["exec", "some-mcp", "--versions"]),
    # npm reads these as an archive and a folder.
    ("npx", ["-y", "alias@some-mcp.tgz"]),
    ("npx", ["-y", "alias@."]),
    ("npx", ["-y", "github:owner/some-mcp#semver:%3D1.2.3"]),
    # In a PEP 508 URL, a marker starts after whitespace.
    ("uvx", ["--from", "some-mcp @ git+https://example.org/some-mcp;x.git@v1", "some-bin"]),
    # npm does not read an alias of an alias.
    ("npx", ["-y", "a@npm:" * 1100 + "some-mcp"]),
])
def test_a_pinned_or_unread_launch_is_not_reported(tree, command, args):
    assert _unpinned_details(tree, command, args) == []


@pytest.mark.parametrize("args, shown", [
    (["run", "some-mcp"], "some-mcp"),
    (["run", "some-mcp>=1.0", "serve"], "some-mcp>=1.0"),
    (["run", "--spec", "some-mcp", "some-bin"], "some-mcp"),
    (["run", "--spec=git+https://github.com/owner/some-mcp", "some-bin"],
     "git+https://github.com/owner/some-mcp"),
    # Options that take a value: the next argument is the value, not the app.
    (["run", "--python", "3.12", "some-mcp"], "some-mcp"),
    (["run", "-i", "https://pypi.example/simple", "some-mcp"], "some-mcp"),
    # argparse also takes a short option's value attached.
    (["run", "-ihttps://pypi.example/simple", "some-mcp"], "some-mcp"),
    (["run", "--backend", "uv", "--cooldown", "7", "some-mcp"], "some-mcp"),
    (["run", "--no-cache", "--quiet", "some-mcp"], "some-mcp"),
    (["run", "--with", "helper-lib", "some-mcp==1.0.0"], "helper-lib"),
    (["run", "--", "some-mcp"], "some-mcp"),
    # The last --spec is the one pipx reads.
    (["run", "--spec", "some-mcp==1.0.0", "--spec", "some-mcp", "some-bin"], "some-mcp"),
])
def test_pipx_run_of_an_unpinned_package_is_reported(tree, args, shown):
    assert _unpinned_details(tree, "pipx", args) == [f"server 's': pipx run {shown}"]


@pytest.mark.parametrize("args", [
    ["run", "some-mcp==1.0.0"],
    ["run", "--spec", "some-mcp==1.0.0", "some-bin"],
    ["run", "--spec", "git+https://github.com/owner/some-mcp@v1.0", "some-bin"],
    # The app after --spec is a command, not a package.
    ["run", "--spec", "some-mcp==1.0.0", "some-mcp"],
    # A script, a local path, and __pypackages__ install no package.
    ["run", "server.py"],
    ["run", "--path", "some-bin"],
    ["run", "--pypackages", "some-bin"],
    ["run", "https://example.org/server.py"],
    # What follows the app is its own.
    ["run", "some-mcp==1.0.0", "--spec", "other"],
    # Help runs nothing.
    ["run", "--help", "some-mcp"],
    # An option pipx does not document may take the next argument.
    ["run", "--unknown", "some-mcp"],
    ["install", "some-mcp"],
    # The last --spec is the one pipx reads.
    ["run", "--spec", "some-mcp", "--spec", "some-mcp==1.0.0", "some-bin"],
    # With no app, pipx refuses the command.
    ["run", "--spec", "some-mcp"],
    ["run", "--with", "some-mcp"],
])
def test_pipx_run_of_a_pinned_or_unread_package_is_not_reported(tree, args):
    assert _unpinned_details(tree, "pipx", args) == []


@pytest.mark.parametrize("command, args, shown", [
    ("bunx", ["some-mcp"], "bunx some-mcp"),
    ("bunx", ["--bun", "some-mcp@latest", "serve"], "bunx some-mcp@latest"),
    ("bunx", ["-p", "some-mcp", "some-bin"], "bunx some-mcp"),
    ("bunx", ["--package=@scope/some-mcp@^1.0.0", "some-bin"], "bunx @scope/some-mcp@^1.0.0"),
    ("bunx", ["--cwd", "/srv", "--silent", "some-mcp"], "bunx some-mcp"),
    ("bunx.exe", ["some-mcp"], "bunx some-mcp"),
    ("bun", ["x", "some-mcp"], "bun x some-mcp"),
    ("pnpm", ["dlx", "some-mcp"], "pnpm dlx some-mcp"),
    ("pnpm", ["dlx", "--package=some-mcp", "--package", "helper-lib@1.0.0", "some-bin"],
     "pnpm dlx some-mcp"),
    ("pnpm", ["dlx", "--allow-build", "esbuild", "-s", "some-mcp@next"], "pnpm dlx some-mcp@next"),
    ("pnpx", ["some-mcp"], "pnpx some-mcp"),
    ("pnx", ["github:owner/some-mcp"], "pnx github:owner/some-mcp"),
    ("yarn", ["dlx", "some-mcp"], "yarn dlx some-mcp"),
    ("yarn", ["dlx", "-q", "-p", "some-mcp@^2", "some-bin"], "yarn dlx some-mcp@^2"),
    # bunx reads npm's -y and its own -b as flags.
    ("bunx", ["-y", "some-mcp"], "bunx some-mcp"),
    ("bunx", ["-b", "--yes", "some-mcp@latest"], "bunx some-mcp@latest"),
    # In shell mode, a --package value is still installed.
    ("pnpm", ["dlx", "--shell-mode", "--package=helper-lib", "some-bin | cat"],
     "pnpm dlx helper-lib"),
    # Without --package, shell mode installs the command's package too (`opts.package ??
    # [command]`).
    ("pnpm", ["dlx", "-c", "some-mcp@latest"], "pnpm dlx some-mcp@latest"),
    ("pnpx", ["--shell-mode", "some-mcp"], "pnpx some-mcp"),
])
def test_bun_pnpm_and_yarn_runners_of_an_unpinned_package_are_reported(tree, command, args, shown):
    assert _unpinned_details(tree, command, args) == [f"server 's': {shown}"]


@pytest.mark.parametrize("command, args", [
    ("bunx", ["some-mcp@1.2.3"]),
    ("bunx", ["-p", "some-mcp@1.2.3", "some-bin"]),
    # bunx passes what follows the package to it.
    ("bunx", ["some-mcp@1.2.3", "--package=other"]),
    ("bun", ["run", "start"]),
    ("bun", ["x", "--unknown", "some-mcp"]),
    ("pnpm", ["dlx", "some-mcp@1.2.3"]),
    # The catalog's version is not in the file.
    ("pnpm", ["dlx", "some-mcp@catalog:"]),
    # In shell mode, only --package values are packages when given; a command with a space is
    # no package spec.
    ("pnpm", ["dlx", "-c", "some-bin --flag"]),
    ("pnpm", ["dlx", "--shell-mode", "--package=some-mcp@1.2.3", "some-bin | cat"]),
    ("pnpm", ["exec", "some-mcp"]),
    ("yarn", ["dlx", "some-mcp@1.2.3"]),
    ("yarn", ["some-mcp"]),
])
def test_bun_pnpm_and_yarn_runners_of_a_pinned_or_unread_package_are_not_reported(
        tree, command, args):
    assert _unpinned_details(tree, command, args) == []


@pytest.mark.parametrize("command, args, shown", [
    ("dnx", ["Some.Mcp"], "dnx Some.Mcp"),
    ("dnx", ["Some.Mcp@2.*", "--yes"], "dnx Some.Mcp@2.*"),
    ("dnx", ["Some.Mcp@[1.0,2.0)"], "dnx Some.Mcp@[1.0,2.0)"),
    ("dnx", ["Some.Mcp@"], "dnx Some.Mcp@"),
    # Options that take a value, before or after the package.
    ("dnx", ["--source", "https://feed.example/v3/index.json", "Some.Mcp"], "dnx Some.Mcp"),
    ("dnx", ["-v", "q", "Some.Mcp", "--add-source", "https://feed.example"], "dnx Some.Mcp"),
    ("dnx", ["--prerelease", "Some.Mcp", "-y"], "dnx Some.Mcp"),
    ("dnx", ["Some.Mcp", "--version", "1.*"], "dnx Some.Mcp@1.*"),
    # What follows `--` is the tool's, not a version.
    ("dnx", ["Some.Mcp", "--", "--version", "1.2.3"], "dnx Some.Mcp"),
    # System.CommandLine also takes ':' between an option and its value.
    ("dnx", ["-v:q", "Some.Mcp"], "dnx Some.Mcp"),
    ("dnx", ["Some.Mcp@[1.0,2.0]"], "dnx Some.Mcp@[1.0,2.0]"),
    # Numbers longer than Python reads as an int are compared as text.
    ("dnx", [f"Some.Mcp@[{'1' * 5000},{'2' * 5000}]"], f"dnx Some.Mcp@[{'1' * 5000},{'2' * 5000}]"),
    ("dotnet", ["tool", "execute", "Some.Mcp"], "dotnet tool execute Some.Mcp"),
    ("dotnet", ["tool", "exec", "Some.Mcp"], "dotnet tool exec Some.Mcp"),
    ("dotnet", ["dnx", "Some.Mcp"], "dotnet dnx Some.Mcp"),
    ("dnx.cmd", ["Some.Mcp"], "dnx Some.Mcp"),
])
def test_dnx_of_an_unpinned_package_is_reported(tree, command, args, shown):
    assert _unpinned_details(tree, command, args) == [f"server 's': {shown}"]


@pytest.mark.parametrize("command, args", [
    ("dnx", ["Some.Mcp@5.0.0-rc.5-26219.1", "--yes"]),
    # A bare version is exact, of one to four numbers, as is a one-version range.
    ("dnx", ["Some.Mcp@1.2.3"]),
    ("dnx", ["Some.Mcp@1.2"]),
    ("dnx", ["Some.Mcp@1.2.3.4+build"]),
    ("dnx", ["Some.Mcp@[1.2.3]"]),
    ("dnx", ["Some.Mcp@[1.2.3,1.2.3]"]),
    # NuGet reads 1.0.0.0 as 1.0.0.
    ("dnx", ["Some.Mcp@[1.0.0,1.0.0.0]"]),
    # A version in the spec wins over --version.
    ("dnx", ["Some.Mcp@1.2.3", "--version", "1.*"]),
    ("dnx", ["Some.Mcp", "--version:1.2.3"]),
    ("dnx", ["Some.Mcp", "--version", "1.2.3"]),
    ("dnx", ["--version=1.2.3", "Some.Mcp"]),
    # What follows `--` is the tool's.
    ("dnx", ["Some.Mcp@1.2.3", "--", "--version", "1.*"]),
    ("dnx", ["--help", "Some.Mcp"]),
    ("dnx", ["--unknown", "Some.Mcp"]),
    ("dnx", ["./tools/server.nupkg"]),
    ("dotnet", ["run", "--project", "Some.Mcp"]),
    ("dotnet", ["tool", "run", "some-mcp"]),
])
def test_dnx_of_a_pinned_or_unread_package_is_not_reported(tree, command, args):
    assert _unpinned_details(tree, command, args) == []


DIGEST = "sha256:" + "0123456789abcdef" * 4


@pytest.mark.parametrize("command, args, shown", [
    ("docker", ["run", "-i", "--rm", "ghcr.io/owner/some-mcp"], "docker run ghcr.io/owner/some-mcp"),
    ("docker", ["run", "-i", "--rm", "owner/some-mcp:latest"], "docker run owner/some-mcp:latest"),
    # A tag can be moved to another image, a version tag too: only a digest pins one.
    ("docker", ["run", "-i", "--rm", "owner/some-mcp:1.2.3"], "docker run owner/some-mcp:1.2.3"),
    ("docker", ["run", "some-mcp:main"], "docker run some-mcp:main"),
    # Options that take a value, with it apart, after '=' or attached to a short option.
    ("docker", ["run", "-e", "TOKEN", "--env=A=1", "-p8080:80", "-v", "/a:/b", "owner/some-mcp"],
     "docker run owner/some-mcp"),
    # Short flags in one cluster, and one that ends with an option that takes a value.
    ("docker", ["run", "-it", "--rm", "owner/some-mcp"], "docker run owner/some-mcp"),
    ("docker", ["run", "-ite", "TOKEN", "owner/some-mcp"], "docker run owner/some-mcp"),
    # -h is --hostname, which takes a value.
    ("docker", ["run", "-h", "mcp", "owner/some-mcp"], "docker run owner/some-mcp"),
    ("docker", ["run", "--rm=true", "--name", "mcp", "localhost:5000/some-mcp"],
     "docker run localhost:5000/some-mcp"),
    ("docker", ["container", "run", "owner/some-mcp"], "docker container run owner/some-mcp"),
    ("docker.exe", ["run", "owner/some-mcp"], "docker run owner/some-mcp"),
    ("podman", ["run", "--rm", "-i", "quay.io/owner/some-mcp"], "podman run quay.io/owner/some-mcp"),
    ("podman", ["run", "--tls-verify", "docker://quay.io/owner/some-mcp:latest"],
     "podman run docker://quay.io/owner/some-mcp:latest"),
    ("podman", ["run", "--secret", "token", "--userns=keep-id", "owner/some-mcp"],
     "podman run owner/some-mcp"),
    ("podman", ["container", "run", "owner/some-mcp"], "podman container run owner/some-mcp"),
    # A flag given `=false` is off.
    ("docker", ["run", "--help=false", "owner/some-mcp"], "docker run owner/some-mcp"),
    ("podman", ["run", "--rootfs=false", "owner/some-mcp"], "podman run owner/some-mcp"),
    # Docker has no transports: this is an image `oci-archive` with a tag.
    ("docker", ["run", "oci-archive:some-mcp.tar"], "docker run oci-archive:some-mcp.tar"),
    # Hidden aliases that take a value.
    ("docker", ["run", "--net", "host", "owner/some-mcp"], "docker run owner/some-mcp"),
    ("docker", ["run", "[2001:db8::1]:5000/owner/some-mcp:latest"],
     "docker run [2001:db8::1]:5000/owner/some-mcp:latest"),
    # Both read a boolean as Go does: 0 and f are false too.
    ("docker", ["run", "--help=0", "owner/some-mcp"], "docker run owner/some-mcp"),
    ("docker", ["run", "--pull", "missing", "--network", "none", "owner/some-mcp:latest"],
     "docker run owner/some-mcp:latest"),
    # An upper-case first component is a registry host, as docker splits a name.
    ("docker", ["run", "REGISTRY/team/some-mcp:latest"], "docker run REGISTRY/team/some-mcp:latest"),
    ("podman", ["run", "--rootfs=f", "owner/some-mcp"], "podman run owner/some-mcp"),
    # docker:// selects a registry, whatever the name.
    ("podman", ["run", "docker://oci-archive:some-mcp.tar"],
     "podman run docker://oci-archive:some-mcp.tar"),
])
def test_a_container_image_with_no_digest_is_reported(tree, command, args, shown):
    assert _unpinned_details(tree, command, args) == [f"server 's': {shown}"]


@pytest.mark.parametrize("command, args", [
    ("docker", ["run", "-i", "--rm", f"owner/some-mcp@{DIGEST}"]),
    ("docker", ["run", "-i", "--rm", f"ghcr.io/owner/some-mcp:1.2.3@{DIGEST}"]),
    ("docker", ["run", "--pull", "missing", "--network", "none", f"owner/some-mcp@{DIGEST}"]),
    # An image ID names one image.
    ("docker", ["run", "0123456789abcdef" * 4]),
    ("docker", ["run", "${IMAGE}"]),
    ("docker", ["run", "-i", "owner/some-mcp:${VERSION}"]),
    # What follows the image is its command.
    ("docker", ["run", f"owner/some-mcp@{DIGEST}", "other/image"]),
    ("docker", ["run", "--help", "owner/some-mcp"]),
    ("podman", ["run", f"[2001:db8::1]:5000/owner/some-mcp@{DIGEST}"]),
    # An option the reference does not list may take the next argument as its value.
    ("docker", ["run", "--unknown", "x", f"owner/some-mcp@{DIGEST}"]),
    ("docker", ["run", "-iZ", "owner/some-mcp"]),
    ("docker", ["run", "-Zi", "owner/some-mcp"]),
    # Not an image reference: docker refuses upper case in a name.
    ("docker", ["run", "Owner/Some-MCP"]),
    ("docker", ["exec", "-i", "container", "some-mcp"]),
    ("docker", ["compose", "run", "some-mcp"]),
    # A local transport, or a root file system, pulls no image.
    ("podman", ["run", "oci-archive:some-mcp.tar"]),
    ("podman", ["run", "containers-storage:some-mcp"]),
    ("podman", ["run", "--rootfs", "image-fs", "some-bin"]),
    ("podman", ["run", "-i", f"quay.io/owner/some-mcp@{DIGEST}"]),
])
def test_a_container_image_with_a_digest_or_unread_is_not_reported(tree, command, args):
    assert _unpinned_details(tree, command, args) == []


@pytest.mark.parametrize("command, args, shown", [
    ("/bin/bash", ["-lc", "uvx --from some-mcp some-bin"], "bash -c uvx some-mcp"),
    ("sh", ["-c", "npx -y some-mcp"], "sh -c npx some-mcp"),
    ("zsh", ["-l", "-c", "exec npx -y 'some-mcp@latest'"], "zsh -c npx some-mcp@latest"),
    ("bash", ["-c", "uvx --from \"some-mcp[cli]>=1.0\" some-bin"], "bash -c uvx some-mcp[cli]>=1.0"),
    ("dash", ["-eo", "pipefail", "-c", "pipx run some-mcp"], "dash -c pipx run some-mcp"),
    # A variable set for the command only comes before it.
    ("sh", ["-c", "NODE_OPTIONS=--no-warnings npx -y some-mcp"], "sh -c npx some-mcp"),
    ("bash", ["-c", "docker run -i --rm owner/some-mcp"], "bash -c docker run owner/some-mcp"),
    ("cmd", ["/c", "npx", "-y", "some-mcp"], "cmd /c npx some-mcp"),
    ("cmd.exe", ["/d", "/s", "/C", "npx", "-y", "some-mcp@latest"], "cmd /c npx some-mcp@latest"),
    # cmd strips the quotes a host puts around one argument with spaces.
    ("C:\\Windows\\System32\\cmd.exe", ["/c", "npx -y some-mcp"], "cmd /c npx some-mcp"),
    ("cmd", ["/k", "uvx", "some-mcp"], "cmd /c uvx some-mcp"),
    # A shell in a shell.
    ("sh", ["-c", "bash -c 'npx -y some-mcp'"], "sh -c bash -c npx some-mcp"),
    # Each argument after the command is one word, one with a space too.
    ("cmd", ["/c", "docker", "run", "--label", "description=MCP server", "owner/some-mcp"],
     "cmd /c docker run owner/some-mcp"),
    # A variable set for the command has an unquoted '='.
    ("sh", ["-c", "MODE='demo' npx some-mcp"], "sh -c npx some-mcp"),
    # Eight shells deep is read.
    ("cmd", ["/c", "cmd"] * 7 + ["/c", "npx", "some-mcp"], "cmd /c " * 8 + "npx some-mcp"),
])
def test_a_launcher_in_a_simple_shell_string_is_reported(tree, command, args, shown):
    assert _unpinned_details(tree, command, args) == [f"server 's': {shown}"]


@pytest.mark.parametrize("command, args", [
    ("sh", ["-c", "npx -y some-mcp@1.2.3"]),
    ("cmd", ["/c", "npx", "-y", "some-mcp@1.2.3"]),
    ("bash", ["-lc", "node server.js"]),
    ("bash", ["scripts/start.sh", "npx"]),
    ("bash", ["-c", "echo use npx some-mcp"]),
    # The command string is the first argument after the options, the rest its $0 and $1.
    ("sh", ["-c", "node server.js", "npx", "some-mcp"]),
    ("cmd", ["/c", "start.cmd", "npx"]),
    # A string that names no launcher is not read, whatever its form.
    ("sh", ["-c", "cd /srv && exec node server.js"]),
    ("powershell", ["-Command", "npx -y some-mcp"]),
    # Each argument after the command is a word, one with a space too.
    ("cmd", ["/c", "npx", "-y", "some-mcp@1.2.3", "C:\\My Docs"]),
    # A chain of shells deeper than the check follows, with no launcher.
    ("cmd", ["/c", "cmd"] * 8 + ["/c", "node", "server.js"]),
    # A shell that only reads the string's syntax runs nothing.
    ("bash", ["-nc", "npx some-mcp"]),
    ("bash", ["-o", "noexec", "-c", "npx some-mcp"]),
    # A quoted '=' makes the word the command, not a variable: npx is its argument.
    ("sh", ["-c", "'MODE=demo' npx some-mcp"]),
])
def test_a_shell_string_with_no_unpinned_launcher_is_not_reported(tree, command, args):
    root = tree({".mcp.json": _servers(s=_stdio(command, *args)), ".skillchecker.yaml": PACK})
    assert [f.id for f in run(root, ["spec"]) if f.id in (UNPINNED, "repo.not-checked")] == []


@pytest.mark.parametrize("command, args", [
    ("bash", ["-lc", "cd /srv && npx -y some-mcp@1.2.3"]),
    ("sh", ["-c", "token=$(gh auth token); exec npx -y some-mcp"]),
    ("sh", ["-c", "npx -y \"$PKG\""]),
    ("sh", ["-c", "npx -y $PKG"]),
    ("bash", ["-c", "npx -y some-mcp | tee log"]),
    ("bash", ["-c", "npx -y some-mcp-*"]),
    ("bash", ["-c", "npx -y some-mcp\nnpx other"]),
    ("bash", ["-c", "time npx -y some-mcp"]),
    ("bash", ["-c", "exec -a name npx -y some-mcp"]),
    ("sh", ["-c", "npx -y 'some-mcp"]),
    ("cmd", ["/c", "npx", "-y", "some-mcp", "&&", "echo", "done"]),
    ("cmd", ["/c", "npx", "-y", "%PKG%"]),
    ("cmd", ["/c", "\"npx\" -y some-mcp"]),
    ("cmd", ["/c", "npx -y", "some mcp"]),
    # cmd's ^ escapes a letter of the launcher's name.
    ("cmd", ["/c", "n^px", "-y", "some-mcp"]),
    # A cmd conditional, in any case.
    ("cmd", ["/c", "IF", "exist", "ready", "npx", "some-mcp"]),
    # A quoted launcher, in a string that is not read.
    ("sh", ["-c", "cd /srv && \"/usr/bin/docker\" 'run' owner/some-mcp"]),
    ("sh", ["-c", "cd /srv && \"do\"cker run owner/some-mcp"]),
    ("bash", ["-c", "cd /srv && docker \\\nrun owner/some-mcp"]),
    ("sh", ["-c", "cd /srv && 'C:\\nodejs\\npx.cmd' -y some-mcp"]),
    # A chain of shells deeper than the check follows: nine shells, and more.
    ("cmd", ["/c", "cmd"] * 8 + ["/c", "npx", "some-mcp"]),
    ("cmd", ["/c", "cmd"] * 600 + ["/c", "npx", "some-mcp"]),
])
def test_a_launcher_in_another_shell_string_is_reported_as_not_checked(tree, command, args):
    text = json.dumps({"mcpServers": {"s": {"command": command, "args": args}}}, indent=2)
    root = tree({".mcp.json": text, ".skillchecker.yaml": PACK})
    findings = [f for f in run(root, ["spec"]) if f.id in (UNPINNED, "repo.not-checked")]
    # The string's line: cmd's command starts after /c, a POSIX shell's string is the last here.
    string = json.dumps(args[1] if command == "cmd" else args[-1])
    line = next(n for n, row in enumerate(text.splitlines(), 1)
                if row.strip().rstrip(",") == string)
    assert [(f.id, f.line, f.severity.value) for f in findings] == [
        ("repo.not-checked", line, "error")]
    switch = "/c" if command == "cmd" else "-c"
    assert findings[0].message.endswith(
        f": server 's': the {command} {switch} string names a package launcher in a form the "
        "mcp-unpinned-package check does not read")


def test_a_rule_of_the_repo_names_no_pack_rule_for_a_string_it_does_not_read(tree):
    rule = {"id": "repo.launch", "kinds": ["mcp-config"], "severity": "warning", "message": "m",
            "source": "https://example.test/guide", "check": {"type": "mcp-unpinned-package"}}
    root = tree({".mcp.json": _servers(s=_stdio("sh", "-c", "cd /srv && npx -y some-mcp")),
                 ".skillchecker.yaml": {"version": 1, "rules": [rule]}})
    [finding] = [f for f in run(root, ["spec"]) if f.id == "repo.not-checked"]
    assert "security." not in finding.message


@pytest.mark.parametrize("command, args, spec_at", [
    # A string holds every word: the finding is on its line.
    ("sh", ["-c", "npx -y some-mcp"], 1),
    ("cmd", ["/c", "npx -y some-mcp"], 1),
    # Each word its own argument: the finding is on the spec's.
    ("cmd", ["/c", "npx", "-y", "some-mcp"], 3),
])
def test_a_shell_warning_is_on_the_line_of_the_string_or_the_spec(tree, command, args, spec_at):
    text = json.dumps({"mcpServers": {"s": {"command": command, "args": args}}}, indent=2)
    root = tree({".mcp.json": text, ".skillchecker.yaml": PACK})
    line = text.splitlines().index("        " + json.dumps(args[spec_at])) + 1
    assert [(f.id, f.line) for f in run(root, ["spec"]) if f.id == UNPINNED] == [(UNPINNED, line)]


@pytest.mark.parametrize("command, args, shown", [
    ("pnpm", ["dlx", "--package=some-mcp", "--package", "helper-lib", "some-bin"],
     ["pnpm dlx some-mcp", "pnpm dlx helper-lib"]),
    ("pipx", ["run", "--with", "helper-lib", "some-mcp"], ["pipx run helper-lib", "pipx run some-mcp"]),
])
def test_each_unpinned_package_of_one_launch_is_reported(tree, command, args, shown):
    assert sorted(_unpinned_details(tree, command, args)) == sorted(
        f"server 's': {s}" for s in shown)


def test_the_finding_is_a_pack_warning_on_the_line_of_the_package_spec(tree):
    text = ('{\n  "mcpServers": {\n    "docs": {\n      "command": "uvx",\n'
            '      "args": [\n        "--from",\n        "markitdown-mcp",\n        "markitdown"\n'
            '      ]\n    }\n  }\n}\n')
    root = tree({".mcp.json": text, ".skillchecker.yaml": PACK})
    [finding] = [f for f in run(root, ["spec"]) if f.id == UNPINNED]
    assert (finding.path, finding.line, finding.host, finding.severity.value) == (
        ".mcp.json", 7, "repo", "warning")
    assert finding.message.endswith(": server 'docs': uvx markitdown-mcp")


def test_without_the_pack_no_mcp_rule_runs(tree):
    root = tree({".mcp.json": _servers(s=_stdio("npx", "some-mcp")),
                 ".skillchecker.yaml": {"version": 1}})
    assert _pack(root) == []


@pytest.mark.parametrize("path, text", [
    (".mcp.json", _servers(s=_stdio("npx", "some-mcp"))),
    # Copilot CLI's bare format: each top-level key is a server.
    (".mcp.json", json.dumps({"s": _stdio("npx", "some-mcp")})),
    (".github/mcp.json", _servers(s=_stdio("npx", "some-mcp"))),
    # VS Code's editor-managed format.
    (".vscode/mcp.json", json.dumps({"servers": {"s": _stdio("npx", "some-mcp")}, "inputs": []})),
    ("plugin/mcp.json", json.dumps({"$schema": "https://agent-plugins.org/schemas/1.0.0/mcp.schema.json",
                                    "mcpServers": {"s": {"type": "stdio", **_stdio("npx", "some-mcp")}}})),
    ("home/.copilot/mcp-config.json", _servers(s=_stdio("npx", "some-mcp"))),
    # Inline in the manifests Claude Code and Copilot CLI read.
    ("p/.claude-plugin/plugin.json", json.dumps({"name": "p", "mcpServers": {"s": _stdio("npx", "some-mcp")}})),
    ("q/plugin.json", json.dumps({"name": "q", "mcpServers": {"s": _stdio("npx", "some-mcp")}})),
])
def test_each_mcp_file_is_read(tree, path, text):
    root = tree({path: text, ".skillchecker.yaml": PACK})
    assert [(p, m.split(": ", 1)[1]) for _, p, _, m in _pack(root)] == [(path, "server 's': npx some-mcp")]


@pytest.mark.parametrize("git, found", [(True, ["mcp.json"]), (False, [])])
def test_a_github_folder_linted_as_the_root_reads_its_mcp_file_in_the_bare_format(tree, git, found):
    # Its path from the Git root is .github/mcp.json, as for a kind's globs.
    server = {**_stdio("npx", "some-mcp"), "tools": ["*"], "env": {"GITHUB_TOKEN": GITHUB}}
    root = tree({".github/mcp.json": json.dumps({"s": server}),
                 ".github/.skillchecker.yaml": PACK})
    if git:
        (root / ".git").mkdir()
    assert [p for _, p, _, _ in _pack(root / ".github")] == found
    assert [p for p, _, _ in _credentials(root / ".github")] == found
    assert [p for _, p, *_ in _copilot(root / ".github")] == found


def test_a_warning_that_stays_takes_the_number_of_one_that_goes(tree):
    # Warnings of one file with one detail are numbered in order. The `--from` value, once a
    # package, is an interpreter request now, so the `--with` warning that stays is the -1.
    server = _stdio("uvx", "--from", "python>=3.13.dev0", "--with", "python>=3.13.dev0",
                    "python")
    root = tree({".mcp.json": _servers(s=server), ".skillchecker.yaml": PACK})
    [first] = [f.fingerprint for f in run(root, ["spec"]) if f.id == UNPINNED]
    second = first.removesuffix("-1") + "-2"
    tree({".skillchecker.yaml": {**PACK, "baseline": "b.yaml"},
          "b.yaml": f"entries:\n  - fingerprint: {first}\n    reason: r\n"
                    f"  - fingerprint: {second}\n    reason: r\n"})
    assert [(f.id, f.message) for f in run(root, ["spec"])] == [
        ("repo.baseline-unused", f"baseline entry matches no finding: {second}")]


@pytest.mark.parametrize("request_", [
    "python" + ">=1 " * 26 + "!",
    # Each separator between a version's segments has one reading.
    "python" + ">=1rc.post.dev," * 13 + "!",
])
def test_an_interpreter_request_is_read_in_linear_time(tree, request_):
    import time
    start = time.monotonic()
    assert _unpinned_details(tree, "uvx", [request_]) == []
    assert time.monotonic() - start < 5


def test_a_plugin_manifest_is_read_for_its_mcp_servers_only(tree):
    root = tree({"p/.claude-plugin/plugin.json": json.dumps({"name": "p", "author": _stdio("npx", "x")}),
                 ".skillchecker.yaml": PACK})
    assert _pack(root) == []


@pytest.mark.parametrize("manifest", ["p/.claude-plugin/plugin.json", "p/plugin.json"])
def test_a_manifest_that_names_its_mcp_file_by_path_declares_no_inline_server(tree, manifest):
    root = tree({manifest: json.dumps({"name": "p", "mcpServers": "./.mcp.json"}),
                 "p/.mcp.json": _servers(s=_stdio("npx", "some-mcp")),
                 ".skillchecker.yaml": PACK})
    assert [p for _, p, _, _ in _pack(root, ["claude-code", "copilot"])] == ["p/.mcp.json"]


def test_claude_code_reads_inline_servers_in_a_list_and_the_last_definition_wins(tree):
    servers = [{"c": _stdio("npx", "c-mcp")}, "./.mcp.json",
               {"a": _stdio("npx", "first-mcp"), "b": _stdio("npx", "b-mcp")},
               {"a": _stdio("npx", "a-mcp@1.0.0")}]
    root = tree({"p/.claude-plugin/plugin.json": json.dumps({"name": "p", "mcpServers": servers},
                                                           indent=1),
                 "p/.mcp.json": _servers(d=_stdio("node", "d.js")),
                 ".skillchecker.yaml": PACK})
    # 'c' comes before a file that declares no 'c', so nothing replaces it.
    assert [(line, m.split(": ", 1)[1]) for *_, line, m in _pack(root)] == [
        (8, "server 'c': npx c-mcp"), (23, "server 'b': npx b-mcp")]


def test_a_server_of_the_plugin_mcp_file_is_reported_whatever_the_manifest_declares(tree):
    # Claude Code replaces 's' of .mcp.json, but Copilot CLI 1.0.129 loads the plugin's
    # .mcp.json and not the manifest's servers, and a host reads a .mcp.json on its own.
    root = tree({"p/.claude-plugin/plugin.json": json.dumps(
                     {"name": "p", "mcpServers": {"s": _stdio("npx", "some-mcp@1.2.3")}}),
                 "p/.mcp.json": _servers(s=_stdio("npx", "some-mcp"), t=_stdio("npx", "t-mcp")),
                 ".skillchecker.yaml": PACK})
    assert [(p, m.split(": ", 1)[1]) for _, p, _, m in _pack(root)] == [
        ("p/.mcp.json", "server 's': npx some-mcp"), ("p/.mcp.json", "server 't': npx t-mcp")]


@pytest.mark.parametrize("name", [".mcp.json", "mcp.json", "mcp-config.json"])
def test_a_server_of_a_file_a_host_reads_on_its_own_is_reported_whatever_replaces_it(tree, name):
    root = tree({"p/.claude-plugin/plugin.json": json.dumps(
                     {"name": "p", "mcpServers": [f"./{name}", "./good.json"]}),
                 f"p/{name}": _servers(s=_stdio("npx", "s-mcp")),
                 "p/good.json": _servers(s=_stdio("npx", "s-mcp@1.0.0")),
                 ".skillchecker.yaml": PACK})
    assert _mcp_findings(root, ["spec"]) == [(UNPINNED, f"p/{name}")]


def test_only_a_claude_code_manifest_lists_servers(tree):
    for folder in ("p", "not.claude-plugin"):
        root = tree({f"{folder}/plugin.json": json.dumps(
                         {"name": "p", "mcpServers": [{"s": _stdio("npx", "x")}]}),
                     ".skillchecker.yaml": PACK})
        assert _pack(root, ["copilot"]) == []


def test_a_manifest_is_read_as_strict_json(tree):
    text = '{"name": "p", // comment\n "mcpServers": {"s": {"command": "npx", "args": ["x"]}}}'
    root = tree({"p/.claude-plugin/plugin.json": text, ".skillchecker.yaml": PACK})
    assert _pack(root, ["claude-code"]) == []


def test_an_agent_plugins_manifest_has_no_inline_servers(tree):
    # Agent Plugins 1.0.0 keeps servers in mcp.json, and Copilot CLI ignores the field.
    server = {**_stdio("npx", "some-mcp"), "tools": ["*"]}
    root = tree({"p/plugin.json": json.dumps({
        "$schema": "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json", "name": "p",
        "mcpServers": {"s": server}}), ".skillchecker.yaml": PACK})
    found = {f.id for f in run(root, ["copilot"])}
    assert UNPINNED not in found and "host.copilot.plugin-manifest-all-tools" not in found


def test_a_custom_mcp_config_glob_is_read_as_json_whatever_the_name(tree):
    kinds = {**{k: ["**/x"] for k in ("skill", "skill-file", "agents-md", "agent")},
             "mcp-config": ["**/*.jsonc"]}
    root = tree({"servers.jsonc": _servers(s=_stdio("npx", "some-mcp")),
                 ".skillchecker.yaml": {**PACK, "kinds": kinds}})
    assert [m.split(": ", 1)[1] for *_, m in _pack(root)] == ["server 's': npx some-mcp"]


def test_comments_and_trailing_commas_are_read_and_keep_their_lines(tree):
    text = ('// shared servers\n{\n  /* one\n     server */\n  "mcpServers": {\n'
            '    "s": {"command": "npx", "args": [\n      "some-mcp", // latest\n    ],},\n  },\n}\n')
    root = tree({".vscode/mcp.json": text, ".skillchecker.yaml": PACK})
    assert [(p, line) for _, p, line, _ in _pack(root)] == [(".vscode/mcp.json", 7)]


def test_an_mcp_file_that_is_not_json_is_not_checked_and_says_so(tree):
    root = tree({".mcp.json": "", ".skillchecker.yaml": PACK})
    found = [(f.id, f.path) for f in run(root, ["spec"])]
    assert found == [("repo.frontmatter-unchecked", ".mcp.json")]


@pytest.mark.parametrize("cfg", [{"version": 1}, PACK])
def test_copilot_reports_an_mcp_file_it_cannot_read_in_place_of_the_unchecked_error(tree, cfg):
    root = tree({".mcp.json": '{"mcpServers": {}, /* unclosed', ".github/mcp.json": "[]",
                 ".skillchecker.yaml": cfg})
    found = sorted((f.id, f.path, f.line, f.severity.value) for f in run(root, ["copilot"]))
    assert found == [("host.copilot.mcp-config-json", ".github/mcp.json", 1, "warning"),
                     ("host.copilot.mcp-config-json", ".mcp.json", 1, "warning")]


def test_copilot_reports_the_parse_error_once_for_the_other_kinds_of_the_file_too(tree):
    rule = {"id": "repo.object", "kinds": ["skill-file"], "severity": "warning", "message": "m",
            "source": "https://example.org", "check": {"type": "schema", "schema": {"type": "object"}}}
    root = tree({"skills/p/.mcp.json": "[]", ".skillchecker.yaml": {"version": 1, "rules": [rule]}})
    assert [f.id for f in run(root, ["spec"])] == ["repo.frontmatter-unchecked"]
    assert [f.id for f in run(root, ["copilot"])] == ["host.copilot.mcp-config-json"]


@needs_symlinks
def test_an_mcp_file_that_links_out_of_the_root_is_not_checked(tree, tmp_path_factory):
    outside = tmp_path_factory.mktemp("outside") / "mcp.json"
    outside.write_text(_servers(s=_stdio("npx", "some-mcp")), encoding="utf-8")
    root = tree({".skillchecker.yaml": PACK})
    os.symlink(outside, root / ".mcp.json")
    assert [(f.id, f.path, f.message) for f in run(root, ["spec"])] == [
        ("repo.not-checked", ".mcp.json", "not checked: symlink to a path outside the lint root")]


def test_a_kinds_map_without_mcp_config_is_a_config_error_with_the_pack(tree):
    kinds = {k: ["**/x"] for k in ("skill", "skill-file", "agents-md", "agent")}
    root = tree({".skillchecker.yaml": {**PACK, "kinds": kinds}})
    with pytest.raises(ConfigError, match="rule security.mcp-unpinned-package: unknown kind 'mcp-config'"):
        run(root, ["spec"])


def _copilot(root):
    return [(f.id, f.path, f.line, f.severity.value, f.message.split(": ", 1)[1])
            for f in run(root, ["copilot"]) if f.id.endswith("all-tools")]


def test_copilot_reports_a_wildcard_tool_list_in_the_files_it_reads(tree):
    server = {**_stdio("node", "server.js"), "tools": ["*"]}
    root = tree({".mcp.json": _servers(a=server), ".github/mcp.json": _servers(b=server),
                 "home/.copilot/mcp-config.json": _servers(c=server),
                 # Copilot CLI does not read .vscode/mcp.json.
                 ".vscode/mcp.json": json.dumps({"servers": {"d": server}}),
                 "p/plugin.json": json.dumps({"name": "p", "mcpServers": {"e": server}})})
    assert sorted(_copilot(root)) == [
        ("host.copilot.mcp-all-tools", ".github/mcp.json", 9, "info", "server 'b'"),
        ("host.copilot.mcp-all-tools", ".mcp.json", 9, "info", "server 'a'"),
        ("host.copilot.mcp-all-tools", "home/.copilot/mcp-config.json", 9, "info", "server 'c'"),
        ("host.copilot.plugin-manifest-all-tools", "p/plugin.json", 1, "info", "server 'e'")]


@pytest.mark.parametrize("tools", [["read_file", "search"], [], "*", {"*": {}}])
def test_copilot_does_not_report_a_tool_list_without_the_wildcard(tree, tools):
    root = tree({".mcp.json": _servers(a={**_stdio("node", "s.js"), "tools": tools})})
    assert _copilot(root) == []


def test_copilot_does_not_read_vs_code_servers_key(tree):
    server = {**_stdio("node", "server.js"), "tools": ["*"]}
    root = tree({".mcp.json": json.dumps({"servers": {"s": server}})})
    assert _copilot(root) == []


def test_copilot_reads_the_bare_format_in_workspace_files_only(tree):
    # The docs show the bare format for project-level files; the user file has mcpServers.
    server = {**_stdio("node", "server.js"), "tools": ["*"]}
    root = tree({"home/.copilot/mcp-config.json": json.dumps({"s": server}),
                 ".github/mcp.json": json.dumps({"s": server})})
    assert [path for _, path, *_ in _copilot(root)] == [".github/mcp.json"]


def test_copilot_reads_mcp_config_json_in_its_user_folder_only(tree):
    server = {**_stdio("node", "server.js"), "tools": ["*"]}
    root = tree({"home/.copilot/mcp-config.json": _servers(s=server),
                 "other/mcp-config.json": _servers(s=server), "other/x/mcp-config.json": "[]"})
    assert [(f.id, f.path) for f in run(root, ["copilot"])] == [
        ("host.copilot.mcp-all-tools", "home/.copilot/mcp-config.json")]


def test_copilot_reports_all_tools_only_for_a_server_with_a_command_or_url(tree):
    root = tree({".mcp.json": _servers(a={"tools": ["*"]},
                                       b={"type": "http", "url": "https://example.org/mcp",
                                          "tools": ["*"]})})
    assert [detail for *_, detail in _copilot(root)] == ["server 'b'"]


def test_the_rules_run_from_the_command_line(tree, capsys):
    root = tree({".mcp.json": _servers(a={**_stdio("npx", "-y", "some-mcp"), "tools": ["*"]}),
                 ".skillchecker.yaml": {**PACK, "hosts": ["copilot"]}})
    assert main(["lint", str(root), "--format", "json", "--fail-on", "warning"]) == 1
    out = json.loads(capsys.readouterr().out)
    assert sorted(f["id"] for f in out["findings"]) == [
        "host.copilot.mcp-all-tools", "security.mcp-unpinned-package"]
    assert out["summary"]["files"]["mcp-config"] == 1


def _mcp_findings(root, hosts):
    return sorted((f.id, f.path) for f in run(root, hosts)
                  if f.id in (UNPINNED, "host.copilot.mcp-all-tools"))


ALL_TOOLS_UNPINNED = {**_stdio("npx", "-y", "some-mcp"), "tools": ["*"]}


@pytest.mark.parametrize("named", ["config/mcp-config.json", "config/servers.json", "./servers.json"])
def test_copilot_reads_the_mcp_file_its_plugin_manifest_names(tree, named):
    path = "p/" + named.removeprefix("./")
    root = tree({"p/plugin.json": json.dumps({"name": "p", "mcpServers": named}),
                 path: _servers(s=ALL_TOOLS_UNPINNED), ".skillchecker.yaml": PACK})
    assert _mcp_findings(root, ["copilot"]) == [("host.copilot.mcp-all-tools", path),
                                                 (UNPINNED, path)]


@pytest.mark.parametrize("manifest, named, path", [
    (".claude-plugin/plugin.json", "./mcp/servers.json", "mcp/servers.json"),
    (".claude-plugin/plugin.json", ["./a.json", {"t": _stdio("node", "t.js")}], "a.json"),
    (".codex-plugin/plugin.json", "./codex.mcp.json", "codex.mcp.json")])
def test_the_pack_reads_the_mcp_file_a_claude_code_or_codex_manifest_names(tree, manifest, named,
                                                                           path):
    root = tree({f"p/{manifest}": json.dumps({"name": "p", "mcpServers": named}),
                 f"p/{path}": _servers(s=_stdio("npx", "some-mcp")), ".skillchecker.yaml": PACK})
    assert _mcp_findings(root, ["spec"]) == [(UNPINNED, f"p/{path}")]


@pytest.mark.parametrize("named", ["s.json", "mcp.json"])
def test_a_named_mcp_file_is_read_in_the_bare_format_too(tree, named):
    # mcp.json was of the kind before, by its name, and not read in the bare format.
    root = tree({"p/.codex-plugin/plugin.json": json.dumps({"name": "p", "mcpServers": f"./{named}"}),
                 f"p/{named}": json.dumps({"s": _stdio("npx", "some-mcp")}), ".skillchecker.yaml": PACK})
    assert _mcp_findings(root, ["spec"]) == [(UNPINNED, f"p/{named}")]


@pytest.mark.parametrize("manifest, named", [
    (".claude-plugin/plugin.json", "./config/plugin.json"),
    (".codex-plugin/plugin.json", "./config/plugin.json"),
    ("plugin.json", "config/plugin.json")])
@pytest.mark.parametrize("text", [
    json.dumps({"s": _stdio("npx", "some-mcp")}),
    # As in any named file, `servers` is read where `mcpServers` is not, and the bare format
    # only where neither is.
    json.dumps({"servers": {"s": _stdio("npx", "some-mcp")}, "t": _stdio("npx", "t-mcp")})])
def test_a_named_mcp_file_called_plugin_json_is_read_as_any_named_file(tree, manifest, named,
                                                                        text):
    # Claude Code 2.1.357 and Copilot CLI 1.0.129 load such a file as any file a manifest names.
    root = tree({f"p/{manifest}": json.dumps({"name": "p", "mcpServers": named}),
                 "p/config/plugin.json": text, ".skillchecker.yaml": PACK})
    assert [(f.path, f.message.split(": ", 1)[1]) for f in run(root, ["spec"])
            if f.id == UNPINNED] == [("p/config/plugin.json", "server 's': npx some-mcp")]


def test_a_named_mcp_file_called_plugin_json_is_read_with_comments(tree):
    root = tree({"p/.claude-plugin/plugin.json": json.dumps(
                     {"name": "p", "mcpServers": "./config/plugin.json"}),
                 "p/config/plugin.json": '{\n  // the docs server\n  "mcpServers": '
                                         '{"s": {"command": "npx", "args": ["some-mcp"]}}\n}',
                 ".skillchecker.yaml": PACK})
    assert [f.id for f in run(root, ["spec"])] == [UNPINNED]


@pytest.mark.parametrize("text", [
    json.dumps({"s": ALL_TOOLS_UNPINNED}),
    json.dumps({"$schema": "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json",
                "name": "cfg", "version": "1.0.0", "mcpServers": {"s": ALL_TOOLS_UNPINNED}})])
def test_copilot_reads_a_named_mcp_file_called_plugin_json_as_an_mcp_file_only(tree, text):
    # Read as the manifest of a plugin at p/config, the file declares no server: none inline in
    # the bare format, and none in an Agent Plugins manifest.
    root = tree({"p/plugin.json": json.dumps({"name": "p", "mcpServers": "config/plugin.json"}),
                 "p/config/plugin.json": text, ".skillchecker.yaml": PACK})
    assert sorted((f.id, f.path) for f in run(root, ["copilot"])
                  if f.id.endswith("all-tools") or f.id == UNPINNED) == [
        ("host.copilot.mcp-all-tools", "p/config/plugin.json"), (UNPINNED, "p/config/plugin.json")]


def test_copilot_reads_a_plugin_json_only_a_marketplace_entry_names(tree):
    root = tree({**_marketplace([{"name": "r", "source": "p", "mcpServers": "config/plugin.json"}]),
                 "p/config/plugin.json": json.dumps({"s": ALL_TOOLS_UNPINNED}),
                 ".skillchecker.yaml": PACK})
    assert _mcp_findings(root, ["copilot"]) == [
        ("host.copilot.mcp-all-tools", "p/config/plugin.json"), (UNPINNED, "p/config/plugin.json")]


def test_copilot_reads_a_named_mcp_file_called_plugin_json_with_comments(tree):
    # The file is also the manifest of a plugin at p/config, which Copilot CLI cannot read.
    root = tree({"p/plugin.json": json.dumps({"name": "p", "mcpServers": "config/plugin.json"}),
                 "p/config/plugin.json": "// the docs server\n" + json.dumps({"s": ALL_TOOLS_UNPINNED}),
                 ".skillchecker.yaml": PACK})
    assert sorted((f.id, f.path) for f in run(root, ["copilot"])) == [
        ("host.copilot.mcp-all-tools", "p/config/plugin.json"),
        ("host.copilot.plugin-manifest-json", "p/config/plugin.json"),
        (UNPINNED, "p/config/plugin.json")]


def test_copilot_reports_a_named_file_it_cannot_read_in_place_of_the_unchecked_error(tree):
    root = tree({"p/plugin.json": json.dumps({"name": "p", "mcpServers": "config/mcp-config.json"}),
                 "p/config/mcp-config.json": "[]", ".skillchecker.yaml": PACK})
    assert [f.id for f in run(root, ["spec"])] == ["repo.frontmatter-unchecked"]
    assert [f.id for f in run(root, ["copilot"])] == ["host.copilot.mcp-config-json"]


def test_copilot_reports_a_named_file_of_another_kind_in_place_of_its_unchecked_error(tree):
    rule = {"id": "repo.obj", "kinds": ["skill-file"], "severity": "warning", "message": "m",
            "source": "https://example.test/guide",
            "check": {"type": "schema", "schema": {"type": "object"}}}
    root = tree({"plugin.json": json.dumps({"name": "p", "mcpServers": "skills/p/s.json"}),
                 "skills/p/s.json": "[]", ".skillchecker.yaml": {"version": 1, "rules": [rule]}})
    assert [f.id for f in run(root, ["spec"])] == ["repo.frontmatter-unchecked"]
    assert [f.id for f in run(root, ["copilot"])] == ["host.copilot.mcp-config-json"]


def test_a_named_file_too_large_to_read_is_not_checked(tree):
    root = tree({"p/plugin.json": json.dumps({"name": "p", "mcpServers": "s.json"}),
                 "p/s.json": " " * (1024 * 1024 + 1), ".skillchecker.yaml": PACK})
    assert [(f.id, f.path) for f in run(root, ["spec"])] == [("repo.not-checked", "p/s.json")]


@pytest.mark.parametrize("manifest, named", [
    # Claude Code and Codex: a path starts with './' and has no '..' name; Claude Code reads a
    # .json file, not a bundle.
    (".claude-plugin/plugin.json", "mcp/s.json"),
    (".claude-plugin/plugin.json", "./x/../mcp/s.json"),
    (".claude-plugin/plugin.json", "./mcp/s.mcpb"),
    (".claude-plugin/plugin.json", "./mcp/s.json/"),
    # A list item that is neither a path nor a map fails Claude Code's validation.
    (".claude-plugin/plugin.json", ["./mcp/s.json", 3]),
    (".codex-plugin/plugin.json", "mcp/s.json"),
    # Copilot CLI: no absolute path, no '..' name, no backslash.
    ("plugin.json", "/mcp/s.json"),
    ("plugin.json", "x/../mcp/s.json"),
    ("plugin.json", "mcp\\s.json"),
    (".codex-plugin/plugin.json", "./x/../mcp/s.json"),
    # A path that ends in '/' names a folder, for every host.
    ("plugin.json", "mcp/s.json/"),
    (".codex-plugin/plugin.json", "./mcp/s.json/")])
def test_a_named_path_the_host_refuses_is_not_read(tree, manifest, named):
    # A root plugin.json keeps Copilot CLI, whose path rules differ, from reading the other
    # manifests.
    root = tree({"p/plugin.json": json.dumps({"name": "p"}),
                 f"p/{manifest}": json.dumps({"name": "p", "mcpServers": named}),
                 "p/mcp/s.json": _servers(s=ALL_TOOLS_UNPINNED),
                 "p/mcp/s.mcpb": _servers(s=ALL_TOOLS_UNPINNED),
                 ".skillchecker.yaml": PACK})
    assert _mcp_findings(root, ["spec", "copilot"]) == []


def _folder_link(target: str, link) -> None:
    # Windows reads only '\\' between the names of a relative target.
    os.symlink(target.replace("/", os.sep), link, target_is_directory=True)


def _only(manifest: str) -> dict:
    """A root plugin.json with no `mcpServers` beside another host's manifest, so Copilot CLI,
    which reads it first, names no file by the other manifest."""
    return {} if manifest == "plugin.json" else {"p/plugin.json": json.dumps({"name": "p"})}


@needs_symlinks
@pytest.mark.parametrize("manifest, named", [
    (".claude-plugin/plugin.json", "./alias/s.json"),
    (".codex-plugin/plugin.json", "./alias/s.json"),
    ("plugin.json", "alias/s.json")])
def test_a_named_mcp_file_through_a_link_to_the_plugin_folder_is_read(tree, manifest, named):
    # Claude Code 2.1.357 and Copilot CLI 1.0.129 load p/s.json through alias -> ., and Codex
    # follows links in a path it accepts; the walk lists the file at p/s.json only, as it does
    # not enter a link back up the tree.
    root = tree({f"p/{manifest}": json.dumps({"name": "p", "mcpServers": named}),
                 **_only(manifest), "p/s.json": json.dumps({"s": _stdio("npx", "some-mcp")}),
                 ".skillchecker.yaml": PACK})
    _folder_link(".", root / "p/alias")
    assert _mcp_findings(root, ["spec"]) == [(UNPINNED, "p/s.json")]


@needs_symlinks
def test_copilot_reads_a_file_a_marketplace_entry_names_through_a_link(tree):
    root = tree({**_marketplace([{"name": "r", "source": "p", "mcpServers": "alias/s.json"}]),
                 "p/s.json": json.dumps({"s": ALL_TOOLS_UNPINNED}), ".skillchecker.yaml": PACK})
    _folder_link(".", root / "p/alias")
    assert _mcp_findings(root, ["copilot"]) == [
        ("host.copilot.mcp-all-tools", "p/s.json"), (UNPINNED, "p/s.json")]


@needs_symlinks
def test_a_marketplace_entry_path_that_resolves_out_of_the_plugin_is_not_read(tree):
    # Copilot CLI 1.0.129: "Ignoring marketplace.mcpServers for plugin \"p\": path
    # \"dir/s.json\" resolves outside the plugin source directory via a symlink."
    root = tree({**_marketplace([{"name": "r", "source": "p", "mcpServers": "dir/s.json"}]),
                 "p/x": "", "elsewhere/s.json": json.dumps({"s": ALL_TOOLS_UNPINNED}),
                 ".skillchecker.yaml": PACK})
    _folder_link("../elsewhere", root / "p/dir")
    assert _mcp_findings(root, ["spec", "copilot"]) == []


@needs_symlinks
@pytest.mark.parametrize("folder, found", [
    ("elsewhere", []), ("p", [("repo.not-checked", "p/s.json")])])
def test_a_dangling_link_a_marketplace_entry_names_is_not_checked_inside_the_plugin_only(
        tree, folder, found):
    # p/dir -> ../elsewhere: an entry's path whose folder resolves out of the plugin names no
    # file, as Copilot CLI 1.0.129 ignores it; one whose folder stays in it names the link.
    root = tree({**_marketplace([{"name": "r", "source": "p", "mcpServers": "dir/s.json"}]),
                 "p/x": "", "elsewhere/x": "", ".skillchecker.yaml": PACK})
    os.symlink("missing.json", root / folder / "s.json")
    _folder_link("../elsewhere" if folder == "elsewhere" else ".", root / "p/dir")
    assert [(f.id, f.path) for f in run(root, ["spec", "copilot"])] == found


@needs_symlinks
def test_a_marketplace_entry_path_out_of_the_plugin_to_a_file_link_back_into_it_is_read(tree):
    # Copilot CLI 1.0.129 loaded an entry's path through a folder link out of the plugin to a
    # file link back into it: the file is p/s.json, read at each path the walk lists it at
    # below the marketplace's folder.
    root = tree({**_marketplace([{"name": "r", "source": "p", "mcpServers": "dir/back.json"}]),
                 "p/s.json": json.dumps({"s": ALL_TOOLS_UNPINNED}), "elsewhere/x": "",
                 ".skillchecker.yaml": PACK})
    os.symlink(os.path.join("..", "p", "s.json"), root / "elsewhere/back.json")
    _folder_link("../elsewhere", root / "p/dir")
    assert _mcp_findings(root, ["copilot"]) == [
        (rule, path) for rule in ("host.copilot.mcp-all-tools", UNPINNED)
        for path in ("elsewhere/back.json", "p/dir/back.json", "p/s.json")]


@needs_symlinks
def test_a_later_path_through_a_link_replaces_as_the_file_it_names(tree):
    # Claude Code 2.1.357 loads later.json's 's' in place of bad.json's: it is reported there,
    # where the walk lists the file.
    root = tree({"p/.claude-plugin/plugin.json": json.dumps(
                     {"name": "p", "mcpServers": ["./bad.json", "./alias/later.json"]}),
                 "p/bad.json": _servers(s=_stdio("npx", "bad-mcp")),
                 "p/later.json": _servers(s=_stdio("npx", "later-mcp")),
                 ".skillchecker.yaml": PACK})
    _folder_link(".", root / "p/alias")
    assert [(p, m.split(": ", 1)[1]) for _, p, _, m in _pack(root)] == [
        ("p/later.json", "server 's': npx later-mcp")]


@needs_symlinks
def test_a_file_named_again_through_a_link_counts_at_its_last_place(tree):
    # Claude Code 2.1.357 loads a.json's 's': the file is named last, through the link, so it
    # replaces b.json's.
    root = tree({"p/.claude-plugin/plugin.json": json.dumps(
                     {"name": "p", "mcpServers": ["./a.json", "./b.json", "./alias/a.json"]}),
                 "p/a.json": _servers(s=_stdio("npx", "a-mcp")),
                 "p/b.json": _servers(s=_stdio("npx", "b-mcp")),
                 ".skillchecker.yaml": PACK})
    _folder_link(".", root / "p/alias")
    assert _mcp_findings(root, ["spec"]) == [(UNPINNED, "p/a.json")]


@needs_symlinks
@pytest.mark.parametrize("link, target, back", [
    ("dir", "../elsewhere", False), ("up", "..", False),
    # The file leads back into the plugin, but its folder resolves out of it.
    ("dir", "../elsewhere", True)])
def test_a_later_path_through_a_link_out_of_the_plugin_replaces_nothing(tree, link, target,
                                                                        back):
    # Claude Code does not load such a file from a marketplace that does not hold the link's
    # target, so bad.json's 's' stays in that installation.
    later = f"./{link}/elsewhere/later.json" if link == "up" else f"./{link}/later.json"
    root = tree({"p/.claude-plugin/plugin.json": json.dumps(
                     {"name": "p", "mcpServers": ["./bad.json", later]}),
                 "p/bad.json": _servers(s=_stdio("npx", "bad-mcp")),
                 "p/real.json" if back else "elsewhere/later.json":
                     _servers(s=_stdio("npx", "later-mcp@1.0.0")),
                 "elsewhere/x": "", ".skillchecker.yaml": PACK})
    if back:
        os.symlink(os.path.join("..", "p", "real.json"), root / "elsewhere/later.json")
    _folder_link(target, root / "p" / link)
    assert _mcp_findings(root, ["spec"]) == [(UNPINNED, "p/bad.json")]


@needs_symlinks
@pytest.mark.parametrize("named", ["./s.json", "./alias/s.json"])
def test_a_named_mcp_file_that_is_a_dangling_link_is_not_checked(tree, named):
    root = tree({"p/.claude-plugin/plugin.json": json.dumps({"name": "p", "mcpServers": named}),
                 ".skillchecker.yaml": PACK})
    os.symlink("missing.json", root / "p/s.json")
    _folder_link(".", root / "p/alias")
    assert [(f.id, f.path, f.message) for f in run(root, ["spec"])] == [
        ("repo.not-checked", "p/s.json", "not checked: broken symlink")]


def test_a_named_path_below_more_missing_folders_than_the_recursion_limit_names_no_file(tree):
    named = "./missing/" + "x/" * 1200 + "s.json"
    root = tree({"p/.claude-plugin/plugin.json": json.dumps({"name": "p", "mcpServers": named}),
                 "p/s.json": json.dumps({"s": _stdio("npx", "some-mcp")}),
                 ".skillchecker.yaml": PACK})
    assert [(f.id, f.path) for f in run(root, ["spec", "copilot"])] == []


@needs_symlinks
@pytest.mark.parametrize("manifest, named", [
    (".claude-plugin/plugin.json", "./dir/s.json"),
    (".codex-plugin/plugin.json", "./dir/s.json"),
    ("plugin.json", "dir/s.json")])
def test_a_named_mcp_file_through_a_folder_link_out_of_the_plugin_is_read(tree, manifest,
                                                                          named):
    # Claude Code 2.1.357 and Copilot CLI 1.0.129 load elsewhere/s.json through dir; the walk
    # lists it at p/dir/s.json in the plugin.
    root = tree({f"p/{manifest}": json.dumps({"name": "p", "mcpServers": named}),
                 **_only(manifest),
                 "elsewhere/s.json": json.dumps({"s": _stdio("npx", "some-mcp")}),
                 ".skillchecker.yaml": PACK})
    _folder_link("../elsewhere", root / "p/dir")
    assert _mcp_findings(root, ["spec"]) == [(UNPINNED, "p/dir/s.json")]


@needs_symlinks
def test_a_server_of_a_file_named_through_a_folder_link_that_a_later_source_replaces(tree):
    # The walk lists bad.json at p/dir/bad.json, a path the merge knows by where it leads.
    root = tree({"p/.claude-plugin/plugin.json": json.dumps(
                     {"name": "p", "mcpServers": ["./dir/bad.json", "./good.json"]}),
                 "elsewhere/bad.json": _servers(s=_stdio("npx", "s-mcp"), t=_stdio("npx", "t-mcp")),
                 "p/good.json": _servers(s=_stdio("npx", "s-mcp@1.0.0")),
                 ".skillchecker.yaml": PACK})
    _folder_link("../elsewhere", root / "p/dir")
    assert [(p, m.split(": ", 1)[1]) for _, p, _, m in _pack(root)] == [
        ("p/dir/bad.json", "server 't': npx t-mcp")]


@needs_symlinks
def test_a_named_mcp_file_is_read_at_each_path_the_walk_lists_it_at_in_the_plugin(tree):
    # dir/back.json leaves the plugin and leads back to p/s.json, which both hosts load.
    root = tree({"p/.claude-plugin/plugin.json": json.dumps(
                     {"name": "p", "mcpServers": "./dir/back.json"}),
                 "p/s.json": json.dumps({"s": _stdio("npx", "some-mcp")}),
                 "elsewhere/x": "", ".skillchecker.yaml": PACK})
    os.symlink(os.path.join("..", "p", "s.json"), root / "elsewhere/back.json")
    _folder_link("../elsewhere", root / "p/dir")
    assert _mcp_findings(root, ["spec"]) == [(UNPINNED, "p/dir/back.json"), (UNPINNED, "p/s.json")]


@needs_symlinks
@pytest.mark.parametrize("back", [False, True])
def test_a_named_path_through_a_link_out_of_the_root_is_not_followed(tree, tmp_path_factory,
                                                                     back):
    # Both hosts load what the link leads to; the tool looks up no name outside the lint root,
    # so it reads neither the file there nor, through a link back, p/s.json as a named file.
    outside = tmp_path_factory.mktemp("outside")
    root = tree({"p/.claude-plugin/plugin.json": json.dumps(
                     {"name": "p", "mcpServers": "./dir/s.json"}),
                 "p/s.json": json.dumps({"s": _stdio("npx", "some-mcp")}),
                 ".skillchecker.yaml": PACK})
    if back:
        os.symlink(root / "p/s.json", outside / "s.json")
    else:
        (outside / "s.json").write_text(_servers(s=_stdio("npx", "some-mcp")), encoding="utf-8")
    _folder_link(str(outside), root / "p/dir")
    assert sorted((f.id, f.path, f.message) for f in run(root, ["spec"])) == [
        ("repo.not-checked", "p/dir", "not checked: symlink to a path outside the lint root")]


def test_a_manifest_the_host_does_not_install_names_no_mcp_file(tree):
    # Copilot CLI installs no plugin whose legacy name is not lowercase kebab-case; an Agent
    # Plugins manifest has no mcpServers field.
    root = tree({"p/plugin.json": json.dumps({"name": "Not Kebab", "mcpServers": "s.json"}),
                 "q/plugin.json": json.dumps({
                     "$schema": "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json",
                     "name": "q", "mcpServers": "./s.json"}),
                 "p/s.json": _servers(s=ALL_TOOLS_UNPINNED), "q/s.json": _servers(s=ALL_TOOLS_UNPINNED),
                 ".skillchecker.yaml": PACK})
    assert _mcp_findings(root, ["copilot"]) == []


def test_copilot_does_not_report_all_tools_in_a_file_only_another_host_names(tree):
    root = tree({"p/.codex-plugin/plugin.json": json.dumps({"name": "p", "mcpServers": "./s.json"}),
                 "p/s.json": _servers(s=ALL_TOOLS_UNPINNED)})
    assert _mcp_findings(root, ["copilot"]) == []


def test_copilot_reads_its_user_file_in_its_own_format_whatever_another_host_names(tree):
    # Copilot CLI reads ~/.copilot/mcp-config.json only under mcpServers; a Codex manifest
    # that names the file does not make Copilot CLI read the bare format there.
    root = tree({".codex-plugin/plugin.json": json.dumps(
                     {"name": "p", "mcpServers": "./.copilot/mcp-config.json"}),
                 ".copilot/mcp-config.json": json.dumps({"s": ALL_TOOLS_UNPINNED})})
    assert _mcp_findings(root, ["copilot"]) == []


@pytest.mark.parametrize("manifest, named", [
    # Copilot CLI reads a Claude Code manifest too, and Claude Code extracts a bundle.
    (".claude-plugin/plugin.json", "./server.mcpb"),
    (".codex-plugin/plugin.json", "./config.toml"),
    ("plugin.json", "servers.jsonc")])
def test_a_named_file_that_is_not_a_json_file_is_not_read(tree, manifest, named):
    root = tree({f"p/{manifest}": json.dumps({"name": "p", "mcpServers": named}),
                 f"p/{named.removeprefix('./')}": "not JSON", ".skillchecker.yaml": PACK})
    assert [f.id for f in run(root, ["spec", "copilot"])] == []


def test_a_server_a_later_claude_code_source_declares_again_is_still_reported(tree):
    # Copilot CLI reads the file by p/plugin.json, whatever Claude Code replaces after it.
    root = tree({"p/plugin.json": json.dumps({"name": "p", "mcpServers": "s.json"}),
                 "p/.claude-plugin/plugin.json": json.dumps(
                     {"name": "p", "mcpServers": ["./s.json", "./later.json"]}),
                 "p/s.json": _servers(s=_stdio("npx", "s-mcp")),
                 "p/later.json": _servers(s=_stdio("npx", "s-mcp@1.0.0")),
                 ".skillchecker.yaml": PACK})
    assert _mcp_findings(root, ["spec"]) == [(UNPINNED, "p/s.json")]


@pytest.mark.parametrize("bad, good", [
    (_servers(s=_stdio("npx", "s-mcp"), t=_stdio("npx", "t-mcp")),
     _servers(s=_stdio("npx", "s-mcp@1.0.0"))),
    # Claude Code reads a named file with no `mcpServers` key in the bare format.
    (json.dumps({"s": _stdio("npx", "s-mcp"), "t": _stdio("npx", "t-mcp")}),
     json.dumps({"s": _stdio("npx", "s-mcp@1.0.0")})),
    # A remote definition replaces a local one (Claude Code 2.1.357).
    *((_servers(s=_stdio("npx", "s-mcp"), t=_stdio("npx", "t-mcp")),
       _servers(s={"type": kind, "url": "https://example.test/mcp",
                   "headers": {"Authorization": "Bearer ${TOKEN}"}}))
      for kind in ("http", "sse", "ws"))])
def test_a_server_a_later_claude_code_source_replaces_is_not_reported(tree, bad, good):
    # Claude Code loads the sources of `mcpServers` in order, a later definition of a name
    # replacing an earlier one, and no other host loads bad.json.
    root = tree({"p/.claude-plugin/plugin.json": json.dumps(
                     {"name": "p", "mcpServers": ["./bad.json", "./good.json"]}),
                 "p/bad.json": bad, "p/good.json": good, ".skillchecker.yaml": PACK})
    assert [(p, m.split(": ", 1)[1]) for _, p, _, m in _pack(root)] == [
        ("p/bad.json", "server 't': npx t-mcp")]


def test_a_server_one_claude_code_installation_keeps_is_reported(tree):
    # A plugin with no plugin.json installs by each marketplace entry that adds it, and the
    # second entry loads bad.json with nothing after it.
    entries = [{"name": "a", "source": "./p", "mcpServers": ["./bad.json", "./good.json"]},
               {"name": "b", "source": "./p", "mcpServers": ["./bad.json"]}]
    files = {"p/bad.json": _servers(s=_stdio("npx", "s-mcp")),
             "p/good.json": _servers(s=_stdio("npx", "s-mcp@1.0.0")), ".skillchecker.yaml": PACK}
    root = tree({**_marketplace(entries, ".claude-plugin/marketplace.json"), **files})
    assert _mcp_findings(root, ["spec"]) == [(UNPINNED, "p/bad.json")]
    tree(_marketplace(entries[:1], ".claude-plugin/marketplace.json"))
    assert _mcp_findings(root, ["spec"]) == []


def test_a_marketplace_entry_beside_a_plugin_json_replaces_nothing(tree):
    # With a plugin.json, an entry's mcpServers does not apply, so no installation loads the
    # entry's servers and each is read.
    entry = {"name": "p", "source": "./p", "mcpServers": [
        {"s": _stdio("npx", "s-mcp")}, {"s": _stdio("npx", "s-mcp@1.0.0")}]}
    root = tree({**_marketplace([entry], ".claude-plugin/marketplace.json"),
                 "p/skills/a/SKILL.md": "x", ".skillchecker.yaml": PACK})
    assert _mcp_findings(root, ["spec"]) == []
    tree({"p/.claude-plugin/plugin.json": json.dumps({"name": "p"})})
    assert _mcp_findings(root, ["spec"]) == [(UNPINNED, ".claude-plugin/marketplace.json")]


@pytest.mark.parametrize("source", [None, "file"])
def test_a_marketplace_entry_whose_folder_is_not_there_replaces_nothing(tree, source):
    # Claude Code installs nothing from such an entry, so each of its servers is read.
    entry = {"name": "p", "source": "./p", "mcpServers": [
        {"s": _stdio("npx", "s-mcp")}, {"s": _stdio("npx", "s-mcp@1.0.0")}]}
    root = tree({**_marketplace([entry], ".claude-plugin/marketplace.json"),
                 **({"p": "not a folder"} if source else {}), ".skillchecker.yaml": PACK})
    assert _mcp_findings(root, ["spec"]) == [(UNPINNED, ".claude-plugin/marketplace.json")]


def test_a_claude_code_manifest_whose_name_breaks_the_name_rules_names_and_replaces_nothing(
        tree):
    # Claude Code installs no plugin by it, so extra.json is not a file it names, and the inline
    # 's' that a later definition would replace is read.
    manifest = {"name": "p", "mcpServers": ["./extra.json", {"s": _stdio("npx", "s-mcp")},
                                             {"s": _stdio("npx", "s-mcp@1.0.0")}]}
    root = tree({"p/.claude-plugin/plugin.json": json.dumps(manifest),
                 "p/extra.json": _servers(t=_stdio("npx", "t-mcp")), ".skillchecker.yaml": PACK})
    assert _mcp_findings(root, ["spec"]) == [(UNPINNED, "p/extra.json")]
    tree({"p/.claude-plugin/plugin.json": json.dumps({**manifest, "name": "my plugin"})})
    assert _mcp_findings(root, ["spec"]) == [(UNPINNED, "p/.claude-plugin/plugin.json")]


def test_an_entry_of_a_marketplace_file_that_repeats_a_key_replaces_nothing(tree):
    # The file adds no plugin (JsonFiles), so no installation loads the entry's servers, and
    # each is read, whichever value of the repeated key Claude Code reads; nor does the entry
    # name extra.json.
    entry = ('{"name": "p", "source": "./p", "description": "a", "description": "b",'
             ' "mcpServers": ["./extra.json", {"s": {"command": "npx", "args": ["-y", "s-mcp"]}},'
             ' {"s": {"command": "npx", "args": ["-y", "s-mcp@1.0.0"]}}]}')
    root = tree({".claude-plugin/marketplace.json":
                 '{"name": "m", "owner": {"name": "o"}, "plugins": ['
                 + entry.replace('"description": "a", ', '') + ']}\n',
                 "p/extra.json": _servers(t=_stdio("npx", "t-mcp")),
                 "p/skills/a/SKILL.md": "x", ".skillchecker.yaml": PACK})
    assert _mcp_findings(root, ["spec"]) == [(UNPINNED, "p/extra.json")]
    tree({".claude-plugin/marketplace.json":
          '{"name": "m", "owner": {"name": "o"}, "plugins": [' + entry + ']}\n'})
    assert _mcp_findings(root, ["spec"]) == [(UNPINNED, ".claude-plugin/marketplace.json")]


def test_a_marketplace_entry_replaces_only_its_own_servers(tree):
    # The first entry's 's' stays; the second entry's first 's' is replaced in its own list.
    entries = [{"name": "q", "source": "./q", "mcpServers": [{"s": _stdio("npx", "q-mcp")}]},
               {"name": "p", "source": "./p", "mcpServers": [
                   {"s": _stdio("npx", "p-mcp")}, {"s": _stdio("npx", "p-mcp@1.0.0")}]}]
    root = tree({**_marketplace(entries, ".claude-plugin/marketplace.json"),
                 "p/skills/a/SKILL.md": "x", "q/skills/a/SKILL.md": "x",
                 ".skillchecker.yaml": PACK})
    assert [m.split(": ", 1)[1] for *_, m in _pack(root)] == ["server 's': npx q-mcp"]


@pytest.mark.parametrize("earlier", ["file", "inline"])
@pytest.mark.parametrize("later", [
    # Claude Code 2.1.357 loads none of these, so the earlier 's' stays.
    _servers(s={"args": ["s-mcp@1.0.0"]}), _servers(s={"url": "https://example.test/mcp"}),
    _servers(s={"command": "npx", "args": "s-mcp@1.0.0"}),
    _servers(s={"command": "", "args": ["s-mcp@1.0.0"]}),
    _servers(s={"command": "npx", "args": ["s-mcp@1.0.0", 1]}),
    _servers(s={**_stdio("npx", "s-mcp@1.0.0"), "env": {"X": 1}}),
    _servers(s={"type": "http", "url": ""}),
    _servers(s={"type": "http", "url": "https://example.test/mcp", "headers": {"X": 1}}),
    '{"mcpServers": {"s": {"command": "npx", "args": ["s-mcp@1.0.0"]},}}',
    # A repeated key, which Claude Code reads with its last value; the check reads none.
    '{"mcpServers": {"s": {"command": "npx", "args": ["s-mcp"]},'
    ' "s": {"command": "npx", "args": ["s-mcp@1.0.0"]}}}',
    json.dumps({"servers": {"s": _stdio("npx", "s-mcp@1.0.0")}}), None])
def test_a_later_definition_claude_code_does_not_load_replaces_nothing(tree, earlier, later):
    source = "./bad.json" if earlier == "file" else {"s": _stdio("npx", "s-mcp")}
    root = tree({"p/.claude-plugin/plugin.json": json.dumps(
                     {"name": "p", "mcpServers": [source, "./later.json"]}),
                 "p/bad.json": _servers(s=_stdio("npx", "s-mcp")),
                 **({"p/later.json": later} if later else {}), ".skillchecker.yaml": PACK})
    assert _mcp_findings(root, ["spec"]) == [
        (UNPINNED, "p/bad.json" if earlier == "file" else "p/.claude-plugin/plugin.json")]


@pytest.mark.parametrize("text", [
    json.dumps({"s": _stdio("npx", "s-mcp")}),
    json.dumps({"$schema": "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json",
                "name": "cfg", "mcpServers": {"s": _stdio("npx", "s-mcp")}})])
def test_a_later_named_plugin_json_replaces_a_server_and_its_own_is_reported(tree, text):
    # Claude Code 2.1.357 loaded the later file's 's' in place of bad.json's, whatever its
    # $schema; so the server that loads is the later file's.
    root = tree({"p/.claude-plugin/plugin.json": json.dumps(
                     {"name": "p", "mcpServers": ["./bad.json", "./cfg/plugin.json"]}),
                 "p/bad.json": _servers(s=_stdio("npx", "s-mcp")), "p/cfg/plugin.json": text,
                 ".skillchecker.yaml": PACK})
    assert _mcp_findings(root, ["spec"]) == [(UNPINNED, "p/cfg/plugin.json")]


def test_a_server_of_a_named_agent_plugins_plugin_json_a_later_source_replaces_is_not_reported(
        tree):
    # Claude Code 2.1.357 loaded good.json's 's' in place of the named file's; Copilot CLI, which
    # may read the file as the manifest of a plugin at p/cfg, loads no inline server of an
    # Agent Plugins manifest.
    root = tree({"p/.claude-plugin/plugin.json": json.dumps(
                     {"name": "p", "mcpServers": ["./cfg/plugin.json", "./good.json"]}),
                 "p/cfg/plugin.json": json.dumps(
                     {"$schema": "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json",
                      "name": "cfg", "mcpServers": {"s": _stdio("npx", "s-mcp")}}),
                 "p/good.json": _servers(s=_stdio("npx", "s-mcp@1.0.0")),
                 ".skillchecker.yaml": PACK})
    assert _mcp_findings(root, ["spec"]) == []


@pytest.mark.parametrize("later, text", [
    # Claude Code reads later.json in the bare format, 's' included; the pack reads its
    # `servers` key, so its 's' is not checked.
    ("later.json", json.dumps({"s": _stdio("npx", "s-mcp"), "servers": {"command": "node"}}))])
def test_a_later_file_the_pack_reads_otherwise_replaces_nothing(tree, later, text):
    root = tree({"p/.claude-plugin/plugin.json": json.dumps(
                     {"name": "p", "mcpServers": ["./bad.json", f"./{later}"]}),
                 "p/bad.json": _servers(s=_stdio("npx", "s-mcp")), f"p/{later}": text,
                 ".skillchecker.yaml": PACK})
    assert _mcp_findings(root, ["spec"]) == [(UNPINNED, "p/bad.json")]


def test_a_server_of_the_manifest_copilot_cli_reads_is_reported_whatever_replaces_it(tree):
    # Copilot CLI reads p/plugin.json as the plugin's manifest and loads its object of servers.
    root = tree({"p/plugin.json": json.dumps({"name": "p", "mcpServers": {
                     "s": _stdio("npx", "s-mcp")}}),
                 "p/.claude-plugin/plugin.json": json.dumps(
                     {"name": "p", "mcpServers": ["./plugin.json", "./good.json"]}),
                 "p/good.json": _servers(s=_stdio("npx", "s-mcp@1.0.0")),
                 ".skillchecker.yaml": PACK})
    assert _mcp_findings(root, ["spec"]) == [(UNPINNED, "p/plugin.json")]


@pytest.mark.parametrize("again", ["./x/../bad.json", "./../p/bad.json"])
def test_a_file_a_later_path_out_of_the_path_rules_names_again_is_reported(tree, again):
    # Claude Code 2.1.357 loads both, which the manifest reference says it does not read; so
    # bad.json may load last, and its 's' stays.
    root = tree({"p/.claude-plugin/plugin.json": json.dumps(
                     {"name": "p", "mcpServers": ["./bad.json", "./good.json", again]}),
                 "p/bad.json": _servers(s=_stdio("npx", "s-mcp")),
                 "p/good.json": _servers(s=_stdio("npx", "s-mcp@1.0.0")),
                 ".skillchecker.yaml": PACK})
    assert _mcp_findings(root, ["spec"]) == [(UNPINNED, "p/bad.json")]


@pytest.mark.parametrize("host", ["codex", "copilot"])
def test_a_server_another_host_loads_is_reported_whatever_claude_code_replaces(tree, host):
    files = {"codex": {"p/.codex-plugin/plugin.json": json.dumps(
                 {"name": "p", "mcpServers": "./bad.json"})},
             # Copilot CLI uses the entry's file for the plugin at the root, with no servers.
             "copilot": _marketplace([{"name": "r", "source": ".", "mcpServers": "p/bad.json"}])}
    root = tree({"p/.claude-plugin/plugin.json": json.dumps(
                     {"name": "p", "mcpServers": ["./bad.json", "./good.json"]}),
                 "p/bad.json": _servers(s=_stdio("npx", "s-mcp")),
                 "p/good.json": _servers(s=_stdio("npx", "s-mcp@1.0.0")),
                 **files[host], ".skillchecker.yaml": PACK})
    assert _mcp_findings(root, ["spec"]) == [(UNPINNED, "p/bad.json")]


@pytest.mark.parametrize("paths", [None, ["**/s.json"], [{"copilot-plugin": "mcp-servers"}]])
def test_a_host_profile_of_the_config_gets_a_named_mcp_file(tree, paths):
    entry = {"rules": [{"id": "host.acme.all", "severity": "warning", "message": "all",
                        "source": "https://example.test/acme", "check": {"type": "mcp-all-tools"}}],
             **({"paths": paths} if paths else {})}
    profile = {"host": "acme", "title": "Acme", "kinds": {"mcp-config": entry}}
    root = tree({"p/plugin.json": json.dumps({"name": "p", "mcpServers": "s.json"}),
                 "p/s.json": _servers(s=ALL_TOOLS_UNPINNED), "hosts/acme/profile.yaml": profile,
                 ".skillchecker.yaml": {"version": 1, "host-dirs": ["hosts"]}})
    assert [(f.id, f.path) for f in run(root, ["acme"])] == [("host.acme.all", "p/s.json")]


MARKETPLACE = ".github/plugin/marketplace.json"
MARKET_ALL_TOOLS = "host.copilot.plugin-marketplace-all-tools"


def _marketplace(entries: list, at: str = MARKETPLACE) -> dict:
    return {at: json.dumps({"name": "m", "owner": {"name": "o"}, "plugins": entries}, indent=2)}


def _market_findings(root, hosts=("copilot",)):
    return sorted((f.id, f.path, f.line, f.message.split(": ", 1)[1]) for f in run(root, list(hosts))
                  if f.id in (UNPINNED, "host.copilot.mcp-all-tools", MARKET_ALL_TOOLS))


@pytest.mark.parametrize("at", ["marketplace.json", ".plugin/marketplace.json", MARKETPLACE,
                                ".claude-plugin/marketplace.json"])
@pytest.mark.parametrize("source", ["plugins/p", "./plugins/p/"])
@pytest.mark.parametrize("manifest", [{"plugins/p/plugin.json": json.dumps({"name": "p"})}, {}])
def test_copilot_and_the_pack_read_the_mcp_file_a_marketplace_entry_names(tree, at, source,
                                                                          manifest):
    # The path starts at the plugin's source folder, as a legacy manifest's paths do.
    path = "plugins/p/config/servers.json"
    root = tree({**_marketplace([{"name": "p", "source": source,
                                  "mcpServers": "config/servers.json"}], at),
                 **manifest, path: _servers(s=ALL_TOOLS_UNPINNED), ".skillchecker.yaml": PACK})
    assert _mcp_findings(root, ["copilot"]) == [("host.copilot.mcp-all-tools", path),
                                                 (UNPINNED, path)]


@pytest.mark.parametrize("source, below", [
    ("plugins/p", 0), ({"source": "github", "repo": "owner/p"}, 3)])
def test_copilot_and_the_pack_read_the_inline_servers_of_a_marketplace_entry(tree, source, below):
    # Copilot CLI uses them for a plugin whose files are elsewhere too, such as on GitHub.
    root = tree({**_marketplace([{"name": "p", "source": source,
                                  "mcpServers": {"s": ALL_TOOLS_UNPINNED}}]),
                 "plugins/p/plugin.json": json.dumps({"name": "p"}), ".skillchecker.yaml": PACK})
    assert _market_findings(root) == [
        (MARKET_ALL_TOOLS, MARKETPLACE, 18 + below, "server 's'"),
        (UNPINNED, MARKETPLACE, 15 + below, "server 's': npx some-mcp")]


@pytest.mark.parametrize("source", ["q", "./q", "deep/q"])
def test_copilot_reads_an_entry_source_below_the_marketplace_plugin_root(tree, source):
    # Copilot CLI 1.0.129 reads every path source below metadata.pluginRoot, also with './'.
    text = json.dumps({"name": "m", "owner": {"name": "o"}, "metadata": {"pluginRoot": "sub"},
                       "plugins": [{"name": "q", "source": source, "mcpServers": "s.json"}]})
    folder = posixpath.normpath(f"sub/{source}")
    root = tree({MARKETPLACE: text, f"{folder}/s.json": _servers(s=ALL_TOOLS_UNPINNED),
                 f"{posixpath.normpath(source)}/s.json": _servers(t=ALL_TOOLS_UNPINNED),
                 ".skillchecker.yaml": PACK})
    assert _mcp_findings(root, ["copilot"]) == [("host.copilot.mcp-all-tools", f"{folder}/s.json"),
                                                 (UNPINNED, f"{folder}/s.json")]


def test_a_marketplace_entry_path_starts_at_its_source_below_a_nested_marketplace(tree):
    root = tree({**_marketplace([{"name": "p", "source": "p", "mcpServers": "s.json"}],
                                "m/marketplace.json"),
                 "m/p/s.json": _servers(s=ALL_TOOLS_UNPINNED),
                 "p/s.json": _servers(t=ALL_TOOLS_UNPINNED), ".skillchecker.yaml": PACK})
    assert _mcp_findings(root, ["copilot"]) == [("host.copilot.mcp-all-tools", "m/p/s.json"),
                                                 (UNPINNED, "m/p/s.json")]


AGENT_PLUGINS = "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json"


@pytest.mark.parametrize("own", [
    {"plugins/p/.mcp.json": _servers(o=_stdio("node", "o.js"))},
    {"plugins/p/.github/mcp.json": _servers(o=_stdio("node", "o.js"))},
    {"plugins/p/plugin.json": json.dumps({"name": "p", "mcpServers": {"o": _stdio("node", "o.js")}})},
    # Copilot CLI 1.0.129 uses no entry's servers for an Agent Plugins plugin, whose MCP
    # configuration is its mcp.json alone, also when it has none.
    {"plugins/p/plugin.json": json.dumps({"$schema": AGENT_PLUGINS, "name": "p"}),
     "plugins/p/mcp.json": json.dumps({"mcpServers": {}})},
    {"plugins/p/plugin.json": json.dumps({"$schema": AGENT_PLUGINS, "name": "p"})},
    # It installs no plugin whose legacy name is not lowercase kebab-case, nor one whose Agent
    # Plugins manifest is not at its root.
    {"plugins/p/plugin.json": json.dumps({"name": "Not Kebab"})},
    {"plugins/p/.plugin/plugin.json": json.dumps({"$schema": AGENT_PLUGINS, "name": "p"})}])
def test_copilot_reads_no_entry_servers_for_a_plugin_with_its_own_mcp_configuration(tree, own):
    root = tree({**_marketplace([{"name": "p", "source": "plugins/p",
                                  "mcpServers": {"s": ALL_TOOLS_UNPINNED}},
                                 {"name": "q", "source": "plugins/p", "mcpServers": "s.json"}]),
                 "plugins/p/s.json": _servers(s=ALL_TOOLS_UNPINNED), **own,
                 ".skillchecker.yaml": PACK})
    # The pack reads every server the marketplace file declares; no host reads the named file.
    assert _market_findings(root) == [(UNPINNED, MARKETPLACE, 15, "server 's': npx some-mcp")]


def test_copilot_reads_no_entry_servers_for_a_source_folder_that_is_not_there(tree):
    # Copilot CLI installs nothing from it.
    root = tree({**_marketplace([{"name": "p", "source": "plugins/p",
                                  "mcpServers": {"s": ALL_TOOLS_UNPINNED}}]),
                 ".skillchecker.yaml": PACK})
    assert _market_findings(root) == [(UNPINNED, MARKETPLACE, 15, "server 's': npx some-mcp")]


@pytest.mark.parametrize("named", ["../shared/s.json", "/plugins/shared/s.json", "x/../s.json",
                                   "x\\s.json", "s.json/", "s.jsonc"])
def test_a_path_of_a_marketplace_entry_that_the_host_refuses_is_not_read(tree, named):
    root = tree({**_marketplace([{"name": "p", "source": "plugins/p", "mcpServers": named}]),
                 "plugins/shared/s.json": _servers(s=ALL_TOOLS_UNPINNED),
                 "plugins/p/s.json": _servers(s=ALL_TOOLS_UNPINNED),
                 "plugins/p/x/s.json": _servers(s=ALL_TOOLS_UNPINNED),
                 "plugins/p/s.jsonc": _servers(s=ALL_TOOLS_UNPINNED), ".skillchecker.yaml": PACK})
    assert _market_findings(root) == []


@pytest.mark.parametrize("source", ["../p", "/p", "q/../p", "", 7, None, ["p"]])
def test_a_marketplace_entry_whose_source_the_host_refuses_names_no_mcp_file(tree, source):
    # A source is a path from the marketplace root, as a component path is from the plugin's,
    # or an object; an entry with any other installs nothing, so no server of it is used.
    entry = {"name": "p", "source": source, "mcpServers": "s.json"}
    inline = {"name": "q", "source": source, "mcpServers": {"s": {**_stdio("node", "s.js"),
                                                                  "tools": ["*"]}}}
    root = tree({**_marketplace([entry, inline], "m/marketplace.json"),
                 "p/s.json": _servers(s=ALL_TOOLS_UNPINNED),
                 "m/p/s.json": _servers(s=ALL_TOOLS_UNPINNED), ".skillchecker.yaml": PACK})
    assert _market_findings(root) == []


@pytest.mark.parametrize("source", ["/p", "", "C:p"])
def test_a_source_the_host_refuses_stays_refused_below_a_plugin_root(tree, source):
    text = json.dumps({"name": "m", "owner": {"name": "o"}, "metadata": {"pluginRoot": "sub"},
                       "plugins": [{"name": "p", "source": source, "mcpServers": "s.json"}]})
    root = tree({MARKETPLACE: text, "sub/p/s.json": _servers(s=ALL_TOOLS_UNPINNED),
                 "sub/s.json": _servers(s=ALL_TOOLS_UNPINNED), ".skillchecker.yaml": PACK})
    assert _market_findings(root) == []


def test_a_marketplace_entry_path_starts_at_the_plugin_source_not_the_marketplace_root(tree):
    root = tree({**_marketplace([{"name": "p", "source": "plugins/p", "mcpServers": "s.json"}]),
                 "s.json": _servers(s=ALL_TOOLS_UNPINNED), ".skillchecker.yaml": PACK})
    assert _market_findings(root) == []


LOCATIONS = ["marketplace.json", ".plugin/marketplace.json", MARKETPLACE,
             ".claude-plugin/marketplace.json"]


@pytest.mark.parametrize("first, later", list(zip(LOCATIONS, LOCATIONS[1:])))
def test_copilot_reads_the_first_marketplace_file_of_a_folder_only(tree, first, later):
    root = tree({**_marketplace([{"name": "a", "source": "a", "mcpServers": "s.json"}], first),
                 **_marketplace([{"name": "b", "source": "b", "mcpServers": "s.json"},
                                 {"name": "c", "source": "c", "mcpServers": {"s": ALL_TOOLS_UNPINNED}}],
                                later),
                 "a/s.json": _servers(s=ALL_TOOLS_UNPINNED), "b/s.json": _servers(s=ALL_TOOLS_UNPINNED),
                 "c/plugin.json": json.dumps({"name": "c"}), ".skillchecker.yaml": PACK})
    # The pack reads the inline servers of a .claude-plugin/marketplace.json, as Claude Code
    # reads that file whatever lies beside it.
    claude = [(UNPINNED, later)] if later == ".claude-plugin/marketplace.json" else []
    assert [(rule, path) for rule, path, *_ in _market_findings(root)] == sorted([
        ("host.copilot.mcp-all-tools", "a/s.json"), (UNPINNED, "a/s.json"), *claude])


def test_servers_of_one_name_in_two_marketplace_entries_are_each_read(tree):
    root = tree({**_marketplace([{"name": "a", "source": "a", "mcpServers": {"s": _stdio("npx", "a-mcp")}},
                                 {"name": "b", "source": "b", "mcpServers": {"s": _stdio("npx", "b-mcp")}}]),
                 ".skillchecker.yaml": PACK})
    assert [detail for *_, detail in _market_findings(root, ["spec"])] == [
        "server 's': npx a-mcp", "server 's': npx b-mcp"]


def test_two_entries_that_declare_one_server_alike_on_one_line_are_two_findings(tree):
    shell = {"command": "sh", "args": ["-c", "cd /srv && npx -y some-mcp"]}
    entries = [{"name": n, "source": {"source": "github", "repo": f"owner/{n}"},
                "mcpServers": {"s": ALL_TOOLS_UNPINNED, "t": shell}} for n in ("a", "b")]
    text = json.dumps({"name": "m", "owner": {"name": "o"}, "plugins": entries})
    root = tree({MARKETPLACE: text, ".skillchecker.yaml": PACK})
    found = [(f.id, f.line, f.fingerprint) for f in run(root, ["copilot"])]
    assert sorted(rule for rule, *_ in found) == [MARKET_ALL_TOOLS, MARKET_ALL_TOOLS,
                                                  "repo.not-checked", "repo.not-checked",
                                                  UNPINNED, UNPINNED]
    assert len({fingerprint for *_, fingerprint in found}) == 6


@pytest.mark.parametrize("at, s_json, found", [
    # Claude Code reads this file: a later definition of a name replaces an earlier one.
    (".claude-plugin/marketplace.json", _servers(w=_stdio("npx", "w-mcp@1.0.0")), ["u"]),
    # Claude Code does not read this one, and Copilot CLI reads no list: nothing replaces.
    (MARKETPLACE, _servers(w=_stdio("npx", "w-mcp@1.0.0")), ["w", "s", "u"]),
    # s.json declares no 'w', so nothing replaces the map before it.
    (".claude-plugin/marketplace.json", _servers(x=_stdio("npx", "x-mcp@1.0.0")), ["w", "u"])])
def test_the_pack_reads_the_servers_of_a_marketplace_entry_list(tree, at, s_json, found):
    # Claude Code's form, a list of paths and server maps, which Copilot CLI does not document.
    before = {"w": {**_stdio("npx", "w-mcp"), "env": {"GITHUB_TOKEN": GITHUB}}}
    entry = {"name": "p", "source": "./p", "mcpServers": [
        before, "./s.json", {"s": _stdio("npx", "s-mcp")}, {"s": _stdio("npx", "s-mcp@1.0.0")},
        {"u": {**_stdio("npx", "u-mcp"), "tools": ["*"]}}]}
    root = tree({**_marketplace([entry], at), "p/s.json": s_json, ".skillchecker.yaml": PACK})
    assert [(rule, detail.split("'")[1]) for rule, _, _, detail in _market_findings(root)] == [
        (UNPINNED, name) for name in found]
    assert [detail for *_, detail in _credentials(root)] == ["env value: a GitHub token"]


def test_a_named_mcp_file_called_marketplace_json_keeps_its_own_servers(tree):
    entry = {"name": "e", "source": {"source": "github", "repo": "owner/e"},
             "mcpServers": {"e": ALL_TOOLS_UNPINNED}}
    text = json.dumps({"name": "m", "owner": {"name": "o"}, "plugins": [entry],
                       "mcpServers": {"s": ALL_TOOLS_UNPINNED}})
    root = tree({"p/plugin.json": json.dumps({"name": "p", "mcpServers": "cfg/marketplace.json"}),
                 "p/cfg/marketplace.json": text, ".skillchecker.yaml": PACK})
    # Each server once per rule: the top-level one as an MCP file, the entry's as a marketplace.
    assert sorted((rule, detail.split(":")[0]) for rule, _, _, detail in _market_findings(root)) == [
        ("host.copilot.mcp-all-tools", "server 's'"),
        (MARKET_ALL_TOOLS, "server 'e'"),
        (UNPINNED, "server 'e'"), (UNPINNED, "server 's'")]


def test_the_pack_reads_a_claude_code_marketplace_file_that_copilot_cli_does_not(tree):
    # Claude Code reads .claude-plugin/marketplace.json whatever lies beside it.
    entry = {"name": "p", "source": {"source": "github", "repo": "owner/p"}}
    root = tree({**_marketplace([{**entry, "mcpServers": {"a": ALL_TOOLS_UNPINNED}}]),
                 **_marketplace([{**entry, "mcpServers": {"b": ALL_TOOLS_UNPINNED}}],
                                ".claude-plugin/marketplace.json"),
                 ".skillchecker.yaml": PACK})
    assert [(rule, path, detail.split(":")[0]) for rule, path, _, detail in _market_findings(root)] == [
        (MARKET_ALL_TOOLS, MARKETPLACE, "server 'a'"),
        (UNPINNED, ".claude-plugin/marketplace.json", "server 'b'"),
        (UNPINNED, MARKETPLACE, "server 'a'")]


def test_a_credential_in_any_marketplace_entry_is_reported(tree):
    # Also in an entry whose plugin ships its own MCP configuration: it is written in the file.
    server = {**_stdio("node", "s.js"), "env": {"GITHUB_TOKEN": GITHUB}}
    root = tree({**_marketplace([{"name": "p", "source": "p", "mcpServers": {"s": server}}]),
                 "p/.mcp.json": _servers(), ".skillchecker.yaml": PACK})
    assert _credentials(root) == [(MARKETPLACE, 17, "env value: a GitHub token")]


def test_copilot_warns_on_a_marketplace_file_it_cannot_read_as_json(tree):
    # The pack reads it as JSON with comments; the page does not say how Copilot CLI reads it.
    # It is still the first file of its folder: the later one is not read, nor a file either
    # names.
    entry = {"name": "p", "source": {"source": "github", "repo": "owner/p"},
             "mcpServers": {"s": _stdio("npx", "s-mcp")}}
    named = {"name": "q", "source": "q", "mcpServers": "s.json"}
    text = "// a comment\n" + _marketplace([entry, named])[MARKETPLACE]
    root = tree({"marketplace.json": text, **_marketplace([{**named, "source": "r"}]),
                 "q/s.json": _servers(s=ALL_TOOLS_UNPINNED), "r/s.json": _servers(s=ALL_TOOLS_UNPINNED),
                 ".skillchecker.yaml": PACK})
    assert [(f.id, f.path) for f in run(root, ["spec"])] == [(UNPINNED, "marketplace.json")]
    assert [(f.id, f.path) for f in run(root, ["copilot"]) if f.id != UNPINNED] == [
        ("host.copilot.plugin-marketplace-json", "marketplace.json")]


def test_copilot_warns_on_a_marketplace_json_that_is_not_an_object(tree):
    # Such as a file of data that is no marketplace: a warning, which fails no default run.
    root = tree({"data/marketplace.json": "[1, 2]"})
    assert [(f.id, f.severity.value) for f in run(root, ["copilot"])] == [
        ("host.copilot.plugin-marketplace-json", "warning")]


def test_copilot_reads_no_file_a_marketplace_names_when_it_repeats_a_key(tree):
    text = ('{"name": "m", "name": "m", "owner": {"name": "o"},'
            ' "plugins": [{"name": "q", "source": "q", "mcpServers": "s.json"}]}')
    root = tree({MARKETPLACE: text, "q/s.json": _servers(s=ALL_TOOLS_UNPINNED),
                 ".skillchecker.yaml": PACK})
    assert [(f.id, f.path) for f in run(root, ["copilot"])] == [
        ("host.copilot.plugin-marketplace-duplicate-key", MARKETPLACE)]


CODEX = ".codex/config.toml"
CODEX_SERVER = '[mcp_servers.docs]\ncommand = "uvx"\nargs = ["--from", "markitdown-mcp", "markitdown"]\n'


def _toml_pack(tree, text, path=CODEX):
    root = tree({path: text, ".skillchecker.yaml": PACK})
    return [(p, line, m.split(": ", 1)[1]) for _, p, line, m in _pack(root)]


@pytest.mark.parametrize("text, line", [
    # A [mcp_servers.<name>] table, as Codex's MCP page shows them.
    ('model = "m"\n\n[mcp_servers.docs]\ncommand = "uvx"\nargs = [\n  "--from",\n'
     '  "markitdown-mcp",  # latest\n  "markitdown",\n]\n', 7),
    # Dotted keys, with a quoted name.
    ('mcp_servers."docs".command = "uvx"\n'
     'mcp_servers."docs".args = ["--from", \'markitdown-mcp\', "markitdown"]\n', 2),
    # An inline table under [mcp_servers], its array over two lines.
    ('[mcp_servers]\ndocs = { command = "uvx", args = [\n  "--from", "markitdown-mcp", "markitdown"] }\n',
     3),
    # Text that looks like a table, a key or an array, in strings and comments.
    ('note = """\n[mcp_servers.docs]\nargs = ["x"]\n"""\n# args = [\n[mcp_servers.docs]\n'
     'env = { A = "]", B = \'#\' }\ncommand = "uvx" # [x]\n'
     'args = ["--from", """markitdown-mcp""", "markitdown"]\n', 9),
    # Arrays of tables before the server, and its env table after it.
    ('[[skills.config]]\npath = "a"\n[[skills.config]]\npath = "b"\n' + CODEX_SERVER
     + '[mcp_servers.docs.env]\nA = "1"\n', 7),
    # A BOM at the start, which Codex skips.
    ("\ufeff" + CODEX_SERVER, 3),
])
def test_codex_config_toml_servers_are_reported_on_the_line_of_the_package_spec(tree, text, line):
    assert _toml_pack(tree, text) == [(CODEX, line, "server 'docs': uvx markitdown-mcp")]


@pytest.mark.parametrize("path", [CODEX, "sub/dir/.codex/config.toml"])
def test_each_codex_config_toml_is_read(tree, path):
    # .codex/config.toml at the root is also the user's file, linting the home folder.
    assert [p for p, _, _ in _toml_pack(tree, CODEX_SERVER, path)] == [path]


@pytest.mark.parametrize("git, found", [(True, [("config.toml", 3)]), (False, [])])
def test_a_codex_folder_linted_as_the_root_is_read_inside_a_git_checkout(tree, git, found):
    # A kind's globs match from each folder above the root up to the Git root, and only then.
    root = tree({CODEX: CODEX_SERVER, ".codex/.skillchecker.yaml": PACK})
    if git:
        (root / ".git").mkdir()
    assert [(p, line) for _, p, line, _ in _pack(root / ".codex")] == found


@pytest.mark.parametrize("path", ["config.toml", "codex/config.toml", ".codex/other.toml",
                                  "p/.codex-plugin/config.toml"])
def test_a_toml_file_other_than_a_codex_config_toml_is_not_read(tree, path):
    assert _toml_pack(tree, CODEX_SERVER, path) == []


@pytest.mark.parametrize("text", [
    # Codex reads its servers under mcp_servers only.
    '[mcpServers.docs]\ncommand = "npx"\nargs = ["some-mcp"]\n',
    '[servers.docs]\ncommand = "npx"\nargs = ["some-mcp"]\n',
    'docs = { command = "npx", args = ["some-mcp"] }\n',
    # An exact version, and a remote server.
    '[mcp_servers.a]\ncommand = "npx"\nargs = ["-y", "some-mcp@1.2.3"]\n'
    '[mcp_servers.b]\nurl = "https://mcp.example.test/mcp"\n',
])
def test_a_codex_config_toml_without_an_unpinned_server_is_not_reported(tree, text):
    assert _toml_pack(tree, text) == []


def test_a_codex_config_toml_that_is_not_toml_is_not_checked_and_says_so(tree):
    root = tree({CODEX: '[mcp_servers.secret-name]\n[mcp_servers.secret-name]\n',
                 ".skillchecker.yaml": PACK})
    found = [(f.id, f.path, f.line, f.message) for f in run(root, ["spec", "copilot", "codex"])]
    assert found == [("repo.frontmatter-unchecked", CODEX, 2,
                      "frontmatter does not parse, so these checks did not run: not TOML (repo)")]


def test_copilot_reads_no_codex_config_toml(tree):
    text = '[mcp_servers.s]\ncommand = "npx"\nargs = ["some-mcp"]\ntools = ["*"]\n'
    root = tree({CODEX: text, "s/.mcp.json": "[]", ".skillchecker.yaml": {"version": 1}})
    assert [(f.id, f.path) for f in run(root, ["copilot"])] == [
        ("host.copilot.mcp-config-json", "s/.mcp.json")]


def test_a_toml_file_of_a_kind_read_as_markdown_keeps_its_frontmatter_servers(tree):
    # Only the reader of the role decides the format: here YAML frontmatter, as in 0.21.0.
    rule = {"id": "repo.launch", "kinds": ["custom"], "severity": "warning", "message": "m",
            "source": "https://example.test/guide", "check": {"type": "mcp-unpinned-package"}}
    root = tree({"custom.toml": "---\nmcpServers:\n  docs: {command: npx, args: [foo]}\n---\n",
                 ".skillchecker.yaml": {"version": 1, "kinds": {"custom": ["**/*.toml"]},
                                        "rules": [rule]}})
    assert [(f.id, f.line) for f in run(root, ["spec"])] == [("repo.launch", 3)]


CREDENTIAL = "security.mcp-literal-credential"
# Made-up values in each credential's shape, built from parts so that no secret scanner reads
# this file as holding one.
GITHUB = "ghp" + "_" + "a1B2" * 9
GITHUB_FINE = "github" + "_pat_" + "a1B2" * 20 + "c3"
AWS = "AKIA" + "Q7" * 8
SLACK = "xoxb" + "-" + "1234-5678-" + "a1B2" * 6
SK = "sk" + "-proj-" + "a1B2" * 10
SUPABASE = "sbp" + "_" + "0a1b" * 10
CONTEXT7 = "ctx7sk" + "-" + "0a1b2c3d-0a1b-0a1b-0a1b-0a1b2c3d4e5f"
SLACK_APP = "xapp" + "-" + "1-A0123-" + "a1B2" * 6
ANTHROPIC = "sk" + "-ant-api03-" + "a1B2" * 10
BEARER = "Bearer " + "a1B2" * 8
# RFC 7617: base64 of user-id ":" password, here one with no digit.
BASIC = "Basic " + base64.b64encode(b"user:secretpass").decode()


def _credentials(root, hosts=("spec",)):
    return [(f.path, f.line, f.message.split(": ", 1)[1]) for f in run(root, list(hosts))
            if f.id == CREDENTIAL]


def _env_and_headers(env=None, headers=None, path=".mcp.json"):
    server = {"command": "node", "args": ["server.js"]}
    server.update({} if env is None else {"env": env})
    server.update({} if headers is None else {"url": "https://mcp.example.test", "headers": headers})
    return {path: _servers(s=server), ".skillchecker.yaml": PACK}


@pytest.mark.parametrize("field, key, value, label", [
    ("env", "GITHUB_TOKEN", GITHUB, "a GitHub token"),
    ("env", "GH_TOKEN", GITHUB_FINE, "a GitHub token"),
    ("env", "AWS_ACCESS_KEY_ID", AWS, "an AWS access key ID"),
    ("env", "SLACK_BOT_TOKEN", SLACK, "a Slack token"),
    ("env", "SLACK_APP_TOKEN", SLACK_APP, "a Slack token"),
    ("env", "OPENAI_API_KEY", SK, "an sk- API key"),
    ("env", "ANTHROPIC_API_KEY", ANTHROPIC, "an sk- API key"),
    ("env", "SUPABASE_ACCESS_TOKEN", SUPABASE, "a Supabase access token"),
    ("headers", "CONTEXT7_API_KEY", CONTEXT7, "a Context7 API key"),
    # The shape, whatever the name.
    ("env", "SETTINGS", GITHUB, "a GitHub token"),
    ("headers", "X-Api-Key", SK, "an sk- API key"),
    # Anywhere in the value, also after a placeholder of the same shape.
    ("env", "GITHUB_TOKEN", "ghp" + "_" + "x" * 36 + " " + GITHUB, "a GitHub token"),
    # A reference's default value is written in the file.
    ("env", "GITHUB_TOKEN", "${GITHUB_TOKEN:-" + GITHUB + "}", "a GitHub token"),
    ("headers", "Authorization", "Bearer ${API_TOKEN:-" + "a1B2" * 8 + "}", "credentials"),
    # Also under the name input or env, as Claude Code reads `${input:-...}`.
    ("headers", "Authorization", "Bearer ${input:-" + "a1B2" * 4 + "}", "credentials"),
    # An env value with a scheme, as mcp-remote passes an Authorization header through env.
    ("env", "AUTH_HEADER", BEARER, "credentials"),
    ("env", "AUTH_HEADER", BASIC, "credentials"),
    # An Authorization header's credentials (RFC 9110), with or without a scheme, from 16
    # characters.
    ("headers", "Authorization", BEARER, "credentials"),
    ("headers", "Authorization", "Bearer " + "a1" * 8, "credentials"),
    ("headers", "authorization", "Basic " + "dXNlcjpwYXNzd29yZDEy", "credentials"),
    ("headers", "Authorization", BASIC, "credentials"),
    ("headers", "Authorization", "a1B2" * 8, "credentials"),
    # In an Authorization header, after any scheme.
    ("headers", "Authorization", "Token " + "a1B2" * 8, "credentials"),
    # A shape in Authorization is named by its shape.
    ("headers", "Authorization", "Bearer " + GITHUB, "a GitHub token"),
    ("headers", "Authorization", "Bearer sbp" + "_oauth_" + "0a1b" * 10, "a Supabase access token"),
    # The shortest random parts.
    ("env", "GITHUB_TOKEN", "ghp" + "_" + "a1" * 15, "a GitHub token"),
    ("env", "T", "sbp" + "_oauth_" + "a1" * 15, "a Supabase access token"),
    ("env", "T", "sbp" + "_v0_" + "a1" * 15, "a Supabase access token"),
    # GitHub's, AWS's and Slack's other prefixes.
    ("env", "T", "gho" + "_" + "a1B2" * 9, "a GitHub token"),
    ("env", "T", "ghs" + "_" + "a1B2" * 9, "a GitHub token"),
    ("env", "T", "ghu" + "_" + "a1B2" * 9, "a GitHub token"),
    ("env", "T", "ghr" + "_" + "a1B2" * 9, "a GitHub token"),
    ("env", "T", "ASIA" + "Q7" * 8, "an AWS access key ID"),
    ("env", "T", "xwfp" + "-" + "a1B2" * 6, "a Slack token"),
    # Supabase's OAuth and versioned access tokens.
    ("env", "SUPABASE_ACCESS_TOKEN", "sbp" + "_oauth_" + "0a1b" * 10, "a Supabase access token"),
    ("env", "SUPABASE_ACCESS_TOKEN", "sbp" + "_v0_" + "0a1b" * 10, "a Supabase access token"),
    # Basic credentials of any length, padded or not.
    ("headers", "Authorization", "Basic " + base64.b64encode(b"u:p1").decode(), "credentials"),
])
def test_a_literal_credential_in_env_or_headers_is_reported(tree, field, key, value, label):
    assert not any(c.isdigit() for c in BASIC.split()[1])
    root = tree(_env_and_headers(**{field: {key: value}}))
    assert [detail for *_, detail in _credentials(root)] == [f"{field} value: {label}"]


@pytest.mark.parametrize("field, key, value", [
    # Each host's references to a variable (docs/mcp-config.md, Variable references), also one
    # whose name has a credential's shape.
    ("env", "GITHUB_TOKEN", "${GITHUB_TOKEN}"),
    ("env", "GITHUB_TOKEN", "${" + GITHUB + "}"),
    ("env", "GITHUB_TOKEN", "$" + GITHUB),
    ("env", "GITHUB_TOKEN", "${env:" + GITHUB + "}"),
    ("env", "GITHUB_TOKEN", "${input:github-token}"),
    ("env", "OPENAI_API_KEY", "${input:" + SK + "}"),
    ("headers", "Authorization", "Bearer ${API_TOKEN}"),
    ("headers", "Authorization", "Bearer ${input:api-token}"),
    ("headers", "Authorization", "Bearer $API_TOKEN"),
    ("env", "AUTH_HEADER", "Bearer ${API_TOKEN}"),
    # In env, a value is read as an Authorization header's credentials only after a scheme, and
    # only after Bearer or Basic.
    ("env", "T", "a1B2" * 8),
    ("env", "AUTH_HEADER", "Token " + "a1B2" * 8),
    # The text around a reference is not joined across it.
    ("headers", "Authorization", "Bearer ${ORG}" + "a1B2" * 4),
    # Placeholders: a credential's random part with no digit, or no letter.
    ("env", "GITHUB_TOKEN", "ghp" + "_" + "x" * 36),
    ("env", "OPENAI_API_KEY", "sk-" + "your-api-key-goes-here"),
    ("env", "ANTHROPIC_API_KEY", "sk-ant-api03-" + "your-api-key-goes-here"),
    ("env", "AWS_ACCESS_KEY_ID", "AKIA" + "X" * 16),
    ("headers", "Authorization", "Bearer YOUR_API_TOKEN_HERE"),
    ("headers", "Authorization", "Bearer replace-with-your-read-only-token"),
    ("headers", "Authorization", "Bearer " + "1234" * 8),
    # A version in a prefix is no random part.
    ("env", "OPENROUTER_API_KEY", "sk-or-v1-" + "your-api-key-goes-here"),
    ("env", "SLACK_APP_TOKEN", "xapp-1-" + "your-app-level-token"),
    # Basic credentials that are not base64 of a user-id, ':' and a password (RFC 7617).
    ("headers", "Authorization", "Basic YOUR_BASE64_CREDENTIALS"),
    ("headers", "Authorization", "Basic " + base64.b64encode(b"no colon in this one 42").decode()),
    # Too short to be a credential, or not credentials (RFC 9110 token68).
    ("headers", "Authorization", "Bearer abc123"),
    ("headers", "Authorization", "Bearer " + "a1" * 7 + "a"),
    ("headers", "Authorization", "Bearer a1b2 c3d4 e5f6 g7h8 i9j0"),
    # Runs of 7 letters and digits, each with both, are no random part.
    ("headers", "Authorization", "Bearer a1b2c3d-e4f5g6h-i7j8k9l"),
    ("env", "GITHUB_TOKEN", "ghp" + "_" + "a1" * 14 + "a"),
    ("env", "T", "sbp" + "_oauth_" + "a1" * 14 + "a"),
    ("env", "T", "sbp" + "_v0_" + "a1" * 14 + "a"),
    ("env", "AWS_ACCESS_KEY_ID", "AKIA" + "Q7" * 8 + "Q"),
    # Not a credential: a name that reads as one, with a path, a flag, a secret manager's
    # reference or a class name; a long value in another header.
    ("env", "API_TOKEN_FILE", "/home/user/.config/token-2024.txt"),
    ("env", "HF_HUB_DISABLE_IMPLICIT_TOKEN", "1"),
    ("env", "OPENROUTER_API_KEY", "op://Private/openrouter-2/credential"),
    ("env", "AZURE_TOKEN_CREDENTIALS", "AzureCliCredential"),
    ("headers", "x-organization-id", "123e4567-e89b-12d3-a456-426614174000"),
    # A shape inside a longer word.
    ("env", "NAME", "my" + GITHUB),
])
def test_a_reference_placeholder_or_other_value_is_not_reported(tree, field, key, value):
    assert _credentials(tree(_env_and_headers(**{field: {key: value}}))) == []


def test_the_credential_finding_is_a_pack_warning_on_the_line_of_its_key(tree):
    text = ('{\n  "mcpServers": {\n    "api": {\n      "url": "https://mcp.example.test",\n'
            f'      "headers": {{\n        "Accept": "*/*",\n        "Authorization": "{BEARER}"\n'
            '      }\n    }\n  }\n}\n')
    root = tree({".mcp.json": text, ".skillchecker.yaml": PACK})
    [finding] = [f for f in run(root, ["spec"]) if f.id == CREDENTIAL]
    assert (finding.path, finding.line, finding.host, finding.severity.value) == (
        ".mcp.json", 7, "repo", "warning")
    assert finding.message.endswith(": headers value: credentials")


@pytest.mark.parametrize("path, text", [
    (".vscode/mcp.json", json.dumps({"servers": {"s": {"command": "node", "env": {"T": GITHUB}}}})),
    (".github/mcp.json", json.dumps({"s": {"command": "node", "env": {"T": GITHUB}}})),
    ("home/.copilot/mcp-config.json", _servers(s={"command": "node", "env": {"T": GITHUB}})),
    ("p/.claude-plugin/plugin.json",
     json.dumps({"name": "p", "mcpServers": {"s": {"command": "node", "env": {"T": GITHUB}}}})),
    (CODEX, f'[mcp_servers.s]\ncommand = "node"\n[mcp_servers.s.env]\nT = "{GITHUB}"\n'),
])
def test_each_mcp_file_is_read_for_credentials(tree, path, text):
    root = tree({path: text, ".skillchecker.yaml": PACK})
    assert [(p, detail) for p, _, detail in _credentials(root)] == [
        (path, "env value: a GitHub token")]


def test_codex_http_headers_are_read_for_credentials_and_its_variable_names_are_not(tree):
    # Each of these names a variable; a name in a credential's shape is still a name.
    text = ('[mcp_servers.api]\nurl = "https://mcp.example.test"\n'
            f'bearer_token_env_var = "{GITHUB}"\nenv_vars = ["{GITHUB}"]\n'
            f'env_http_headers = {{ "Authorization" = "{BEARER.split()[1]}", "X-Key" = "{GITHUB}" }}\n'
            f'http_headers = {{ "Authorization" = "{BEARER}" }}\n')
    root = tree({CODEX: text, ".skillchecker.yaml": PACK})
    assert _credentials(root) == [(CODEX, 6, "http_headers value: credentials")]


def test_http_headers_are_read_for_credentials_in_a_json_file(tree):
    # Codex reads a plugin's .mcp.json servers as its config.toml's, headers under http_headers.
    server = {"url": "https://mcp.example.test", "http_headers": {"Authorization": BEARER}}
    root = tree({".mcp.json": _servers(s=server), ".skillchecker.yaml": PACK})
    assert [detail for *_, detail in _credentials(root)] == ["http_headers value: credentials"]


TOKEN_ENV = {"command": "node", "env": {"T": GITHUB}}


@pytest.mark.parametrize("files, path, count", [
    # A server of the plugin's .mcp.json that its Claude Code manifest declares again.
    ({"p/.claude-plugin/plugin.json": json.dumps({"name": "p", "mcpServers": {"s": {"command": "x"}}}),
      "p/.mcp.json": _servers(s=TOKEN_ENV)}, "p/.mcp.json", 1),
    # An inline server before a path in a manifest's list, and the first of two definitions.
    ({"p/.claude-plugin/plugin.json": json.dumps(
        {"name": "p", "mcpServers": [{"s": TOKEN_ENV}, "./other.json", {"t": TOKEN_ENV},
                                     {"t": {"command": "x"}}]})},
     "p/.claude-plugin/plugin.json", 2),
    # Servers under servers, beside mcpServers, also under a name both use.
    ({".mcp.json": json.dumps({"mcpServers": {"a": {"command": "x"}, "s": TOKEN_ENV},
                               "servers": {"s": TOKEN_ENV}}, indent=1)},
     ".mcp.json", 2),
    # Inline servers in an Agent Plugins manifest, which forbids them.
    ({"p/plugin.json": json.dumps({"$schema": "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json",
                                   "name": "p", "mcpServers": {"s": TOKEN_ENV}})}, "p/plugin.json", 1),
    # A list in a manifest no host reads as one.
    ({"p/plugin.json": json.dumps({"name": "p", "mcpServers": [{"s": TOKEN_ENV}]})}, "p/plugin.json", 1),
])
def test_a_credential_is_reported_in_a_server_no_host_loads(tree, files, path, count):
    # The credential is written in the file whether or not a host starts the server.
    root = tree({**files, ".skillchecker.yaml": PACK})
    assert [(p, detail) for p, _, detail in _credentials(root)] == [
        (path, "env value: a GitHub token")] * count


def test_a_credential_in_a_named_mcp_file_called_plugin_json_is_reported(tree):
    root = tree({"p/.claude-plugin/plugin.json": json.dumps(
                     {"name": "p", "mcpServers": "./config/plugin.json"}),
                 "p/config/plugin.json": json.dumps({"s": TOKEN_ENV}), ".skillchecker.yaml": PACK})
    assert [(p, detail) for p, _, detail in _credentials(root)] == [
        ("p/config/plugin.json", "env value: a GitHub token")]


def test_a_credential_in_the_manifest_role_of_a_named_plugin_json_is_reported(tree):
    # The file is read as a manifest too, whose list only that role reads, with its comment.
    root = tree({"p/.claude-plugin/plugin.json": json.dumps(
                     {"name": "p", "mcpServers": "./config/plugin.json"}),
                 "p/config/plugin.json": "// servers\n" + json.dumps({"mcpServers": [{"s": TOKEN_ENV}]}),
                 ".skillchecker.yaml": PACK})
    assert [(p, detail) for p, _, detail in _credentials(root)] == [
        ("p/config/plugin.json", "env value: a GitHub token")]


def test_each_credential_of_one_server_is_a_finding_on_its_own_line(tree):
    root = tree(_env_and_headers(env={"GITHUB_TOKEN": GITHUB, "OPENAI_API_KEY": SK},
                                 headers={"Authorization": BEARER}))
    findings = _credentials(root)
    assert [detail for *_, detail in findings] == [
        "env value: a GitHub token", "env value: an sk- API key", "headers value: credentials"]
    assert len({line for _, line, _ in findings}) == 3


def test_one_credential_written_twice_is_two_findings(tree):
    # Each finding shows only the field and the shape, so two copies of one credential show
    # alike, on one line or on two; each is a finding of its own.
    servers = [{"s": {"command": "n", "env": {"T": GITHUB}}}, {"s": {"command": "n", "env": {"T": GITHUB}}}]
    root = tree({"p/.claude-plugin/plugin.json": json.dumps({"name": "p", "mcpServers": servers}),
                 ".mcp.json": _servers(a=TOKEN_ENV, b=TOKEN_ENV),
                 "q/.mcp.json": json.dumps({"s": {"command": "n", "env": {"A": GITHUB, "B": GITHUB}}}),
                 ".skillchecker.yaml": PACK})
    detail = "env value: a GitHub token"
    assert sorted(_credentials(root)) == [(".mcp.json", 6, detail), (".mcp.json", 12, detail)] + [
        ("p/.claude-plugin/plugin.json", 1, detail)] * 2 + [("q/.mcp.json", 1, detail)] * 2


UUID = "123e4567-e89b-12d3-a456-426614174000"


SHORT_BASIC = base64.b64encode(b"u:p").decode()
LONG_BASIC = base64.b64encode(b"user:secretpass").decode()


@pytest.mark.parametrize("server, values, secret, names", [
    # A short Basic token that starts a long server name: a preview of the name is the token.
    (SHORT_BASIC + " service name", {"headers": {"Authorization": "Basic " + SHORT_BASIC}},
     SHORT_BASIC, [SHORT_BASIC + " service name"]),
    # A Basic token inside a longer key.
    ("svc", {"env": {"AUTH_" + LONG_BASIC: "Basic " + LONG_BASIC}},
     LONG_BASIC, ["svc", "AUTH_" + LONG_BASIC]),
    # A UUID bearer token that is also the server's name.
    (UUID, {"env": {"REMOTE_AUTH_HEADER": "Bearer " + UUID}}, UUID, [UUID, "REMOTE_AUTH_HEADER"]),
    # A UUID bearer token as a word of the server's name.
    ("api " + UUID, {"headers": {"Authorization": "Bearer " + UUID}}, UUID, ["api " + UUID]),
    # Credentials of a shape as the server's name and the key.
    (GITHUB, {"env": {SK: GITHUB}}, GITHUB, [GITHUB, SK]),
    # A generic bearer token as the server's name and the key.
    ("a1B2" * 8, {"env": {"a1B2" * 8: "Bearer " + "a1B2" * 8}}, "a1B2" * 8, ["a1B2" * 8]),
], ids=["short-basic-starts-a-server-name", "basic-inside-a-key", "uuid-bearer-is-the-server-name",
        "uuid-bearer-in-a-server-name", "shaped-names", "bearer-names"])
def test_no_output_format_shows_a_credential_through_a_server_name_or_a_key(
        tree, capsys, monkeypatch, server, values, secret, names):
    # A finding names neither the server nor the key, so no name the file chose can carry the
    # credential into a report.
    # A report of an absolute root shows the root, and pytest's temporary path can hold a piece
    # of the credential (pytest-4567); linted as '.', the report shows only the file's own path.
    # The tree sits in a directory named after such a piece so that every run meets the case.
    piece = secret[:4]
    root = tree({f"{piece}/.mcp.json": _servers(**{server: {"url": "https://mcp.example.test", **values}}),
                 f"{piece}/.skillchecker.yaml": PACK}) / piece
    monkeypatch.chdir(root)
    for fmt in EMITTERS:
        assert main(["lint", ".", "--hosts", "spec", "--format", fmt, "--fail-on", "never"]) == 0
        out, err = capsys.readouterr()
        assert CREDENTIAL in out
        shown = out + err
        assert [secret[i:i + 4] for i in range(len(secret) - 3) if secret[i:i + 4] in shown] == []
        assert [name for name in names if name in shown] == []


def test_an_unclosed_reference_run_is_read_in_linear_time(tree):
    import time
    root = tree({".mcp.json": _servers(s={"command": "n", "env": {"T": "${" * 50000}}),
                 ".skillchecker.yaml": PACK})
    start = time.monotonic()
    assert _credentials(root) == []
    assert time.monotonic() - start < 5


def test_values_and_fields_of_other_types_are_skipped(tree):
    server = {"command": "node", "env": ["T=" + GITHUB],
              "headers": {"A": None, "B": 3, "C": [GITHUB], "Authorization": BEARER}}
    root = tree({".mcp.json": _servers(s=server, t={"command": "node", "env": None}),
                 ".skillchecker.yaml": PACK})
    assert [detail for *_, detail in _credentials(root)] == ["headers value: credentials"]


def test_a_credential_in_args_or_a_url_is_not_read(tree):
    # docs/mcp-config.md, Left out: the rule reads env, headers and http_headers only.
    local = _stdio("npx", "-y", "some-mcp@1.0.0", "--access-token", SUPABASE, "--api-key=" + CONTEXT7)
    remote = {"url": f"https://{GITHUB}@mcp.example.test/mcp?key={SK}"}
    root = tree({".mcp.json": _servers(s=local, t=remote), ".skillchecker.yaml": PACK})
    assert _credentials(root) == []


def test_a_credential_rule_alone_says_an_mcp_file_it_cannot_read_was_not_checked(tree):
    rule = {"id": "repo.credential", "kinds": ["mcp-config"], "severity": "warning", "message": "m",
            "source": "https://example.test/guide", "check": {"type": "mcp-literal-credential"}}
    root = tree({".mcp.json": "{not json", ".skillchecker.yaml": {"version": 1, "rules": [rule]}})
    assert [f.id for f in run(root, ["spec"])] == ["repo.frontmatter-unchecked"]


@pytest.mark.parametrize("fmt", list(EMITTERS))
def test_no_output_format_prints_the_credential(tree, capsys, fmt):
    root = tree(_env_and_headers(env={"GITHUB_TOKEN": GITHUB}, headers={"Authorization": BEARER}))
    assert main(["lint", str(root), "--hosts", "spec", "--format", fmt, "--fail-on", "never"]) == 0
    out, err = capsys.readouterr()
    assert CREDENTIAL in out
    assert GITHUB not in out + err and BEARER.split()[1] not in out + err
