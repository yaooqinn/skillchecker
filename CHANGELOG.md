# Changelog

All notable changes to this project are listed here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Upgrading from 0.10.1

**Files read in more than one role (#32).** Giving a file every kind changes no fingerprint of
a finding that 0.10.1 reports, and, but for the two rare cases at the end of step 1, no `-N` of
one, and no such finding goes away. It reports more findings on files read in more than one
role, so a run that 0.10.1 passed can fail. Before you upgrade a project:

1. **New findings on files of two kinds.** A file now gets every kind whose globs match it, and
   the rules of each. With the default kinds, these files get the findings of a second role:
   - an `AGENTS.md` under `.claude/agents` or `.github/agents`: the `codex` `AGENTS.md` rules,
     such as `host.codex.agents-md-max-bytes`;
   - an `AGENTS.md` or a `*.agent.md` in a `skills/<name>/` folder: the repository rules for
     `skill-file` (the `security` pack names both kinds, so its rules run once, as before);
   - a `SKILL.md` under `.claude/agents` or `.github/agents`: the agent rules of `claude-code`,
     `copilot` and `vscode`, such as `host.claude-code.agent-not-in-root` for one under
     `.github/agents`;
   - a `*.instructions.md` in a `skills/<name>/` folder outside `.github/instructions`, or under
     `.claude/agents` or `.github/agents`: `host.vscode.instructions-not-in-root`;
   - a file that a Claude Code plugin loads as a subagent and that has another kind, such as a
     `*.agent.md` in the plugin's `agents/` folder: the `claude-code` plugin subagent rules.

   A `repo.frontmatter-unchecked` finding on such a file can name one more host, or `repo`;
   its fingerprint does not change. Two rare cases change it: when the new role has a rule of
   its own for the parse error, such as `host.claude-code.plugin-agent-frontmatter-yaml` for a
   plugin inside `.claude/agents`, that rule's finding replaces it and its baseline entry is
   reported unused; and when the new role's parser fails differently, a second one can take
   its `-N` (`docs/multi-role-files.md`, Baselines). Run `skillchecker lint --format json` of
   this release with the roots, config and hosts CI uses, and fix each new finding or add an
   entry for its `fingerprint`, with a reason, to the baseline. `skillchecker baseline write
   --force` writes an entry for every finding, but replaces each existing entry's reason with
   `--reason`.
2. **A repository `kinds` map.** Its order no longer picks one kind for a file. A map that kept
   files out of a kind by listing another kind first must now exclude them from it: for
   `skill: ["**/SKILL.md"]` before `skill-file: ["**/skills/*/**"]`, write `skill-file:
   {globs: ["**/skills/*/**"], exclude: ["**/SKILL.md"]}`, as the default does. Otherwise the
   later kind's rules also run on those files, and the summary counts them under it too.
3. **The summary.** A file of two kinds counts under each kind and once in `N files checked`,
   so the counts by kind in the summary line and in `json` and `sarif` can add up to more than
   the files checked.
4. **Rules that share an id.** Two rules with one id, in a host profile or among a config's
   rules and rule packs, must check the same kinds, else `lint` exits `2` and names the rule:
   on a file of both kinds, the rule of the kind it gained could take the `-N` of a finding it
   had. The check does not ask whether a file can have both kinds, since a host profile meets
   every repository's `kinds` map, so it also refuses two such rules for kinds that never
   overlap. No shipped profile or pack has such rules; give one of them its own id.

**Links whose target leaves the lint root (#251).** `lint` and `baseline write` now look up no
name outside the lint root as they walk it, and as
they look for a file next to the one checked or for a Claude Code plugin manifest (#251).
Whether a link whose target leaves the root leads to a folder, to a file or to nothing cannot
be told without such a lookup, so each such link now gives one `repo.not-checked` finding,
`symlink to a path outside the lint root`, whatever it leads to. A link is a symlink or, on
Windows, a junction or another reparse point that stands for another name, such as a WSL
symlink, whose target `read` does not read and so refuses since 0.10.0. A link leaves the root
as `read` judges since 0.10.0: a `..` above the root leaves it, even when the target comes back
in, and an absolute target counts as inside only when it names the root by its real path, in
the same case. And each link is followed through at most 40 links, as `read` does, on every
OS. These findings change; none other does:

1. **A new message, so a new fingerprint.** A baseline entry that hid one matches nothing: it
   is reported as `repo.baseline-unused` (info), and the finding is shown again as an error:
   - a link whose target leaves the root and leads to a folder: `symlink to a directory outside
     the lint root` is now `symlink to a path outside the lint root`;
   - a link whose target leaves the root and leads to a file or to nothing, of a kind that a
     selected rule reads, such as a `SKILL.md` or, with `--hosts codex`, an `AGENTS.md` above
     the one checked: `symlink to a file outside the lint root` is now `symlink to a path
     outside the lint root`;
2. **New findings.** A run that 0.10.1 passed can fail (`repo.not-checked` is an error):
   - a link whose target leaves the root and leads to a file or to nothing, whose name no kind
     matches or of a kind that no selected rule reads, such as a skill's other files with
     `--hosts spec` or a plugin's `.claude-plugin/plugin.json`. 0.10.1 gave no finding;
   - a link whose target leaves the root and leads to a folder, where a top-level `exclude`
     glob ending in `/**` leaves out a folder of its name, when a kind matches its name.
     0.10.1 skipped it. The walk still skips such a link, whatever it leads to, when no kind
     matches its name, and a link named `.git`;
   - a folder link whose target leaves the root and comes back in, such as through a link
     outside or by an absolute target that names the root through another link to it: now
     reported at the link. 0.10.1 walked it, and gave each file below it that a selected rule
     reads `symlink to a file outside the lint root`; those findings go away;
   - a file next to the checked one that a check looks for, the `unless-sibling` of a
     `text-present` or `max-bytes` check, the `file` of a `sibling-absent` check or a name of
     a `chain-max-bytes` check, such as Codex's `AGENTS.override.md`, that is a link whose
     target leaves the root and leads to a folder or to nothing, as one to a file outside
     already was, or that comes back in to a file. 0.10.1 took the former as no file and the
     latter as a file. The checks that depend on it no longer report the file, such as, with
     `--hosts codex`, `host.codex.agents-md-empty`, `host.codex.agents-md-max-bytes`,
     `host.codex.agents-md-combined-max-bytes` and `host.codex.agents-md-overridden`.
3. **Other findings.**
   - A Claude Code plugin manifest whose path leaves the root and comes back in no longer makes
     its folder a plugin, as a manifest outside the root did not: the skills and agents it
     would load are judged as files of no plugin, so, with `--hosts claude-code`, a skill in
     its `skills` folder gets `host.claude-code.not-in-root`. Its manifest was not read since
     0.10.0.
   - On Windows, which follows 63 links: a folder link through 41 to 63 links is no longer
     walked, so the files below it give no findings, and it is reported as `broken symlink`
     only when a selected rule reads a file of its name; a file next to the checked one
     through 41 to 63 links gives `broken symlink`, so the checks that depend on it no longer
     report the file. 0.10.1 followed both.
   - On macOS, which follows 32 links: a folder link through 33 to 40 links is now walked, and
     a file next to the checked one through 33 to 40 links is now looked up; 0.10.1 did
     neither, and gave `not resolvable (Too many levels of symbolic links)` for the file.
   - On Windows, a reparse point that stands for another name and is not a link or junction,
     such as a WSL symlink, is now reported as a link whose target leaves the root. 0.10.1
     walked one that Windows marks a folder, so each file below it that a selected rule reads
     gave `symlink to a file outside the lint root`, and listed one that Windows marks a file
     as a file, which gave that finding when a selected rule reads its kind.

**One reason for a file that cannot be looked up (#275).** A file that a check looks for next
to the checked one (see step 2 above), and that the walk also lists, got two
`repo.not-checked` findings with different reasons when it could not be looked up: one from
`read` and one from the check. Both now give `read`'s reason for a link and the lookup's for
another file, so these messages change, and with them the fingerprints:

- a file that a check looks for next to the checked one and that is a link that cannot be
  followed for a reason other than a missing target, such as one through more than 40 links:
  `not resolvable (<reason>)`, such as `not resolvable (Too many levels of symbolic links)` or,
  on Windows past 63 links, `not resolvable (The name of the file cannot be resolved by the
  system)`, is now `broken symlink`, as the walk and `read` report it;
- a file that the walk lists, that is not a link, and that cannot be looked up for a reason
  other than that it is missing, such as one in a folder that can be listed but not searched:
  `file not found` is now `not resolvable (<reason>)`, such as `not resolvable (Permission
  denied)`, as the check reports it.

The same reason shows when `lint` or `baseline write` stops, with exit `2`, on a file of the
checkout that it reads, such as the `baseline` file named by a `.skillchecker.yaml` found in
the lint root or a `profile.yaml` in a `host-dirs` folder: `<path>: file not found` is now
`<path>: not resolvable (<reason>)` when the file is not a link and cannot be looked up for a
reason other than that a name is missing.

**Other lookups through links (#274).** `lint` and `baseline write` now also look up no name
outside the lint root as they look for a Claude Code plugin's `skills` folder and the folders
and subagents its manifest lists, for a `chain-max-bytes` marker such as Codex's `.git`, for
the root's own `.git`, and for the `SKILL.md` next to a Hermes support folder. Where 0.10.1
followed a link that leaves the root, it is now taken as what its name says: a plugin's
`skills` link as a folder, a marker or `.git` as present, a `SKILL.md` as a file. No message
or fingerprint changes. These findings can come or go:

- a plugin with no `skills` key whose `skills` is a link that leaves the root and leads to a
  file or to nothing: its own `SKILL.md` is no longer loaded, so, with `--hosts claude-code`,
  it gets `host.claude-code.not-in-root`;
- a subagent path that a plugin manifest lists and that is a link the lookup cannot follow,
  such as one to nothing or through more than 40 links, whose target is outside the plugin:
  now loaded, as one whose target is inside it was, so it gets `repo.not-checked` (`broken
  symlink`) when no other kind matches it;
- a marker of a `chain-max-bytes` check or of a `budget`, such as Codex's `.git`, or the
  lint root's own `.git`, that is a link that leaves the root and leads to nothing: now a
  marker, so the host's budget starts in its folder, and the root is the Git root that ends
  the search above it for an `in-root` check; the findings of the files they decide change,
  such as `host.codex.agents-md-combined-max-bytes`;
- a `SKILL.md` that is a link that leaves the root and leads to a folder, next to a Hermes
  support folder (`references`, `templates`, `assets`, `scripts`): now a skill's `SKILL.md`,
  so a `SKILL.md` below the support folder gets `host.hermes.not-in-root`;
- as for the walk (#251), each such lookup follows at most 40 links on every OS, so on
  Windows a link through 41 to 63 links, and on macOS one through 33 to 40, is taken as one
  that cannot be followed or one that can, as on Linux.

To update a baseline, run `skillchecker lint --format json` with the roots, `--config` and
`--hosts` CI uses. Replace the `fingerprint` of each entry that step 1 of #251 or the changes of
#275 left unused with the one the report prints for its finding; fix each new finding, such as
those of #274, or add an entry for it, and remove an entry left unused because its finding went
away. Or accept every current finding again with `skillchecker baseline write ... --force`, as
the 0.10.0 notes describe.

**`eval trigger --host copilot`: an entry the walk cannot look up (#270).** An entry of a skill
root that the OS cannot look up for a reason other than a missing target, such as a path too
long for the OS, a folder without the right to search it, or a link into a loop of links, now
exits `2` with `a path that cannot be looked up (<the OS's reason>): <path>`. 0.10.1 exited `2`
too, with `a link that leads to nothing`.

**`eval trigger --host copilot` with a trusted root at the top of a Windows share (#265).**
Such a run, which 0.10.1 refused as outside the trusted root, now exits `2` with `the cache path
is inside <root>` when `XDG_CACHE_HOME` is below the share's top, as for any other trusted root.

**Findings at two key paths on one line (#168, #189).** No finding's 16 hex digits change, and
no finding goes away. Findings on one line that 0.10.1 reported as one, because their key
paths read alike, are now one each:

- a key that fails a schema's `propertyNames`, or that its `required` misses, under two parent
  keys, as in `owners: {a: {x: 0}, b: {x: 0}}` (#168);
- two schema findings, or two `duplicate-keys` findings, whose key paths read alike once joined
  with dots, such as `a` > `b.c` and `a.b` > `c`;
- keys `1` and `'1'` that fail a schema in a mapping that has a null key or lies below one
  (#189), or that are each written twice in one flow mapping (`duplicate-keys`).

A run that 0.10.1 passed can fail. The new finding shares the 16 hex digits of the one 0.10.1
reported, so either can take the other's `-N`, and so can a lookalike later in the file (same
rule, path, host and shown detail). Run `skillchecker lint --format json` with the roots,
`--config` and `--hosts` CI uses, and check that each baseline entry for such a finding still
hides the finding it was written for.

**Schema findings through a null key (#283).** A schema finding, of a host's rules or of a
repository rule, whose key path passes through a YAML null key now holds that key in its path:
0.10.1 left it out. No finding whose path holds no null key changes its 16 hex digits. A finding
through a null key changes, as its shown path does: `owners: {null: 2}` under a schema whose
`owners` takes string values only gave `'***' (6 characters) (type)`, for `owners`, on the
`owners` line, and now gives `'***' (11 characters) (type)`, for `owners.None`, on the line of
the null key. Two findings that 0.10.1 reported as one, because their paths differed only by a
null key, are now two: `owners: {null: {x: 0}, x: 0}`, where each value must be a mapping of
strings, gives `owners` > null > `x` and `owners` > `x` a finding each.

A run that 0.10.1 passed can fail, and a baseline entry for a finding through a null key is
reported unused, since the finding's fingerprint changed. A finding through no null key keeps
its 16 hex digits, but its `-N` can change: one through a null key that showed like it in
0.10.1 and came before it no longer takes a number from it, and one that now shows like it can.
Run `skillchecker lint --format json` with the roots, `--config` and `--hosts` CI uses, and fix
each new finding or replace its entry in the baseline.

### Changed

- **Breaking:** a file gets every kind whose globs match it, not the first one, and runs each
  selected host's rules and the repository rules for each of its kinds; a rule that two of its
  kinds share runs once (#32). `.claude/agents/AGENTS.md` gets the Codex `AGENTS.md` rules
  besides the Claude Code subagent rules, and a `*.agent.md` in a skill folder is an `agent`
  and a `skill-file`. The default `skill-file` kind excludes `**/SKILL.md`. Design:
  `docs/multi-role-files.md`.
- A Claude Code plugin's manifest is read once per run for its skills and its subagents
  together, not once for each.

### Fixed

- The walk of the lint root and the lookup of a file next to the one checked or of a Claude
  Code plugin manifest now resolve a link one name at a time from the lint root, as `read`
  does since 0.10.0, so they look up no name outside the root (#251). Before, the walk asked
  `os.DirEntry.is_dir`, which follows a link, and then `os.path.realpath`, and the file lookup
  `os.stat` and `os.path.realpath`, before they checked where the link leads, so a link to a
  network path made a network lookup on Windows. The walk lists a folder by its real path.
  The upgrade notes above list the findings that change.
- A file next to the checked one that the walk also lists and that cannot be looked up, such
  as a link through more than 40 links, got two `repo.not-checked` findings with different
  reasons, one from the walk and one from the check that looks for it. Both now give the same
  reason, so it gets one (#275).
- The lookups of a Claude Code plugin's `skills` folder and of the folders and subagents its
  manifest lists, of a `chain-max-bytes` marker, of the lint root's own `.git` and of the
  `SKILL.md` next to a Hermes support folder now resolve a link one name at a time from the
  lint root, as the walk does, so they look up no name outside the root (#274). Before, they
  called `os.path.isdir`, `os.path.realpath`, `os.path.exists` or `os.DirEntry.is_dir`, which
  follow a link before anything checks where it leads.
- `eval trigger --host copilot` refuses an entry of a skill root that the OS cannot look up,
  such as one whose path is too long, with the OS's reason, not as a link that leads to nothing
  (#270).
- On Windows, the top of a share, such as `\\host\share`, is a folder that holds the paths below
  it (#265): as `--trusted-root` of `security --judge` and `eval trigger`, as the skills
  directory the Hermes index walks (its snapshot is #285), as an arm of the Copilot index, and
  as a folder the Copilot cache must stay out of. Before, the checks took its real path, which
  ends in the share's name with no separator after it, for a relative path: `security --judge`
  and `eval trigger` refused every path below it as outside the trusted root, the Hermes index
  ended with a traceback, the Copilot index refused its roots as links that lead outside the
  arm, and a Copilot cache path below it was not refused. `lint` already took it as its root.
- On Windows, a walk of `eval trigger` that follows a junction stops with exit `2` and the
  reason before the path where Windows refuses a path through it, which it does once the part
  below the junction is some 8,400 characters long (#266): `--host hermes` says `cannot list
  (The data present in the reparse point buffer is invalid): <path below the arm>`, where it
  gave Windows' error with the full path, and `--host copilot` says `a path that cannot be
  looked up` (#270).
- The Hermes index of `eval trigger --host hermes` stops with exit `2` and `cannot look up
  (<reason>): <path>` at an entry of a skill's folder or a folder it walks that the OS cannot
  look up for another reason than a missing target, such as a link into a loop of links or a
  name in a folder without the right to search it (#286), as the Copilot index does since #270.
  Before, such a link was refused as `the link leads to nothing`, and such a file as one that
  `cannot be read`; on Windows, a file whose path is too long says `cannot look up (lstat: path
  too long for Windows): <path>`, where 0.10.1 said `cannot copy (...)` (#259). A folder it
  cannot list now says `cannot list (<reason>): <path below the root>`, where it gave the full
  path before the reason, and a link of the snapshot's copy that cannot be made says
  `cannot copy (<reason>): <path>`.
- Findings on one line whose key paths differ but read alike are no longer reported as one: a
  key that fails `propertyNames`, or that `required` misses, under two parents (#168), paths
  such as `a` > `b.c` and `a.b` > `c`, and keys `1` and `'1'` next to or below a null key
  (#189). The comparison names each key by its type and text, as the file wrote it. The README
  (Frontmatter text in findings) and `docs/fingerprints.md` now say that whether two findings
  on one line are one can show whether their hidden texts are equal (#188).
- A schema finding whose key path passes through a YAML null key holds that key in its path, so
  it is shown, compared and placed on its line with it (#283). jsonschema adds no step to an
  error's path for a key of `None`, so such a finding named its path without the null key, and
  two findings whose paths differed only by it were one. `docs/fingerprints.md` no longer names
  it as an exception.
- The Hermes snapshot of `eval trigger --host hermes` stops with exit `2` and
  `cannot copy (<reason>): <path>`, the reason before the path, at a folder or file of its copy
  that it cannot make, and at a link of its copy too long for Windows, such as one whose path is
  too long where the source's path fits, because the temporary folder's path is longer than the
  skills directory's (#271). Before, such a folder or link ended with a traceback on Windows;
  elsewhere a folder gave the OS's error with the copy's full path, and a file `cannot be read`.
- `tests/copilot_golden.py` reads each SKILL.md of a case through the case's links, as the OS
  resolves them, one name at a time (#269). A skill without a name reached through a directory
  link is allowed under the link's name, which the CLI lists, so the capture no longer stops at
  it; a SKILL.md that is a file link through a directory link is read; and one through a
  missing folder and `..`, which the CLI cannot open, is not read. No committed case had any.
  A file or folder outside the case's tree is not read, as before.

## [0.10.1] - 2026-12-12

### Upgrading from 0.10.0

This patch release changes no fingerprint, so a baseline needs no update. A run that 0.10.0
passed can fail, with exit `2`:

- `lint` and `baseline write`, with a `.skillchecker.yaml` found in the lint root (not one
  named by `--config`), whose `host-dirs` entry, and each name in its folder, is now looked up
  name by name as a file of the root is read since 0.10.0 (#251): through at most 40 links,
  and refused at a name that cannot be told to stay inside the root, such as, on Windows, one
  that ends in a dot or space, or a reparse point other than a link or junction that stands
  for another name:
  - an entry that this lookup refuses, such as one whose path leaves the root and comes back
    in, by a link, or outside Windows by `..` (such as `../top/hosts` for a lint root named
    `top`): `host-dirs: <entry> is outside the lint root`, or `is not a directory` past 40
    links. 0.10.0 passed such an entry only when its folder held no folder: it stopped at the
    first profile's `profile.yaml`;
  - a name in its folder that is a link to a file or to nothing that this lookup refuses, such
    as one whose target leaves the root: it is now taken as a profile folder, so its
    `profile.yaml` gives `symlink to a file outside the lint root`, as a link to a folder
    outside did; 0.10.0 skipped it. On macOS, which follows 32 links, a name through 33 to 40
    links to a folder is now a profile folder too, so its `profile.yaml` must load;
  - a name in its folder whose lookup fails for a reason that `Path.is_dir` of Python 3.10 to
    3.13 raises, such as `Permission denied`: `host-dirs: <entry>: <reason>`. 0.10.0 stopped
    there too with those versions; with Python 3.14, whose `Path.is_dir` raises none, it
    skipped the name.
- `skillchecker eval trigger --host copilot` (#172), when a folder on the Copilot CLI text
  cache's path:
  - is replaced by a symbolic link after the path is checked and before that folder is opened,
    as the cache is read or written: `--copilot: the cache path has a symbolic link on it,
    <folder>: <cache file>`; 0.10.0 read or wrote through the link. A link already there when
    the path is checked was refused before too;
  - is the trusted root or `--out` under another name, such as through a bind mount, which the
    check of real paths missed: `--copilot: the cache path is inside <folder>; set
    XDG_CACHE_HOME to a directory outside it: <cache file>`.

### Changed

- `tests/copilot_golden.py`, which records the Copilot CLI captures, now stops before it writes
  a case's file unless each project or personal entry it keeps is one a SKILL.md of the case
  gives at that location, with its description exactly as the renderer reads and escapes it
  (or, for a SKILL.md the renderer refuses, as the case states it), each built-in entry and
  each name on the names line is a known built-in or listed skill's, and the request's field
  names, the tool names and the role of the message that holds the section are identifiers
  (#169). Before, only `render` cases were compared with the renderer, by `--check-render`,
  after the file was written. The message shows the text it refuses by digest only. A CLI
  version that writes its own text into an entry or the names line now stops the capture; one
  that writes an identifier into the request's names does not.

### Fixed

- `skillchecker eval trigger --host copilot` now opens the Copilot CLI text cache's folders one
  at a time from the top, each without following a link (with `O_PATH` on Linux, so a folder
  needs no right to list it), and reads, writes, renames and cleans up the cache file in the
  folder so opened (#172). Before, the path was checked by name and then looked up again by
  name, so a folder on it swapped for a link after the check could make the read follow the
  link, or the write land elsewhere. Each folder so opened that is the trusted root or `--out`
  is refused, as before, now by its device and inode, so also under another name. A file in
  place of the cache's own folder now gives `cannot write the cache (Not a directory)`, not
  `(File exists)`. Where the OS cannot open a folder relative to another without following a
  link, Windows included, the cache is neither read nor written; Windows wrote it but never
  read it.
- A `host-dirs` entry of a config in the lint root, and each name in it, is now resolved one
  name at a time from the lint root, as a file is read since 0.10.0, and the entry's real path
  is listed, so no name outside the root is looked up (#251). Before, `os.path.realpath`
  resolved the entry, and listing it followed each link in it to tell a folder, so a link to a
  network path made a network lookup on Windows. As each name is looked up alone, an entry
  whose whole path is too long for the OS but whose names resolve, such as one with many
  `d/..`, is now read, and an entry that names a missing folder before it leaves the root is
  `not a directory`. A config named by `--config` is looked up as before.
- On Windows, `skillchecker security --judge` and `skillchecker eval trigger --host hermes` now
  exit 2 with `cannot list (<call>: path too long for Windows): <folder>` for a folder below
  `PATH` or an arm root whose path, as the walk builds it, is over 32,767 characters, and
  `eval trigger --host hermes` with `cannot copy (...): <file>` for such a file it copies,
  instead of ending with a traceback (#259). The reason comes first: the message is cut to
  300 characters. Seen through a share: through `\\server\<share>`, a tree that the server
  keeps under a shorter folder has longer paths. The `eval trigger --host copilot` walk
  already exits 2 there.

## [0.10.0] - 2026-12-12

### Upgrading from 0.9.2

This minor release changes some fingerprints, once. Before you upgrade a project:

1. **What stops working.** A baseline entry with a fingerprint of 0.8.0 or before (16 hex
   digits without `-N`) makes `lint` exit `2`, with an error that names the entry's place in
   the baseline and skillchecker 0.9.2, never its value; and `skillchecker baseline migrate` is
   gone, so a script that runs it exits `2` (#132). A baseline that 0.9.2 reported no
   `repo.baseline-old-fingerprint` for needs nothing. Otherwise, before you upgrade, once every
   consumer of the baseline runs 0.9.x, run `skillchecker baseline migrate` of 0.9.2 with the
   roots, config and hosts CI uses. Keep the entries it reports `rewritten as`; for each `not
   rewritten`, do what its line says (delete the entry, review the findings it would also hide,
   or write the shown value by hand), and run it again until it exits `0`; then commit the
   baseline. Or replace the whole baseline with `baseline write` of this release, as in step 4.
2. **Findings that get a new fingerprint, once.** A baseline entry with a reason that hid one
   matches nothing: it is reported as `repo.baseline-unused` (info), and the finding is shown
   again at its own severity, so a run that 0.9.2 passed can fail. These are:
   - every `field-max-length` finding (#235), of the shipped rules `spec.name-max-length`,
     `host.claude-code.agent-name-max-length`, `host.claude-code.plugin-agent-name-max-length`,
     `host.hermes.description-max-length`, `host.hermes.description-over-60`,
     `host.vscode.name-max-length` and `host.vscode.description-max-length`, and of a
     repository rule of that type;
   - every `repo.frontmatter-unchecked` finding (#260);
   - a `repo.not-checked` finding whose reason changes because this release no longer reads the
     file (#239): a link that does not resolve and whose target leaves the lint root is now
     `symlink to a file outside the lint root`, not `broken symlink`, and so is a file that
     0.9.2 did not check for another reason, such as `over 1 MiB`, reached through a link that
     this release no longer follows;
   - in rare cases, a numbered finding whose `-N` moves: findings that were one are now two or
     the other way round (#132), or a finding of `repo.frontmatter-unchecked` or of a rule id
     that also names a `field-max-length` check now shares its 16 hex digits with another
     finding of its rule in the same file, or no longer does (#235, #260); the entries below
     name the cases. Then an entry can hide another finding of that rule in that file instead
     of being reported unused, so review the numbered entries of those rules, not only the
     unused ones.

   No other finding's fingerprint changes. As in any release, a finding that step 3 adds or
   removes can move the `-N` of a later finding of its rule in that file that shows alike.
3. **New failure modes.** A run that 0.9.2 passed can also fail:
   - `lint` and `baseline write` no longer read some files that 0.9.2 read through a link, or
     through `..` names that go above the root and come back in (#239): a linted file gets
     `repo.not-checked`; a `.skillchecker.yaml` found in the root, and a baseline or host
     profile file that it names, is a config error (exit `2`), though not when the config is
     named by `--config`; a `field-true` rule's companion file counts as missing; and a plugin
     manifest counts as missing, so the skills it would place in a root are not in one. A
     `links-exist` rule can also report a link that 0.9.2 passed. The #239 entry names the
     links.
   - `skillchecker security` and `skillchecker eval trigger` exit `2` with a `--log` that the
     OS cannot open, also in a run that sends no call, such as a `--resume` of a run whose calls
     are all stored, though not in a `--dry-run`; a usable `--log` is created if missing, and
     nothing is written to it (#252).
   - On Windows, they exit `2` with an `--out` whose stored calls' temporary files would be over
     32,767 characters, also in a run that would store no call, such as a `--dry-run` or an
     `eval trigger` run with no visible change (#253). They also exit `2` for a `PATH`,
     `--baseline`, `--candidate`, `--trusted-root`, `--out`, `--log` or `--copilot` spelled in
     over 32,767 characters where 0.9.2 passed (#245): in a `--dry-run`, which does not write
     `--out` or `--log`, with Python 3.11.5 and later 3.11 releases or 3.12 and later, whose
     `os.path.realpath` does not raise for such a path; and for a path whose `..` names fold it
     to a shorter one.
   - With Python versions whose `os.path.realpath` stops resolving links after a loop, such as
     3.10, they exit `2` for a `security` `PATH` or an `eval trigger --host hermes` arm that
     goes through a symlink loop, back out by `..`, and then through a link that the check
     refuses (#248).
4. **Update a baseline.** After reviewing the findings of steps 2 and 3, either:
   - run `skillchecker lint --format json` (or `--format sarif`) with the roots, `--config` and
     `--hosts` CI uses, and replace the `fingerprint` of each entry that step 2 left unused with
     the `fingerprint` the report prints for its finding (in SARIF, the `skillchecker/v2` value
     of `partialFingerprints`); an entry that `baseline write` wrote names the finding's rule id
     and path in its `id` and `path` notes; or
   - accept every current finding again: run `skillchecker baseline write` with each root whose
     config names that baseline, the `--config` and `--hosts` CI uses, a `--reason` and
     `--force`, such as:

     ```bash
     skillchecker baseline write . --hosts spec,claude-code --reason "accepted on upgrading to 0.10.0" --force
     ```

     `--force` replaces the whole file, so every entry gets that reason and the reasons it held
     are lost.

### Removed

- 0.8.0 fingerprints (#132). A finding no longer has a 0.8.0 value in memory, so no baseline
  entry matches by one, and `repo.baseline-old-fingerprint` and the `skillchecker baseline
  migrate` command are gone. With them go the 0.8.0 roots of the shipped `in-root` rules (#232)
  and the replay of how 0.8.0 read links (#218). A baseline entry must hold
  `<16 hex digits>-<N>`. `repo.baseline-old-fingerprint` is no longer a built-in rule id, so a
  repository rule may use it. Two findings equal in every field, the detail before masking
  included, are now one, as the fingerprint design says; 0.9.2 compared their 0.8.0 values
  instead, which differ in two rare cases. Two details that a finding masks alike, such as two
  keys or two values, on one line, whose texts differ only in lone surrogates that encode to
  the same bytes with `surrogateescape`, such as the YAML escapes `"\u00e9\udcc3\udca9"` and
  `"\udcc3\udca9\u00e9"`, were one finding and are now two, `-1` and `-2`, numbered as other
  findings that show alike are (#133); a later finding of that rule on that file that shows
  alike moves up one number. And when one rule id names a `links-exist` check and
  another check that report one finding, with the same message, on one line, that finding was
  given twice when the line had a reference link and no inline link to its target, and is now
  given once.

### Changed

- A `field-max-length` finding's fingerprint hashes the measured length, such as `61
  characters`, and no longer the rule's limit, which its message still shows (`61 characters,
  limit 60`), so a release that changes a host's limit no longer moves it (#235). Other
  findings keep their 16 hex digits. One whose rule id also names a `field-max-length` check
  and whose detail is exactly such a length, such as a `field-true` rule on a key named `3
  characters`, can now share them and get another `-N`; one whose detail is such a length and
  limit, such as a key named `3 characters, limit 2`, no longer shares them with the length
  finding, so its `-N` can drop.
- A `repo.frontmatter-unchecked` finding's fingerprint hashes the fixed text `frontmatter not
  checked`, and no longer its detail, the parse error and the hosts that lost their checks,
  which its message still shows (#260). The host list follows the order of `--hosts`
  (`--hosts codex,vscode` and `--hosts vscode,codex` gave one finding two fingerprints) and the
  profiles' roots, so a run with the hosts in another order, or a release that changes which
  hosts load a file, no longer changes its 16 hex digits, nor does a change from one parse
  error to another in the file. Two such findings in one file, from parsers that fail
  differently (VS Code's instructions kind and a repository rule on it, say), now share the 16
  hex digits and are told apart by `-N`: by line, then by the error as shown, then by parser. A
  host that newly loads the file can add such a second finding, which can take the first's
  number, so review numbered entries of this rule when the hosts or their roots change.

### Fixed

- A file is now read by resolving its path one name at a time from the lint root's real path,
  so no name outside the root is looked up (#239). Before, the path was resolved in full and
  only then refused when it was outside the root: a `field-true` rule's `unless.file` with `..`
  names looked up names above the root, and a link in the checkout to a network path made a
  network lookup on Windows, for a linted file, a companion file, a plugin manifest, or a
  config, baseline or host profile file in the checkout. So a link that does not resolve and
  whose target leaves the lint root, such as one to `../../../../missing.md`, is now
  `repo.not-checked` with `symlink to a file outside the lint root`, not `broken symlink`:
  whether such a target exists cannot be told without looking it up outside the root. And
  these are no longer read: a link whose relative target goes above the root by `..`, even
  when it comes back in; a link whose absolute target names the root by another path, such as
  through a link above the root or, on Windows, in another case (`links-exist` now reports a
  Markdown link through such a link as `repo.link-outside-root`); a path through more than 40
  links (`broken symlink` or `file not found`); on Windows, a link target with a name that ends
  in a dot or a space, and a reparse point that stands for another name but is neither a
  symlink nor a junction, such as a WSL symlink; and, with Python 3.10 to 3.12 outside Windows,
  a link target such as `f/`, `f/.` or `f/../g` where `f` is a file, which the OS does not open
  there (`broken symlink`). On Windows, a `links-exist` rule now follows a link in the root as
  Windows does: it folds `.` and `..` in the link's target by name, and a relative target that
  holds a `/`, which Windows does not follow, makes a Markdown link through it a broken link.
  Outside Windows, it no longer drops a `\\?\` prefix from a link's target: there a target
  such as `\\?\C:x` names a file of that name, not `C:x`.
- `skillchecker security` and `skillchecker eval trigger` now exit 2 with `<option>: cannot
  resolve (<reason>): <path>` for a `PATH`, `--baseline`, `--candidate`, `--trusted-root`,
  `--out`, `--log` or `--copilot` that Python cannot pass to the OS, instead of ending with a
  traceback (#245). On Windows, for a path over 32,767 characters, Python 3.10 raised
  `ValueError: _getfinalpathname: path too long for Windows` from `os.path.realpath`, and
  Python 3.13 raised `ValueError` from the first call that used the path (listing `PATH` or an
  arm, the run directory's lock or the log); both raised it when opening `--copilot`. Nothing
  is read or sent before the check.
- With two or more roots, a root that is not a directory is now named as such (`<root>: not a
  directory`, exit 2) in `lint` and `baseline write`, not reported as overlapping another root
  (#246). The roots were compared before each was checked, so a file inside another root, or a
  path the OS cannot open whose `..` names `os.path.realpath` folds to another root, was
  reported as `<a> and <b> overlap`. The exit code was 2 either way.
- The link check of `skillchecker security` (`PATH`) and `skillchecker eval trigger`
  (`--baseline`, `--candidate`) now takes time linear in the number of names in the path, not
  quadratic (#248). It found the real path of each leading part of the path on its own: on
  Linux with Python 3.10, a path 4,000 names deep below the trusted root took 39 s to check,
  and now takes 2 ms. Where the real path of a part does not follow from the one before, the
  check still finds the real path of each leading part on its own: for a trusted root that
  does not exist, and on Windows for a drive-relative path (`D:x`) and from a name that ends
  in a space or a dot or a folder whose real path keeps the `\\?\` prefix. It reports the same
  link as before, but for a path that goes through a symlink loop and back out by `..`: with
  Python versions whose `os.path.realpath` stops resolving links after a loop, such as 3.10, a
  link after it was not found.
- `skillchecker security` and `skillchecker eval trigger` now open `--log` for appending,
  creating it if missing, once they hold the run directory and before they write anything
  there, and exit 2 with `--log: cannot open (<reason>): <path>` when the OS cannot open it,
  such as one in a folder that does not exist, a folder, or a name too long for the OS (#252).
  It was first opened for the first call, after the run directory was written, and the error
  named the model, not `--log`, and said to continue with `--resume`, which could not help.
  `--out` is left as an empty folder. A FIFO or a device, such as `/dev/stdout`, is still first
  opened by the first call, and a dry run does not open `--log`.
- On Windows, `skillchecker security` and `skillchecker eval trigger` now exit 2 with
  `--out: cannot resolve (<reason>): <path>` before anything is read when `--out` fits but a
  stored call's temporary file below it, `calls\<64 hex digits>.json.tmp`, would be over 32,767
  characters (#253). The run sent its calls and then ended with a traceback (`ValueError:
  unlink: path too long for Windows`) when it stored the first, with Python 3.10 and 3.13.
  Not changed: a file below `PATH` or an arm root with a path that long, which a test on
  Windows could not create, through 8.3 names either (#259).

## [0.9.2] - 2026-12-11

### Upgrading from 0.9.1

No fix changes a finding's fingerprint. Two can fail a run that 0.9.1 passed: a config or
host profile that 0.9.1 loaded is now a config error (exit 2) when it has

- a `field-true` rule's `unless.file` that starts with `/` or holds a `\` or a `:`, also where
  the value worked: write `agents/openai.yaml`, not `agents\openai.yaml`, and rename a
  companion file whose name holds a `:` or a `\` (#226);
- a rule `source` with a control character (U+0000 to U+001F) other than tab, LF or CR before
  the URL or path it cites, in it, or just after it (#227).

### Fixed

- `skillchecker baseline write`, when a later write or the lint after the writes fails, tries
  to put back every baseline it wrote, as `baseline migrate` does (#222). It stopped at the
  first one it could not write back, so the others were left written, and the error named only
  that one. A baseline that changed since `baseline write` wrote it is now kept, not overwritten
  or deleted, and is named in the error with those that cannot be put back. An interrupt, such
  as Ctrl+C, after a write and before lint after it passes now puts the baselines back too, in
  `baseline write`, and in both commands each one that cannot be put back is named on stderr.
- A `baseline` or `host-dirs` path too long for the OS is now a config error (exit 2), not a
  traceback, and a sibling file name in a rule (`file`, `unless-sibling`, or the `names` of
  `chain-max-bytes` or a budget) too long for the OS is reported as `repo.not-checked` (#225).
  On Linux and macOS with Python 3.13 or older, `Path.is_dir` raised `OSError` (`File name too
  long`) for the baseline's folder in `baseline write` and for a `host-dirs` entry in `lint`,
  `baseline migrate` and `baseline write`. On Windows, Python raises a `ValueError` (such as
  `lstat: path too long for Windows`) for a path over 32,767 characters: a single name that long
  in a `baseline` (with the config in the checkout) or a sibling name crashed those three
  commands, and with Python 3.10, or 3.11 before 3.11.5, so did any `baseline` path that long,
  and a `field-true` rule's `unless.file` that long, which now counts as a missing file.
- A `field-true` rule's `unless.file` that starts with `/` or holds a `\` or a `:` is now a
  config error that names the key (exit 2), as a local rule `source` is (#226). Such a value is
  rooted (`/x.yaml`, `//server/share/x.yaml`), names a drive (`D:x.yaml`) or a stream, or
  separates names with `\`, which only Windows does; on Windows a network path could be looked
  up.
- A rule source with a control character (U+0000 to U+001F) other than tab, LF or CR before
  the URL or path it cites, in it, or just after it, is now a config error (exit 2):
  `rule <id>: source does not start with an http(s) URL or a relative path` (#227). Python
  3.10.12 and later 3.10 releases, 3.11.4 and later 3.11 releases, and 3.12 and later drop such
  a character at the start of a URL, and every Python takes U+000B, U+000C and U+001C to U+001F
  for spaces, so a source such as `"\x1fdoc"` was checked as `doc` and loaded when `doc` was a
  file; with the Pythons that drop it so did `"\0doc"`, and `"\x01https://..."` loaded as that
  URL.
- A lint root argument too long for the OS now exits 2 with `not a directory`, not a
  traceback, in `lint`, `baseline migrate` and `baseline write` (#242). On Linux and macOS with
  Python 3.13 or older, `Path.is_dir` raised `OSError` (`File name too long`); on Windows, a
  root over 32,767 characters raised a `ValueError` (such as `stat: path too long for Windows`)
  where the roots are compared; and comparing a root thousands of names deep built every folder
  above it first, which could run out of memory. A Claude Code plugin manifest that lists a
  `skills` or `agents` path over 32,767 characters no longer crashes those three commands on
  Windows with Python 3.10, or 3.11 before 3.11.5: such a path, which Python cannot resolve, is
  dropped as one that leaves the plugin.

## [0.9.1] - 2026-12-11

### Upgrading from 0.9.0

These fixes change a finding's fingerprint, new and 0.8.0, or can fail a run that 0.9.0
passed. A baseline entry for a finding whose fingerprint changes no longer hides it and becomes
`repo.baseline-unused`; `baseline migrate` lists a 0.8.0 one as matching no finding, and
`baseline write` without `--force` no longer replaces the baseline (exit 2).

- Every location finding (an `in-root` rule, such as `host.<host>.not-in-root`, of any host)
  gets a new fingerprint, once: it hashes a fixed text, not the roots or the skipped folder its
  message lists, so a later change to a host's roots moves none (#232). A 0.9.0 entry for one
  becomes `repo.baseline-unused`, and `baseline migrate` does not rewrite it: replace its value
  with the one the JSON or SARIF report prints, after review. `baseline migrate` leaves a 0.9.0
  entry alone and does not list it, so with no 0.8.0 entry left it prints nothing and exits 0;
  lint reports the entry as `repo.baseline-unused` next to the finding. A 0.8.0 entry keeps
  hiding its location finding, also for `host.codex.not-in-root` and `host.hermes.not-in-root`,
  whose roots changed (#202), and `baseline migrate` rewrites it.
- A `SKILL.md` directly in a Codex or Hermes project skill root, such as
  `.agents/skills/SKILL.md`, no longer gets `host.codex.not-in-root` or `host.hermes.not-in-root`
  (#202): that host's other checks now read it, and their findings, such as
  `host.codex.description-required` (error), can fail a run that passed. If its frontmatter does
  not parse, `repo.frontmatter-unchecked` now also names Codex, a new fingerprint, or
  `host.hermes.frontmatter-yaml` or `host.hermes.unclosed-frontmatter` reports the error in its
  place.
- With an `in-root` root glob that has no folder before its first wildcard, such as
  `**/SKILL.md`, and `skip-dirs` or `support-dirs`, linting a folder inside a Git checkout now
  reports a skill in a skipped folder above it, and a finding for a skipped folder inside it
  names that folder from the outermost match, such as `pkg/.hidden` (#212).
- A schema subschema named `propertyNames`, in a repository rule or a host profile, reports a
  value it rejects by field and keyword, such as `propertyNames (enum)`, not as the masked
  value, a new fingerprint (#140).
- A 0.8.0 entry for a link's finding, in a paragraph with a reference link or a link reference
  definition, now hides only the link it was written for: a finding that 0.9.0 hid with it is
  reported, and an entry whose link is gone matches nothing. The new fingerprints do not change
  (#215).
- `host.codex.agents-md-empty` no longer reports a blank `AGENTS.md` that Codex loads after a
  budget cut inside a character; one within 32 KiB alone gets
  `host.codex.agents-md-combined-max-bytes` (warning) instead, which no entry hides yet. A
  repository `chain-max-bytes` rule also reports such a file now, at its severity. For a blank
  `AGENTS.md` with a character past ASCII, these rules read the files above it, and one that is
  not checked, such as an `AGENTS.override.md` over 1 MiB, gets `repo.not-checked` (error)
  (#209).
- New config errors (exit 2): a null name under `properties` or `dependentSchemas` in a schema
  (#140); a NUL, or a character the file system encoding cannot encode, in a path or a file name
  in the config or a host profile (#199); a NUL or a `:` in a check option that takes a file
  name (#207); a checkout config's `baseline:` that is rooted, has a drive or a `:`, has a `..`
  above the lint root even to come back into it, or passes a link that leaves the root, or on
  Windows a name with a trailing dot or space (#206).
- `skillchecker baseline migrate` exits 2 and puts back the baselines it wrote when lint with
  them fails or reports other findings, or a later write fails (#214).

### Fixed

- A subschema that a repository schema rule names `propertyNames`, under `properties`,
  `patternProperties` or `dependentSchemas`, is no longer taken for the `propertyNames`
  keyword, so its errors are no longer reported as a key, and a mapping or list value no longer
  crashes the lint (#140). A value such a field rejects is reported as any field's is, such as
  `propertyNames (enum)`, not as the masked value; a 0.9.0 baseline entry for such a finding
  no longer matches it. No built-in host schema has such a name. A null name under
  `properties` or `dependentSchemas`, which jsonschema leaves out of an error's path, is now a
  config error (exit 2).
- A path in the config or a host profile that holds a NUL, or a character the file system
  encoding cannot encode (such as a lone surrogate, `"\ud800"`, on Linux), is now a config error
  that names its key (exit 2), checked when the file is read (#199). A `baseline`, a rule's
  `unless.file` or a profile kind's `schema` with either, or a rule's local `source` or file-name
  option with such a character, crashed the lint with a traceback; a `host-dirs` entry gave a
  config error that named neither the config file nor the entry.
- `host.codex.not-in-root` and `host.hermes.not-in-root` no longer report a `SKILL.md` directly
  in a project skill root, such as `.agents/skills/SKILL.md`: both scans walk the root itself,
  and Codex 0.166.0 and Hermes at the pinned commit list such a skill (#202).
- An empty frontmatter (`---` then `---`) in a file read with the `text` YAML parser, such as a
  VS Code instructions file, no longer crashes the lint with a traceback; as in VS Code, it has
  no fields (#204).
- A YAML error in the config, a host profile or a rule pack that names a line and column now
  names those of the file, where only CR, LF and CRLF end a line, as a frontmatter or baseline
  error does; after a U+2028, U+2029 or NEL it named a later line (#205).
- A checkout config's `baseline:` is now resolved name by name from the lint root, as a link
  target is, before the file is read or written (#206). The check compared path strings, which
  Windows reads differently: it drops a trailing space, so `missing/.. /.. /outside.yaml` names
  a file above the root though its text is inside it; later checks kept such a file from being
  read or written.
  A rooted value or one with a drive (`C:b.yaml`, which Windows reads from the current folder
  of drive `C:`), a name with a `:`, and a `..` above the root even to come back into it
  (`../repo/b.yaml`) are now a config error (exit 2) on every OS, and on Windows so is a name
  with a trailing dot or space. A config named with `--config` is read as named, as before.
- A check option that takes a file name (`unless-sibling`, `sibling-absent`'s `file`,
  `chain-max-bytes`' `names` and `markers`, and `in-root`'s `skip-dirs` and `support-dirs`)
  rejects a NUL and a `:` as a config error (exit 2)
  (#207). A NUL passed config validation and could then crash a lookup with a `ValueError`;
  on Windows a name such as `D:marker` named a file in the current folder of drive `D:`, not
  one next to the checked file. The built-in host profiles use no such name.
- A tree deeper than Python's recursion limit, such as about 1,000 nested folders, no longer
  crashes the lint with a `RecursionError`: the file walk no longer recurses per folder (#208).
- `host.codex.agents-md-empty` no longer reports a blank `AGENTS.md` that Codex loads because
  the budget left after the files above it cuts the file inside a character: Codex decodes the
  part it keeps as U+FFFD, which is not whitespace. Codex truncates such a file, so
  `host.codex.agents-md-combined-max-bytes` reports it now; one over the budget alone keeps
  only its `host.codex.agents-md-max-bytes` finding. `text-present` takes an optional
  `budget`, the keys of `chain-max-bytes`, for this (#209).
- An `in-root` root glob with no folder before its first wildcard, such as `**/SKILL.md` in
  `host-roots`, that matches a path from several directories is judged from the outermost
  inside a Git checkout, so its `skip-dirs` and `support-dirs` also find a skipped folder above
  the lint root. With `codex: ["**/SKILL.md"]`, linting `.agents/skills/.drafts` now reports
  its `a/SKILL.md`, as linting the checkout does (#212). Without `skip-dirs` or `support-dirs`,
  this does not change which files match.
- `skillchecker baseline migrate` runs lint again after it writes, as `baseline write` does,
  and puts back every baseline it wrote (exit 2) when lint then reports other findings. A
  baseline that lint reads as a file without a finding, such as one named `AGENTS.md` just
  under Codex's 32 KiB limit, was rewritten, and the next lint reported a finding the migrate
  run never saw (#214). A baseline written before a later one failed is now put back too; one
  that changed since migrate wrote it, or that cannot be written back, is kept and named.
- A 0.8.0 baseline entry for a link's finding hides that link again when a reference link or a
  link reference definition is in its paragraph, not another link's finding (#215). 0.9.0
  numbered and hashed such links with the reference links, which 0.8.0 did not read, so
  `baseline migrate` could rewrite the entry to the reference link's value. If 0.9.0 migrated
  such an entry, replace every entry it wrote for it with the 0.8.0 entry from version control,
  and migrate it again with this release.
- A location finding (an `in-root` rule, such as `host.<host>.not-in-root`,
  `host.<host>.agent-not-in-root`, `host.vscode.instructions-not-in-root`, or one in a profile
  in `host-dirs` or in the config's `rules`) no longer hashes the roots or the skipped folder its
  message lists: its fingerprint hashes a fixed text, so a later change to a host's roots moves
  no fingerprint (#232). The message still lists the roots. The #202 fix above changed the Codex
  and Hermes roots and with them both values of such findings, so a 0.8.0 entry for one stopped
  matching, though 0.9.0 promises that 0.8.0 values keep matching in the 0.9 releases. The
  0.8.0 value now hashes the roots each shipped rule had in 0.8.0, so a 0.8.0 entry for a
  shipped host's location finding hides it again, and `skillchecker baseline migrate` rewrites
  it when its new value hides the same findings. A 0.9.0 entry for a location finding of any
  host no longer matches, once: lint reports the finding again and the entry as
  `repo.baseline-unused`. `baseline migrate` rewrites only 0.8.0 entries, so after review
  replace each such entry's fingerprint with the one the JSON or SARIF report now prints, which
  keeps its reason; with several lint roots, check that the value names no other finding there,
  as for any entry. `skillchecker baseline write PATH --force --reason TEXT`, with the roots,
  config and hosts CI uses, also works, but it rewrites the whole baseline: it accepts every
  current finding and gives every entry that one reason. The new value stays the same when a
  later release changes a host's roots.

## [0.9.0] - 2026-12-10

### Upgrading from 0.8.0

Every fingerprint changes once, to a shape that holds no file text the report does not show
(#132). A 0.8.0 fingerprint hashed the finding's line and its detail before masking, so a
short value on that line, such as a 6-digit PIN, could be found from a report or a baseline
by trying values.

- Every 0.8.0 baseline entry still hides the findings it hid in 0.8.0, in this release only:
  0.9.0 also matches each finding by its 0.8.0 fingerprint. The exceptions are the two findings
  below whose 0.8.0 fingerprint changes, a `repo.frontmatter-unchecked` (#198) and a
  `repo.link-outside-root` (#203). Each 0.8.0 entry gives a `repo.baseline-old-fingerprint`
  warning, which a default run does not fail on; `--fail-on warning` does. The findings about
  such an entry name it by its position, such as `entry 3`, not by its value.
- Run `skillchecker baseline migrate <roots>` once, with the config and hosts that CI uses,
  and commit the baseline. It rewrites only the entries whose new values hide exactly the same
  findings in its run, and lists the rest with what to do (delete, review, or write the printed
  values by hand). It exits `1` while any 0.8.0 entry remains, `0` when none does, and `2` on
  an error, leaving the file as it was; a second run changes nothing.
- The next minor release no longer matches 0.8.0 values, so migrate with this one. Older
  releases reject a baseline with new values (exit 2), so migrate a baseline that several
  projects share once all of them run this release.
- A fingerprint is now 16 hex digits and `-N`, such as `7a5bbaa4d6afe22f-1`. It hashes the
  rule id, the path, the host and the detail as the message shows it (a line or byte limit
  hashes no detail, since its count moves); `N` numbers the findings of a lint root that share
  those digits, by line. JSON shows the new value, and SARIF carries it as
  `partialFingerprints["skillchecker/v2"]`; no output shows a 0.8.0 value. On GitHub, code
  scanning tracks alerts by `primaryLocationLineHash`, so the new key reopens none.
- An entry binds to what the report shows: it still hides its finding when only hidden text
  changes, such as an unknown key renamed to another of the same length. Two identical copies
  of a line now get two fingerprints, `-1` and `-2`, so each needs its own entry; migrate
  copies the entry where it can, and lists it where it cannot.
- Git history keeps old baselines and old reports. Rotate any secret that a baselined or
  reported line ever held.

Findings whose message or count changes:

- `host.codex.not-in-root` and `host.hermes.not-in-root`: every message gains `, or in a hidden
  folder there` (Codex) or `, or in a folder it skips there` (Hermes) before the roots it
  lists; a 0.8.0 entry still hides them. A skill in a hidden folder below a Codex root, or in a
  folder Hermes skips, now gets the host's location finding, and that host's other findings
  for it go away. If the skill's frontmatter does not parse, `repo.frontmatter-unchecked` no
  longer names that host: its text and 0.8.0 fingerprint change, so a 0.8.0 entry no longer
  hides it, or it goes away when no other check needs the frontmatter. Where that host's own
  finding, such as `host.hermes.unclosed-frontmatter`, was the only report of the parse error,
  the skill now gets a `repo.frontmatter-unchecked` error when another selected host or a
  repository rule needs the frontmatter, which can fail a run that passed. An entry that then
  matches no finding in any root becomes `repo.baseline-unused` (#198).
- `host.codex.agents-md-combined-max-bytes` (warning) is new: an `AGENTS.md` that Codex cuts for
  the files it reads before it. No 0.8.0 entry hides it; `--fail-on warning` fails on it. An
  `AGENTS.override.md` over 1 MiB that the budget reads gets `repo.not-checked` (error), which
  fails a default run (#200).
- `links-exist` reports broken reference links. As CommonMark does, it no longer reads an
  inline link in a link reference definition's title, and a line of only non-breaking spaces
  no longer ends a paragraph, so a link after it can now be in a code span: such inline
  findings go away. A finding for a hidden target counts reference links in its `link N on its
  line`. A `repo.link-outside-root` after a reference link on its line gets a new 0.8.0
  fingerprint, which hashes that number: a 0.8.0 entry for it no longer hides it, and can hide
  the reference link's finding instead, which `baseline migrate` then keeps. Check such lines
  before migrating (#203).
- `repo.not-checked` is no longer reported for a link to a directory outside the root, in a
  lint root below a folder that the top-level `exclude` leaves out whole (#184).
- A YAML escape past U+10FFFF, or a `%YAML` version past Python's integer digit limit, no longer
  stops lint with a traceback: in frontmatter it is a finding at its line where a selected
  check reads the frontmatter, and in a config or a baseline a config error (exit 2). On
  Python 3.10, a Codex `agents/openai.yaml` with an escape such as `"\UFFFFFFFF"` reads as one
  without a policy, so its skill can get `host.codex.dmi-ignored` (#191).
- `repo.baseline-reason`, `repo.baseline-unused` and `repo.baseline-size` name a 0.8.0 entry by
  its position, such as `entry 3` (#132). For an entry with a new value, they add its position,
  such as `(entry 2)`, where another entry on its line has the same value (#185).
- A config that 0.8.0 loaded is a config error (exit 2) where a repository rule has the id
  `repo.baseline-old-fingerprint`, or a baseline `fingerprint` ends with a newline.
- `lint` ends `text`, `github` and `azure` output with one summary line, so a script that reads
  `text` output line by line gets one more line (#182). No finding changes.

### Added

- `skillchecker baseline write PATH... --reason TEXT [--hosts H] [--config FILE] [--force]`
  writes the baseline the config names, with one entry per fingerprint of the current findings
  of every root that reads it: its fingerprint, the reason, the size of a size-limit finding,
  and its rule id and path as notes. It does not
  replace a baseline that holds other text unless `--force` is given, leaves one that holds the
  same text as it is, writes nothing over 1 MiB, and puts every file back when `lint` with the
  same arguments still reports a finding afterwards (#195).
- `skillchecker baseline migrate PATH... [--hosts H] [--config FILE]` rewrites baseline entries
  with a 0.8.0 fingerprint to the new ones. It changes only the value's text, gives an entry
  that hid two copies of a line one entry per copy, lists aliases, anchors, tags, merge keys,
  flow style, unused entries and entries whose new value would hide more, and writes nothing
  unless the new baseline hides the same findings (#132).
- `lint` ends `text`, `github` and `azure` output with one summary line: the files of each kind
  it checked, the hosts and rule packs selected, the findings, and the findings a baseline
  accepted (README, "Command line"). A CI log now shows what a run checked, also when it
  passes; `0 files checked` points at a wrong path, `exclude` or host. It is a plain log line,
  not an annotation or a logging command. `json` output has the same counts in a `summary`
  object, and `sarif` in the run's `properties`. Findings, fingerprints, exit codes and SARIF
  results do not change; a script that reads `text` output line by line gets one more line
  (#182).
- `host.codex.agents-md-combined-max-bytes` (warning) reports an `AGENTS.md` that Codex
  truncates or skips because the `AGENTS.md` or `AGENTS.override.md` files it reads before it,
  one per folder from the project root (the nearest folder with `.git`), or from the lint root
  when that is below it, down, leave less than
  its size of the 32 KiB budget. A file over the budget alone keeps its
  `host.codex.agents-md-max-bytes` finding and fingerprint, and gets no second one. The new
  `chain-max-bytes` check type does the counting (#200).
- `in-root` checks take `skip-dirs`, folder names a host's scan skips below its root, and
  `support-dirs`, folders it skips directly inside a folder that holds a `SKILL.md`. With them,
  `host.codex.not-in-root` reports a skill in a hidden folder below `.agents/skills` or
  `.codex/skills`, and `host.hermes.not-in-root` a skill in a folder Hermes skips: one of its
  excluded folders, such as `node_modules` or `.archive`, or a `references/`, `templates/`,
  `scripts/` or `assets/` folder of another skill. As for any skill a host does not load, that
  host then reports only its location for it. The two rules' messages name these folders; the
  new text changes no fingerprint, new or 0.8.0, of a finding for a skill outside the roots. As
  before, the walk below a lint root does not enter `.git` folders, so a skill in one is not
  reported (#198).
- `links-exist` also checks reference links (`[text][label]`, `[label][]`, `[label]`, and the
  same for images) against their link reference definitions (`[label]: target`), as
  CommonMark 0.31.2 reads them: the first definition of a label wins, labels match without
  case and with runs of spaces as one, and a definition is not paragraph text; as for inline
  links, indented code is still read as text (README, "Limitations"). A finding for
  one is at the line of the `]` that closes its text. A reference link counts in the number
  that a finding for a hidden target shows (`link 2 on its line`), so an inline link after one
  on the same line gets a new number there, and a new fingerprint; an outside-root finding after
  one on the same line no longer matches a 0.8.0 baseline entry, which hashes that number. A
  broken reference link above a finding with the same detail also takes the fingerprint's `-N`
  number of that finding, which moves down by one (README, "Baseline") (#203).

### Changed

- The baseline's own findings (`repo.baseline-reason`, `repo.baseline-unused`,
  `repo.baseline-size`) name and hash the entry's value, or the position of an entry with a
  0.8.0 value, not the baseline line, and are
  numbered once per baseline. A long baseline line that holds many entries is no longer hashed
  once per entry (#132, #186).
- A baseline `fingerprint` that ends with a newline, such as `"0123456789abcdef\n"`, is a
  config error (exit 2); 0.8.0 accepted it and it matched nothing (#132).
- An error in the baseline file no longer quotes it: a YAML error shows its line and column,
  and a schema error the place and the rule it breaks, not the value (#132).

### Fixed

- `tests/test_rules.py` defined one linear-time `links-exist` test twice, so pytest saw only the
  second; each now has its own name and cases (#178).
- A lint root below a folder that the top-level `exclude` leaves out whole, such as `vendor/sub`
  for `vendor/**`, is no longer walked, as `vendor` itself is not: a link in it to a directory
  outside the root no longer gives `repo.not-checked` (#184).
- A YAML escape past U+10FFFF, such as `"\U00110000"`, is a YAML error at its line, not a
  traceback: in frontmatter it gives a finding at that line, and in a config or a baseline it
  is a config error (exit 2) (#191). On Python 3.10, where `chr()` raises an `OverflowError`
  for an escape such as `"\UFFFFFFFF"`, the same holds, and a Codex `agents/openai.yaml` or a
  skill that `eval trigger --host hermes` reads with such an escape no longer crashes either.
  A `%YAML` version number past Python's integer digit limit is a YAML error the same way.
- Baseline entries with one value on one line, such as a YAML anchor and its alias in a flow
  sequence, gave `repo.baseline-reason`, `repo.baseline-unused` or `repo.baseline-size`
  reports that read the same; each now shows the entry's position, such as `(entry 2)`, which
  is not hashed (#185).
- `skillchecker baseline migrate` rewrites an entry with a comment after its `-`, copies the
  comment lines indented under an entry, and blank lines between them, along with it when it
  becomes one entry per copy, and lists an entry to copy whose last field is an alias on a line
  of its own (#192). It lists every 0.8.0 entry of a file with a NEL, U+2028 or U+2029 line
  break, as it does for a lone CR, and writes nothing when a copy would change a field other
  than a fingerprint.

## [0.8.0] - 2026-12-10

### Upgrading from 0.7.0

Fingerprint changes. Only the findings below can get a new fingerprint. A baseline entry for
the old fingerprint no longer hides such a finding: review the finding again and add an entry
for its new fingerprint. An old entry that then matches no finding is reported as
`repo.baseline-unused`; remove it.

- `repo.frontmatter-unchecked` names only the selected hosts that load the file. Where it also
  named a host that does not load the file, its text and fingerprint change, and where none of
  the hosts it named loads the file, the finding is gone (#117).
- `repo.baseline-reason` hashes the baseline's path from the directory of the config that
  names the baseline, not from the lint root (#146). Its fingerprint changes where those two
  paths differ, as with a `--config` in a subdirectory of the root. An entry written as a YAML
  alias (`- *e`) is now reported at the alias's line, not at its anchor's, so its fingerprint
  changes unless the two lines read the same (#138). A baseline cannot hide this finding, so the
  change shows only where fingerprints track findings, such as code scanning alerts from SARIF.
- A schema finding whose path goes through, or ends at, a key that is not a string and shares
  its text with another key of the same mapping, such as `1` next to `'1'`. The finding under
  `1` changes, and the one under `'1'` keeps its 0.7.0 fingerprint. On one line, as in a flow
  mapping, both findings had that fingerprint in 0.7.0, so an old entry for it now hides only
  the `'1'` finding. A `required` finding, and a finding whose path goes through a mapping with
  a null key, do not change (#144).

No other finding changes its fingerprint. Where 0.7.0 stopped with a traceback, 0.8.0 reports
findings with new fingerprints: for a frontmatter key or value that Python cannot encode or
print (#148), `repo.schema-unchecked`, an error (#123), and the result of a `multipleOf` check
on a number that jsonschema's float arithmetic could not check (#166).

Behaviour changes that can change a run's result:

- A host checks only the files it loads. A file that fails a host's `in-root` rule (its
  location warning, such as `host.hermes.not-in-root`) gets that warning and no other finding
  from that host, so findings such as `host.hermes.description-over-60` on a Copilot-only skill
  go away, and baseline entries for them are reported as `repo.baseline-unused`. A file whose
  parse error only such a host reported, such as with `host.claude-code.agent-frontmatter-closed`,
  now gets a `repo.frontmatter-unchecked` error when a selected host that loads the file, or a
  repository rule, needs its frontmatter. This can fail a run that passed (#117).
- `repo.baseline-unused` (info) reports each baseline entry with a reason that matches no
  finding (#122), and `repo.baseline-size` (info) each entry with a reason, without a `size`,
  whose finding is a line or byte limit (#124). Neither fails a default run; `--fail-on info`
  fails on both.
- `lint` prints each of two findings on one line that show the same message; 0.7.0 printed one
  of them. A run can show more findings, and fails where a finding it dropped was at or above
  `--fail-on` (#133).
- A top-level `exclude` key leaves paths out of every kind, the default kinds included. The
  walk does not enter a folder that one of its globs ending in `/**` leaves out whole (#118,
  #151).
- A config that 0.7.0 loaded can be a config error (exit 2): a repository rule whose id is the
  id of a built-in finding, such as `repo.not-checked` (#147, #149), a schema `multipleOf` of
  `.inf` or `.nan` (#166), and a `patternProperties` name that is not a string (#123).
- `eval trigger` and `security --judge` resume only a run directory that the same skillchecker
  version started, so finish a 0.7.0 run with 0.7.0 or start a new one. The `security --judge`
  report and manifest are format 2 (#113).

### Added

- A CI recipe for `eval trigger --host copilot`, `docs/examples/eval-trigger-copilot.yml`: the
  rules of the `--host hermes` recipe without Hermes. It fetches the Copilot CLI that the
  installed skillchecker pins, checked against the pinned integrity before it is unpacked, and
  uploads `trigger.json` alone, since a router's reply is kept as received in the run directory
  and can quote the CLI's texts. A test enforces each rule, the upload of `trigger.json` alone
  among them, and CI runs the recipe's commands against a local router and checks that job's
  log for the CLI's texts (#119, #179).
- `eval trigger --host copilot` compares the skill list that GitHub Copilot CLI 1.0.123 gives
  its model, for a session at the root of each arm's repository: the skills of `.github/skills`,
  `.agents/skills` and `.claude/skills`, then the CLI's built-in skills. `--copilot` names the
  pinned CLI executable. A run reads from it the texts the CLI writes into the list and its
  skill instructions (skillchecker ships none of them), or takes them from the private cache of
  an earlier read; they reach only the requests sent
  to the routers and the private cache, and every output, run file and error shows a
  placeholder or a digest instead, except a router's reply, which the run directory keeps as
  received. A skill the baseline lists that fails to load in the
  candidate is a regression before any call; a name listed in one arm and absent from the
  other, unless it fails to load there, exits `2`, and so do input the list cannot be rendered
  from exactly and an empty list; a name listed in one arm and hidden in the other is scored.
  The report names the CLI package, version and SHA-256, and each hidden, shadowed and
  not-loaded copy (#119).
- `eval trigger` reports a per-pair confusion table for each router and arm, in `trigger.json`
  (`confusion` in each router's result) and in the text report: for each expected skill, the
  answered calls, the hits, the calls that returned no skill but always-on ones, and, for each
  other name returned, the calls that returned it without the expected skill (substitute) and
  with it (co-load); for no-skill requests, the calls that returned each name. Always-on skills
  have no row; names the index does not list count in one bucket, `null` in JSON. The text
  report shows only the rows with a count other than calls and hits. The report
  stays format 1: no existing field changes, and the verdict does not use the table (#119).
- A top-level `exclude` config key leaves paths out of every kind, the default kinds included,
  so a repository no longer copies the whole `kinds` map to leave out files such as those
  under `.venv/`. Its globs are written and matched as a kind's `exclude`; a glob that is
  absolute, names a drive or has a `..` name is a config error, as in `host-roots`. The walk
  does not enter a folder that a glob ending in `/**` leaves out whole, nor a lint root that is
  one, so a link there to a directory outside the root is not reported as `repo.not-checked`
  (#118, #151).
- A baseline entry takes an optional `size`: for a line or byte limit finding (such as
  `spec.skill-md-max-lines`), the entry hides it only while the file has at most that many
  lines or bytes, so a baselined long `SKILL.md` that keeps growing is reported again. An entry
  for such a finding without a `size` still hides it, and is reported as `repo.baseline-size`
  (info) with the size to add. Existing fingerprints and entries stay valid (#124).
- A baseline entry with a reason that matches no finding in the run is reported as
  `repo.baseline-unused` (info) at its line in the baseline file, so stale entries show up. It
  does not fail a default run; `--fail-on info` makes it fail. With `--config` and several
  roots, an entry is unused only if no root has its finding. Existing fingerprints do not
  change (#122).

### Changed

- The findings about a baseline (`repo.baseline-reason`, and the new `repo.baseline-unused`
  and `repo.baseline-size`) hash the baseline's path from the directory of the config that
  names it, not from the lint root. With `--config` and several roots, a path from the last
  root made reordering roots at different depths change them; now they do not depend on the
  roots. The fingerprint of `repo.baseline-reason` changes where the baseline's path from the
  config's directory differs from its path from the lint root; for a root's own config it does
  not change (#146).
- On the `openai-chat` wire, a reply whose `choices` is an empty list, that names its model and
  whose `object`, if any, is `chat.completion`, is `no answer: refusal`, kept with the reply's
  model and usage, and the run goes on; it was a protocol error that stopped `eval trigger` and
  `security --judge`. A hosted provider was seen to answer some calls that way, with no field
  that says why. An empty list in any other reply, two or more choices, or a `choices` that is
  not a list stays a protocol error (#121).
- A stored call of a refusal by HTTP status (the `cyber_policy` 422) holds `"by": "status"`, so
  it is told apart from a refusal stated in a reply, and the `security --judge` report and
  manifest are format 2. The judge scorer (`bench/judge/score.py`) lets a stored refusal name no
  model only when it is by status; a run of report format 1, which did not mark it, keeps the
  old rule that any refusal may name none, and a report of another format is refused (#113).

- A file that fails a host's `in-root` rule (its location warning, such as
  `host.hermes.not-in-root`) gets that finding and no other from that host. A Copilot-only
  skill under `.github/skills`, linted for `spec, copilot, hermes`, used to get Hermes rules
  such as `host.hermes.description-over-60` as well. A folder declared under `host-roots`
  passes the rule, so the host's rules check it. Those findings leave reports, and baselines no
  longer need them. Other findings keep their fingerprints, except
  `repo.frontmatter-unchecked`, which now counts only the hosts whose `in-root` rules accept
  the file: where it named another host with others, its text and fingerprint change. And as
  a host that does not load the file no longer reports its parse error, a file whose only such
  report came from that host now gets a `repo.frontmatter-unchecked` error, which can fail a
  run that passed (#117).
- The message of `host.copilot.agent-unknown-key` reads `key not in the Copilot CLI agent
  fields; the CLI warns and does not use it`, in place of `...; ignored with a warning`, before
  the key it names. The `source` of that rule and of `host.copilot.not-in-root` is reworded.
  Neither text is hashed, so the new texts change no fingerprint (#150).

- `security --judge` stays a preview: the one test run of its acceptance configuration
  (`gpt-6.2-astra` through the GitHub Copilot API) on MaliciousSkillBench's held-out
  source-disjoint test split does not meet the bar. Recall is 692/839 = 82.5%, above 66.7%; the
  charged false-positive rate is 108/545 = 19.8%, above 15.4%. `docs/security-judge.md` records
  the result, per source, and what it means for users: the judge stays advisory, and no rubric
  iteration is planned. It also fills the cross-model references on validation for Claude Opus
  5.5 and Gemini 4, with their caveats (#125).
- CI runs the judge measurement tests that read Parquet, which skip without `pyarrow`, in a
  `bench-judge` job that installs `pyarrow` pinned by hash; there no test skips for want of it,
  so the job cannot pass without it (#114).

### Fixed

- A schema `multipleOf` stopped lint with a traceback where jsonschema's float arithmetic
  raises: under a float `multipleOf` such as `1.5` or `1.0`, a frontmatter integer past the
  float range, such as a long `0x...`, or `.inf` or `.nan`; under an integer `multipleOf` past
  the float range, any float. Such a number is now checked exactly (`0x` and 300 `f`s, a
  multiple of 3, is a multiple of `1.5`), and `.inf` and `.nan` are reported as a multiple of
  no number, as jsonschema already did under an integer `multipleOf`. Values jsonschema checked
  keep its result, so no finding or fingerprint changes. A `multipleOf` of `.inf` or
  `.nan` in a schema is a config error (exit 2): with `.nan` lint raised on every number, with
  `.inf` on the values above (#166).
- A frontmatter key or value that PyYAML builds but Python cannot encode or print stopped lint
  with a traceback: a lone surrogate escape such as `"\uD800"` cannot be encoded as UTF-8 for
  a fingerprint, and an integer with more decimal digits than Python prints (4,300 by
  default), such as a long `0x...`, cannot be printed. Such a key is now reported, masked, like any other (for example as an unknown
  key), and such an integer prints as written. Fingerprints that could be computed before do
  not change. `eval trigger --host hermes` refuses such an integer as a skill's name or
  description, since Hermes's own `str()` raises on it; the port raised a `ValueError` there
  (#148).
- A baseline entry written as a YAML alias (`- *e`) is reported at the alias's line, not at
  its anchor's. As for any finding, the fingerprint hashes the text of that line, so the
  `repo.baseline-reason` fingerprint of such an entry changes (#138).
- With `--config` and several roots, one spelled relative and another absolute, a finding about
  the shared baseline was printed once for each spelling; it is printed once (#145).
- A repository rule whose id is the id of a finding skillchecker reports itself, such as
  `repo.not-checked` or `repo.baseline-unused`, is a config error (exit 2) that names the rule
  and lists the reserved ids. Such a rule used to load, and its findings and the built-in ones
  shared one SARIF rule descriptor, so one of them showed the other's description, source and
  level (#147, #149).
- Two findings under the keys `1` and `'1'` of one mapping no longer share a fingerprint, so a
  baseline entry for one does not hide the other; on one line, the run used to report only one
  of them. Fingerprint impact: only a schema finding whose path goes through, or ends at, a key
  that is not a string and shares its text with another key of the same mapping changes its
  fingerprint; a `required` finding, and a finding whose path goes through a mapping with a
  null key (which the validator leaves out of paths), do not. Findings under string keys, list
  items and non-string keys without such a sibling keep theirs (#144).
- A `links-exist` finding quoted a missing link's whole target, its query and fragment
  included, and a `repo.link-outside-root` finding the user part and the path of an address on
  another machine, such as `//user:password@host/hook/secret`. Either can hold a credential. A
  link finding now quotes the target up to its query or fragment only when that is a plain path;
  any other link, such as one that starts with `//` (also encoded, `%2F%2F`) or holds `@`, `&`
  or a `:` past a drive, shows as `link N on its line (target not shown)`. Fingerprints do not
  change (#133).
- A finding of a field that a host schema checks under `then` or `else`, such as `handoffs` of a
  VS Code agent whose `target` is `github-copilot`, showed the field masked, as
  `'***' (8 characters)`; it shows the field's name again (#133).
- `lint` printed one finding for two on one line that showed the same message, such as two
  masked keys that share a length and a prefix or, now, two links to one path with different
  queries. Each is printed now. A finding that two roots report from a shared config's
  baseline, and a finding equal in every field, such as one a host selected twice gives, are
  still printed once (#133).
- The README's Advanced Security steps publish the SARIF only after the report step finishes:
  a run that stopped early (for example on a config error) left an empty SARIF that the publish
  step then failed on, hiding the first error.

- The judge measurement's test-split gate (`bench/judge/msb.py`, not part of the package)
  refuses a tracked file whose executable bit differs from the commit, or a tracked link
  replaced by a file of its text, though the repository's `core.fileMode=false` or
  `core.symlinks=false` hid the change from `git status`. On Windows, whose file systems record
  no executable bit, Git's configured handling is unchanged (#120).
- The judge measurement's `measure.py` (`bench/judge`, not part of the package) requires
  `--data`, and before any call derives the split its manifest names from the pinned files, as
  `score.py` does: a manifest that does not hold exactly those skills is refused, so a test
  manifest edited to name validation is not judged (#112).
- A rule's findings on one long line hash the line once while lint checks that file, not once
  per finding. A flow sequence of 8,000 bad items on a 0.8 MB line took 6.8 s before this
  change. Only a line of 1,024 characters or more keeps its hash: a file with a finding on each
  of 30,000 short lines peaked at 21.1 MB of traced memory while each line kept one, and at
  15.4 MB now. Fingerprints do not change (#94, #155).
- A schema check whose `patternProperties` meets a frontmatter key that YAML reads as another
  type than a string, such as `1: x`, no longer crashes lint. The new `repo.schema-unchecked`
  error reports it once for the file, in place of that check's other findings. A
  `patternProperties` name that is not a string, such as an unquoted `1:` in a YAML schema, is a
  config error; lint crashed when it matched that name against a key (#123).
- A `schema` rule builds its validator once, when the rule is made from its config, host
  profile or rule pack. Each lint run built it again, once for each kind the rule checks. A
  `Rule` made in Python builds it too, with the `format` checks (#90, #157).

## [0.7.0] - 2026-12-08

### Added

- A `host-roots` config key maps a host to more roots for its `in-root` rules, written as an
  `in-root` check's `roots`. A repository that keeps skills in a folder no host loads, and
  copies it at setup time to where a host loads them for the user (such as `.copilot/skills`
  copied to `~/.copilot/skills` for Copilot CLI), declares the folder there; that host's
  location warnings then accept those skills. Other hosts, and files that match no root, are
  reported as before, with the same fingerprints. An unknown host, or a glob that is absolute,
  names a drive or has a `..` name, is a config error (#101).
- `skillchecker --version` prints the installed version and exits `0`, so a CI log or a bug
  report can name it without `pip show`.
- A kind in the config's `kinds` map can exclude paths: `{globs: [...], exclude: [...]}` in
  place of its list of globs. A file has the kind when its path matches one of `globs` and
  none of `exclude`. A list of globs keeps its meaning.
- `skillchecker security --judge` (preview): one model judges whether each `SKILL.md` under one
  directory is malicious or benign, with the trust rules, run directory and resume of `eval
  trigger`. Nothing below the directory, or on its path from the trusted root, may be a link. It judges `SKILL.md` only, up to 64 KiB, sends it between tags that hold a nonce
  drawn for each call, and reads only an exact `{"verdict": ...}` reply; anything else is
  `unknown`. An endpoint whose host is not loopback needs `--allow-remote`. It exits `0`
  whatever the verdicts are; `lint`, the Action and the Azure template never run it. The judge
  is not measured yet. Design: `docs/security-judge.md`.
- An `instructions` file kind, `**/*.instructions.md` outside `.claude/rules`, and `vscode`
  host rules for it from the VS Code custom instructions reference: a warning outside
  `.github/instructions` and its subfolders, a warning when `name`, `description` or `applyTo`
  is not a scalar, and info for a key other than those and `excludeAgent` (#43). A
  `*.instructions.md` under `.github/instructions` is no longer a `skill-file`.
- A profile kind can name its own `yaml` parser. The new `text` parser keeps every scalar's
  text, as VS Code's parser does; the `vscode` host reads instructions files with it.
- The `vscode` host loads a skill that a VS Code extension lists in `contributes.chatSkills` of
  a `package.json` in the lint root or a directory below it, so such a skill gets no location
  warning. As in VS Code, the path is joined to the extension's folder and must stay inside it,
  the manifest needs a string `engines.vscode`, and an entry whose `when` is `false` does not
  count. The `in-root` check takes this as an optional `extension-contributes: chatSkills`
  (#44).
- The `claude-code` host accepts the plugin skills that Claude Code loads from the plugin
  manifest: a `SKILL.md` at the plugin root when the plugin has no `skills/` folder and no
  `skills` key, and skills in the folders the `skills` key lists. They got a location warning.
  The `in-root` check takes `plugin-skills: true` for this, and reads the manifest once per
  run (#14).
- Claude Code rules for plugin subagents, from the plugin components docs: a new file kind,
  `plugin-agent`, for the files a plugin loads as subagents that no other kind claims (every
  `*.md` under its `agents/` folder, or the files its manifest's `agents` key lists instead), and
  warnings for the fields a plugin subagent ignores (`permissionMode`, `hooks`, `mcpServers`,
  `initialPrompt`), unknown fields (also in `experimental`), field values outside the
  reference, a `name` over 256 characters (ignored) or with `:`, and frontmatter that is not
  closed or does not parse (the subagent loads under its file name; the parser's message is
  left out, since it can quote a value). A kind's list takes `{claude-plugin: agents}` for
  these files, and `frontmatter-parses` takes `redact: true` (#33).
- `--endpoint` takes `header=NAME:VALUE`, any number of times, for a provider that requires a
  header beyond `Authorization`: the GitHub Copilot API takes a fine-grained personal access
  token only with `Copilot-Integration-Id` (observed, not documented). `NAME` is an HTTP token
  and cannot be one the transport or a wire sends, one that controls framing, encoding or the
  connection, or `Proxy-Authorization`; `VALUE` is visible ASCII with no space. The manifest
  records the name, not the value, so start a new run after changing a value. There is still no
  Copilot preset (#107).

### Changed

- `links-exist` checks only links inside the lint root. It resolves a target one name at a
  time from the root, reading a link in the root rather than following it. A target that
  leaves the root, by `..` or through such a link, or that is rooted (`/x`, `\x`, `c:x`,
  `\\server\share\x`), is not looked up; each such link gets an info finding,
  `repo.link-outside-root`, which shows the target's path without its query or fragment and
  does not change the exit code unless `--fail-on info`. A rooted target was skipped without a
  finding before, and one that left the root by `..` was looked up and could be reported as a
  broken link.
- `lint` parses each file's frontmatter once per YAML parser, not once per selected host that
  reads it, and builds the validator of each `schema` check once per run, not once per file.
  The findings do not change.
- The `vscode` host checks the two agent formats VS Code reads separately. In `.claude/agents`,
  the Claude agent format requires a non-blank `name` and `description` (a warning), types
  `model`, `permissionMode` and `memory` as strings, and accepts only its own fields; elsewhere, the VS Code format types `skills` as an array of strings and no longer
  accepts the Claude format's `disallowedTools`, `permissionMode`, `mcpServers` and `memory`
  (info). A host profile entry can now name the file `kind` it checks and the `paths` it checks
  it at, so one kind can have an entry per format.
- The `vscode` host also reports `deferred-tool-loading`, `strict-tools-list` and
  `include-custom-instructions` in an agent with `target: vscode`: the Local schema does not
  accept them. The reference names these as Copilot schema fields, and the VS Code source has
  the complete field list of each target.
- A rule's `source` must start with what it cites: an `http://` or `https://` URL with a host,
  or the relative path, written as a relative URL, of a regular file, from the directory of the
  config, host profile or rule pack that holds the rule. When the config or profile is in the
  lint root, a `--config` one included, the file must be inside the root and not reached
  through a link, which is decided before the file is looked up. A `#` anchor and any text may
  follow. A source such as `TODO` loaded before; it now stops the run with exit code 2 (#6).
- The `vscode` host checks inside an agent's `mcp-servers` and `hooks`
  (`host.vscode.agent-mcp-server`, `host.vscode.agent-hook`, warnings), as VS Code's validator
  does for the file's target. With `target: github-copilot`, each server is an object; a
  remote one (with `url`, or `type` `http` or `sse`) needs `type`, `url` and `tools`, a local
  one `command`, `args` and `tools`; `type` fits the server, `args` and `tools` hold scalars,
  `env` and `headers` map names to scalars, `url` is an HTTP or HTTPS URL with a host and
  `timeout` a positive integer. Each hook event is an array of action objects. With
  `target: github-copilot`, an action's `timeout` and `timeoutSec` are finite numbers above 0
  and an `http` action needs such a `url`, HTTPS with `allowedEnvVars`; otherwise a timeout is
  a finite number or a string, also inside a matcher group.
- A schema finding inside an agent's `mcp-servers` or `hooks` masks the field it names when
  the path holds a key the file chose (a server name, an `env` or `headers` key, a hook event),
  as for a key of `metadata`: `'mcp-***' (21 characters) (type)` for `mcp-servers.s.env.KEY`.
  Such a key can hold any text, a credential included. The line and the fingerprint do not
  change.
- `eval trigger`'s accounting no longer lists the model names the replies returned (`models`,
  and the text line `returned models ...`). The server chooses that string, so it could carry
  any text, a skill's included, into a report meant for upload. The accounting now counts, as
  `returned_model`, the calls whose reply named the configured model (`matched`), another one
  (`changed`) or none (`missing`); each stored call still holds the string.
- A baseline finds its line breaks once, and the line of only the entries it reports; it
  counted the line breaks before every entry, so the time grew with the square of the
  entries. The findings do not change.
- Frontmatter finds the line of each key after one pass over its line breaks; it counted the
  line breaks before every key, so the time grew with the square of the keys. The findings do
  not change.

### Fixed

- `--format azure` gives every error and warning finding a line and a column, and no longer
  repeats the rule id in the message. Azure Pipelines shows an issue that has a file as
  `path(line,column): type id: message`, with empty text for a part not given: a finding
  without a line showed as `path(,)`, and one with a line as `path(4,)`. A finding without a
  line now points at line 1, column 1; one with a line, at column 1 of it. An info line
  without a line number reads `path: info`, not `path:: info` (#100).
- A model call that the provider refuses for its content with HTTP 422 and the error code
  `cyber_policy`, as the GitHub Copilot API does, is `no answer: refusal` (an `unknown` verdict
  in `security --judge`), and the run goes on. It was a transport error that stopped the run.
  Any other 422 is still an error. Only a body of at most 64 KiB is read, only its `error.code`
  is used, and nothing of it is quoted or stored (#108).
- Findings mask the frontmatter text they quote, as `redact: true` masks a match, in every
  output format: a `name` that differs from its directory or fails a pattern, an unknown or
  repeated key, and a key of a map such as `metadata`. A YAML error whose message could quote
  the file, such as an undefined alias, shows only its line and column. A credential there was
  printed even when a redacted rule matched it. Fingerprints do not change (#81).
- A tagged value PyYAML cannot build, such as `!!bool x`, `!!int 0x` or `!!timestamp x`, is a
  YAML error at its line. The lint crashed, and its traceback printed the value (#81).
- `security.download-and-run` and `security.decode-and-run` read more of what follows the pipe.
  Python's `-X` and `-W` take an argument, bare or quoted (`curl <URL> | python3 -X utf8` and
  `python3 -W "ignore"` are reported), and only the flags Python accepts count: `-h`, `-V`, an
  unknown option such as `-Z`, and a shell's `--version` and `--help` do not run the input. A
  quote after a blank opens a script operand (`bash "reader.sh"`) unless it closes a string
  around the command, and a stdin redirection replaces the pipe (`bash < local.sh`,
  `bash -s < /dev/null`, `python3 - < /dev/null`) unless it redirects stdin to itself (`<&0`).
- `security.invisible-unicode` decides which emoji and viramas exempt a joiner from Unicode
  properties, not from code-point ranges. The emoji are a flag and the assigned
  `Extended_Pictographic` and `Emoji_Modifier` characters, so a joiner after U+25A1 WHITE
  SQUARE, a lone regional indicator or a reserved position is reported, and a joiner after a
  virama is exempt, such as the legacy Malayalam chillu at the end of a word. The exemption
  between two characters of a joining script still uses the script blocks.
- `links-exist` scans a line in time in proportion to its length. A line of many `[`, or of
  many link titles in parentheses that do not close, took time in the square of its length. A
  title in parentheses now holds a parenthesis only escaped, as CommonMark 0.31.2 reads it
  (6.3).
- `links-exist` reads more Markdown as CommonMark 0.31.2 does: link text that holds matched or
  escaped brackets or spans lines, a destination that nests parentheses up to 32 deep or
  escapes a character, a title that escapes its delimiter, a code span that continues onto the
  next line of its paragraph, and a fenced block in a block quote or a list item. It missed
  such links, and reported links inside such code (#5).
- The `strictyaml` parser mode, and so the `spec` profile, rejects sibling mappings indented
  differently, as strictyaml 1.7.3 does (`InconsistentIndentationDisallowed`): the values of one
  mapping that are mappings must start in the same column. Tests check it against strictyaml
  itself, now a test dependency (#12).
- The `strictyaml` parser mode reads a plain `<<` key as a merge key, as strictyaml 1.7.3 does:
  a value other than a mapping or a list of mappings is an error. In the top-level mapping it
  merges nothing, since strictyaml builds what it merges only after the merge; in any other
  mapping it merges as YAML does (#12). It read `<<` as an ordinary key, so the `spec` profile
  reported it as an unknown field. A plain `<<` value is not a string, as strictyaml builds it
  as a tagged scalar, so `description: <<` fails the `spec` type check.
- The `strictyaml` parser mode reads a second document end marker (`...`) as the start of another
  document, an error, as strictyaml 1.7.3 does unless the frontmatter declares `%YAML 1.1`;
  PyYAML skips it (#12).
- The `strictyaml` parser mode reads a `:` where a key should be, as in `metadata:` then `  : x`,
  as a value with an empty key, as strictyaml 1.7.3 does unless the frontmatter declares
  `%YAML 1.1`; it was an error (#12).
- The `strictyaml` parser mode, as strictyaml 1.7.3's YAML 1.2 reader, does not start a line at
  NEL, U+2028 or U+2029: `name: a` and U+2028 then `description: b` on one line is an error, and
  `a: x` and U+2028 then `y` is the text `x`, U+2028, `y` (#12). It read the first as two fields
  and rejected the second.
- The `strictyaml` parser mode reads an empty frontmatter, or one that holds only comments, as
  a string, as strictyaml 1.7.3 does, so it is not a mapping; it was an empty mapping (#12).
- Matching a glob no longer backtracks. A file name made for it, such as 60 `a`s and `.md`
  against `*a*a*a*a*a*a*a*a*a*a*b.md`, kept `lint` matching it for longer than a 30 s timeout;
  the time now grows with the length of the path times the length of the glob.
- `**` in a glob matches a newline in a file or folder name, as `*` does. A `SKILL.md` in a
  folder whose name held a newline had no kind, so no rule checked it.
- A glob's `**` matches a file name that holds a newline, as `*` already did, so such a file
  in a host's root is in it.
- `eval trigger` refuses an arm root reached through a symlink to the trusted root itself, such
  as an alias of the checkout outside it; only links below the trusted root, or leading below
  it, were refused.
- `eval trigger` refuses a `--log` inside `--out` before any call. Such a log could be a run
  file: as `attempts.jsonl`, its prompt lines were counted as attempts.
- A token count above 10^9 in a reply is unknown usage. Two counts of 4,300 digits each, valid
  JSON alone, summed to a total that `json.dumps` refuses, so `eval trigger` lost its report
  after every call was stored, as did the resume.
- A reply parser that raises is now a protocol error with fixed text, so its message cannot
  carry reply text past the output's key check; a prompt that cannot be built stops the run
  like a failed call. No shipped parser or prompt raised.

## [0.6.0] - 2026-12-07

### Added

- `skillchecker eval trigger` (preview): compares how often router models load the expected
  skill from the Hermes Agent skill index of a baseline and a candidate skills directory, with a
  manifest-bound, resumable run directory, a paired sign test and a gate; exit `1` on a
  regression. Keys come only from environment variables; `lint` still never imports the
  model-call layer. Each arm root must be a path below `--trusted-root` without links, and the
  two arms must not overlap. `trigger.json` holds every verdict, including those reached before
  any call. Design: `docs/llm-layer.md`.
- An example workflow that runs `eval trigger` on pull requests into the default branch,
  `docs/examples/eval-trigger.yml`, following the CI recipe in `docs/llm-layer.md`: keys in an
  environment with required reviewers, hash-pinned, wheel-only installs of `skillchecker` and of
  the pinned Hermes's locked dependencies before the pull request is checked out, and the pull
  request's skills, a fork's included, read as data only. A test checks each rule of the recipe
  on it, and a CI job runs its commands against a local server.
- Internal: the model-call layer `skillchecker.llm`, on the standard library only, from
  `docs/llm-layer.md`: the `openai-responses`, `openai-chat` and `anthropic` wire formats and
  their call outcomes, and the transport rules (HTTPS except on loopback, verified TLS, no
  redirects, a proxy policy, deadlines, retries, a request ceiling, keys from environment
  variables kept out of every error). No command uses it yet, and `lint` never imports it
  (#54).
- Internal: `skillchecker.llm.hermes_index` renders the skill index Hermes Agent shows for a
  skills directory, matching the pinned Hermes byte for byte (golden files generated by Hermes's
  own code), and runs Hermes's quarantine scan from the pinned commit, whose objects it hashes;
  the scan and the index read one private copy of the skills directory.

## [0.5.0] - 2026-12-06

### Added

- `redact: true` on a `text-absent` check: its findings show only `***` and the match length (with
  the first 4 characters when the match has 12 or more), in every output format, so a rule whose match can hold a
  credential does not print it (#46). Other rules' findings that quote the same text are not masked.
- An opt-in `security` rule pack, enabled with `rule-packs: [security]` in the config:
  `security.invisible-unicode` (error), `security.download-and-run` and
  `security.decode-and-run` (warnings, redacted). They report risky patterns for a reviewer; they
  are not a malware detector. Design and measurements in `docs/security-rules.md` (#48).

### Fixed

- A config error in a rule's `check` names the bad property, such as `redact` on a check type
  that has none, instead of blaming the rule's other properties (#46).

## [0.4.0] - 2026-12-06

### Added

- A `vscode` host for GitHub Copilot in VS Code, from its Agent Skills reference and custom
  agent file reference: skill and agent roots, skill header fields, and agent field types,
  targets and the deprecated `infer` (#17).

### Fixed

- A plugin manifest link that does not resolve, such as one through a missing directory, no
  longer counts as a manifest (#25).
- A dangling `.git` link no longer stops location matching at its directory (#26).
- A config error path quotes a key that holds a bracket or a quote, not only one with a dot, so
  a key such as `team[0]` no longer reads like a list index (#27).
- An `AGENTS.override.md` link (any `sibling-absent` or `unless-sibling` file) to a file outside
  the lint root, or one the OS cannot follow, is reported as `repo.not-checked` instead of
  counting as absent or as present (#31).
- `links-exist` skips a target rooted on Windows, such as `\missing.md` or `c:missing.md`, on
  every OS, so Linux and macOS no longer report links that Windows skips (#34).

## [0.3.0] - 2026-12-06

### Added

- An Azure Pipelines step template, `templates/azure-pipelines.yml`, that installs
  skillchecker from PyPI and prints findings as Azure Pipelines logging commands.
- Claude Code rules for subagent files in `.claude/agents` and its subfolders, from the
  subagents docs: location, the files Claude Code skips (no `name` or `description` that is a
  non-empty string, a `name` that starts with `-`, contains `:` or is over 256 characters,
  frontmatter without a closing `---`, and YAML that does not parse), fields it ignores and
  field values outside the reference, `experimental.cacheTtl` included (#16). Subagents in a
  Claude Code plugin's `agents/` folder are not checked by these rules.
- Codex rules for `AGENTS.md`, from the Codex source and its AGENTS.md guide: a file over the
  32 KiB default `project_doc_max_bytes` budget, an empty file (as Rust's `str::trim()` sees
  it), and an `AGENTS.md` next to an `AGENTS.override.md`. An overridden `AGENTS.md` gets only
  the override finding.
- Check types `text-present`, `max-bytes` and `sibling-absent`; the first two take an optional
  `unless-sibling`. A host kind's `skip-in-plugin` leaves files at those paths in a Claude Code
  plugin to other hosts.
- Windows support: the command line and the action run on Windows, and CI runs the tests and
  the action on `windows-latest` (#9). Finding paths and SARIF URIs are `/`-separated there
  too. A baseline on another drive than the lint root is reported by its absolute path, as
  an absolute `file:` URI in SARIF, and `links-exist` skips a target that decodes to a rooted path such as `/x` with Python 3.13 or
  later on Windows. The action splits a multiline `paths` input with CRLF line ends too.

### Changed

- With the `claude-code` host, agent files outside `.claude/agents`, such as
  `.github/agents/*.agent.md`, now get a location warning.
- Default kinds: `agent` and `agents-md` now come before `skill-file`, so every `.md` under
  `.claude/agents` (an `AGENTS.md` or one under a `skills` folder too) is an agent, and an
  `AGENTS.md` or a `*.agent.md` inside a skill directory is no longer a `skill-file`.

## [0.2.0] - 2026-12-06

### Added

- Releases are built and published by a workflow: a version tag builds the package, publishes
  it to PyPI with trusted publishing and creates the GitHub release.
- CI runs the tests and the action on macOS as well as Linux.
- The action's `exit-code` output is `2` when setting up Python or installing fails (#8).
- Contributing guide, security policy and this changelog.
- Issue and pull request templates, and Dependabot updates for GitHub Actions and pip.

### Changed

- The fingerprints of `spec.name-max-length` findings changed, so baseline entries for them
  must be regenerated.

### Fixed

- The `spec` name length and directory checks strip the name and apply NFKC normalization
  first, as the reference validator does (#4).
- Copilot finds plain Markdown agents when the lint root is an agents folder (#10).
- Location matching stops at the nearest directory that holds `.git` (#11).
- A `<<` merge key is no longer a repeat of a quoted `"<<"` key, and its keys join the
  mapping it is merged into (#15).
- A key merged from a `<<` sequence points at the value PyYAML keeps, and a repeated key in
  an aliased mapping is reported once.
- Overlapping lint roots are detected on case-insensitive file systems (#18).
- The Claude plugin manifest is found without being read, so a manifest over 1 MiB counts
  (#19).
- Config error paths quote keys that contain dots and write list indexes as `[i]` (#20).

## [0.1.0] - 2026-12-06

First preview release.

### Added

- A rules engine where every rule is data, with an id, a severity, a message and a public
  `source`.
- Host profiles: `spec` (the Agent Skills specification), `claude-code`, `copilot`, `codex`
  and `hermes`.
- A command line, `skillchecker lint`, with the output formats `text`, `json`, `sarif`,
  `github` and `azure`, and a `--fail-on` level.
- A `.skillchecker.yaml` config: hosts, allowed keys, extra host profiles, repository rules
  and a baseline.
- A baseline that hides reviewed findings by fingerprint; each entry needs a reason.
- A GitHub Action that prints findings as annotations and sets an `exit-code` output.
- Runs on Linux and macOS with Python 3.10 or later. Windows is not supported.

[Unreleased]: https://github.com/yaooqinn/skillchecker/compare/v0.10.1...HEAD
[0.10.1]: https://github.com/yaooqinn/skillchecker/compare/v0.10.0...v0.10.1
[0.10.0]: https://github.com/yaooqinn/skillchecker/compare/v0.9.2...v0.10.0
[0.9.2]: https://github.com/yaooqinn/skillchecker/compare/v0.9.1...v0.9.2
[0.9.1]: https://github.com/yaooqinn/skillchecker/compare/v0.9.0...v0.9.1
[0.9.0]: https://github.com/yaooqinn/skillchecker/compare/v0.8.0...v0.9.0
[0.8.0]: https://github.com/yaooqinn/skillchecker/compare/v0.7.0...v0.8.0
[0.7.0]: https://github.com/yaooqinn/skillchecker/compare/v0.6.0...v0.7.0
[0.6.0]: https://github.com/yaooqinn/skillchecker/compare/v0.5.0...v0.6.0
[0.5.0]: https://github.com/yaooqinn/skillchecker/compare/v0.4.0...v0.5.0
[0.4.0]: https://github.com/yaooqinn/skillchecker/compare/v0.3.0...v0.4.0
[0.3.0]: https://github.com/yaooqinn/skillchecker/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/yaooqinn/skillchecker/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/yaooqinn/skillchecker/releases/tag/v0.1.0
