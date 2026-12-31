"""Which files are read: confinement to the lint root, special and large files, binaries."""
import inspect
import itertools
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import types
from collections import Counter
from pathlib import Path

import pytest

from helpers import link_chain, needs_fifo, needs_symlinks, skill, v2
from skillchecker import config, engine, files
from skillchecker.cli import main, run

HOME_RULE = [{"id": "repo.no-home-path", "kinds": ["skill", "skill-file"], "severity": "warning",
              "message": "home path", "source": "https://example.test",
              "check": {"type": "text-absent", "pattern": "/home/"}}]
TODO_RULE = {"id": "repo.todo", "kinds": ["note"], "severity": "warning", "message": "todo",
             "source": "https://example.test", "check": {"type": "text-absent", "pattern": "TODO"}}


def found(findings):
    return sorted((f.id, f.path, f.line, f.message) for f in findings)


@needs_symlinks
def test_a_symlink_to_a_file_outside_the_root_is_not_read(tree, capsys):
    base = tree({"outside/secret.md": "token at /home/alice/.netrc\n",
                 "root/.skillchecker.yaml": {"version": 1, "rules": HOME_RULE},
                 "root/.agents/skills/a/SKILL.md": skill("a")})
    os.symlink(base / "outside/secret.md", base / "root/.agents/skills/a/notes.md")
    assert main(["lint", str(base / "root"), "--hosts", "spec", "--format", "json"]) == 1
    out = capsys.readouterr().out
    assert "netrc" not in out and "repo.no-home-path" not in out
    assert found(run(base / "root", ["spec"])) == [
        ("repo.not-checked", ".agents/skills/a/notes.md", None,
         "not checked: symlink to a path outside the lint root")]


@needs_symlinks
def test_a_dangling_symlink_is_reported_not_a_crash(tree):
    root = tree({".agents/skills/b/SKILL.md": skill("b")})
    (root / ".agents/skills/a").mkdir()
    os.symlink(root / "missing.md", root / ".agents/skills/a/SKILL.md")
    assert found(run(root, ["spec"])) == [
        ("repo.not-checked", ".agents/skills/a/SKILL.md", None, "not checked: broken symlink")]


@needs_symlinks
def test_a_symlink_through_more_links_than_the_os_follows_is_broken(tree):
    root = tree({".agents/skills/a/real.md": skill("a")})
    link_chain(root / ".agents/skills/a/SKILL.md", "real.md")
    assert found(run(root, ["spec"])) == [
        ("repo.not-checked", ".agents/skills/a/SKILL.md", None, "not checked: broken symlink")]


@needs_symlinks
def test_a_symlink_inside_the_root_is_read(tree):
    root = tree({"shared/a.md": skill("a", "platforms: linux")})
    (root / ".agents/skills/a").mkdir(parents=True)
    # normpath: Windows follows a relative link only with its own separators.
    os.symlink(os.path.normpath("../../../shared/a.md"), root / ".agents/skills/a/SKILL.md")
    assert [f.id for f in run(root, ["spec"])] == ["spec.unknown-key"]


@needs_symlinks
def test_a_dangling_symlink_whose_target_leaves_the_root_is_outside_it(tree):
    # Whether such a target exists cannot be told without a lookup outside the root.
    root = tree({".agents/skills/b/SKILL.md": skill("b")})
    (root / ".agents/skills/a").mkdir()
    os.symlink(os.path.normpath("../../../../missing.md"), root / ".agents/skills/a/SKILL.md")
    assert found(run(root, ["spec"])) == [
        ("repo.not-checked", ".agents/skills/a/SKILL.md", None,
         "not checked: symlink to a path outside the lint root")]


OUTSIDE = "symlink to a file outside the lint root"


def _dot_dot(root, base, monkeypatch):
    # As a field-true rule reads an `unless.file` of '../../../../outside/x.yaml'.
    return root / ".agents/skills/a" / "../../../../outside/x.yaml", root, OUTSIDE


def _absolute_link(root, base, monkeypatch):
    os.symlink(base / "outside/x.yaml", root / "x.yaml")
    return root / "x.yaml", root, OUTSIDE


def _relative_link(root, base, monkeypatch):
    os.symlink(os.path.normpath("../../../../outside/x.yaml"), root / ".agents/skills/a/x.yaml")
    return root / ".agents/skills/a/x.yaml", root, OUTSIDE


def _folder_link(root, base, monkeypatch):
    os.symlink(base / "outside", root / "shared", target_is_directory=True)
    return root / "shared/x.yaml", root, OUTSIDE


def _absolute_path_for_a_relative_root(root, base, monkeypatch):
    # As an absolute `host-dirs` path is read for a root given as a relative path. POSIX reads
    # 'dir/..' after it follows 'dir', so this names outside/x.yaml; Windows folds it first.
    os.symlink(base / "outside/deep", root / "dir", target_is_directory=True)
    monkeypatch.chdir(base)
    return root / "dir/../x.yaml", Path("root"), (
        "file not found" if os.name == "nt" else OUTSIDE)


def _folder_chain(root, base, monkeypatch):
    # More folder links than skillchecker follows, though fewer than Windows does, to outside.
    link_chain(root / "d", str(base / "outside"), length=45, directory=True)
    return root / "d/x.yaml", root, TOO_MANY_LINKS


class _SpiedEntry:
    """An os.DirEntry whose lookups are recorded as the os function each may call: one that
    follows a link as stat, one that does not as lstat. The entry's own data often answers
    without a lookup, but not for a link that is followed."""

    def __init__(self, entry, looked):
        self._entry, self._looked = entry, looked

    def __getattr__(self, name):
        return getattr(self._entry, name)

    def __fspath__(self):
        return self._entry.path

    def _record(self, follow):
        self._looked.append(("stat" if follow else "lstat", self._entry.path))

    def is_dir(self, *, follow_symlinks=True):
        self._record(follow_symlinks)
        return self._entry.is_dir(follow_symlinks=follow_symlinks)

    def is_file(self, *, follow_symlinks=True):
        self._record(follow_symlinks)
        return self._entry.is_file(follow_symlinks=follow_symlinks)

    def stat(self, *, follow_symlinks=True):
        self._record(follow_symlinks)
        return self._entry.stat(follow_symlinks=follow_symlinks)

    def is_symlink(self):
        self._record(False)
        return self._entry.is_symlink()

    def is_junction(self):
        self._record(False)
        return self._entry.is_junction()


class _Listing:
    """What os.scandir returns, with each entry wrapped by `wrap`."""

    def __init__(self, it, wrap):
        self._it, self._wrap = it, wrap

    def __enter__(self):
        self._it.__enter__()
        return self

    def __exit__(self, *exc):
        return self._it.__exit__(*exc)

    def __iter__(self):
        return self

    def __next__(self):
        return self._wrap(next(self._it))

    def close(self):
        self._it.close()


def _spy(monkeypatch, looked):
    """Record (function, path) for each lookup Python makes, Windows' own included: there
    ntpath's realpath, and in newer Pythons islink, isdir and exists, call nt functions, not
    os.lstat."""
    def spy(module, name):
        real = getattr(module, name)
        monkeypatch.setattr(module, name,
                            lambda p, *a, **k: looked.append((name, p)) or real(p, *a, **k))
    for name in ("lstat", "stat", "readlink", "open", "listdir"):
        spy(os, name)
    scandir = os.scandir
    monkeypatch.setattr(os, "scandir", lambda p=".": looked.append(("scandir", p))
                        or _Listing(scandir(p), lambda entry: _SpiedEntry(entry, looked)))
    for name in ("_getfinalpathname", "_nt_readlink", "_findfirstfile", "islink", "isdir",
                 "isfile", "exists", "lexists", "isjunction"):
        if hasattr(os.path, name):
            spy(os.path, name)


# Lookups that follow a link in the last name too.
FOLLOWING = {"stat", "open", "scandir", "listdir", "_getfinalpathname", "isdir", "isfile",
             "exists"}


@pytest.mark.parametrize("make", [
    _dot_dot, pytest.param(_absolute_link, marks=needs_symlinks),
    pytest.param(_relative_link, marks=needs_symlinks),
    pytest.param(_folder_link, marks=needs_symlinks),
    pytest.param(_absolute_path_for_a_relative_root, marks=needs_symlinks),
    pytest.param(_folder_chain, marks=needs_symlinks)])
def test_a_read_looks_up_no_name_outside_the_root(tree, monkeypatch, make):
    # On Windows a link to a network path would make such a lookup a network request.
    base = tree({"outside/x.yaml": "a: 1\n", "outside/deep/.keep": "",
                 "root/.agents/skills/a/SKILL.md": skill("a")})
    path, root, why = make(base / "root", base, monkeypatch)
    looked = []
    with pytest.MonkeyPatch.context() as spying:
        _spy(spying, looked)
        assert files.read(path, root) == why
    assert _outside(looked, root) == []


def _outside(looked, root, also=()):
    """The lookups in `looked` that may name something outside `root`, other than those inside
    the folders `also`. The root's own resolution looks up the root and the folders above it,
    but lists and opens none of them. Any other lookup names its folder by its real path inside
    the root, or is of the root's real path, so the OS follows no link on the way, and one
    that follows the last name names no link there. Only Windows folds '..' by name."""
    absolute = os.path.abspath if os.name == "nt" else lambda p: os.path.join(os.getcwd(), p)
    top, real_root = absolute(os.fspath(root)), os.path.realpath(root)

    def outside(name, path):
        path = absolute(os.fspath(path))
        folder = os.path.dirname(path)
        return not (files.inside(top, path) and name not in ("scandir", "listdir", "open")) \
            and not any(files.inside(path, a) for a in also) \
            and not (os.path.realpath(folder) == folder and files.inside(path, real_root)
                     and (name not in FOLLOWING or os.path.realpath(path) == path))
    return [(name, p) for name, p in looked
            if isinstance(p, (str, os.PathLike)) and outside(name, p)]


ACME = "host: acme\ntitle: Acme agent\nkinds: {}\n"


def _host_dirs_link(root, base):
    os.symlink(base / "outside/hosts", root / "hosts", target_is_directory=True)


def _host_dirs_out_and_back(root, base):
    # Out of the root and back into it: realpath would end inside.
    (root / "real/acme").mkdir(parents=True)
    os.symlink(root / "real", base / "outside/back", target_is_directory=True)
    os.symlink(base / "outside/back", root / "hosts", target_is_directory=True)


def _profile_folder_link(root, base):
    (root / "hosts").mkdir()
    os.symlink(base / "outside/hosts/acme", root / "hosts/acme", target_is_directory=True)


def _profile_file_link(root, base):
    # Which a folder link outside cannot be told from without a lookup outside.
    (root / "hosts/acme").mkdir(parents=True)
    (root / "hosts/acme/profile.yaml").write_text(ACME)
    os.symlink(base / "outside/hosts/acme/profile.yaml", root / "hosts/notes.yaml")


@needs_symlinks
@pytest.mark.parametrize("make, error", [
    (_host_dirs_link, "hosts is outside the lint root"),
    (_host_dirs_out_and_back, "hosts is outside the lint root"),
    (_profile_folder_link, "acme/profile.yaml: symlink to a file outside the lint root"),
    (_profile_file_link, "notes.yaml/profile.yaml: symlink to a file outside the lint root")])
def test_host_dirs_look_up_no_name_outside_the_root(tree, make, error):
    # On Windows a link to a network path would make such a lookup a network request.
    base = tree({"outside/hosts/acme/profile.yaml": ACME, "root/.keep": ""})
    root = base / "root"
    make(root, base)
    looked = []
    with pytest.MonkeyPatch.context() as spying:
        _spy(spying, looked)
        with pytest.raises(config.ConfigError) as exc:
            config.load_profiles([root / "hosts"], root)
    assert str(exc.value).replace(os.sep, "/").endswith(error)
    assert _outside(looked, root, also=[os.path.realpath(config.DATA)]) == []


@needs_symlinks
def test_a_host_dirs_link_inside_the_root_is_followed(tree):
    root = tree({"real/acme/profile.yaml": ACME, "real/notes.yaml": ""})
    os.symlink(root / "real", root / "hosts", target_is_directory=True)
    os.symlink(root / "real/acme", root / "real/acme-link", target_is_directory=True)
    os.symlink(root / "missing", root / "real/dangling", target_is_directory=True)
    # A folder link in it is a profile folder; a dangling link and a file are skipped.
    with pytest.raises(config.ConfigError, match="acme-link: host 'acme' must equal"):
        config.load_profiles([root / "hosts"], root)
    os.remove(root / "real/acme-link")
    assert "acme" in config.load_profiles([root / "hosts"], root)


@needs_symlinks
@pytest.mark.parametrize("verbatim", [False, pytest.param(True, marks=pytest.mark.skipif(
    os.name != "nt", reason="a Windows extended-length path"))])
def test_a_host_dirs_folder_is_listed_by_the_real_path_checked(tree, verbatim):
    root = tree({"real/acme/profile.yaml": ACME, "outside/.keep": ""})
    os.symlink(root / "real", root / "hosts", target_is_directory=True)
    os.symlink(root / "outside", root / "other", target_is_directory=True)
    # Windows folds 'other\..' by name, but the OS does not fold it in an extended-length path.
    extra = Path("\\\\?\\" + str(root / "other/../hosts")) if verbatim else root / "hosts"
    looked = []
    with pytest.MonkeyPatch.context() as spying:
        _spy(spying, looked)
        assert [p.name for p in config._host_folders(extra, root)] == ["acme"]
    assert [os.fspath(p) for name, p in looked if name in ("listdir", "scandir")] == [
        os.path.join(os.path.realpath(root), "real")]


def test_a_host_dirs_folder_that_cannot_be_looked_up_exits_2(tree, monkeypatch):
    # Not skipped as a missing folder: the run would go on without its profile.
    root = tree({"hosts/acme/profile.yaml": ACME})

    def refuse(real):
        def lookup(path, *args, **kwargs):
            if os.path.basename(path) == "acme":
                raise PermissionError(13, "Permission denied", path)
            return real(path, *args, **kwargs)
        return lookup
    monkeypatch.setattr(os, "lstat", refuse(os.lstat))
    monkeypatch.setattr(os, "stat", refuse(os.stat))
    with pytest.raises(config.ConfigError, match="hosts: Permission denied"):
        config.load_profiles([root / "hosts"], root)


LEAVES = "symlink to a path outside the lint root"
TOO_MANY_LINKS = "not resolvable (Too many levels of symbolic links)"


def _walk_folder_link(root, base):
    # A name a file could have: whether it leads to a folder or a file is not looked up.
    os.symlink(base / "outside", root / "a/notes-dir.md", target_is_directory=True)
    return [("a/notes-dir.md", LEAVES)], []


def _walk_file_link(root, base):
    os.symlink(base / "outside/x.yaml", root / "a/notes.md")
    return [("a/notes.md", LEAVES)], []


def _walk_dangling_link(root, base):
    os.symlink(os.path.normpath("../../missing.md"), root / "a/gone.md")
    return [("a/gone.md", LEAVES)], []


def _walk_out_and_back(root, base):
    # Out of the root and back into it: realpath would end inside.
    (root / "real").mkdir()
    (root / "real/n.md").write_text("n")
    os.symlink(root / "real", base / "outside/back", target_is_directory=True)
    os.symlink(base / "outside/back", root / "a/back", target_is_directory=True)
    return [("a/back", LEAVES)], ["real/n.md"]


def _walk_folder_chain(root, base):
    # More folder links than skillchecker follows, though fewer than Windows does, to outside:
    # a link that cannot be resolved is a file, and a file with no kind is not listed. The
    # links from d.5 on reach outside through at most 40.
    link_chain(root / "d", str(base / "outside"), length=45, directory=True)
    return [(name, LEAVES) for name in sorted(f"d.{i}" for i in range(5, 45))], []


def _walk_folder_link_inside(root, base):
    (root / "shared").mkdir()
    (root / "shared/n.md").write_text("n")
    os.symlink(root / "shared", root / "a/shared", target_is_directory=True)
    return [], ["a/shared/n.md", "shared/n.md"]


def _walk_junction(root, base):
    import _winapi
    _winapi.CreateJunction(str(base / "outside"), str(root / "a/junction"))
    return [("a/junction", LEAVES)], []


@needs_symlinks
@pytest.mark.parametrize("make", [
    _walk_folder_link, _walk_file_link, _walk_dangling_link, _walk_out_and_back,
    _walk_folder_chain, _walk_folder_link_inside,
    pytest.param(_walk_junction, marks=pytest.mark.skipif(
        os.name != "nt", reason="directory junctions are Windows only"))])
def test_the_walk_looks_up_no_name_outside_the_root(tree, make):
    # On Windows a link to a network path would make such a lookup a network request.
    base = tree({"outside/x.yaml": "a: 1\n", "outside/deep/.keep": "", "root/a/SKILL.md": "s"})
    root = base / "root"
    problems, more = make(root, base)
    looked = []
    with pytest.MonkeyPatch.context() as spying:
        _spy(spying, looked)
        listed, why = files.discover(root, lambda rel: ("note",) if rel.endswith(".md") else ())
    assert _outside(looked, root) == []
    assert (why, sorted(rel for rel, _, _ in listed)) == (problems, sorted(["a/SKILL.md", *more]))


PLUGIN_MANIFEST = "p/.claude-plugin/plugin.json"


def _lint_plugin_skills_folder(root, base):
    # With no `skills` key, the plugin's own SKILL.md loads only when it has no skills folder.
    (root / "p/.claude-plugin").mkdir(parents=True)
    (root / PLUGIN_MANIFEST).write_text('{"name": "p"}\n')
    (root / "p/SKILL.md").write_text(skill("p"))
    os.symlink(base / "outside/deep", root / "p/skills", target_is_directory=True)
    # A link whose target leaves the root is taken as the folder its name stands for.
    return ["claude-code"], [("host.claude-code.not-in-root", "p/SKILL.md"),
                             ("repo.not-checked", "p/skills")]


def _lint_plugin_listed_skills(root, base):
    # A SKILL.md of the plugin makes the lint look at the folders its manifest lists.
    (root / "p/.claude-plugin").mkdir(parents=True)
    (root / PLUGIN_MANIFEST).write_text('{"name": "p", "skills": ["./s"]}\n')
    (root / "p/x").mkdir()
    (root / "p/x/SKILL.md").write_text(skill("x"))
    os.symlink(base / "outside/deep", root / "p/s", target_is_directory=True)
    return ["claude-code"], [("host.claude-code.not-in-root", "p/x/SKILL.md"),
                             ("repo.not-checked", "p/s")]


def _lint_plugin_listed_agent(root, base):
    # A .md file of the plugin makes the lint look at the agents its manifest lists.
    (root / "p/.claude-plugin").mkdir(parents=True)
    (root / PLUGIN_MANIFEST).write_text('{"name": "p", "agents": ["./a.md"]}\n')
    (root / "p/b.md").write_text("b\n")
    os.symlink(base / "outside/x.yaml", root / "p/a.md")
    return ["claude-code"], [("repo.not-checked", "p/a.md")]


def _lint_marker(root, base):
    # A marker in a/ starts the chain there, so the budget is not spent on the root's file.
    rule = {"id": "repo.chain", "kinds": ["note"], "severity": "warning", "message": "chain",
            "source": "https://example.test",
            "check": {"type": "chain-max-bytes", "max": 3, "names": ["AGENTS.md"],
                      "markers": ["MARK"]}}
    (root / ".skillchecker.yaml").write_text(json.dumps(
        {"version": 1, "kinds": {"note": ["**/AGENTS.md"]}, "rules": [rule]}))
    (root / "MARK").write_text("")
    (root / "AGENTS.md").write_text("ab")
    (root / "a").mkdir()
    (root / "a/AGENTS.md").write_text("ab")
    os.symlink(base / "outside/deep", root / "a/MARK", target_is_directory=True)
    return ["spec"], [("repo.not-checked", "a/MARK")]


def _lint_git_link(root, base):
    # The root's own .git: the Git root for the walk up and Codex's project root marker.
    shutil.rmtree(root / ".git")
    os.symlink(base / "outside/deep", root / ".git", target_is_directory=True)
    (root / "AGENTS.md").write_text("# Root\n")
    return ["codex", "copilot"], []


def _lint_support_folder(root, base):
    # Hermes skips a support folder of a skill: one directly in a folder with a SKILL.md.
    (root / ".agents/skills/x/scripts/y").mkdir(parents=True)
    os.symlink(base / "outside/x.yaml", root / ".agents/skills/x/SKILL.md")
    (root / ".agents/skills/x/scripts/y/SKILL.md").write_text(skill("y"))
    return ["hermes"], [("host.hermes.not-in-root", ".agents/skills/x/scripts/y/SKILL.md"),
                        ("repo.not-checked", ".agents/skills/x/SKILL.md")]


@needs_symlinks
@pytest.mark.parametrize("make", [
    _lint_plugin_skills_folder, _lint_plugin_listed_skills, _lint_plugin_listed_agent,
    _lint_marker, _lint_git_link, _lint_support_folder])
def test_lint_looks_up_no_name_outside_the_root(tree, make):
    # On Windows a link to a network path would make such a lookup a network request. A .git
    # in the root stops the walk up for a Git root, which looks above the root.
    base = tree({"outside/x.yaml": "a: 1\n", "outside/deep/.keep": "",
                 "root/.git/HEAD": "ref: refs/heads/main\n"})
    root = base / "root"
    hosts, expected = make(root, base)
    looked = []
    with pytest.MonkeyPatch.context() as spying:
        _spy(spying, looked)
        got = run(root, hosts)
    assert _outside(looked, root, also=[os.path.realpath(config.DATA)]) == []
    assert sorted((f.id, f.path) for f in got) == expected


@needs_symlinks
def test_the_walk_of_a_root_given_through_a_link_lists_only_its_real_path(tree):
    base = tree({"root/a/SKILL.md": "s"})
    os.symlink(base / "root", base / "link", target_is_directory=True)
    looked = []
    with pytest.MonkeyPatch.context() as spying:
        _spy(spying, looked)
        listed, why = files.discover(base / "link", lambda rel: ("note",))
    assert _outside(looked, base / "link") == []
    assert [(rel, path) for rel, _, path in listed] == [("a/SKILL.md", base / "link/a/SKILL.md")]


@needs_symlinks
def test_the_walk_counts_the_folder_links_on_the_way_toward_the_link_limit(tree):
    # As read counts them for the path it is given, so the file is reported once: sub/f.md
    # reaches target.md through 41 links, real/f.md through 40.
    root = tree({"real/target.md": "t"})
    os.symlink("real", root / "sub", target_is_directory=True)
    link_chain(root / "real/f.md", "target.md", length=40)
    listed, why = files.discover(root, lambda rel: ("note",) if rel.endswith("f.md") else ())
    assert why == []
    assert {rel: files.read(path, root) for rel, _, path in listed} == {
        "real/f.md": b"t", "sub/f.md": "broken symlink"}


@needs_symlinks
def test_the_files_of_one_linked_folder_each_count_its_links_toward_the_link_limit(tree):
    # Each file of d counts the 40 links that reach d, however often the run has looked d up:
    # d/a.md is read, and d/b.md, one link more, is not.
    root = tree({".skillchecker.yaml": {"version": 1, "kinds": {"note": ["d/*.md"]},
                                        "rules": [TODO_RULE]},
                 "real/a.md": "TODO\n", "real/target.md": "TODO\n"})
    link_chain(root / "d", "real", length=40, directory=True)
    os.symlink("target.md", root / "real/b.md")
    assert found(run(root, ["spec"])) == [
        ("repo.not-checked", "d/b.md", None, "not checked: broken symlink"),
        ("repo.todo", "d/a.md", 1, "todo: 'TODO'"),
        ("repo.todo", "d/target.md", 1, "todo: 'TODO'")]


@needs_symlinks
def test_a_folder_through_a_link_is_its_targets_in_every_lookup(tree):
    # l leads to a/b, and s/m to a/b by its absolute path, however often the run has looked
    # them up: l/../x.md is a/x.md, l/../../x.md is x.md in the root, which is missing, and
    # the folder s/a/b is missing.
    rule = {"id": "repo.links", "kinds": ["note"], "severity": "error", "message": "broken link",
            "source": "https://example.test", "check": {"type": "links-exist"}}
    root = tree({".skillchecker.yaml": {"version": 1, "kinds": {"note": ["*.md"]},
                                        "rules": [rule]},
                 "n.md": "[y](l/y.md)\n\n[x](l/../x.md)\n\n[z](l/../../x.md)\n\n"
                         "[w](s/m/y.md)\n\n[v](s/a/b)\n",
                 "a/b/y.md": "y\n", "a/x.md": "x\n", "s/s.md": "s\n"})
    os.symlink(os.path.join("a", "b"), root / "l", target_is_directory=True)
    os.symlink(os.path.join(os.path.realpath(root), "a", "b"), root / "s/m",
               target_is_directory=True)
    assert found(run(root, ["spec"])) == [
        ("repo.links", "n.md", 5, "broken link: 'l/../../x.md'"),
        ("repo.links", "n.md", 9, "broken link: 's/a/b'")]


def test_a_run_looks_up_the_folders_of_a_plugin_as_often_whatever_its_skills(tmp_path,
                                                                            monkeypatch):
    lstat, looked_up = os.lstat, Counter()

    def counted(path, *args, **kwargs):
        looked_up[os.fsdecode(path)] += 1
        return lstat(path, *args, **kwargs)
    monkeypatch.setattr(os, "lstat", counted)

    def lookups(skills: int) -> list[int]:
        root = tmp_path / str(skills)
        (root / "pkg/.claude-plugin").mkdir(parents=True)
        (root / "pkg/.claude-plugin/plugin.json").write_text('{"name": "pkg"}\n', encoding="utf-8")
        for i in range(skills):
            (root / f"pkg/skills/s{i}").mkdir(parents=True)
            (root / f"pkg/skills/s{i}/SKILL.md").write_text(skill(f"s{i}"), encoding="utf-8")
        looked_up.clear()
        run(root, ["spec", "claude-code", "codex", "copilot", "hermes", "vscode"])
        real = os.path.realpath(root)
        return [looked_up[os.path.join(real, *folder)] for folder in (["pkg"], ["pkg", "skills"])]
    assert lookups(2) == lookups(8)


def test_a_run_looks_up_a_folder_as_often_whatever_the_links_that_name_it(tmp_path, monkeypatch):
    # A folder that links name through '.' or '..' is looked up once too.
    lstat, looked_up = os.lstat, Counter()

    def counted(path, *args, **kwargs):
        looked_up[os.fsdecode(path)] += 1
        return lstat(path, *args, **kwargs)
    monkeypatch.setattr(os, "lstat", counted)
    rule = {"id": "repo.links", "kinds": ["note"], "severity": "error", "message": "broken link",
            "source": "https://example.test", "check": {"type": "links-exist"}}

    def lookups(notes: int) -> list[int]:
        root = tmp_path / str(notes)
        for folder in ("notes/refs", "shared"):
            (root / folder).mkdir(parents=True)
            (root / folder / "x.md").write_text("x\n", encoding="utf-8")
        (root / ".skillchecker.yaml").write_text(json.dumps(
            {"version": 1, "kinds": {"note": ["notes/n*.md"]}, "rules": [rule]}),
            encoding="utf-8")
        for i in range(notes):
            (root / f"notes/n{i}.md").write_text("[r](./refs/x.md)\n\n[s](../shared/x.md)\n",
                                                 encoding="utf-8")
        looked_up.clear()
        assert found(run(root, ["spec"])) == []
        real = os.path.realpath(root)
        return [looked_up[os.path.join(real, *folder)]
                for folder in (["notes", "refs"], ["shared"])]
    assert lookups(2) == lookups(8)


@needs_symlinks
def test_a_run_looks_up_again_a_folder_that_a_link_replaced_after_the_run_before(tmp_path):
    # What a run remembers of the tree ends with it: the next run sees the link.
    root, outside = tmp_path / "root", tmp_path / "outside"
    for folder in (root / "a", outside):
        folder.mkdir(parents=True)
        (folder / "f.md").write_text("TODO\n", encoding="utf-8")
    (root / ".skillchecker.yaml").write_text(json.dumps(
        {"version": 1, "kinds": {"note": ["a/*.md"]}, "rules": [TODO_RULE]}), encoding="utf-8")
    assert found(run(root, ["spec"])) == [("repo.todo", "a/f.md", 1, "todo: 'TODO'")]
    shutil.rmtree(root / "a")
    os.symlink(outside, root / "a", target_is_directory=True)
    assert found(run(root, ["spec"])) == [
        ("repo.not-checked", "a", None, "not checked: symlink to a path outside the lint root")]


TIMED_LOOKUP = """
import json, os, sys, tempfile, time
from skillchecker import files
# The step time.process_time() moves in: on Windows it is 15.6 ms.
steps = []
for _ in range(5):
    start = time.process_time()
    while (now := time.process_time()) == start:
        pass
    steps.append(now - start)
tick = max(steps)
# Each sample spans 20 ms of CPU time, or 50 steps of the clock where a step is longer, so a
# step of the clock or a short stall moves it little.
window = max(50 * tick, 0.02)


def cpu_seconds(root, size, calls):
    runs, start = 0, time.process_time()
    while (seconds := time.process_time() - start) < window or not runs:
        with files.same_tree():
            for _ in range(calls):
                # Not an assert: python -O drops it.
                if not files.exists_inside(root, ["a", *["."] * size, "x"]):
                    sys.exit("a/x not found")
        runs += 1
    return seconds / runs


with tempfile.TemporaryDirectory() as tmp:
    root = os.path.realpath(tmp)
    os.mkdir(os.path.join(root, "a"))
    open(os.path.join(root, "a", "x"), "w").close()
    # The two sizes take turns, so a slow stretch of the machine slows both; the fastest
    # sample of each counts.
    big = small = float("inf")
    for _ in range(5):
        big = min(big, cpu_seconds(root, 8000, 1))
        small = min(small, cpu_seconds(root, 1000, 8))
    print(json.dumps([big / small, tick]))
"""


def test_a_lookup_in_a_run_takes_time_linear_in_the_names_of_the_path():
    # A link's target in a file may hold any number of '.' names. In CPU seconds in one
    # process, one lookup of 8,000 names against eight of 1,000: the same work when the time
    # grows with the number of names, 8 times as much when it grows with its square. It took
    # 0.7 to 1.2 times as long on a busy Linux host; 5.7 to 6.5 times with a copy of the names
    # left at each '.', and 62 to 65 times with each start of the path remembered by its
    # names. Samples of 50 steps of the clock, one size after the other, came out at up to 2.3
    # on a macOS runner.
    proc = subprocess.run([sys.executable, "-c", TIMED_LOOKUP], capture_output=True, text=True,
                          timeout=600)
    assert proc.returncode == 0, proc.stderr
    ratio, tick = json.loads(proc.stdout)
    assert ratio < 3, (ratio, tick)


@needs_symlinks
@pytest.mark.parametrize("check", [
    {"type": "sibling-absent", "file": "target.md"},
    {"type": "max-bytes", "max": 0, "unless-sibling": "target.md"},
    {"type": "chain-max-bytes", "max": 10, "names": ["target.md", "main.md"],
     "markers": [".skillchecker.yaml"]}])
def test_a_sibling_the_walk_lists_gets_one_not_checked_finding(tree, check):
    # The walk lists target.md and read reports it, and the sibling lookup reports it too:
    # lint drops only equal findings, so both must give the same reason.
    rule = {"id": "repo.sibling", "kinds": ["note"], "severity": "warning", "message": "sibling",
            "source": "https://example.test", "check": check}
    root = tree({".skillchecker.yaml": {"version": 1, "kinds": {"note": ["*.md"]},
                                        "rules": [rule]},
                 "main.md": "m", "real.md": "r"})
    link_chain(root / "target.md", "real.md", length=41)
    assert found(run(root, ["spec"])) == [
        ("repo.not-checked", "target.md", None, "not checked: broken symlink")]


def test_a_file_that_cannot_be_looked_up_gets_one_reason_from_read_and_file_state(
        tree, monkeypatch):
    # Not a link, so the reason is the lookup's: the walk lists such a file in a folder that
    # can be listed but not searched, and a check may look for it as a sibling.
    root = tree({"a/f.md": "f"})
    lstat = os.lstat

    def refuse(path, *args, **kwargs):
        if os.path.basename(path) == "f.md":
            raise PermissionError(13, "Permission denied", path)
        return lstat(path, *args, **kwargs)
    monkeypatch.setattr(os, "lstat", refuse)
    assert files.read(root / "a/f.md", root) == files.file_state(root / "a/f.md", root) == (
        "not resolvable (Permission denied)")


def _state_folder_link(root, base):
    os.symlink(base / "outside/deep", root / "a/sibling.md", target_is_directory=True)
    return root / "a/sibling.md", LEAVES


def _state_file_link(root, base):
    os.symlink(base / "outside/x.yaml", root / "a/sibling.md")
    return root / "a/sibling.md", LEAVES


def _state_dangling_link(root, base):
    os.symlink(os.path.normpath("../../missing.md"), root / "a/sibling.md")
    return root / "a/sibling.md", LEAVES


def _state_out_and_back(root, base):
    (root / "real.md").write_text("r")
    os.symlink(root / "real.md", base / "outside/back.md")
    os.symlink(base / "outside/back.md", root / "a/sibling.md")
    return root / "a/sibling.md", LEAVES


def _state_folder_chain(root, base):
    link_chain(root / "d", str(base / "outside"), length=45, directory=True)
    return root / "d/x.yaml", TOO_MANY_LINKS


def _state_link_inside(root, base):
    os.symlink(os.path.normpath("../a/SKILL.md"), root / "a/sibling.md")
    return root / "a/sibling.md", True


@needs_symlinks
@pytest.mark.parametrize("make", [_state_folder_link, _state_file_link, _state_dangling_link,
                                  _state_out_and_back, _state_folder_chain, _state_link_inside])
def test_a_file_state_looks_up_no_name_outside_the_root(tree, make):
    # As a sibling file or a plugin manifest is looked up.
    base = tree({"outside/x.yaml": "a: 1\n", "outside/deep/.keep": "", "root/a/SKILL.md": "s"})
    root = base / "root"
    path, state = make(root, base)
    looked = []
    with pytest.MonkeyPatch.context() as spying:
        _spy(spying, looked)
        got = files.file_state(path, root)
    assert _outside(looked, root) == []
    assert got == state


@needs_symlinks
def test_a_file_state_follows_at_most_40_links(tree):
    # As the walk and read: Linux follows 40, Windows 63, macOS 32. The reason is read's, the
    # same on every OS.
    root = tree({"a/real.md": "r"})
    link_chain(root / "a/sibling.md", "real.md", length=45)
    link_chain(root / "a/far.md", "real.md")
    link_chain(root / "a/near.md", "real.md", length=40)
    assert files.file_state(root / "a/near.md", root) is True
    for name in ("sibling.md", "far.md"):
        assert files.file_state(root / "a" / name, root) == "broken symlink"


def _os_reads(path):
    try:
        with open(path, "rb") as handle:
            return handle.read()
    except OSError:
        return None


@needs_symlinks
@pytest.mark.parametrize("native", [True, False], ids=["os-separator", "slash"])
@pytest.mark.parametrize("target", [
    "f/", "f/.", "f/../g", "d/../f", "../d/f",
    pytest.param("\\\\?\\C:notes", id="junction-prefix", marks=pytest.mark.skipif(
        os.name == "nt", reason="on Windows this is a junction's target, not a file name"))])
def test_a_link_inside_the_root_is_read_as_the_os_reads_it(tree, target, native):
    # A host opens the link: the read gets the bytes the OS opens, or a reason when it fails.
    base = tree({"top/f": "f", "top/g": "g", "top/d/f": "d/f", "top/d/g": "d/g",
                 "top/d/C:notes" if os.name != "nt" else "top/d/notes": "substitute"})
    root = base / "top"
    if os.name != "nt":
        (root / "d/\\\\?\\C:notes").write_text("original")
    os.symlink(target.replace("/", os.sep) if native else target, root / "d/link")
    expected = _os_reads(root / "d/link")
    assert files.read(root / "d/link", root) == (
        "broken symlink" if expected is None else expected)


@needs_symlinks
@pytest.mark.parametrize("target", ["./", ".", "a/../", "a/.."])
def test_a_folder_link_to_its_own_folder_is_followed_as_the_os_follows_it(tree, target):
    base = tree({"top/d/f": "d/f", "top/d/a/.keep": ""})
    root = base / "top"
    os.symlink(target.replace("/", os.sep), root / "d/self", target_is_directory=True)
    expected, got = _os_reads(root / "d/self/f"), files.read(root / "d/self/f", root)
    assert got == expected if expected is not None else isinstance(got, str)


@needs_symlinks
@pytest.mark.parametrize("target", ["../../top/f", "../../top/d/../g"])
def test_a_relative_link_that_leaves_the_root_and_comes_back_is_outside_it(tree, target):
    base = tree({"top/f": "f", "top/g": "g", "top/d/g": "d/g"})
    os.symlink(target.replace("/", os.sep), base / "top/d/link")
    assert files.read(base / "top/d/link", base / "top") == OUTSIDE


def test_a_root_that_the_os_cannot_open_reads_as_the_os_reads(tree):
    # POSIX fails on the missing folder before '..'; Windows folds 'missing\..' by name first.
    base = tree({"f": "ok"})
    root = base / "missing" / ".."
    expected = _os_reads(root / "f")
    assert files.read(root / "f", root) == ("file not found" if expected is None else expected)


@pytest.mark.skipif(os.name == "nt", reason="Windows cannot remove the working folder")
def test_an_absolute_path_is_read_without_a_working_folder(tree, monkeypatch):
    base = tree({"top/f": "ok", "gone/.keep": ""})
    monkeypatch.chdir(base / "gone")
    shutil.rmtree(base / "gone")
    assert files.read(base / "top/f", base / "top") == b"ok"


@needs_symlinks
def test_an_absolute_path_through_a_folder_link_is_read_as_the_os_reads_it(tree, monkeypatch):
    # As an absolute `host-dirs` path is read for a root given as a relative path.
    base = tree({"root/nested/profile.yaml": "nested", "root/profile.yaml": "root",
                 "root/nested/deep/.keep": ""})
    os.symlink(os.path.normpath("nested/deep"), base / "root/dirlink", target_is_directory=True)
    monkeypatch.chdir(base)
    path = base / "root/dirlink/../profile.yaml"
    assert files.read(path, Path("root")) == _os_reads(path)


@needs_symlinks
def test_a_link_to_the_root_spelled_in_another_case_is_outside_it(tree):
    # On Windows a folder can be case-sensitive, where 'Root' and 'root' are two folders.
    base = tree({"Root/f": "f"})
    root = base / "Root"
    os.symlink(os.path.join(os.path.realpath(base), "root", "f"), root / "link")
    assert files.read(root / "link", root) == OUTSIDE


def _unc(path):
    drive, rest = os.path.splitdrive(path)
    return f"\\\\localhost\\{drive[0]}${rest}"


@needs_symlinks
@pytest.mark.skipif(os.name != "nt", reason="a UNC path is a Windows path")
def test_a_link_to_a_file_in_a_unc_root_is_read(tree):
    base = tree({"root/f": "f"})
    root = Path(_unc(os.path.realpath(base / "root")))
    if not os.path.isdir(root):
        pytest.skip("the drive's administrative share is not reachable")
    os.symlink(root / "f", base / "root/link")
    assert files.read(root / "link", root) == b"f"


@needs_symlinks
@pytest.mark.skipif(os.name != "nt", reason="an extended-length path is a Windows path")
def test_a_link_to_a_file_in_an_extended_length_root_is_read(tree):
    base = tree({"top/f": "f"})
    real = os.path.realpath(base / "top")
    os.symlink(os.path.join(real, "f"), base / "top/link")
    root = Path("\\\\?\\" + real)
    assert files.read(root / "link", root) == b"f"


# IO_REPARSE_TAG_LX_SYMLINK: a symlink made by WSL, a name surrogate that Python cannot read.
WSL_SYMLINK = 0xA000001D


def _tag_as_wsl_symlink(monkeypatch, name):
    """Make each entry called `name` look, by its lstat and to a walk, like a WSL symlink, as
    Windows marks one: the walk reads an entry's lstat from its listing."""
    lstat, scandir = os.lstat, os.scandir

    def tagged(st):
        return types.SimpleNamespace(st_mode=st.st_mode, st_reparse_tag=WSL_SYMLINK,
                                     st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT)

    def tagged_lstat(path, *args, **kwargs):
        st = lstat(path, *args, **kwargs)
        return tagged(st) if os.path.basename(path) == name else st

    class Entry:
        def __init__(self, entry):
            self._entry = entry

        def __getattr__(self, attr):
            return getattr(self._entry, attr)

        def stat(self, *, follow_symlinks=True):
            st = self._entry.stat(follow_symlinks=follow_symlinks)
            return st if follow_symlinks or self._entry.name != name else tagged(st)

    monkeypatch.setattr(os, "lstat", tagged_lstat)
    monkeypatch.setattr(os, "scandir", lambda p=".": _Listing(scandir(p), Entry))


@pytest.mark.skipif(os.name != "nt", reason="a reparse tag is a Windows file attribute")
def test_a_windows_name_surrogate_that_is_not_a_link_is_not_followed(tree, monkeypatch):
    base = tree({"top/wsl/f": "f"})
    _tag_as_wsl_symlink(monkeypatch, "wsl")
    assert files.read(base / "top/wsl/f", base / "top") == OUTSIDE


@pytest.mark.skipif(os.name != "nt", reason="a reparse tag is a Windows file attribute")
@pytest.mark.parametrize("name", ["wsl", "wsl.md"])
def test_the_walk_reports_a_windows_name_surrogate_that_is_not_a_link(tree, monkeypatch, name):
    # As read refuses it: where it leads is not read, so it may leave the root.
    base = tree({"top/wsl/f.md": "f", "top/wsl.md": "f"})
    _tag_as_wsl_symlink(monkeypatch, name)
    listed, why = files.discover(base / "top", lambda rel: ("note",) if rel.endswith(".md") else ())
    assert (sorted(rel for rel, _, _ in listed), why) == (
        sorted({"wsl/f.md", "wsl.md"} - {name, f"{name}/f.md"}), [(name, LEAVES)])


def _lint_in_subprocess(root, hosts="spec"):
    # A FIFO blocks a reader forever; a subprocess with a timeout turns a hang into a failure.
    return subprocess.run([sys.executable, "-m", "skillchecker", "lint", str(root), "--hosts", hosts,
                           "--format", "json"], capture_output=True, text=True, timeout=30)


def test_matching_a_glob_does_not_backtrack_on_a_crafted_file_name(tree):
    # As a backtracking regex, this glob tries every way to split 60 'a's between its ten
    # '*'s before it fails, which takes longer than the timeout.
    root = tree({".skillchecker.yaml": {"version": 1, "kinds": {"note": ["*a" * 10 + "*b.md"]},
                                        "rules": [TODO_RULE]},
                 "a" * 60 + ".md": "TODO\n", "a" * 10 + "b.md": "TODO\n"})
    proc = _lint_in_subprocess(root)
    assert proc.returncode == 0, proc.stderr  # the finding is a warning
    assert [os.path.basename(f["path"]) for f in json.loads(proc.stdout)["findings"]] == [
        "a" * 10 + "b.md"]


def _glob_regex(pattern: str) -> re.Pattern:
    """The regex a glob was translated to before glob_match: `**/` = any directories (or none),
    `**` = anything but a newline, `*` = within one path segment."""
    parts = {"**/": "(?:.*/)?", "**": ".*", "*": "[^/]*"}
    return re.compile("".join(parts.get(part) or re.escape(part)
                              for part in re.split(r"(\*\*/|\*\*|\*)", pattern)) + r"\Z")


def test_a_glob_matches_the_paths_its_regex_matched():
    # '.' and '[' are literals here, as the regex escaped them.
    tokens = ["a", ".", "[", "/", "*", "**", "**/"]
    globs = {"".join(p) for n in range(1, 4) for p in itertools.product(tokens, repeat=n)}
    paths = ["".join(p) for n in range(6) for p in itertools.product("a.[/", repeat=n)]
    differ = [(g, p) for g, regex in ((g, _glob_regex(g)) for g in sorted(globs)) for p in paths
              if engine.glob_match(g, p) != bool(regex.match(p))]
    assert differ == []


TIMED_GLOB = """
import json, sys, time
from skillchecker.engine import glob_match
# The step time.process_time() moves in: on Windows it is 15.6 ms.
steps = []
for _ in range(5):
    start = time.process_time()
    while (now := time.process_time()) == start:
        pass
    steps.append(now - start)
tick = max(steps)
glob = "**a" * 6 + "**b**c"  # a backtracking regex tries every split of the 'a's among the '**'s


made = 0


def cpu_seconds(size, calls):
    global made
    best = float("inf")
    for _ in range(3):
        runs, start = 0, time.process_time()
        while (seconds := time.process_time() - start) < 50 * tick or not runs:
            for _ in range(calls):
                made += 1  # a path never matched before, so no cache answers
                if glob_match(glob, f"{made}{'a' * size}c"):  # not an assert: python -O drops it
                    sys.exit("the glob matched")
            runs += 1
        best = min(best, seconds / runs)
    return best
print(json.dumps([cpu_seconds(8000, 1) / cpu_seconds(1000, 8), tick]))
"""


def test_matching_a_glob_takes_time_linear_in_the_path():
    # In CPU seconds in one process: the same work when the time grows with the length of the
    # path. A subprocess with a timeout turns a backtracking matcher, which would not finish,
    # into a failure.
    proc = subprocess.run([sys.executable, "-c", TIMED_GLOB], capture_output=True, text=True,
                          timeout=600)
    assert proc.returncode == 0, proc.stderr
    ratio, tick = json.loads(proc.stdout)
    assert ratio < 2, (ratio, tick)


@pytest.mark.skipif(os.name == "nt", reason="a file name cannot hold a newline on Windows")
def test_a_recursive_wildcard_matches_a_newline_in_a_name(tree):
    root = tree({".skillchecker.yaml": {"version": 1, "kinds": {"note": ["**/SKILL.md", "docs/**"]},
                                        "rules": [TODO_RULE]},
                 "a\nb/SKILL.md": "TODO\n", "docs/c\nd.md": "TODO\n"})
    assert [f.path for f in run(root, ["spec"])] == ["a\nb/SKILL.md", "docs/c\nd.md"]


@needs_fifo
def test_a_special_file_is_reported_and_not_opened(tree):
    root = tree({".skillchecker.yaml": {"version": 1, "rules": HOME_RULE}})
    (root / ".agents/skills/a").mkdir(parents=True)
    os.mkfifo(root / ".agents/skills/a/SKILL.md")
    proc = _lint_in_subprocess(root)
    assert proc.returncode == 1, proc.stderr
    assert "not checked: not a regular file" in proc.stdout


@needs_fifo
def test_a_file_no_selected_rule_applies_to_is_not_opened(tree):
    root = tree({".agents/skills/a/SKILL.md": skill("a")})
    os.mkfifo(root / ".agents/skills/a/model.bin")  # a skill-file: no spec rule reads it
    proc = _lint_in_subprocess(root)
    assert proc.returncode == 0, proc.stderr


def test_a_large_file_is_not_read_in_full(tree):
    root = tree({".agents/skills/a/SKILL.md": skill("a"),
                 ".agents/skills/a/data.txt": "/home/x/\n" * 200_000,
                 ".skillchecker.yaml": {"version": 1, "rules": HOME_RULE}})
    assert found(run(root, ["spec"])) == [
        ("repo.not-checked", ".agents/skills/a/data.txt", None, "not checked: over 1 MiB")]


def test_text_rules_skip_binary_files(tree):
    root = tree({".agents/skills/a/SKILL.md": skill("a"),
                 ".skillchecker.yaml": {"version": 1, "rules": HOME_RULE}})
    (root / ".agents/skills/a/image.png").write_bytes(b"\x89PNG\x00/home/\xff\n")
    assert run(root, ["spec"]) == []


def test_a_manifest_that_is_not_utf8_fails(tree):
    root = tree({})
    (root / ".agents/skills/a").mkdir(parents=True)
    (root / ".agents/skills/a/SKILL.md").write_bytes(
        b"---\nname: a\ndescription: Use when caf\xe9.\n---\n# A\n")
    assert [(f.id, f.line) for f in run(root, ["spec"])] == [("spec.frontmatter-yaml", 3)]
    assert [(f.id, f.line) for f in run(root, ["codex"])] == [("repo.frontmatter-unchecked", 3)]


def test_a_nul_byte_in_the_body_leaves_the_frontmatter_checked(tree):
    # A NUL is UTF-8 text: the reference parser reads the file as text and parses only the
    # frontmatter, so a NUL in the body stops no frontmatter check (#415).
    root = tree({".agents/skills/a/SKILL.md": skill("a", "foo: 1", body="A NUL \0 here.\n")})
    assert [(f.id, f.line) for f in run(root, ["spec"])] == [("spec.unknown-key", 4)]
    assert run(root, ["codex"]) == []


def test_a_nul_byte_in_a_json_file_is_a_json_error(tree):
    # JSON allows no control character in a string, so the decoder stops at the NUL.
    root = tree({"p/.claude-plugin/plugin.json": '{\n"name": "p\0"\n}\n'})
    assert [(f.id, f.line, f.message.rsplit(": ", 1)[1]) for f in run(root, ["claude-code"])] == [
        ("host.claude-code.plugin-manifest-json", 2, "Invalid control character at")]


def test_a_nul_byte_in_the_frontmatter_does_not_parse(tree):
    # YAML does not allow a NUL in a stream; strictyaml's reader refuses one at its position.
    root = tree({".agents/skills/a/SKILL.md": skill("a", "foo: a\0b", body="A NUL \0 here.\n")})
    [finding] = run(root, ["spec"])
    assert (finding.id, finding.line) == ("spec.frontmatter-yaml", 4)
    assert "unacceptable character #x0000" in finding.message


def test_a_nul_byte_in_the_body_leaves_the_frontmatter_error_its_own(tree):
    root = tree({".agents/skills/a/SKILL.md": "---\nname: [\n---\nA NUL \0 here.\n"})
    assert [(f.id, f.line, f.message.rsplit(": ", 1)[1]) for f in run(root, ["spec"])] == [
        ("spec.frontmatter-yaml", 2, "strictyaml does not allow flow style ({...} or [...])")]


def test_an_unclosed_frontmatter_with_a_nul_byte_is_reported_unclosed(tree):
    root = tree({".agents/skills/a/SKILL.md": "---\nname: a\0\ndescription: d\n"})
    assert [(f.id, f.line) for f in run(root, ["spec"])] == [("spec.unclosed-frontmatter", 1)]


def test_a_nul_byte_gives_each_reading_of_a_json_file_its_own_error(tree):
    # A plugin manifest that a config also makes instructions is read as JSON and as Markdown.
    rule = {"id": "repo.inst-schema", "kinds": ["instructions"], "severity": "warning",
            "message": "m", "source": "https://example.com/x",
            "check": {"type": "schema", "schema": {"type": "object"}}}
    root = tree({"plug/.codex-plugin/plugin.json": '---\napplyTo: "**"\0\n---\n',
                 ".skillchecker.yaml": {"version": 1, "rules": [rule], "kinds": {
                     "instructions": ["plug/.codex-plugin/*.json"],
                     "codex-plugin-manifest": ["**/.codex-plugin/plugin.json"]}}})
    assert [(f.id, f.line) for f in run(root, ["codex"])] == [
        ("host.codex.plugin-manifest-json", 1), ("repo.frontmatter-unchecked", 2)]


def test_a_baseline_entry_for_a_nul_byte_parse_error_of_0_18_0(tree):
    # 0.18.0 reported `not text: NUL byte` for a NUL anywhere. spec.frontmatter-yaml hashes
    # the error it shows, so its entry no longer matches; repo.frontmatter-unchecked hashes
    # none, so its entry still accepts the error YAML gives.
    path = ".agents/skills/a/SKILL.md"
    old = {"spec": v2("spec.frontmatter-yaml", path, "spec", "not text: NUL byte"),
           "codex": v2("repo.frontmatter-unchecked", path, "repo", "frontmatter not checked")}
    for host, fingerprint in old.items():
        root = tree({path: skill("a", "foo: a\0b"),
                     "baseline.yaml": f"entries:\n  - fingerprint: {fingerprint}\n    reason: known\n",
                     ".skillchecker.yaml": {"version": 1, "baseline": "baseline.yaml"}})
        found = sorted(f.id for f in run(root, [host]))
        assert found == {"spec": ["repo.baseline-unused", "spec.frontmatter-yaml"],
                         "codex": []}[host]


def test_a_line_limit_finding_can_take_the_entry_of_a_nul_byte_parse_error_of_0_18_0(tree):
    # A redacted parse error and a line limit hash no detail, so two rules with one id give
    # them one fingerprint. 0.18.0 read a NUL in the body as binary: a parse error, no lines.
    # Now the frontmatter parses and the limit finding takes that fingerprint, so the entry
    # accepts it, and repo.baseline-size reports the entry, which has no size.
    def rule(message, check):
        return {"id": "repo.same", "kinds": ["note"], "severity": "error", "message": message,
                "source": "https://example.test", "check": check}
    fingerprint = v2("repo.same", "a/SKILL.md", "repo", "")
    root = tree({"a/SKILL.md": skill("a", body="A NUL \0 here.\n"),
                 "b.yaml": f"entries:\n  - fingerprint: {fingerprint}\n    reason: known\n",
                 ".skillchecker.yaml": {
                     "version": 1, "baseline": "b.yaml", "kinds": {"note": ["**/*.md"]},
                     "rules": [rule("parse", {"type": "frontmatter-parses", "redact": True}),
                               rule("length", {"type": "max-lines", "max": 1})]}})
    assert [(f.id, f.message) for f in run(root, ["spec"]) if f.id.startswith("repo.")] == [
        ("repo.baseline-size", "baseline entry accepts its size-limit finding at any size: "
                               f"{fingerprint}; add 'size: 5'")]


@needs_symlinks
def test_a_folder_link_through_more_links_than_skillchecker_follows_is_not_walked(tree):
    # skillchecker follows 40 links on every OS, as Linux does; Windows follows 63, macOS 32.
    # a.i reaches real through 45 - i links, so a to a.4 are not walked.
    root = tree({"real/SKILL.md": skill("a", "platforms: linux")})
    (root / ".agents/skills").mkdir(parents=True)
    link_chain(root / ".agents/skills/a", os.path.normpath("../../real"), length=45,
               directory=True)
    # Each walked link gives findings below it: a SKILL.md, or why it was not read.
    walked = {f.path.split("/")[2] for f in run(root, ["spec"]) if f.path.startswith(".agents/")}
    assert walked == {f"a.{i}" for i in range(5, 45)}


@needs_symlinks
def test_a_directory_symlink_inside_the_root_is_followed_once(tree):
    root = tree({"shared/a/SKILL.md": skill("a", "platforms: linux")})
    (root / ".claude/skills").mkdir(parents=True)
    os.symlink(os.path.normpath("../../shared/a"), root / ".claude/skills/a",
               target_is_directory=True)
    # A cycle must not hang the walk.
    os.symlink("..", root / ".claude/skills/loop", target_is_directory=True)
    assert [(f.id, f.path) for f in run(root, ["spec"])] == [
        ("spec.unknown-key", ".claude/skills/a/SKILL.md"), ("spec.unknown-key", "shared/a/SKILL.md")]


@needs_symlinks
def test_a_directory_symlink_outside_the_root_is_reported(tree):
    base = tree({"outside/a/SKILL.md": skill("a"), "root/.agents/skills/b/SKILL.md": skill("b")})
    os.symlink(base / "outside/a", base / "root/.agents/skills/a", target_is_directory=True)
    assert found(run(base / "root", ["spec"])) == [
        ("repo.not-checked", ".agents/skills/a", None,
         "not checked: symlink to a path outside the lint root")]


@needs_symlinks
@pytest.mark.parametrize("target", ["outside/notes", "outside/notes.md", "outside/missing"])
def test_a_link_that_leaves_the_root_gives_one_finding_whatever_it_leads_to(tree, target):
    # Whether it leads to a folder, a file or nothing cannot be told without a lookup outside
    # the root. No spec rule reads a skill-file, so a file of that name would not be read.
    base = tree({"outside/notes/a.md": "", "outside/notes.md": "",
                 "root/.agents/skills/a/SKILL.md": skill("a")})
    os.symlink(base / target, base / "root/.agents/skills/a/notes-dir.md",
               target_is_directory=not target.endswith(".md"))
    assert found(run(base / "root", ["spec"])) == [
        ("repo.not-checked", ".agents/skills/a/notes-dir.md", None,
         "not checked: symlink to a path outside the lint root")]


@needs_symlinks
def test_the_walk_skips_a_folder_the_top_level_exclude_leaves_out_whole(tree):
    # A glob that ends in /** and matches the folder's path, from the root or above it, leaves
    # out every path below it. "docs/*" leaves out only the files right in docs. A link in such
    # a folder's place whose name a kind matches could be a file to read, so it is reported.
    base = tree({"outside/a/SKILL.md": skill("a"), "repo/.git/HEAD": "ref: refs/heads/main\n",
                 "repo/pkg/.skillchecker.yaml": {"version": 1, "rules": [TODO_RULE],
                                                 "kinds": {"note": ["**/*.md"]},
                                                 "exclude": ["pkg/.venv/**", "**/node_modules/**",
                                                             "docs/*", "y.md/**"]},
                 "repo/pkg/docs/sub/a.md": "TODO\n", "repo/pkg/docs/b.md": "TODO\n"})
    pkg = base / "repo/pkg"
    for link in (".venv/lib/link", "node_modules", "x/node_modules/link", "docs/sub/link",
                 "y.md"):
        (pkg / link).parent.mkdir(parents=True, exist_ok=True)
        os.symlink(base / "outside", pkg / link, target_is_directory=True)
    assert found(run(pkg, ["spec"])) == [
        ("repo.not-checked", "docs/sub/link", None,
         "not checked: symlink to a path outside the lint root"),
        ("repo.not-checked", "y.md", None, "not checked: symlink to a path outside the lint root"),
        ("repo.todo", "docs/sub/a.md", 1, "todo: 'TODO'")]
    # A lint root inside such a folder, seen from above it, is not walked either, at any depth
    # below it; seen from itself, the root's files are not below it: "*/**" leaves out none
    # of them.
    for inside in (".venv", ".venv/lib"):
        assert run(pkg / inside, ["spec"], config=pkg / ".skillchecker.yaml") == []
    repo = base / "repo"
    (repo / "b.md").write_text("TODO\n")
    (repo / ".skillchecker.yaml").write_text(json.dumps({
        "version": 1, "rules": [TODO_RULE], "kinds": {"note": ["**/*.md"]}, "exclude": ["*/**"]}))
    assert found(run(repo, ["spec"])) == [("repo.todo", "b.md", 1, "todo: 'TODO'")]


@needs_symlinks
def test_a_link_that_leaves_the_root_where_no_kind_could_read_gives_no_finding(tree):
    # A checkout after `uv sync`: .venv/bin/python links to the host's interpreter, and each
    # kind excludes .venv. No path there, nor below such a link were it a folder, gets a kind,
    # so the link cannot hide a file to check. A link that some kind could read through stays
    # reported: under docs, or in a skills folder.
    venv = [".venv/**"]
    base = tree({"outside/python": "", "outside/a/SKILL.md": skill("a"),
                 "root/.agents/skills/b/SKILL.md": skill("b"), "root/docs/a.md": "",
                 "per-kind.yaml": {"version": 1, "kinds": {
                     "skill": {"globs": ["**/SKILL.md"], "exclude": venv},
                     "skill-file": {"globs": ["**/skills/*/**"],
                                    "exclude": [*venv, "**/SKILL.md"]},
                     "docs": ["docs/**/*.md"]}},
                 "default.yaml": {"version": 1}})
    root = base / "root"
    for link, target in {".venv/bin/python": "outside/python", ".venv/SKILL.md": "outside/python",
                         ".venv/lib/a": "outside/a", "docs/python": "outside/python",
                         ".agents/skills/a": "outside/a"}.items():
        (root / link).parent.mkdir(parents=True, exist_ok=True)
        os.symlink(base / target, root / link, target_is_directory=not target.endswith("python"))
    leaves = "not checked: symlink to a path outside the lint root"
    assert found(run(root, ["spec"], config=base / "per-kind.yaml")) == [
        ("repo.not-checked", ".agents/skills/a", None, leaves),
        ("repo.not-checked", "docs/python", None, leaves)]
    # With the default kinds, a SKILL.md below any of them would be a skill: a top-level
    # `exclude: [".venv/**"]` is what leaves .venv out.
    assert [f.path for f in run(root, ["spec"], config=base / "default.yaml")] == [
        ".agents/skills/a", ".venv/SKILL.md", ".venv/bin/python", ".venv/lib/a", "docs/python"]


def test_the_walk_does_not_enter_a_folder_no_kind_could_read(tree, monkeypatch):
    root = tree({".skillchecker.yaml": {"version": 1, "kinds": {
                     "skill": {"globs": ["**/SKILL.md"], "exclude": [".venv/**"]}}},
                 ".venv/lib/SKILL.md": skill("a"), "a/SKILL.md": skill("a")})
    blocked = {str(root / ".venv"), str(root / "a")}
    real_scandir = os.scandir

    def scandir(path="."):
        if os.fspath(path) in blocked:
            raise PermissionError(13, "Permission denied", os.fspath(path))
        return real_scandir(path)

    monkeypatch.setattr(os, "scandir", scandir)
    assert found(run(root, ["spec"])) == [
        ("repo.not-checked", "a", None, "not checked: directory not readable (Permission denied)")]


def test_an_unreadable_directory_is_reported(tree, monkeypatch):
    root = tree({".agents/skills/a/SKILL.md": skill("a"), ".agents/skills/b/SKILL.md": skill("b")})
    blocked = str(root / ".agents/skills/b")
    real_scandir = os.scandir

    def scandir(path="."):
        if os.fspath(path) == blocked:
            raise PermissionError(13, "Permission denied", blocked)
        return real_scandir(path)

    monkeypatch.setattr(os, "scandir", scandir)
    assert found(run(root, ["spec"])) == [
        ("repo.not-checked", ".agents/skills/b", None,
         "not checked: directory not readable (Permission denied)")]


def test_the_walk_reaches_a_folder_deeper_than_the_recursion_limit(tmp_path):
    # A real tree past Python's default limit of 1,000 frames needs paths longer than Windows
    # allows by default, so this lowers the limit below the depth of a shorter tree instead.
    names = ["d"] * 60
    agents = tmp_path.joinpath(*names, "AGENTS.md")
    agents.parent.mkdir(parents=True)
    agents.write_text("x\n", encoding="utf-8")
    limit = sys.getrecursionlimit()
    sys.setrecursionlimit(len(inspect.stack(0)) + 30)
    try:
        listed = files.discover(tmp_path, lambda rel: ("agents",) if rel.endswith(".md") else ())
    finally:
        sys.setrecursionlimit(limit)
    assert listed == ([("d/" * 60 + "AGENTS.md", ("agents",), agents)], [])


def _data_file_cases():
    def link_config(root, base):
        os.symlink(base / "outside/config.yaml", root / ".skillchecker.yaml")

    def fifo_config(root, base):
        os.mkfifo(root / ".skillchecker.yaml")

    def baseline_above(root, base):
        (root / ".skillchecker.yaml").write_text("version: 1\nbaseline: ../outside/baseline.yaml\n")

    def link_baseline(root, base):
        (root / ".skillchecker.yaml").write_text("version: 1\nbaseline: baseline.yaml\n")
        os.symlink(base / "outside/baseline.yaml", root / "baseline.yaml")

    def link_profile(root, base):
        (root / ".skillchecker.yaml").write_text("version: 1\nhost-dirs: [hosts]\n")
        (root / "hosts/acme").mkdir(parents=True)
        os.symlink(base / "outside/profile.yaml", root / "hosts/acme/profile.yaml")

    def link_host_dirs(root, base):
        # An empty folder: no profile in it would be read, but listing it reads outside.
        (root / ".skillchecker.yaml").write_text("version: 1\nhost-dirs: [hosts]\n")
        (base / "outside/hosts").mkdir()
        os.symlink(base / "outside/hosts", root / "hosts", target_is_directory=True)

    def unreadable_host_dirs(root, base):
        (root / ".skillchecker.yaml").write_text("version: 1\nhost-dirs: [hosts]\n")
        (root / "hosts").mkdir(mode=0)

    return {"config link": (link_config, "outside the lint root"),
            "host-dirs link": (link_host_dirs, "outside the lint root"),
            "host-dirs not readable": (unreadable_host_dirs, "Permission denied"),
            "config FIFO": (fifo_config, "not a regular file"),
            "baseline above the root": (baseline_above, "outside the lint root"),
            "baseline link": (link_baseline, "outside the lint root"),
            "profile link": (link_profile, "outside the lint root")}


# What each case needs that some systems lack.
_CASE_NEEDS = {"config link": needs_symlinks, "host-dirs link": needs_symlinks,
               "host-dirs not readable": pytest.mark.skipif(
                   os.name == "nt", reason="Windows does not apply POSIX permission bits"),
               "config FIFO": needs_fifo, "baseline link": needs_symlinks,
               "profile link": needs_symlinks}


@pytest.mark.parametrize("case", [pytest.param(c, marks=_CASE_NEEDS.get(c, ()))
                                  for c in _data_file_cases()])
def test_repository_data_files_are_read_only_inside_the_root(tree, case):
    make, reason = _data_file_cases()[case]
    base = tree({"outside/config.yaml": "version: 1\n", "outside/baseline.yaml": "entries: []\n",
                 "outside/profile.yaml": "host: acme\ntitle: t\nkinds: {}\n",
                 "root/.agents/skills/a/SKILL.md": skill("a")})
    if case == "host-dirs not readable" and os.geteuid() == 0:
        pytest.skip("root reads any directory")
    make(base / "root", base)
    proc = _lint_in_subprocess(base / "root")
    assert proc.returncode == 2, proc.stdout + proc.stderr
    assert reason in proc.stderr
