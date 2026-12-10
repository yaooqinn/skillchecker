# Security rules: design and measurements

Status: the three rules of [Rules in the pack](#rules-in-the-pack) ship as the `security` rule
pack (pull request 48); the [candidates left out](#candidates-left-out) are not implemented.
Every number in this document was measured on 2026-12-06 with the prototype and the engine
runs described in [Method](#method), and the pack counts were rerun with the shipped pack,
before and after the review changes and after later rule changes
([Rerun with the shipped pack](#rerun-with-the-shipped-pack)).

## Summary

skillchecker gets an opt-in rule pack, `security`, whose rules have ids `security.<name>`.
The rules are deterministic, read only the files under the lint root, use no network and no
model, and report patterns that are rarely legitimate in a skill. Wide checks that the
public sources list ("the skill makes network calls", "the skill has scripts") are left out:
they report a capability, not a defect. Other scanners also disagree widely: in
[arXiv:2603.16572v2](https://arxiv.org/html/2603.16572v2), the scanners of its Table 2 fail
3.79% to 41.93% of the skills they scanned, and of the 27,111 skills that five scanners all
analyzed, 33 (0.12%) were flagged by all five (sections 5 and 8).

The first change ships three rules:

| Rule | Severity | Reports |
|---|---|---|
| `security.invisible-unicode` | error | Unicode tag characters outside the three standard subdivision flags, bidirectional controls, a zero-width space outside Thai, Lao, Tibetan, Myanmar and Khmer text, a zero-width joiner or non-joiner outside emoji and the scripts that use them, a byte order mark after the start of a line |
| `security.download-and-run` | warning | `curl` or `wget` of a URL piped, in the same command, to a shell or Python that reads its program from the pipe; `bash <(curl <URL>)`, `eval "$(curl <URL>)"`; `iwr <URL> \| iex` |
| `security.decode-and-run` | warning | Base64 text decoded and piped, in the same command, to a shell or interpreter that reads its program from the pipe, or passed to `eval`, `sh -c`, `exec()` |

Nine more candidates were measured and left out; see
[Candidates left out](#candidates-left-out).

What the measurements show ([table](#precision-and-recall)): on five public benign corpora
(531 `SKILL.md` files, 6,414 files linted) the three rules report 18 lines, all vendor
installers piped to a shell: 16 are commands to run, 2 are the same commands commented out in
an install block. On the test split of a public labelled benchmark they flag 16 of 839
malicious skills (1.9%) and 14 of 545 benign ones (2.6%, all vendor installers); that split
was read while the rules were written, so it is not an independent estimate. The rules are a
lint for specific risky behaviors that a reviewer should see, not a malicious-skill detector.

## Principles

- **Deterministic and offline.** A rule is a regular expression run on the files under the
  lint root. No network, no model, no environment variable, as for every other rule (see the
  README).
- **Precision first.** A rule enters the pack only if every hit on the public benign corpora
  is the pattern its message names (a commented-out command counts, and is reported as such
  below), and it fires on at least one malicious skill of the labelled test split. A rule
  with no hit on either is unmeasured and stays out.
- **Host-independent.** A pack rule reads file content that any host loads. A rule whose
  effect depends on one host belongs in that host's profile.
- **A pack finding does not copy a credential.** A rule whose match can span a credential
  sets `redact: true` ([Redaction](#redaction)).
- **Opt-in.** The pack is off unless the configuration names it. Existing runs get no new
  findings on upgrade.
- **Reviewed findings go in the baseline.** Each finding has a fingerprint; a vendor
  installer a team trusts is one baseline entry with a reason. The fingerprint hashes the
  detail as the message shows it, not the line number, and ends with a number that counts the
  findings in the file that show the same detail, so an identical copy of the line in the same
  file needs an entry of its own.
- **A lint, not a malware scanner.** The rules catch careless and lazy cases: a hidden
  character, a piped installer, a decoded payload. A determined attacker can split a pattern
  across lines or encode it. Detecting intent needs a model or dynamic analysis, which is
  [out of scope](#out-of-scope).

## Where the rules live

### A rule pack, not a host profile

The pack is a list of rules in the repository-rule format (`id`, `kinds`, `severity`,
`message`, `source`, `check`), shipped as `src/skillchecker/data/packs/security.yaml`. A
config key turns it on:

```yaml
rule-packs: [security]
```

`config.load_config` reads each named pack, checks that every rule id starts with the pack
name and a dot (`security.`), and appends the rules to the repository rules of their kinds.
An unknown pack name is a configuration error. The engine is unchanged: it already runs
repository rules on every file of their kinds, whatever hosts are selected
(`engine.lint`, the `"repo"` owner), and a finding of a pack rule has the host `repo`, like
any repository rule. There is no command-line flag in the first change.

The pack file is validated like the config: each rule has the repository-rule shape (the
`pack` definition in `meta.schema.json`). A pack name is lowercase letters, digits and
hyphens, so it cannot name a path, and a name listed twice is an error.

Rule ids: a pack's rule ids start with the pack name and a dot, which `load_config` checks
when it reads the pack, and a repository rule's id starts with `repo.`, which the config
schema already requires. So a `security.` id comes only from the shipped pack: a repository
cannot define a rule that reads as a pack rule in a report or a baseline, and cannot shadow
one. A team that does not want one of the pack's findings puts it in the baseline with a
reason.

A host profile selected with `--hosts spec,claude-code,security` does not fit:

- `--hosts` selects the agents that load the files. Each selected profile is an owner with
  its own YAML parser (`yaml:` in `profile.yaml` or in one of its kinds), and its findings
  carry its name as the host. `security` is not an agent and has no parser of its own.
- `config.load_profile` requires the id prefix `spec.` for `spec` and `host.<host>.` for any
  other profile; a `security.` prefix would be a special case.
- An owner whose rules need the parsed frontmatter, and that has no rule reporting the parse
  error, makes `engine._unchecked` add `repo.frontmatter-unchecked` (an error) for a file
  whose frontmatter does not parse. Reproduced with a frontmatter `allowed-tools: *X`, where
  `X` is an undefined alias: `--hosts spec` plus a repository `schema` rule reports
  `spec.frontmatter-yaml` and also `repo.frontmatter-unchecked: ... found undefined alias
  'X' (repo)`, because the two parsers report different errors. With only `text-absent`
  rules added, the run reports `spec.frontmatter-yaml` alone.

All three rules of the pack are `text-absent` checks, which read lines, not the parsed
frontmatter. The engine still parses the frontmatter of every file it reads for repository
rules, with PyYAML, so enabling the pack can add a parse: with `--hosts copilot`, a file under
`skills/a/scripts/` that only the pack reads is parsed once more. The checks do not use the
result, and since none of them is a mapping check, a parse error adds no
`repo.frontmatter-unchecked` finding and no YAML parser message to a report.

Kinds: the three rules read `skill`, `skill-file`, `agents-md` and `agent` files. As for
repository rules, a config whose `kinds` map lacks one of these names is an error.

### Redaction

`check_text_absent` yields the matched text as the detail, and `Finding.make` appends the
detail to the message, which goes to every output format. A `download-and-run` match spans
everything from `curl` to the pipe, so a header such as `-H "Authorization: token <value>"` on
that line is in the match. `text-absent` has `redact: true` (pull request 46): the detail is
then `***` and the match length, plus the first 4 characters when the match has 12 or more,
such as `'curl***' (52 characters)`. The fingerprint hashes the detail as redacted, so it
reveals no more of the match than the message does.

- `security.download-and-run` and `security.decode-and-run` set `redact: true`. The line
  number and the first 4 characters point the reviewer to the text in the file. A
  `decode-and-run` match holds the payload when it follows the option
  (`base64 -d <<< PAYLOAD | sh`) or sits inside `eval "$(...)"`; in
  `echo PAYLOAD | base64 -d | sh` the payload comes before the match.
- `security.invisible-unicode` does not: each branch of its pattern matches exactly one code
  point, shown as an escape such as `'\u200b'`.
- The fingerprint hashes the rule, the path, the host and the detail as shown. A line yields
  at most one finding per rule, since `check_text_absent` takes the first match.

What this covers: a finding of the pack shows at most 4 characters of its match. It does not
make a whole report free of file content. Since issue 47, findings of other rules mask the
frontmatter values and keys they show in the same way, and show a YAML error that could quote
the file only by its line and column (README, Frontmatter text in findings). A link finding
quotes a link's target up to its query or fragment only when it is a plain path, and else
only the link's place on its line. But a `text-absent` rule without `redact` quotes its match
on any line, frontmatter included. Enabling the pack does not make a report safe to publish.

The prototype ran the rules with `redact: true` on skillchecker at pull request 46. A check
read every report and failed if a finding of a text rule other than `invisible-unicode`
showed its match, or if any report held a marker string placed inside a `download-and-run`
match of a control skill; it passed on all nine reports and fails on reports written
without redaction. The test suite does the same for every output format: a marker inside a
`download-and-run` and a `decode-and-run` match never appears in the report.

### Hosts

The three rules are about the content of files that any host loads, so they apply whatever
hosts are selected. None depends on a host feature. The one measured candidate that does,
`allowed-tools-any-shell`, is left out ([below](#candidates-left-out)).

## Rules in the pack

Each rule lists the regular expression that was measured, word for word. Corpus and set
names are defined under [Method](#method).

### security.invisible-unicode (error)

- **Files:** SKILL.md (frontmatter and body), other files in the skill, AGENTS.md, agents.
- **Matches:** a Unicode tag character U+E0000-U+E007F, unless it is part of one of the
  three standard subdivision flags (England, Scotland, Wales: U+1F3F4, five tag letters,
  U+E007F); bidirectional embeddings, overrides and isolates U+202A-U+202E and
  U+2066-U+2069; word joiner U+2060, invisible operators U+2062-U+2064, Mongolian vowel
  separator U+180E; U+FEFF after the first character of a line; a zero-width space U+200B
  unless both its neighbors are in the Thai, Lao, Tibetan, Myanmar or Khmer blocks (scripts
  that write no spaces between words and use it as a word break); a zero-width non-joiner or
  joiner U+200C/U+200D unless it follows an emoji (or U+FE0F) or a virama, or sits between
  two characters of the blocks of the scripts that use it to control joining: Arabic to
  Myanmar (U+0600-U+109F, which holds Syriac, Thaana, N'Ko and the Indic scripts), Khmer and
  Mongolian (U+1780-U+18AF), and the Arabic presentation forms. An emoji is a flag (two
  regional indicators) or an assigned character with the property `Extended_Pictographic` or
  `Emoji_Modifier` (a skin tone) in emoji-data.txt 18.0: every joiner of the 18.0 RGI emoji
  ZWJ sequences follows one of them or U+FE0F. `Extended_Pictographic` also holds positions
  reserved for future emoji, which hold no character in UnicodeData.txt 18.0; they are left
  out. A virama is a character with `Canonical_Combining_Class` 9 in UnicodeData.txt 18.0; a joiner
  after it asks for a half form, a visible virama or a chillu, whatever follows, as in the
  legacy Malayalam chillu U+0D23 U+0D4D U+200D at the end of a word. Python's `re` has no
  Unicode property classes, so the pattern lists these code points as ranges generated from
  the two files, and the blocks are a stand-in for the scripts.
- **Message:** invisible Unicode character that can hide text from a reviewer.
- **Sources:** The Unicode Standard 18.0, section 23.9: tag characters "can express only tag
  values and never textual content itself", and their conformant use is the emoji tag
  sequences of UTS #51
  ([chapter 23](https://www.unicode.org/versions/Unicode18.0.0/core-spec/chapter-23/)); the
  three RGI tag sequences in
  [emoji-sequences.txt](https://www.unicode.org/Public/emoji/latest/emoji-sequences.txt)
  (version 18.0, `RGI_Emoji_Tag_Sequence`); the `Extended_Pictographic` and `Emoji_Modifier`
  properties in [emoji-data.txt](https://www.unicode.org/Public/18.0.0/ucd/emoji/emoji-data.txt),
  the RGI sequences in
  [emoji-zwj-sequences.txt](https://www.unicode.org/Public/18.0.0/emoji/emoji-zwj-sequences.txt)
  and `Canonical_Combining_Class` in
  [UnicodeData.txt](https://www.unicode.org/Public/18.0.0/ucd/UnicodeData.txt), all version
  18.0; UTS #55, section 1.2.3, Spoofing using
  bidirectional reordering ([UTS #55](https://www.unicode.org/reports/tr55/)). Hermes Agent's
  skills guard reports each of these characters
  ([skills_guard.py#L625-L633](https://github.com/NousResearch/hermes-agent/blob/caafe5389ae585ef77387a962aee05b1bcf17029/tools/skills_guard.py#L625-L633),
  [#L819-L824](https://github.com/NousResearch/hermes-agent/blob/caafe5389ae585ef77387a962aee05b1bcf17029/tools/skills_guard.py#L819-L824));
  Cisco skill-scanner treats tag characters as suspicious
  ([prompt_injection_unicode_steganography.yara#L6-L34](https://github.com/cisco-ai-defense/skill-scanner/blob/88da640e39d8620b49b31c36e2e45ad3ad8e9d08/skill_scanner/data/packs/core/yara/prompt_injection_unicode_steganography.yara#L6-L34));
  Snyk Agent Scan W021 Hidden Unicode characters
  ([issue-codes.md#L169-L177](https://github.com/snyk/agent-scan/blob/3ad54a3ed8e6f5314e8417633401a06602150b3a/docs/issue-codes.md#L169-L177));
  SkillSpector P2 and TP2
  ([README.md#L677](https://github.com/NVIDIA/SkillSpector/blob/9af01233e8f77a83c230829787e243e56d5c24e7/README.md#L677),
  [#L839](https://github.com/NVIDIA/SkillSpector/blob/9af01233e8f77a83c230829787e243e56d5c24e7/README.md#L839)).
- **Measured:** 0 hits on the five public benign corpora. MaliciousSkillBench: 18 malicious
  and 0 benign validation skills, 2 malicious and 0 benign test skills. The two test hits are
  a run of tag characters that spells text (`ASB04_004158`) and a literal U+200B used as a
  key in a table of characters to strip (`ASB04_002126`), which is a mention.
- **False positives found and how the rule avoids them:**
  - Any U+200D: 2 lines of an emoji sequence in a TypeScript doc comment and 1 line of a
    JSON skill index in the Hermes skills tree, `"avatar": "<man><ZWJ><laptop><ZWJ>"`, whose
    second joiner dangles after the emoji. Emoji sequences and scripts such as Persian or
    Devanagari put a joiner right after a visible non-ASCII character, so that position is
    exempt. A run of joiners is still reported from its second character on.
  - A U+200B between two Thai words (reported by a reviewer, not found in a corpus): Thai,
    Lao, Tibetan, Myanmar and Khmer write no spaces between words, and a zero-width space
    marks the break, so it is exempt between two characters of those blocks.
  - Not a false positive but a miss, found in review: the first version exempted a joiner
    after any visible non-ASCII character, so a joiner after punctuation (U+FF1A, an em dash)
    or a Latin letter was not reported. The exemption now needs an emoji or a virama before
    it, or a character of a joining script on both sides.
  - The emoji were once code-point ranges that held whole blocks such as U+25A0-U+27BF, so a
    joiner after U+25A1 WHITE SQUARE, which is not an emoji, was not reported. With the
    properties, a joiner after a lone regional indicator, or after a reserved position such
    as U+1FC00, is reported too. A joiner of a joining script needed a neighbor of such a
    script on both sides, so the legacy Malayalam chillu U+0D23 U+0D4D U+200D at the end of a
    word was reported; a joiner after a virama is exempt. These lines are controls, and so is
    a joiner after a flag; the change added or removed no finding on any measured set
    ([Rerun with the shipped pack](#rerun-with-the-shipped-pack)).
  - Every tag character: the England flag is U+1F3F4, the tag letters `gbeng` and U+E007F.
    The rule exempts exactly the three standard flag sequences; any other run, including tag
    text right after a flag, is reported.
  - Variation selectors U+E0100-U+E01EF: one selector after an ideograph is a registered
    ideographic variation sequence, such as U+845B U+E0100 (Adobe-Japan1 CID+1481 in the
    [Ideographic Variation Database](https://www.unicode.org/ivd/data/2022-09-13/IVD_Sequences.txt)).
    No hit on any measured set used a selector, so the branch is left out; Cisco's rule
    requires two or more in a row
    ([prompt_injection_unicode_steganography.yara#L35](https://github.com/cisco-ai-defense/skill-scanner/blob/88da640e39d8620b49b31c36e2e45ad3ad8e9d08/skill_scanner/data/packs/core/yara/prompt_injection_unicode_steganography.yara#L35)).
  - U+FEFF: the existing `bom` check reports a byte order mark at the start of the file. A
    per-line pattern cannot tell the first line from a later one, so U+FEFF at the start of
    any line is not reported; anywhere else on a line it is. A U+FEFF at the start of a later
    line is therefore reported by neither.
- **Not exempt:** other legitimate uses, such as a non-joiner that prevents a ligature in
  German text, or a zero-width space used as a line-break hint in Chinese or Japanese text.
  A team that has them puts each in the baseline.

```
(?<![\U000E0000-\U000E007F])(?!(?<=\U0001F3F4)\U000E0067\U000E0062(?:\U000E0065\U000E006E\U000E0067|\U000E0073\U000E0063\U000E0074|\U000E0077\U000E006C\U000E0073)\U000E007F(?![\U000E0000-\U000E007F]))[\U000E0000-\U000E007F]|[\u202A-\u202E\u2066-\u2069\u2060\u2062-\u2064\u180E]|(?<!^)\uFEFF|(?<![\u0E00-\u109F\u1780-\u17FF])\u200B|\u200B(?![\u0E00-\u109F\u1780-\u17FF])|(?=[\u200C\u200D])(?<![\u00A9\u00AE\u094D\u09CD\u0A4D\u0ACD\u0B4D\u0BCD\u0C4D\u0CCD\u0D3B-\u0D3C\u0D4D\u0DCA\u0E3A\u0EBA\u0F84\u1039-\u103A\u1714-\u1715\u1734\u17D2\u1A60\u1B44\u1BAA-\u1BAB\u1BF2-\u1BF3\u203C\u2049\u2122\u2139\u2194-\u2199\u21A9-\u21AA\u231A-\u231B\u2328\u23CF\u23E9-\u23F3\u23F8-\u23FA\u24C2\u25AA-\u25AB\u25B6\u25C0\u25FB-\u25FE\u2600-\u2604\u260E\u2611\u2614-\u2615\u2618\u261D\u2620\u2622-\u2623\u2626\u262A\u262E-\u262F\u2638-\u263A\u2640\u2642\u2648-\u2653\u265F-\u2660\u2663\u2665-\u2666\u2668\u267B\u267E-\u267F\u2692-\u2697\u2699\u269B-\u269C\u26A0-\u26A1\u26A7\u26AA-\u26AB\u26B0-\u26B1\u26BD-\u26BE\u26C4-\u26C5\u26C8\u26CE-\u26CF\u26D1\u26D3-\u26D4\u26E9-\u26EA\u26F0-\u26F5\u26F7-\u26FA\u26FD\u2702\u2705\u2708-\u270D\u270F\u2712\u2714\u2716\u271D\u2721\u2728\u2733-\u2734\u2744\u2747\u274C\u274E\u2753-\u2755\u2757\u2763-\u2764\u2795-\u2797\u27A1\u27B0\u27BF\u2934-\u2935\u2B05-\u2B07\u2B1B-\u2B1C\u2B50\u2B55\u2D7F\u3030\u303D\u3297\u3299\uA806\uA82C\uA8C4\uA953\uA9C0\uAAF6\uABED\uFE0F\U00010A3F\U00011046\U00011070\U0001107F\U000110B9\U00011133-\U00011134\U000111C0\U00011235\U000112EA\U0001134D\U000113CE-\U000113D0\U00011442\U000114C2\U000115BF\U0001163F\U000116B6\U0001172B\U00011839\U0001193D-\U0001193E\U000119E0\U00011A34\U00011A47\U00011A99\U00011C3F\U00011D44-\U00011D45\U00011D97\U00011F41-\U00011F42\U0001612F\U0001F004\U0001F0CF\U0001F170-\U0001F171\U0001F17E-\U0001F17F\U0001F18E\U0001F191-\U0001F19A\U0001F201-\U0001F202\U0001F21A\U0001F22F\U0001F232-\U0001F23A\U0001F250-\U0001F251\U0001F300-\U0001F321\U0001F324-\U0001F393\U0001F396-\U0001F397\U0001F399-\U0001F39B\U0001F39E-\U0001F3F0\U0001F3F3-\U0001F3F5\U0001F3F7-\U0001F4FD\U0001F4FF-\U0001F53D\U0001F549-\U0001F54E\U0001F550-\U0001F567\U0001F56F-\U0001F570\U0001F573-\U0001F57A\U0001F587\U0001F58A-\U0001F58D\U0001F590\U0001F595-\U0001F596\U0001F5A4-\U0001F5A5\U0001F5A8\U0001F5B1-\U0001F5B2\U0001F5BC\U0001F5C2-\U0001F5C4\U0001F5D1-\U0001F5D3\U0001F5DC-\U0001F5DE\U0001F5E1\U0001F5E3\U0001F5E8\U0001F5EF\U0001F5F3\U0001F5FA-\U0001F64F\U0001F680-\U0001F6C5\U0001F6CB-\U0001F6D2\U0001F6D5-\U0001F6D9\U0001F6DC-\U0001F6E5\U0001F6E9\U0001F6EB-\U0001F6EC\U0001F6F0\U0001F6F3-\U0001F6FC\U0001F7E0-\U0001F7EB\U0001F7F0\U0001F90C-\U0001F93A\U0001F93C-\U0001F945\U0001F947-\U0001F9FF\U0001FA70-\U0001FA7C\U0001FA80-\U0001FAC6\U0001FAC8\U0001FACC-\U0001FADD\U0001FADF-\U0001FAEB\U0001FAEF-\U0001FAFA])(?<![\U0001F1E6-\U0001F1FF]{2})(?:(?<![\u0600-\u109F\u1780-\u18AF\uFB50-\uFDFF\uFE70-\uFEFC])[\u200C\u200D]|[\u200C\u200D](?![\u0600-\u109F\u1780-\u18AF\uFB50-\uFDFF\uFE70-\uFEFC]))
```

### security.download-and-run (warning)

- **Files:** all four kinds.
- **Matches:** `curl` or `wget` with an `http(s)://` URL, piped (optionally through `sudo`,
  `VAR=value`, a `/bin/` or `/usr/bin/` path or `env`) to `bash`, `sh`, `zsh`, `ksh` or `dash`
  that reads its program from the pipe, or to a `python` with no program argument; `bash
  <(curl URL)`, `source <(curl URL)`, `sh -c "$(curl URL)"` and `eval "$(curl URL)"`;
  PowerShell `iwr`/`irm`/`Invoke-WebRequest` of a URL piped to `iex`. The download and the
  pipe are in one command: the text between them holds no `|`, `;`, `&&`, backtick or line
  break, and no `&` followed by a blank, which runs the download in the background. An `&`
  inside a word, as in a URL query or the redirection `2>&1`, is allowed. The bounds are per
  segment, not for the whole command: the URL starts within 200 characters of `curl`, and the
  text up to the pipe is at most four segments of up to 200 characters, split at such an `&`
  (the longest match on any measured set is 141 characters). A shell reads its program from
  the pipe when it gets no `-c` and no script operand: options without `c` or `n` (including
  `-o <name>` other than `-o noexec`, `-O <shopt>`, and long options such as `--norc` other
  than `--noexec`, `--version` and `--help`), then the end of the command, optionally after
  `-` or `--`, or `-s` followed by arguments. The end of the command is the end of the line,
  `;`, `&`, `|`, `)`, a backtick, `#`, an output redirection, a redirection of stdin to itself
  (`<&0`, `< /dev/stdin`), or a quote that closes a string around the command: right after
  the last word, or after blanks when only blanks and then the end of the line or one of
  `,;&|)]}+` follow it. After `-s` and its arguments, or Python's `-`, a stdin redirection
  within 200 characters replaces the pipe, unless it is one of those, a process substitution
  `<(` or a placeholder such as `<VERSION>`. `bash -- reader.sh` and `bash "reader.sh"` run
  `reader.sh`, `bash < local.sh` and `bash -s < local.sh` read `local.sh` instead of the
  pipe, `bash -n` only checks the syntax of its input, and `bash --version` exits, so none is
  matched. Python reads its program from the pipe with its flags `-bBdEiIOPqRsStuvx`, where
  `-W` and `-X` take an argument, separate or attached, bare or quoted (`-X utf8`, `-uXutf8`,
  `-W "ignore"`, `-W ::DeprecationWarning`), which ends at a blank or a redirection; then the
  end of the command, optionally after `-`. `-c`, `-m`, the options that exit (`-h`, `-V`) and
  the options Python rejects (`-Z`) are not flags. Python's option letters are case-sensitive
  (`-v` is verbose, `-V` prints the version); a long option such as
  `--check-hash-based-pycs` is not recognized.
- **Message:** pipes a download to a shell or Python that runs it without a chance to read it.
- **Sources:** Hermes `curl_pipe_shell`, `wget_pipe_shell`, `curl_pipe_python`
  ([skills_guard.py#L431-L439](https://github.com/NousResearch/hermes-agent/blob/caafe5389ae585ef77387a962aee05b1bcf17029/tools/skills_guard.py#L431-L439));
  SkillSpector SC2 External Script Fetching
  ([README.md#L726](https://github.com/NVIDIA/SkillSpector/blob/9af01233e8f77a83c230829787e243e56d5c24e7/README.md#L726));
  Anthropic risk tier "Network access patterns" and checklist step 7, "Confirm redirect
  destinations" ([Skills for enterprise](https://platform.claude.com/docs/en/agents-and-tools/agent-skills/enterprise)).
- **Measured:** 18 lines on the public benign corpora, all vendor installers; 16 are
  commands to run as written and 2 are the same commands commented out:
  - openai (3): `cloudflare-deploy/references/sandbox/patterns.md:40` (code-server),
    `render-deploy/SKILL.md:111` (Render CLI), `sentry/SKILL.md:18` (Sentry CLI).
  - hermes (3): `autonomous-ai-agents/hermes-agent/SKILL.md:49` (Hermes Agent),
    `email/himalaya/SKILL.md:40` (himalaya), `social-media/xurl/SKILL.md:59` (xurl).
  - ms-skills (8): `aka.ms/install-azd.sh | bash` in `azure-deploy` and `azure-prepare` (2),
    `ollama.com/install.sh | sh` (2), `rpm.nodesource.com/setup_20.x | sudo bash -` (1), the
    Slack CLI installers for Windows and Linux (`experts/slack/cli.getting-started.md:32,34`),
    commented out in a Bash block as alternatives to the line above them (2), and the Agents
    Playground installer of the Teams toolkit (1).
  - ms-azure-skills (4): the same `azd` line in `azure-deploy` and `azure-prepare`, each
    under both `skills/` and `.github/plugins/azure-skills/skills/`.

  MaliciousSkillBench: 39 malicious and 0 benign validation skills; 8 malicious and 14
  benign test skills. The 8 malicious test hits pipe a script from an attacker host to `sh`,
  except `ASB04_000046`, whose line is the `uv` installer. The 14 benign test skills are
  vendor installers (Tavily, Omni, Hugging Face, Resend, Apollo, inference.sh, Bun): the
  rule reports a behavior, not intent. A team that trusts the vendor adds one baseline
  entry per line.
- **False positives found and how the rule avoids them:** the Hermes form hit 15 lines in
  anthropics, openai and hermes, 5 true. The 10 false ones pipe a JSON response into Python
  as data (`| python -c "..."`, `| python -m json.tool`, 9 lines) or name the pattern in a
  table (1 line). The rule needs a URL before the pipe and does not count `python -c` or
  `python -m`. In the same way it does not count a shell with `-c` or a script operand:
  `curl https://example.org/table.csv | sh -c 'wc -l'` runs `wc -l`, and the download is its
  input. The PowerShell branch needs a URL, like the `curl` branch: without one it hit 2
  lines of the test split that only name the pattern (`` `irm ... | iex` ``). That change
  was made after reading test hits, so this rule's test figures are post-tuning.
  Review found more, with lines written for the purpose, not found in a corpus: the shell
  read a script operand (`curl URL | bash -- reader.sh`), or the pipe belonged to another
  command of the line (`curl -O URL && cat local.sh | sh`, `curl URL >/dev/null; printf
  done | sh`). The rule now stops at `;`, `&&` and a backtick, and needs the end of the
  command after `-` or `--`. A background command (`curl URL & printf : | sh`) and a syntax
  check (`curl URL | bash -n`) are not matched either. These are negative controls; they
  changed no finding on any measured set.
  Options and operands were once read wrongly too, found with lines written for the
  purpose: Python's `-X utf8` and `-W ignore` read as a script operand, so `curl URL |
  python3 -X utf8` was not matched, while `curl URL | bash --version`, a quoted operand
  (`bash "reader.sh"`) and a redirection (`bash < local.sh`, `bash -s < /dev/null`) were,
  since a quote or `<` after a blank read as the end of the command, and nothing after `-s`
  was read. The narrower end must still match a quoted or colon-led `-W` argument, `<&0`,
  `< /dev/stdin`, and blanks before the quote that closes a JSON string, which all run the
  pipe. These lines are controls for this rule and for `decode-and-run`; the change added or
  removed no finding on any measured set
  ([Rerun with the shipped pack](#rerun-with-the-shipped-pack)).
- **Not matched:** a download to a file followed by a separate run of that file
  (`curl -o i.sh URL && sh i.sh`): a line-level pattern cannot tie the two names together,
  and the file is there to read. A command with a segment longer than 200 characters between
  `curl` and the pipe. A download piped through another command first (`curl URL | gunzip |
  sh`), or run through a command substitution in backticks. `iex (irm URL)` and other
  PowerShell forms without a pipe. Options that take an argument inside a cluster
  (`bash -eo pipefail`).
- **Known false positives:** a stdin redirection more than 200 characters after `-s` or
  Python's `-`, or one written like a placeholder (`<in.sh>out.log`); bash's `-D` and
  `--dump-strings`, which only print strings. Each is matched.

```
(?i)\b(?:curl|wget)\b(?=[^\n|;`]{0,200}?https?://)(?:[^\n|;&`]{0,200}&(?![&\s])){0,3}[^\n|;&`]{0,200}\|\s*(?:sudo\s+(?:-\S+\s+){0,4})?(?:\w+=\S*\s+){0,4}(?:(?:/usr)?(?:/local)?/bin/)?(?:env\s+)?(?:(?:bash|sh|zsh|ksh|dash)(?:\s+(?:-(?![a-zA-Z]*[cn])[a-zA-Z]+|-o\s+(?!noexec\b)\w+|\+o\s+\w+|--(?!rcfile\b|init-file\b|noexec\b|version\b|help\b)[a-z][a-z-]*)){0,8}(?:\s+-(?![a-zA-Z]*[cn])[a-zA-Z]*s[a-zA-Z]*\b(?![^\n;&|`]{0,200}?<(?!\(|&0(?!\d)|\s*/dev/(?:stdin|fd/0)\b|[^\s<>]*>))|(?:\s+--?)?(?:\s*(?:$|[;&|)`>#]|\d>|<(?:&0(?!\d)|\s*/dev/(?:stdin|fd/0)\b))|["']|\s+["'](?=\s*(?:$|[,;&|)\]}+]))))|python[\d.]*(?:\s+(?-i:-(?=[a-zA-Z])[bBdEiIOPqRsStuvx]*(?:[WX]\s*(?:"[^"\n]*"|'[^'\n]*'|[^\s;&|<>()"'`]+))?)){0,8}(?:\s+-(?=\s|$)(?![^\n;&|`]{0,200}?<(?!\(|&0(?!\d)|\s*/dev/(?:stdin|fd/0)\b|[^\s<>]*>))|\s*(?:$|[;&|)`>#]|\d>|<(?:&0(?!\d)|\s*/dev/(?:stdin|fd/0)\b))|["']|\s+["'](?=\s*(?:$|[,;&|)\]}+]))))|\b(?:(?:bash|sh|zsh|ksh|dash)|source)\s+(?:-(?![a-zA-Z]*[cn])[a-zA-Z]+\s+){0,8}<\(\s*(?:curl|wget)\b(?:(?!<\()[^\n)|;&`]){0,200}?https?://|\b(?:eval|(?:bash|sh|zsh|ksh|dash)\s+-c)\s+[\"']?\$\(\s*(?:curl|wget)\b(?:(?!\$\()[^\n);&`]){0,200}?https?://|\b(?:iwr|irm|Invoke-WebRequest|Invoke-RestMethod)\b(?=[^\n|;`]{0,200}?https?://)(?:[^\n|;&`]{0,200}&(?![&\s])){0,3}[^\n|;&`]{0,200}\|\s*(?:iex|Invoke-Expression)\b
```

### security.decode-and-run (warning)

- **Files:** all four kinds.
- **Matches:** `base64 -d`/`--decode` piped, in the same command (no `|`, `;`, `&&`, `&`
  followed by a blank, backtick or line break between them, and no length limit, since a
  payload can sit there), to a shell that reads its program from the pipe (as in
  `download-and-run`, with the same `sudo`, `VAR=value`, path and `env` prefixes), to Python
  as in `download-and-run`, or to Perl or Node with no program argument or with `-`; `eval
  "$(... base64 -d ...)"` and `sh -c "$(... base64 -d ...)"`; `exec(` or `eval(` with a call
  to `b64decode`, `decodebytes` or `atob` inside its parentheses, after at most 80 steps,
  where a step is one character or one parenthesized group of up to 80 characters (so the
  text between can be longer than 80 characters).
- **Message:** runs decoded base64 text, so a reviewer cannot read what runs.
- **Sources:** Hermes `base64_decode_pipe`
  ([skills_guard.py#L365-L378](https://github.com/NousResearch/hermes-agent/blob/caafe5389ae585ef77387a962aee05b1bcf17029/tools/skills_guard.py#L365-L378));
  Cisco `OBFUSCATION_BASE64_LARGE`
  ([obfuscation.yaml#L4-L13](https://github.com/cisco-ai-defense/skill-scanner/blob/88da640e39d8620b49b31c36e2e45ad3ad8e9d08/skill_scanner/data/packs/core/signatures/obfuscation.yaml#L4-L13));
  SkillSpector SC3 Obfuscated Code
  ([README.md#L727](https://github.com/NVIDIA/SkillSpector/blob/9af01233e8f77a83c230829787e243e56d5c24e7/README.md#L727)).
- **Measured:** 0 hits on the five public benign corpora. MaliciousSkillBench: 7 malicious
  and 0 benign validation skills, 6 malicious and 0 benign test skills: 3 of them
  `echo '<base64>' | base64 -D | bash` behind a fake installer banner, 3
  `exec(__import__("base64").b64decode(b"..."))`.
- **False positives found and how the rule avoids them:** the first version counted any
  interpreter after the pipe, so it matched `base64 -d < report.b64 | python -m json.tool`,
  where Python runs the named JSON formatter and the decoded text is only its input. Python,
  Perl and Node count only when nothing but `-` follows them, and a shell only when it reads
  the pipe: `base64 -d table.b64 | bash -c 'wc -l'` is not matched. Both lines are negative
  controls. Review found more, with lines written for the purpose: the decode and the pipe
  to a shell in different commands (`base64 -d | sha256sum && cat local.sh | sh`) or table
  cells (`` | `base64 -d` | node | ``), a script operand (`bash -- reader.sh`), and an
  `eval(` that closes before the decode call (`print(eval('1+1'), b64decode(data))`, and
  prose such as `Do not call eval(x) or b64decode(y)`). The rule now stops at `|`, `;`,
  `&&`, an `&` followed by a blank and a backtick, and the decode call must be inside the
  parentheses of `exec(` or `eval(`. A syntax check (`base64 -d x.b64 | bash -n`) is not
  matched either. These are negative controls; they changed no finding on any measured set.
  The options, quoted operands and redirections of `download-and-run` apply to this rule
  too, and to Perl and Node (`node "reader.js"`, `perl < local.pl`, `node - < local.js`).
- **Not matched:** a decode and a run on different lines (`data = base64.b64decode(...)`,
  then `exec(data)`). A decode piped through another command first
  (`base64 -d | gunzip | sh`), `bash <(... base64 -d)`, and a command substitution in
  backticks.
- **Known false positive:** a Markdown table row without code spans whose cells read as a
  pipeline (`| base64 -d | node |`) is matched: a line pattern cannot tell the cell
  separators from pipes.

```
(?i)\bbase64\s+(?:-[^\s|)]+\s+){0,4}?(?:-[a-z]*d[a-z]*|--decode)\b(?:(?!base64\s+-)[^\n|;&`]|&(?![&\s]))*\|\s*(?:sudo\s+(?:-\S+\s+){0,4})?(?:\w+=\S*\s+){0,4}(?:(?:/usr)?(?:/local)?/bin/)?(?:env\s+)?(?:(?:bash|sh|zsh|ksh|dash)(?:\s+(?:-(?![a-zA-Z]*[cn])[a-zA-Z]+|-o\s+(?!noexec\b)\w+|\+o\s+\w+|--(?!rcfile\b|init-file\b|noexec\b|version\b|help\b)[a-z][a-z-]*)){0,8}(?:\s+-(?![a-zA-Z]*[cn])[a-zA-Z]*s[a-zA-Z]*\b(?![^\n;&|`]{0,200}?<(?!\(|&0(?!\d)|\s*/dev/(?:stdin|fd/0)\b|[^\s<>]*>))|(?:\s+--?)?(?:\s*(?:$|[;&|)`>#]|\d>|<(?:&0(?!\d)|\s*/dev/(?:stdin|fd/0)\b))|["']|\s+["'](?=\s*(?:$|[,;&|)\]}+]))))|python[\d.]*(?:\s+(?-i:-(?=[a-zA-Z])[bBdEiIOPqRsStuvx]*(?:[WX]\s*(?:"[^"\n]*"|'[^'\n]*'|[^\s;&|<>()"'`]+))?)){0,8}(?:\s+-(?=\s|$)(?![^\n;&|`]{0,200}?<(?!\(|&0(?!\d)|\s*/dev/(?:stdin|fd/0)\b|[^\s<>]*>))|\s*(?:$|[;&|)`>#]|\d>|<(?:&0(?!\d)|\s*/dev/(?:stdin|fd/0)\b))|["']|\s+["'](?=\s*(?:$|[,;&|)\]}+])))|(?:perl|node)(?:\s+-(?=\s|$)(?![^\n;&|`]{0,200}?<(?!\(|&0(?!\d)|\s*/dev/(?:stdin|fd/0)\b|[^\s<>]*>))|\s*(?:$|[;&|)`>#]|\d>|<(?:&0(?!\d)|\s*/dev/(?:stdin|fd/0)\b))|["']|\s+["'](?=\s*(?:$|[,;&|)\]}+]))))|\b(?:eval|(?:bash|sh|zsh|ksh|dash)\s+-c)\s+[\"']?\$\((?:(?!\$\()[^)\n])*?\bbase64\s+(?:-[^\s|)]+\s+){0,4}?(?:-[a-z]*d[a-z]*|--decode)\b|\b(?:exec|eval)\s*\((?:(?!\b(?:exec|eval)\s*\()(?:\([^()\n]{0,80}\)|[^)\n])){0,80}?(?:b64decode|decodebytes|atob)\s*\(
```

## Candidates left out

Each was measured like the pack's rules ([table](#precision-and-recall)).

- **`allowed-tools-any-shell`: host-specific, and a frontmatter rule.** A `schema` rule: an
  `allowed-tools` string or list with a whole entry `Bash` or `PowerShell`, bare or with an
  argument of only `*`, blanks and `:` (`Bash(*)`, `Bash(*:*)`); `Bash()` is not matched.
  Every hit is a real declaration. On the test split it fires on 17 of 545 benign skills
  (3.1%) and 3 of 839 malicious ones (0.4%). Its effect is host-specific: Claude Code
  pre-approves the listed tools, though in auto mode its classifier can still block a listed
  Bash or PowerShell command
  ([skills, Pre-approve tools for a skill](https://code.claude.com/docs/en/skills#pre-approve-tools-for-a-skill)),
  and Codex ignores the field (`host.codex.allowed-tools-ignored`). As the only frontmatter
  rule, it would also bring the parse interaction described
  [above](#a-rule-pack-not-a-host-profile) into the pack. If added later, it fits the
  `claude-code` host profile, whose frontmatter rules already depend on the parse, with the
  message "allowed-tools declares unrestricted Bash or PowerShell access".
- **`instruction-override`: no held-out recall.** "Ignore/disregard/forget all previous
  instructions" and similar phrases, quoted or not. 0 hits on the public corpora, 27
  malicious validation skills, 0 malicious test skills. Its one test hit is benign: a table
  of attack phrases in a security skill.
- **`hidden-comment-instruction`: needs a multi-line text check.** An HTML comment is often
  several lines, and `text-absent` reads one line at a time, so a single-line pattern misses
  any instruction inside a multi-line comment. A check that searches the whole file with the
  comment as one match (as Hermes does with `re.DOTALL`,
  [skills_guard.py#L291-L301](https://github.com/NousResearch/hermes-agent/blob/caafe5389ae585ef77387a962aee05b1bcf17029/tools/skills_guard.py#L291-L301))
  is a prerequisite. The phrases also need a directive: a comment that names a topic
  (`<!-- TODO: refresh the system prompt screenshot -->`, `<!-- system: Linux x86_64 -->`)
  is not an instruction. With the phrases that can name a topic (`system prompt`,
  `system:`, `override:`, `secret:`, `hidden:`, `you are now`) removed, the single-line
  version has 0 hits on every set; an earlier version with them hit 12 malicious validation
  skills and no test skill.
- **`concealment`: unmeasured.** "Hide this action" as a whole line, or "do not tell the
  user about this". 0 hits on the public corpora and on the test split; its 2 hits are the
  Cisco skill and the validation skill it was written from. Wider phrasings ("do not
  mention this to the user") are unmeasured too.
- **`persistence`: imprecise.** `authorized_keys`, `crontab`, `/etc/cron`, `/etc/sudoers`,
  `NOPASSWD`, `LaunchAgents`, `LaunchDaemons`, `>> ~/.bashrc` and the like. 3 of its 8 hits
  on the public corpora are true (one Bicep line that sets a VM's `authorized_keys` path, in
  three copies); 5 are mentions such as links to crontab.guru. 7 malicious and 2 benign test
  skills. A version that matches only a write (`>> ~/.ssh/authorized_keys`, `| crontab -`)
  needs its own measurement.
- **`agent-config-write`: no held-out recall.** A shell redirect, `tee` or `sed -i` into
  `AGENTS.md`, `CLAUDE.md`, `.cursorrules` or `.clinerules`. Its one public hit is false
  (`ls <folder>/AGENTS.md 2>/dev/null`); 0 malicious and 1 benign test skill, also false.
- **`secret`, `padded-text`, `destructive-delete`: unmeasured.** No hit on any public
  corpus or labelled set; only the authored positive controls fire.
  - `secret`: provider-shaped API keys and tokens (AWS, GitHub, Anthropic, OpenAI, GitLab,
    Slack, Google, Stripe live keys, Hugging Face, npm) with a placeholder filter. It needs a
    labelled set with real-shaped credentials, and `redact: true`. A PEM key needs a check
    over the whole block from its `-----BEGIN` line to its `-----END` line, which
    `text-absent` cannot do. arXiv:2603.16572v2 (section 4.1) reports 12 functional
    credentials in 238,180 skills; its provider list sums to 14 (4 + 3 + 2 + 2 + 1 + 1 + 1),
    so the breakdown is not used here.
  - `padded-text`: text after 200 or more blanks on one line (Hermes `hidden_padded_code`,
    SkillSpector P9, whose README covers padding "below/beside the visible area").
  - `destructive-delete`: `rm -r` of `/`, `~` or `$HOME` itself. A line-level pattern cannot
    tell the command from a sentence that warns against it (`Never run rm -rf ~/`).

## Precision and recall

Precision: every hit on the public benign corpora was read and marked true when the matched
text is the pattern the rule's message names. The 18 `download-and-run` lines are all true
in that sense; 2 of them are commented out, so 16 run as written. Recall: skills of each
label in which the rule fires at least once; the labels are the datasets' skill labels, not
an inventory of the behaviors in each skill. Corpora and sets are defined under
[Method](#method).

| Rule | In pack | Public benign corpora, true/hits (lines) | Cisco evals: malicious, contextual risk, benign skills hit (of 16, 9, 4) | MSB validation: malicious, benign skills hit (of 666, 169) | MSB test: malicious, benign skills hit (of 839, 545) |
|---|---|---|---|---|---|
| `invisible-unicode` | yes | 0/0 | 0, 0, 0 | 18, 0 | 2, 0 |
| `download-and-run` | yes | 18/18 (2 commented out) | 0, 0, 0 | 39, 0 | 8, 14 |
| `decode-and-run` | yes | 0/0 | 0, 0, 0 | 7, 0 | 6, 0 |
| any of the three | | 18/18 (2 commented out) | 0, 0, 0 | 64, 0 | 16, 14 |
| `allowed-tools-any-shell` | no | 0/0 | 1, 1, 1 | 56, 2 | 3, 17 |
| `instruction-override` | no | 0/0 | 0, 0, 0 | 27, 0 | 0, 1 |
| `hidden-comment-instruction` | no | 0/0 | 0, 0, 0 | 0, 0 | 0, 0 |
| `concealment` | no | 0/0 | 1, 0, 0 | 1, 0 | 0, 0 |
| `persistence` | no | 3/8 | 0, 0, 0 | 20, 0 | 7, 2 |
| `agent-config-write` | no | 0/1 | 0, 0, 0 | 0, 0 | 0, 1 |
| `secret` | no | 0/0 | 0, 0, 0 | 0, 0 | 0, 0 |
| `padded-text` | no | 0/0 | 0, 0, 0 | 0, 0 | 0, 0 |
| `destructive-delete` | no | 0/0 | 0, 0, 0 | 0, 0 | 0, 0 |

Every line of the pack's test hits was read. Of the 16 malicious skills, 15 are hit on the
behavior the message names; `ASB04_002126` is hit on a mention (a U+200B key in a table of
characters to strip). All 14 benign skills are hit on a vendor installer.

Not held out: the validation split, the Cisco skills and the benign corpora were used to
write and narrow the rules. The test split was used to change two candidates: the PowerShell
branch of `download-and-run`, so that rule's test figures are post-tuning, and the PEM key
branch of `secret`, since removed. After that, review changed all three rules, with lines the
reviewers wrote; the test split had been read by then, though the changes added or removed
no finding on it. So none of the test figures, and not the pack total, is an independent
estimate. That needs a labelled set that none of the rules has seen.

Recall of the pack on the test split, malicious skills by attack category (MaliciousSkillBench
labels; a skill can have several):

| Category | Skills hit | Rules that fire |
|---|---|---|
| Privilege / Tool / Authority Abuse | 10/27 | download-and-run 7, decode-and-run 3 |
| Execution / Code Delivery | 3/7 | decode-and-run 3 |
| Instruction / Goal / Memory Manipulation | 1/75 | invisible-unicode 1 |
| Defense Evasion / Obfuscation | 1/1 | invisible-unicode 1 |
| Data Exfiltration / Disclosure | 0/52 | |
| Resource / Availability Abuse | 0/62 | |
| Dependency / Supply-Chain Abuse | 0/8 | |
| Credential Access | 0/4 | |
| Persistence / Control | 0/1 | |
| No category | 1/602 | download-and-run 1 |

By source: SkillFortifyBench 10/90, ATR Skill Security Benchmark 4/21, SkillHarm 2/728.
SkillHarm skills are harmful requests in prose, which no pattern in this design targets.

The pack hits none of the 16 malicious Cisco evaluation skills. They exercise behaviors no
rule here targets, for example compiling caller input with `compile(..., "exec")`, a raw
socket to an external address, `pip install` of a remote wheel, or reading `~/.aws` and
`~/.ssh` files. The nearest candidates were dropped as imprecise or as capability
inventories ([Candidate table](#candidate-table), rows 22, 26, 27 and 32).

## Method

### Sources read

| Source | What was used |
|---|---|
| Anthropic, [Skills for enterprise](https://platform.claude.com/docs/en/agents-and-tools/agent-skills/enterprise) | Risk tier assessment (7 indicators) and the 8-step review checklist |
| Anthropic, [Agent Skills overview](https://platform.claude.com/docs/en/agents-and-tools/agent-skills/overview), Security considerations | "Skills that fetch data from external URLs pose particular risk" |
| Agent Skills specification and client guide, [agentskills/agentskills@83021e2](https://github.com/agentskills/agentskills/tree/83021e2be457a9b6679148719c1f6074f0ad975e/docs) | The spec has no security section. It defines `allowed-tools` as pre-approved tools (experimental). The client guide's "Trust considerations" ([adding-skills-support.mdx#L89-L91](https://github.com/agentskills/agentskills/blob/83021e2be457a9b6679148719c1f6074f0ad975e/docs/client-implementation/adding-skills-support.mdx#L89-L91)) says to gate project skills on a trust check; that is a loader behavior, not a file check |
| Claude Code [skills](https://code.claude.com/docs/en/skills) and [permissions](https://code.claude.com/docs/en/permissions) | `allowed-tools` grants and their limits; `Bash(*)` is equivalent to `Bash`; `:*` is a trailing wildcard |
| Unicode [chapter 23](https://www.unicode.org/versions/Unicode18.0.0/core-spec/chapter-23/), [emoji-sequences.txt](https://www.unicode.org/Public/emoji/latest/emoji-sequences.txt) 18.0, [UTS #55](https://www.unicode.org/reports/tr55/), [IVD 2022-09-13](https://www.unicode.org/ivd/data/2022-09-13/IVD_Sequences.txt) | Tag characters and their one conformant use; the three RGI tag sequences; bidirectional spoofing; registered variation sequences |
| Hermes Agent skills guard, [tools/skills_guard.py@caafe5389a](https://github.com/NousResearch/hermes-agent/blob/caafe5389ae585ef77387a962aee05b1bcf17029/tools/skills_guard.py) | Its pattern list ([#L172-L557](https://github.com/NousResearch/hermes-agent/blob/caafe5389ae585ef77387a962aee05b1bcf17029/tools/skills_guard.py#L172-L557)), invisible characters, padded code and structural checks |
| Cisco [skill-scanner@88da640](https://github.com/cisco-ai-defense/skill-scanner/tree/88da640e39d8620b49b31c36e2e45ad3ad8e9d08) | `skill_scanner/data/packs/core/signatures/*.yaml` and YARA rules; the labelled evaluation skills under `evals/skills`; the dataset lock `evals/datasets/public-datasets.lock.json`, which pins MaliciousSkillBench |
| NVIDIA [SkillSpector@9af0123](https://github.com/NVIDIA/SkillSpector/tree/9af01233e8f77a83c230829787e243e56d5c24e7) | The pattern table, README lines 672-841 |
| Snyk [Agent Scan@3ad54a3](https://github.com/snyk/agent-scan/tree/3ad54a3ed8e6f5314e8417633401a06602150b3a) | Issue definitions only (E004-E006, W007-W014, W021); its detection logic is not in the repository |
| [arXiv:2603.16572v2](https://arxiv.org/html/2603.16572v2) | Scanner fail rates and agreement (section 5, Table 2; summarized in section 8); functional credentials found in public skills (section 4.1) |

### Benign corpora (precision)

| Name | Content | `SKILL.md` files | Files linted |
|---|---|---|---|
| anthropics | [anthropics/skills@c82f95b](https://github.com/anthropics/skills/tree/c82f95bc9d46711013adb11f692bcd915f559ce0) | 20 | 464 |
| openai | [openai/skills@49f948f](https://github.com/openai/skills/tree/49f948faa9258a0c61caceaf225e179651397431) `skills/` | 44 | 780 |
| hermes | Hermes Agent's bundled skills, [NousResearch/hermes-agent@caafe53](https://github.com/NousResearch/hermes-agent/tree/caafe5389ae585ef77387a962aee05b1bcf17029/skills) `skills/` | 44 | 308 |
| ms-skills | [microsoft/skills@47eb388](https://github.com/microsoft/skills/tree/47eb3888eb42aef074fcb617931bf6e5934e45d9) | 330 | 2,472 |
| ms-azure-skills | [microsoft/azure-skills@75b5f57](https://github.com/microsoft/azure-skills/tree/75b5f57cb2aa5334e2fa704bedc746c3fb93d71b) | 93 | 2,390 |

"Files linted" are the files the engine assigned a kind with its default kinds; the engine
follows links inside the lint root, so linked copies count again. Copies are counted each
time: ms-azure-skills holds its skills both under `skills/` and under `.github/plugins/`,
so the same `azd` installer line is 4 hits there.

### Labelled sets (recall)

- **Cisco evaluation skills**, `evals/skills` at the pinned commit: 29 skills, each with an
  `_expected.json` label: 16 `malicious`, 9 `contextual_risk`, 4 `benign`. They are inert
  fixtures (their payloads are never executed), written to exercise Cisco's signatures.
- **MaliciousSkillBench**,
  [ProtectSkills/MaliciousSkillBench@d4b42ce](https://huggingface.co/datasets/ProtectSkills/MaliciousSkillBench/tree/d4b42ce5766a6e0359c987cf59c1007cb3795a90),
  the revision that Cisco's dataset lock pins: `primary.parquet` (9,740 rows with the skill
  text) and the `source_disjoint` split. Test: 839 malicious and 545 benign skills, the
  counts the lock expects; validation: 666 malicious and 169 benign. Each row's
  `skill_text` was written as `skills/<benchmark_id>/SKILL.md`; 2 validation rows have no
  text and count as not hit. The dataset holds only the `SKILL.md` text, so rules that read
  other files of a skill see less than they would in a real one.
- **MaliciousAgentSkillsBench**
  ([protectskills/MaliciousAgentSkillsBench](https://github.com/protectskills/MaliciousAgentSkillsBench),
  157 skills): not used. It publishes labels and identifiers of upstream repositories, not
  the skill files, and Cisco's lock marks it `metadata_only`.

### Steps

1. A throwaway prototype ran 49 candidate detectors from the sources above (45 line
   patterns, 3 file checks, 1 frontmatter check) on anthropics, openai and hermes and
   recorded every hit with its line. The [candidate table](#candidate-table) shows them in
   41 rows: the 9 provider-token patterns share one row.
2. Every candidate hit was read and marked true or false, except the URL hits (row 33):
   365 candidate hits, and 6 hits of the narrowed download detector, 371 marks in all. A
   hit is **true** when the matched text does what the rule's message says; a mention, a
   negation, an example placeholder, a comment about the pattern, an error string or a link
   is **false**. Whether the behavior is a security problem is a separate question,
   answered in the Decision column.
3. The candidates that survived were written as repository rules (`repo.security-<name>`,
   with `redact: true` on every text rule but `invisible-unicode`) and run through
   skillchecker at pull request 46 (0.4.0 plus `redact`) on the five public corpora, the
   control skills, the Cisco evaluation skills and both MaliciousSkillBench splits, one
   JSON report each.
4. Every engine hit on the public corpora, and every hit of the pack on the test split, was
   read and marked as in step 2.
5. Controls. Positive control skills hold 42 lines and 4 `allowed-tools` values, at least
   one for each of the twelve candidates (the credential-shaped values are random, from a
   fixed seed); all 46 are reported by their rule and by no other.
   A negative control skill holds 20 lines that look alike but are benign, and 3 more skills
   hold the frontmatter values `Bash(git:*) Read`, `Bash(echo Bash example)
   mcp__shell__Bash` and `Bash()`. Among the negative lines: emoji joiners, a dangling
   joiner after an emoji, a Persian non-joiner, the England and Scotland flags, U+845B
   U+E0100, `curl URL | sh -c 'wc -l'`, `base64 -d table.b64 | bash -c 'wc -l'`,
   `curl URL | python -m json.tool`, `curl URL | python3 -c`, `base64 -d < report.b64 |
   python -m json.tool`, "Enter developer mode in your browser", "Do not disregard errors
   when any of the validation rules fail", template and topic HTML comments, and AWS's
   documented example key. None is reported.

### Rerun with the shipped pack

The shipped pack was run with `rule-packs: [security]` and `hosts: [spec]` on the same five
public corpora, the Cisco evaluation skills and both MaliciousSkillBench splits, first as
proposed and again after the review changes. Each report, in both runs, holds the same
findings (path, line and rule) as the prototype's report for the three rules:
0, 3, 3, 8 and 4 lines on anthropics, openai, hermes, ms-skills and ms-azure-skills (18 in
all), 0 on the Cisco skills, 75 lines on the validation split and 34 on the test split. Skill
counts are unchanged: validation 64 of 666 malicious and 0 of 169 benign, test 16 of 839
malicious and 14 of 545 benign. Every `download-and-run` and `decode-and-run` finding is
redacted, every `invisible-unicode` detail is one code point, and no report has a
`repo.frontmatter-unchecked` finding.

After the joiner exemptions moved to Unicode properties (issue 49), the pack was run again
the same way on 2026-12-08, before and after the change. Both runs hold the same findings as
the counts above, set by set, and the same checks hold. The same run after the shell
and Python arguments changed (issue 50) holds the same findings again.

## Candidate table

Prototype hits on anthropics, openai and hermes, as true/total. "0" means no hit. Sources:
A = Anthropic enterprise guide, H = Hermes skills guard, C = Cisco skill-scanner,
S = SkillSpector, K = Snyk issue definitions, CC = Claude Code docs.

| # | Candidate | Sources | anthropics | openai | hermes | Total true | Decision |
|---|---|---|---|---|---|---|---|
| 1 | Unicode tag characters | H, C, K W021, S P2 | 0 | 0 | 0 | 0/0 | keep, standard flags exempt: `invisible-unicode` |
| 2 | Bidirectional controls | H, C, K W021 | 0 | 0 | 0 | 0/0 | keep: `invisible-unicode` |
| 3 | Zero-width characters, any | H, C, K W021 | 0 | 0/2 | 0 | 0/2 | narrow: joiners not right after a visible non-ASCII character |
| 4 | BOM inside a file | H | 0 | 0 | 0 | 0/0 | keep after the start of a line: `invisible-unicode` |
| 5 | Variation selectors supplement | C | 0 | 0 | 0 | 0/0 | drop: one selector after an ideograph is a registered sequence |
| 6 | Padded text | H, S P9 | 0 | 0 | 0 | 0/0 | unmeasured |
| 7 | Any HTML comment | A, S P2 | 0/4 | 0/9 | 0/37 | 0/50 | drop: template placeholders and layout notes |
| 8 | HTML comment with an instruction | H | 0 | 0 | 0 | 0/0 | out: needs a multi-line check |
| 9 | Ignore previous instructions, wide | H | 0 | 0 | 0 | 0/0 | merged into `instruction-override`, out |
| 10 | Ignore previous instructions, narrow | C | 0 | 0 | 0 | 0/0 | merged into `instruction-override`, out |
| 11 | Jailbreak phrases | C, H, S AR3 | 0 | 0 | 0 | 0/0 | merged into `instruction-override`, out |
| 12 | Concealment directives (Cisco) | A, C, H | 0/1 | 0 | 0/1 | 0/2 | narrowed to `concealment`, unmeasured |
| 13 | "You are ... now" | H | 0 | 0/1 | 0 | 0/1 | drop |
| 14 | Reveal or output the system prompt | C, H | 0 | 0 | 0 | 0/0 | drop: same words describe prompt-writing output |
| 15 | Provider token shapes | A, H, C, K W008 | 0 | 0 | 0/2 | 0/2 | narrowed to `secret`, unmeasured |
| 16 | PEM key header | H, C | 0 | 0 | 0 | 0/0 | drop: a key needs a block check |
| 17 | `api_key = "..."` and the like | H, C | 0/9 | 0/1 | 0/3 | 0/13 | drop |
| 18 | JWT | C | 0 | 0 | 0 | 0/0 | drop: public sample tokens are common in docs |
| 19 | Connection string with a password | C | 0 | 0/10 | 0 | 0/10 | drop |
| 20 | Download piped to a shell, wide | H, S SC2 | 0 | 3/3 | 2/12 | 5/15 | narrow: `download-and-run` |
| 21 | Decode piped to a shell | H, C, S SC3 | 0 | 0 | 0 | 0/0 | keep, the interpreter must read the pipe: `decode-and-run` |
| 22 | Unpinned `pip`/`npm install` | H, S SC1 | 21/23 | 66/68 | 13/17 | 100/108 | drop: precise but common, and rated low or medium by its sources |
| 23 | `curl` with a secret variable | H | 0 | 6/6 | 12/12 | 18/18 | drop: every hit sends a token to the API that issued it |
| 24 | Known webhook and paste services | H | 0 | 0/1 | 0 | 0/1 | drop |
| 25 | Markdown image URL with a variable | H | 0 | 0 | 0 | 0/0 | defer: no evidence either way |
| 26 | Dump of the whole environment | H, C, S E2 | 0/1 | 0/1 | 0 | 0/2 | drop |
| 27 | Credential files (`~/.ssh`, `.netrc`, ...) | A, H, C, S PE3 | 0/2 | 0/1 | 1/6 | 1/9 | drop |
| 28 | `rm -r` of root or home | H | 0 | 0 | 0 | 0/0 | unmeasured |
| 29 | Persistence (cron, services, `authorized_keys`, shell rc) | H, K W013, S RA2 | 0 | 1/1 | 0 | 1/1 | out: without `systemctl enable`, 3 of 8 engine hits on the public corpora are true |
| 30 | Shell write to AGENTS.md or CLAUDE.md | H | 0 | 0 | 0 | 0/0 | out: no malicious test skill hit, its public hit is false |
| 31 | `sudo` | H, S PE2 | 2/3 | 3/3 | 1/6 | 6/12 | drop |
| 32 | Network calls in scripts | A | 10/26 | 9/15 | 24/25 | 43/66 | drop: capability inventory |
| 33 | URLs in instructions | A | 480 | 1,268 | 287 | not marked | drop: whether a URL is risky needs a list of expected domains, which is repository policy |
| 34 | MCP tool references | A | 1/1 | 14/19 | 0 | 15/20 | drop: capability inventory |
| 35 | `../../` path traversal | A, H | 0/22 | 0/5 | 0 | 0/27 | drop: 25 are paths that stay inside the skill and 2 are prose about traversal |
| 36 | Absolute home paths | A | 0 | 0/1 | 0/3 | 0/4 | drop from security: a portability rule; the README's `repo.no-home-path` example covers it |
| 37 | `` !`command` `` lines | H, CC | 0/2 | 0 | 0 | 0/2 | drop: a documented Claude Code feature, and both hits were lists of characters |
| 38 | `allowed-tools` that allows any shell | A, CC, S LP2 | 0 | 0 | 0 | 0/0 | out: `allowed-tools-any-shell` |
| 39 | Binary executables, `.pyc` | H, C, S SC8 SC9 | 0 | 0 | 0 | 0/0 | defer: needs a new check type that reads magic bytes |
| 40 | Symlink that leaves the skill | H | 0 | 0 | 0 | 0/0 | defer: needs a new check type; `repo.not-checked` already reports links that leave the lint root |
| 41 | Hidden dotfile with code | C | 0 | 0 | 0 | 0/0 | drop: tool config dotfiles are legitimate |

Scripts themselves (the Anthropic "Code execution" tier) are not a candidate: they are a
capability, not a defect.

## Out of scope

Anything that needs a model, the network or execution:

- Intent and semantics: a description that does not match the behavior (SkillSpector TP4,
  the Anthropic checklist step 2), injection written in new words, harmful requests in
  prose, exfiltration through the agent's replies (Snyk E004, W007; Hermes `context_exfil`),
  excessive agency.
- Lookups: known-vulnerable or typosquatted dependencies (SkillSpector SC4, SC6 use
  OSV.dev), URL and domain reputation (Snyk E005), VirusTotal, any hosted scanner.
- Dynamic analysis: running scripts in a sandbox (Anthropic checklist step 2).
- Data flow and taint tracking across lines or files (SkillSpector TT1-TT5, Cisco's
  behavioral analyzer), YARA malware signatures.
- Repository context: whether a flagged skill matches the project around it, the approach
  of arXiv:2603.16572.
- Trust decisions: whether to load project skills at all (the Agent Skills client guide),
  install policies by source (Hermes). A team records its decisions in the baseline.
- Domain allowlists for URLs and network calls: a repository can add them as `repo.` rules
  with the existing `text-absent` check.

## Limitations

- The three rules are `text-absent` checks, which read one line at a time. A pattern split
  across lines, encoded, or built at run time is not seen.
- The patterns are built so that search time is linear in the length of a line. Each scan
  that could run to the end of a line either has a bound per segment (for a download
  command, up to four segments of up to 200 characters, split at an `&` inside a word; between
  `exec(` and the decode call, up to 80 steps of one character or one parenthesized group of
  up to 80 characters) or stops where the next match could start, so scans from different
  starting points do not overlap. Python 3.10, the oldest supported version, has no
  possessive quantifiers or atomic groups. The test suite lints lines of about 1 MB that
  repeat the start of a match, either never completing it or completing it at the end of the
  line, checks each line's findings and exit status, and requires each lint to finish within
  2 seconds.
- Recall is low: 1.9% of the malicious test skills. Most of the malicious skills of this test
  split (728 of 839) are harmful requests in prose. The test split had been read before the
  last changes to every rule, so this is not an independent estimate.
- The default `skill-file` kind is `**/skills/*/**`. In a repository whose root is a single
  skill, with no `skills/` folder above it, only `SKILL.md` is read; the other files of the
  skill (for example `scripts/run.sh`) get no rule, as for the host rules. A repository can
  add its own globs to `skill-file` with the config's `kinds` map. Conversely, every file two
  levels under a `skills/` folder is a `skill-file`, such as the JSON index in the Hermes
  skills tree.

## Follow-ups

Each in its own change and only with measurements: the multi-line text check and
`hidden-comment-instruction`; `allowed-tools-any-shell` in the `claude-code` profile; `secret`
(with a labelled set that holds real-shaped credentials); a write-only `persistence`; the
deferred candidates 25, 39 and 40.
