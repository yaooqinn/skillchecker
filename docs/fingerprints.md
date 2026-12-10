# Fingerprints that do not reveal a short secret: design

Status: design; nothing is implemented. Tracks issue #132. The commands below were run with
skillchecker at `a15059a` on 2026-12-10, and the external pages were fetched that day.

## Problem

A finding's fingerprint is the first 16 hex digits of a SHA-256 over the rule id, the path,
the host and an anchor ([`Finding.make`](../src/skillchecker/model.py)). For most findings the
anchor is the stripped text of the finding's line plus its unmasked detail
([`line_anchor`](../src/skillchecker/model.py)). #81 and #133 mask the text a finding quotes,
because "reports leave the repository" (README, "Frontmatter text in findings"). To keep
baseline entries matching, both kept hashing the unmasked text: "Masking does not change a
finding's fingerprint" (same section).

So the fingerprint is a test for the hidden text. When the rest of the line can be guessed,
anyone with the fingerprint can try values for the hidden part offline. A skill with this
frontmatter:

```yaml
---
name: demo
description: Demo skill.
api_pin: 731906
---
```

gives, with `skillchecker lint <root> --hosts spec --format json`, one finding at line 4:
`spec.unknown-key`, message `key not in the specification field table: '***' (7 characters)`,
fingerprint `af3d55e1b5340151`. The message hides the key and never shows the value. A Python
loop that hashes `spec.unknown-key\0.agents/skills/demo/SKILL.md\0spec\0api_pin: NNNNNN\0'api_pin'`
for each 6-digit `NNNNNN` found `731906` after 731,907 tries in 0.60 s on one core. It needed
only the report and a guess of the 7-character key name.

The README lists this under Limitations. This design removes it.

## Design at a glance

- A new fingerprint, v2, hashes only what the finding shows: the rule id, the path, the host
  and the detail as printed (masked where the report masks it), or a fixed part of that
  detail. It never hashes file text the report does not show.
- Findings that look the same in one file are numbered in report order. The fingerprint is
  `<16 hex digits>:<N>`, as GitHub's `primaryLocationLineHash` is. SARIF carries it as
  `partialFingerprints["skillchecker/v2"]`.
- No output prints a v1 fingerprint again. For one minor release, a baseline entry in the v1
  shape (16 hex digits) still matches, and gets a warning that names the fix.
- `skillchecker baseline migrate` rewrites v1 entries to v2 in place and keeps reasons, sizes
  and comments.
- Cost: every fingerprint changes once. An entry binds to what the report shows, so it also
  accepts a finding whose hidden text changed but whose shown detail and order did not.

## Threat

### What an attacker has

- **A report.** The JSON and SARIF formats print the fingerprint with the rule id, the path,
  the host, the line and the masked message (`to_json`, `to_sarif` in
  [`emit.py`](../src/skillchecker/emit.py)). The `text`, `github` and `azure` formats print no
  fingerprint. A report is made to leave the repository: a CI artifact, a SARIF file uploaded
  to a code scanning service, output pasted into an issue.
- **A baseline.** It holds fingerprints, a reason each and optional `id`, `path` and `size`.
  It is committed. When it sits in the same repository as the files, its readers can read the
  secret in the file, so it adds little. It adds exposure when:
  - a shared baseline, named with `--config`, lives in a repository that more people can read
    than the roots it covers;
  - the secret was deleted from the file, or from history, but the entry was kept or is still
    in the history of the baseline;
  - the baseline file is copied somewhere else.

### What the fingerprint reveals

The hashed text is the line, stripped, and the unmasked detail. The attacker knows the rule
id, the path relative to the lint root, the host and the line number from the same report.
The masked message gives the length of the masked text, and its first 4 characters when it
has 12 or more ([`redact`](../src/skillchecker/engine.py)). With that, the attacker can:

- recover a short secret on the line when the rest of the line can be guessed, as above;
- confirm a guess of any length, such as a password from a leaked list;
- tell that a line did not change between two reports, so a secret was not rotated.

The rule id, path and host act as a salt per finding. A table built for one repository is no
use for another, but a search aimed at one finding costs the same.

These findings hash text that the report does not show:

| Findings | Hashed besides rule, path, host | Shown |
|---|---|---|
| Any finding with a line, by default (`Finding.make` with a `(line, detail)` hit) | the line and the detail | the detail |
| Schema findings: unknown keys, keys of a map such as `metadata`, value errors | the line and the key text or path, unmasked | the key masked, or a named path |
| `duplicate-keys`, `field-pattern`, `name-matches-dir` | the line and the key or value, unmasked | masked |
| `text-absent` with `redact: true` (`security.download-and-run`, `security.decode-and-run`) | the line and the match | `'curl***' (52 characters)` |
| `frontmatter-parses`, `repo.frontmatter-unchecked` | the line and PyYAML's full message | a safe message or the place only |
| `links-exist` | the line and the whole link target | the target up to `?` or `#`, or `link N on its line (target not shown)` |
| `repo.link-outside-root` | a SHA-256 of the line, and the link's place on it | as `links-exist` |
| `repo.baseline-reason` | the baseline line and the entry's fingerprint | the entry's fingerprint |

Size limits (`max-lines`, `max-bytes`) hash an empty anchor, and `repo.baseline-unused` and
`repo.baseline-size` hash the entry's fingerprint. They reveal nothing more than the report.

The secret is often not the text a finding masks. In the example, the finding masks the key,
and the secret is the value next to it. Any rule that reports a line can carry a secret in its
hash, also a rule about a named key: a flow mapping puts the whole frontmatter on one line.

### How fast a search is

Each guess is one SHA-256 of about 80 bytes, two compression blocks. The table gives the time
to try every value. On average a search finds the value in half that time. A secret of unknown
length costs at most a factor `a/(a-1)` more for an alphabet of `a` characters, such as 1.11
for digits.

| Secret | Values | Python, 1 core | OpenSSL, 32 processes | 1 GPU (cited rate) | False matches per fingerprint |
|---|---|---|---|---|---|
| 4 digits | 10^4 | 7 ms | under 1 ms | under 1 ms | 5.4e-16 |
| 6 digits | 10^6 | 0.70 s | 9 ms | under 1 ms | 5.4e-14 |
| 8 characters, `a-z0-9` | 2.8e12 | 22.7 days | 6.9 hours | 2.4 minutes | 1.5e-7 |
| 8 characters, `A-Za-z0-9` | 2.2e14 | 4.8 years | 22.1 days | 3.1 hours | 1.2e-5 |
| 12 characters, `A-Za-z0-9`, masked with its first 4 shown | 2.2e14 | 4.8 years | 22.1 days | 3.1 hours | 1.2e-5 |
| 10 characters, `A-Za-z0-9` | 8.4e17 | 18,500 years | 233 years | 1.4 years | 0.045 |
| 16 hex digits | 1.8e19 | 407,000 years | 5,100 years | 30 years | 1 |
| 36 characters, `A-Za-z0-9`, such as the body of a GitHub token | 3.4e64 | out of reach | out of reach | out of reach | 1.8e45 |

How the numbers were made:

- **Python, 1 core: 1,437,092 guesses per second** (measured). The loop above copies a
  `hashlib.sha256` state that holds the fixed prefix, adds the candidate and the suffix, and
  compares the first 16 hex digits: 1,000,000 candidates in 0.70 s. It found the planted
  6-digit value after 731,907 tries in 0.60 s.
- **OpenSSL, 32 processes: 114,318,379 guesses per second** (measured).
  `openssl speed -multi 32 -evp sha256 -bytes 64 -seconds 3` printed 7,316,376.23k bytes per
  second, divided by 64 bytes per message. A 64-byte message is two blocks with padding, as a
  guess is. One process printed 336,345.47k, or 5.3 million guesses per second.
- **1 GPU: 19,450.8 million guesses per second** (not measured here). Hashcat 6.2.6 on an
  NVIDIA RTX 4090 runs mode 1420, `sha256($salt.$pass)`, at `19450.8 MH/s`
  ([benchmark](https://gist.github.com/Chick3nman/32e662a5bb63bc4f51b847bb422222fd)). The
  hashed text also has a suffix after the secret, which mode 1420 does not model, so read this
  column as an order of magnitude. Renting more GPUs divides the time.
- **False matches**: the number of values divided by 2^64, since the fingerprint keeps 64 bits.
  Below about 2^64 values, a match is almost surely the secret. Another finding on the same
  line gives a second 64-bit check.
- **Host**: AMD EPYC 7763, 32 vCPUs, Linux under WSL 2, Python 3.14.9, OpenSSL 3.6.4. The
  rates are for this host and are directional.

A longer fingerprint does not help: the search runs over the secret, not over the hash. A
random secret of up to 8 characters falls within hours on one GPU. A random token of 16 or more
characters from `A-Za-z0-9` is out of reach. The risk is short secrets, such as PINs, short
passwords and short keys of internal services, and any secret on a list the attacker holds.

### A channel outside skillchecker

When a SARIF file is uploaded with GitHub's `upload-sarif` action, the action computes its
own fingerprint from the checkout. `addFingerprints` runs on every upload
([`upload-lib.ts` L647](https://github.com/github/codeql-action/blob/85fbd84f16fa50e45d9220231f4d97196476e3bf/src/upload-lib.ts#L647)).
It sets `primaryLocationLineHash` to a rolling hash of "the first BLOCK_SIZE non-space/tab
characters counted from the start of the line", with `BLOCK_SIZE = 100`, unless the result
already has one ([`fingerprints.ts` L16, L35, L167](https://github.com/github/codeql-action/blob/85fbd84f16fa50e45d9220231f4d97196476e3bf/src/fingerprints.ts#L35)).
That hash is a function of the line's text too. What skillchecker prints cannot change it,
except by setting `primaryLocationLineHash` itself. [Later](#later) has that step.

## What peers do

| Tool | Identity of a finding | Secret text in it | Source |
|---|---|---|---|
| SARIF 2.1.0 | A fingerprint "SHALL ... be the same for all results that are logically identical", and should resist changes "such as ... the line number where a result appears" | Not addressed. Its example puts a prohibited word in `partialFingerprints`: "the tool might set the value of a property in the partialFingerprints object to the prohibited word" | [SARIF 2.1.0](https://docs.oasis-open.org/sarif/sarif/v2.1.0/os/sarif-v2.1.0-os.html), 3.27.16 and Appendix B |
| GitHub code scanning | "Code scanning only uses the `primaryLocationLineHash`." If it is missing, "GitHub attempts to populate the `partialFingerprints` field from the source files" | Yes: the hash covers the line's text | [SARIF support for code scanning](https://docs.github.com/en/code-security/code-scanning/integrating-with-code-scanning/sarif-support-for-code-scanning) |
| CodeQL action | A rolling hash of 100 characters from the line, with a count: `` `${hashValue}:${hashCounts[hashValue]}` `` "so we can disambiguate identical hashes" | Yes | [`fingerprints.ts` L64-L76](https://github.com/github/codeql-action/blob/85fbd84f16fa50e45d9220231f4d97196476e3bf/src/fingerprints.ts#L64-L76) |
| Semgrep | `match_based_id`: a hash of the rule's formula with the matched metavariable values put in, the path and the rule id, plus an index: `code = f"{hashed}_{str(self.match_based_index)}"`. Without a login, the CLI prints `"matchBasedId/v1": "requires login"` | Yes, the matched code | [`rule_match.py` L314-L358](https://github.com/semgrep/semgrep/blob/cab3591b5838867d870dc1c39023dd23b322e5af/cli/src/semgrep/rule_match.py#L314-L358), [`Gated_data.ml`](https://github.com/semgrep/semgrep/blob/cab3591b5838867d870dc1c39023dd23b322e5af/src/osemgrep/reporting/Gated_data.ml), [SARIF snapshot](https://github.com/semgrep/semgrep/blob/cab3591b5838867d870dc1c39023dd23b322e5af/cli/tests/default/e2e/snapshots/test_output/test_output_format/--sarif/results.out#L13-L15) |
| gitleaks | The fingerprint is `` `file:rule-id:start-line` ``, with the commit first in git mode ([`detect.go` L180-L186](https://github.com/gitleaks/gitleaks/blob/5f6ec56cfa6f8c67648d863582c7ae2f206d5c1c/detect/detect.go#L180-L186)). A baseline is a previous report: it matches on `Match` and `Secret` in plain text, or, with `--redact`, on the place and entropy only: `(redact > 0 \|\| (finding.Match == b.Match && finding.Secret == b.Secret))` | No in the fingerprint. The plain report baseline holds the secret | [`detect.go` L712-L717](https://github.com/gitleaks/gitleaks/blob/5f6ec56cfa6f8c67648d863582c7ae2f206d5c1c/detect/detect.go#L712-L717), [`baseline.go` L12-L31](https://github.com/gitleaks/gitleaks/blob/5f6ec56cfa6f8c67648d863582c7ae2f206d5c1c/detect/baseline.go#L12-L31) |
| detect-secrets | `.secrets.baseline` stores `hashed_secret`: `hashlib.sha1(secret.encode('utf-8')).hexdigest()`, with no salt. Its design says "we didn't want the baseline to be the single file that contained all the secrets ... Therefore, we mask the secret by hashing it" | Yes, the same weakness, and a table built once works on every repository | [`potential_secret.py` L70-L72](https://github.com/Yelp/detect-secrets/blob/5e141933554a0b74e7341841f318be21e895339c/detect_secrets/core/potential_secret.py#L70-L72), [`design.md`](https://github.com/Yelp/detect-secrets/blob/5e141933554a0b74e7341841f318be21e895339c/docs/design.md) |

Two patterns follow. Tools that bind an entry to content hash the content, and none of them
keys the hash. gitleaks is the one tool that drops content from matching when it redacts, and
then it matches on the place. Numbering lookalike results in order is common (CodeQL action,
Semgrep).

## Options

Each option is judged against three readers:

- **R**, a reader of a report without the repository;
- **B**, a reader of a baseline without the files: a shared baseline, a deleted secret, a
  copied file;
- **G**, anyone who holds a candidate list and wants to confirm a guess.

### 1. Keep v1 and document it

- **Protects:** none of R, B, G. The README already says so.
- **Cost:** none.

### 2. A longer or slower hash

A full SHA-256 removes false matches but not the search. A slow hash, such as scrypt at 10 ms a
guess, makes the 6-digit search take 2.8 hours on one core, and less in parallel. Lint would
pay the same 10 ms for every finding, and one line can hold thousands of findings (#94).

- **Protects:** none; it slows the search by a constant factor.
- **Cost:** every entry changes; lint gets slower.

### 3. A public salt per repository

A random value in the config or the baseline, hashed into every fingerprint. The rule id, path
and host already act as a salt per finding, so a public salt adds no work to a search aimed at
one repository. If the salt is kept out of the report, it is a key: option 6.

- **Protects:** nothing more than today.

### 4. Mask the finding's own text, then hash the line

Replace the text the finding masks with its masked form and hash the line as before.

- **Protects:** only the masked text. In the example the masked text is the key, and the
  secret is the value beside it, so the search above still works. Other text on the line,
  such as the rest of a flow mapping, stays in the hash.
- **Cost:** masked findings change fingerprint.

### 5. A structural anchor: rule, path, key path and line context

Hash the key path from the frontmatter root and the lines around the finding, not the line.

- **Protects:** only the parts that are not file text. A key path holds keys the file chose,
  which findings mask since such a key "can hold any text, a credential included"
  (CHANGELOG). The lines
  around the finding are file text, as in GitHub's 100-character window. Made safe, this
  option keeps only named keys and shown text: option 8.

### 6. A keyed hash, key in the repository

HMAC-SHA256 over today's input, with a random key from the config (`fingerprint-key`).

- **Protects:** R. Not B when the key sits next to a shared baseline. G only for those
  without the key.
- **Keeps:** the binding to content. An entry stops matching when the hidden text changes.
- **Cost:** every entry changes. Each repository needs a key, `baseline migrate` must write
  one, and a key copied between repositories or leaked reopens the search for every report it
  made. Rotating the key migrates every entry again.

### 7. A keyed hash, key outside the repository

As option 6, with the key in a CI secret or an environment variable.

- **Protects:** R, B and G for everyone without the key.
- **Cost:** it breaks "`lint` does not read your home directory or any environment variable,
  so the same tree gives the same findings on every machine" (README). A developer without the
  key gets other fingerprints, so the baseline does not match on their machine. A lost key
  means a new baseline.

### 8. Hash only what the finding shows (recommended)

The v2 input is the rule id, the path, the host and the detail as printed, or a fixed part of
it. The occurrence number `N` tells lookalike findings apart.

- **Protects:** R, B and G. The fingerprint is a function of the report, so it tells nobody
  anything the report does not.
- **Cost:** every entry changes once. An entry binds to the shown detail and the order. It
  still hides its finding when hidden text changes but the shown detail does not, such as an
  unknown key renamed to another key of the same length, or a `download-and-run` command
  replaced by another that starts with `curl` and has the same length. A new lookalike finding
  above a reviewed one takes the number 1, so the entry hides the new one and the reviewed one
  is reported. A change to how a detail is shown changes the fingerprint, so it needs a
  migration too.

### Summary

| Option | Protects against | Migration cost | Complexity |
|---|---|---|---|
| 1. Keep v1, document it | nothing | none | none |
| 2. Longer or slower hash | nothing; slows a search by a constant | every entry | low; slower lint |
| 3. Public salt | nothing more | every entry | low |
| 4. Mask own text, hash the line | the masked text only | masked findings | low |
| 5. Structural anchor | named parts only; becomes 8 when made safe | every entry | medium |
| 6. HMAC, key in the repository | report readers | every entry; a key per repository; again on rotation | medium |
| 7. HMAC, key outside | report and baseline readers without the key | every entry; a lost key means a new baseline | high; breaks same findings on every machine |
| 8. Hash only what is shown | report readers, baseline readers, guess confirmation | every entry, once, with `baseline migrate` | medium; later removes the line-hash cache |

## Recommendation

Option 8. A fingerprint that hashes only what the report shows cannot reveal what the report
hides, whoever holds it and whatever key leaks. It needs no secret, so the same tree still
gives the same findings on every machine. The rule can be tested on every finding, and
`Finding.make` can stop taking the file's lines, so a new rule cannot hash hidden text by
accident.

The cost is a weaker binding for findings whose subject is masked. The `security` pack says
it is "a lint, not a malware scanner", and that "a determined attacker can split a pattern
across lines or encode it" ([security rules](security-rules.md#principles)). A same-length
substitution in a baselined line is such an attacker, and a pull request still shows the edit.
If a binding to hidden content is ever needed, a keyed content pin can be added to baseline
entries as an option, without changing the v2 fingerprint.

The root cause is that #81 and #133 had to keep fingerprints stable, and the only way was to
hash the unmasked text. With `baseline migrate`, a change to what a finding shows no longer has
to keep its fingerprint.

## Fingerprint v2

- Input: `"\0".join(("v2", rule.id, path, rule.host, anchor))`, UTF-8 with
  `surrogateescape`, where `anchor` is the shown detail. A check may pass a fixed part of its
  shown detail instead; the size limits pass `""` as today, since their count moves.
- Output: the first 16 hex digits of the SHA-256, then `:` and `N`, the 1-based number of the
  finding among the findings of its root with the same 16 hex digits, in report order. Findings
  on one line keep the order in which the checks yield them, as `sorted` is stable.
- A host named twice in `--hosts` is dropped from the list before the run. Today
  `dict.fromkeys(found)` in `cli.py` removes its duplicate findings. That keeps two lookalike
  findings on one line apart only by their v1 fingerprints, which v2 does not have before
  numbering.
- The baselines' own findings hash the shown entry fingerprint and are numbered among
  themselves.
- The baseline schema accepts `^[0-9a-f]{16}(:[1-9][0-9]*)?$`. The shape tells v1 from v2, so
  no version key is needed.
- SARIF: `partialFingerprints` holds `skillchecker/v2` only.

## Migration

### The release that ships v2

- Every output prints v2. No output prints v1.
- A baseline entry in the v1 shape still hides its finding: when a baseline has v1 entries, the
  run also computes each finding's v1 fingerprint, and never prints it.
- Each v1 entry gets a warning, `repo.baseline-old-fingerprint`, at its line: "baseline entry
  uses a fingerprint that hashes file text; run `skillchecker baseline migrate`". A warning
  does not fail a default run, so an upgrade, such as a Dependabot pull request, stays green.
  The rule id is reserved with the other built-in ids (#161).
- `repo.baseline-unused` and `repo.baseline-size` work for both shapes.

### `skillchecker baseline migrate`

```text
skillchecker baseline migrate [--config FILE] [--hosts H] PATH...
```

- It takes the same roots, config and hosts as `lint` and runs the same checks. For each
  baseline those runs read, it maps each v1 entry to the v2 fingerprints of the findings whose
  v1 fingerprint equals it.
- It rewrites the `fingerprint` scalar of each entry in place and leaves every other byte of
  the file alone: comments, order, `reason`, `size` and notes. The reader already parses the
  nodes to record where each entry starts (`_ItemMarks` in
  [`baseline.py`](../src/skillchecker/baseline.py)); the same parse gives each scalar's start
  and end. The text is written to a temporary file that replaces the old one.
- A v1 entry that hides two findings today, such as two copies of a line in one file, becomes
  one entry per finding, each with the same reason and size, since v2 numbers them.
- An entry that matches no finding in this run is left as it is and listed, with its line. An
  entry written as a YAML alias is listed, not rewritten.
- It is idempotent: v2 entries are skipped, so a second run changes nothing.
- Exit code `0` when no v1 entry is left, `1` when some are, `2` for bad input. It prints one
  line per changed or listed entry.
- Run it with the hosts the config names. An entry for a host left out of `--hosts` matches no
  finding and stays v1.

### The release after

v1 matching, the warning and `baseline migrate` are removed. A v1 entry then fails the
baseline schema with a message that names the last release that migrates it. `LineAnchor`,
`hashing_lines_once` and the line-hash cache of #130 go with them, since no fingerprint hashes
a line.

### What a user must know

- Run `skillchecker baseline migrate` once, after the upgrade, and commit the baseline.
- Git history keeps the v1 fingerprints. If a baselined line ever held a secret, treat the
  secret as exposed and rotate it; the file's own history holds it anyway.
- Fingerprints taken from old reports do not match new ones.
- On GitHub, alerts are tracked by `primaryLocationLineHash`, not by `skillchecker/v1`, so the
  new key does not reopen alerts there. Whether Azure DevOps Advanced Security reads
  `partialFingerprints` was not checked.

## Tests

- **A short token cannot be recovered.** For each finding type in the table under
  [What the fingerprint reveals](#what-the-fingerprint-reveals), lint a tree with a 6-digit
  token on the finding's line, then the same tree with 20 other tokens. Every run gives the
  same fingerprints. So trying candidates against a report finds all or none of them, never
  the token alone.
- **The fingerprint is a function of the report.** For every finding of `tests/fixtures/repo`,
  the fingerprint equals v2 recomputed from the rule id, path, host and printed detail, and the
  number recomputed from the report's order.
- **Lookalikes are numbered.** Two unknown keys of the same length in one file give `:1` and
  `:2`; a third added above takes `:1`. YAML's `1` and `'1'` (#144) still give two
  fingerprints.
- **Dual matching.** A v1 entry hides its finding, gets one `repo.baseline-old-fingerprint`
  warning, and no output holds its value except the baseline's own findings.
- **Migrate.** A baseline with comments, a `size`, an alias, an entry for two copies of a line
  and an unused entry: after one run, the bytes outside the changed scalars are unchanged, the
  two copies have two entries, the alias and the unused entry are listed, and a second run
  changes nothing. The migrated baseline hides the same findings as the old one.
- The pinned fingerprint values in `tests/test_baseline.py`, `tests/test_cli.py` and
  `tests/test_rules.py` (56 literal 16-hex-digit strings, counted with
  `grep -oE "['\"][0-9a-f]{16}['\"]" tests/*.py | wc -l`) are updated to v2, and each test that
  pinned "fingerprint does not change" keeps its intent: the v2 value does not change.

## Delivery

Each step works and is tested on its own; steps 1 and 2 ship in one release.

1. **v2 fingerprints with v1 matching.** `Finding.make` hashes the shown detail; numbering after
   the run; v2 in JSON and SARIF; the schema accepts both shapes; v1 is computed only to match
   v1 entries; `repo.baseline-old-fingerprint`. README (Baseline, Frontmatter text in findings,
   the Limitations entry goes), `docs/security-rules.md` (Redaction) and a CHANGELOG entry that
   says every fingerprint changes. Tests above, except migrate.
2. **`skillchecker baseline migrate`.** The command, its tests and a README section. The
   CHANGELOG entry tells users to run it.
3. **Next minor release: drop v1.** Remove v1 matching, the warning, the command, `LineAnchor`
   and the line-hash cache. A v1 entry is a schema error that names the command's last
   release.

## Later

- Set `primaryLocationLineHash` in SARIF to the v2 fingerprint, so GitHub's uploader does not
  hash the line. The uploader keeps a value it finds and logs a warning when its own differs
  ([`fingerprints.ts` L164-L172](https://github.com/github/codeql-action/blob/85fbd84f16fa50e45d9220231f4d97196476e3bf/src/fingerprints.ts#L164-L172)).
  How GitHub tracks alerts with a value that ignores line edits needs a test upload first.
- A keyed content pin per baseline entry (option 6, opt-in), if a substitution that v2 cannot
  see is reported.

## Out of scope

- Text a finding shows today. #81 and #133 decide that; this design hashes what they show.
- The model commands (`eval trigger`, `security --judge`), which print no fingerprints.
