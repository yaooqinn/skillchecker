# Fingerprints that do not reveal a short secret: design

Status: accepted (option 8). [Delivery](#delivery) steps 1 and 2, v2 fingerprints with v1
matching and `skillchecker baseline migrate`, shipped in 0.9.0 to 0.9.2; step 3, which drops
them, is implemented for 0.10.0. Tracks issue #132. The commands below were run with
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
only the report, the path in it without the root, and a guess of the 7-character key name.

The README lists this under Limitations. This design removes it.

## Design at a glance

- A new fingerprint, v2, hashes the rule id, the path, the host and an anchor that holds no
  file text the finding's message does not show: the detail as printed, masked where the
  report masks it, or a fixed text.
- Findings with the same hash in one root are numbered in order, as GitHub's
  `primaryLocationLineHash` and Semgrep's `match_based_id` add a count. The fingerprint is
  `<16 hex digits>-<N>`. SARIF carries it as `partialFingerprints["skillchecker/v2"]`.
- No report prints a v1 fingerprint again. For one minor release, a baseline entry in the v1
  shape (16 hex digits) still matches, and gets a warning that names the fix.
- `skillchecker baseline migrate` rewrites v1 entries to v2. It rewrites an entry only when the
  new values hide exactly the findings the old value hid, and lists the rest.
- Cost: every fingerprint changes once. An entry binds to what the report shows, so it also
  accepts a finding whose hidden text changed while the shown detail and the order did not.
  One entry no longer covers two identical copies of a line.

## Threat

### What an attacker has

- **A report.** The JSON and SARIF formats print the fingerprint with the rule id, the path
  (with the root as given in front), the host, the line and the masked message (`to_json`,
  `to_sarif` in [`emit.py`](../src/skillchecker/emit.py)). The `text`, `github` and `azure`
  formats print no fingerprint field, but the messages of the baseline's own findings hold
  entry fingerprints in every format (`Baseline.reports` in
  [`baseline.py`](../src/skillchecker/baseline.py)). A report is made to leave the
  repository: a CI log or artifact, a SARIF file uploaded to a code scanning service, output
  pasted into an issue.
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
id, the host and the line number from the same report, and the hashed path once the root is
taken off the printed one. The masked message gives the length of the masked text, and its
first 4 characters when it has 12 or more ([`redact`](../src/skillchecker/engine.py)). With
that, the attacker can:

- recover a short secret on the line when the rest of the line can be guessed, as above;
- confirm a guess of any length, such as a password from a leaked list;
- see that a finding's stripped line text is the same in two reports, which suggests that a
  secret on it was not rotated.

The rule id, path and host act as a salt per finding. A search done for one repository
serves another only when the rule, path, host and the rest of the line are the same, as in
copies of one template. A search aimed at one finding costs the same as without them.

These findings hash text that the report does not show:

| Findings | Hashed besides rule, path, host | Shown |
|---|---|---|
| Any finding with a line, by default (a `(line, detail)` hit, `required` included) | the line and the detail | the detail |
| Schema findings other than `required` | the line, the path with the keys the file chose unmasked (typed for #144), and the keyword | the path, masked whole when it holds a key the file chose, and the keyword |
| `duplicate-keys`, `field-pattern`, `name-matches-dir` | the line and the key or value, unmasked | masked |
| `text-absent` with `redact: true` (`security.download-and-run`, `security.decode-and-run`) | the line and the match | `'curl***' (52 characters)` |
| `frontmatter-parses`, `repo.frontmatter-unchecked` | the line and the parser's own message (`problem`), and for the second the hosts | a message from a fixed safe set or the place only, nothing for a rule with `redact: true`, and the hosts |
| `links-exist` | the line and the whole link target | the target up to `?` or `#`, or `link N on its line (target not shown)` |
| `repo.link-outside-root` | a SHA-256 of the line, and the link's place on it | as `links-exist` |
| `repo.baseline-reason` | the baseline line and the entry's fingerprint | the entry's fingerprint |

Size limits (`max-lines`, `max-bytes`) hash an empty anchor, and `repo.baseline-unused` and
`repo.baseline-size` hash the entry's fingerprint. They hash no file text.

The secret is often not the text a finding masks. In the example, the finding masks the key,
and the secret is the value next to it. Any rule that reports a line can carry a secret in its
hash, also a rule about a named key: a flow mapping puts the whole frontmatter on one line.

### How fast a search is

The table gives the time to try every value, for a search that knows the rest of the hashed
text. On average the value turns up in half that time. A secret of unknown length costs at
most a factor `a/(a-1)` more for an alphabet of `a` characters, such as 1.11 for digits. Any
other unknown part, such as a key name or the spelling of the rest of the line, multiplies the
work by its number of candidates.

| Secret | Values | Python, 1 core | OpenSSL, 32 processes | 1 GPU (cited rate) | False matches per fingerprint |
|---|---|---|---|---|---|
| 4 digits | 10^4 | 7 ms | under 1 ms | under 1 ms | 5.4e-16 |
| 6 digits | 10^6 | 0.70 s | 9 ms | under 1 ms | 5.4e-14 |
| 8 characters, `a-z0-9` | 2.8e12 | 22.7 days | 6.9 hours | 2.4 minutes | 1.5e-7 |
| 8 characters, `A-Za-z0-9` | 2.2e14 | 4.8 years | 22.1 days | 3.1 hours | 1.2e-5 |
| 12 characters, `A-Za-z0-9`, masked with its first 4 shown | 2.2e14 | 4.8 years | 22.1 days | 3.1 hours | 1.2e-5 |
| 10 characters, `A-Za-z0-9` | 8.4e17 | 18,500 years | 233 years | 1.4 years | 0.045 |
| 16 hex digits | 1.8e19 | 407,000 years | 5,100 years | 30 years | 1 |
| 30 characters, `A-Za-z0-9`: the random part of a GitHub token | 5.9e53 | out of reach | out of reach | 9.6e35 years | 3.2e34 |

How the numbers were made:

- **Python, 1 core: 1,437,092 guesses per second** (measured). This is the whole guess: the
  loop above copies a `hashlib.sha256` state that holds the fixed prefix, adds the candidate
  and the suffix, and compares the first 16 hex digits. 1,000,000 candidates took 0.70 s. The
  hashed text of the example is 76 bytes, two SHA-256 blocks.
- **OpenSSL, 32 processes: 114,318,379 digests per second** (measured).
  `openssl speed -multi 32 -evp sha256 -bytes 64 -seconds 3` printed 7,316,376.23k bytes per
  second, divided by 64 bytes per message. A 64-byte message is two blocks with padding, as the
  example is. This counts digests only, not making candidates or comparing, so it is an upper
  bound on guesses. One process printed 336,345.47k, or 5.3 million digests per second.
- **1 GPU: 19,450.8 million digests per second** (not measured here). Hashcat 6.2.6 on an
  NVIDIA RTX 4090 runs mode 1420, `sha256($salt.$pass)`, at `19450.8 MH/s`
  ([benchmark](https://gist.github.com/Chick3nman/32e662a5bb63bc4f51b847bb422222fd)). The
  benchmark notes that "using optimized kernel code limits the maximum supported password
  length", and mode 1420 has no suffix after the secret, which the hashed text has. Read this
  column as an order of magnitude for a purpose-built kernel. Renting more GPUs divides the
  time.
- **Longer input**: a line that needs more blocks is slower in proportion, and
  `repo.link-outside-root` hashes twice (the line, then the anchor).
- **False matches**: the number of values divided by 2^64, since the fingerprint keeps 64 bits.
  When that is far below 1, a match is almost surely the secret; at 2^63 values a false match
  comes up with a probability of 1 - e^-0.5, about 39%. A finding of another rule or detail on
  the same line hashes a different text, so it gives an independent 64-bit check.
- **GitHub token**: "A 32 bit checksum in the last 6 digits of each token"
  ([GitHub blog](https://github.blog/engineering/platform-security/behind-githubs-new-authentication-token-formats/)),
  so 30 of the characters after the prefix are random.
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
characters counted from the start of the line", with `BLOCK_SIZE = 100`, so the window runs on
into the lines below
([`fingerprints.ts` L16, L35](https://github.com/github/codeql-action/blob/85fbd84f16fa50e45d9220231f4d97196476e3bf/src/fingerprints.ts#L35)).
That hash is a function of the file's text too. skillchecker cannot stop it by setting the
value itself: the action still hashes the file, and when its value differs from the one in the
SARIF it logs both, with the file and line
([`fingerprints.ts` L164-L172](https://github.com/github/codeql-action/blob/85fbd84f16fa50e45d9220231f4d97196476e3bf/src/fingerprints.ts#L164-L172)).
The README should say this under Limitations for users who upload SARIF to GitHub.

## What peers do

| Tool | Identity of a finding | Secret text in it | Source |
|---|---|---|---|
| SARIF 2.1.0 | `fingerprints` "SHALL , to the extent that it is feasible, be the same for all results that are logically identical", resistant to changes "such as ... the line number where a result appears". Appendix B: a tool "SHOULD NOT include in partialFingerprints information that a result management system could deduce from other information in the SARIF file" | Not addressed. Its example puts the prohibited word itself in `partialFingerprints`: "the tool might set the value of a property in the partialFingerprints object to the prohibited word" | [SARIF 2.1.0](https://docs.oasis-open.org/sarif/sarif/v2.1.0/os/sarif-v2.1.0-os.html), 3.27.16, 3.27.17 and Appendix B |
| GitHub code scanning | "Code scanning only uses the `primaryLocationLineHash`." If it is missing, "GitHub attempts to populate the `partialFingerprints` field from the source files" | Yes: the hash covers the file's text | [SARIF support for code scanning](https://docs.github.com/en/code-security/code-scanning/integrating-with-code-scanning/sarif-support-for-code-scanning) |
| CodeQL action | A rolling hash of 100 characters from the start of the line, as unpadded hex, with a count: `` `${hashValue}:${hashCounts[hashValue]}` ``, "so we can disambiguate identical hashes" | Yes | [`fingerprints.ts` L64-L76](https://github.com/github/codeql-action/blob/85fbd84f16fa50e45d9220231f4d97196476e3bf/src/fingerprints.ts#L64-L76) |
| Semgrep | `match_based_id`: a hash of the rule's formula with the matched metavariable values put in, the path and the rule id, plus an index: `code = f"{hashed}_{str(self.match_based_index)}"`. Without a login, the CLI prints `"matchBasedId/v1": "requires login"` | Yes, the matched code | [`rule_match.py` L314-L358](https://github.com/semgrep/semgrep/blob/cab3591b5838867d870dc1c39023dd23b322e5af/cli/src/semgrep/rule_match.py#L314-L358), [`Gated_data.ml`](https://github.com/semgrep/semgrep/blob/cab3591b5838867d870dc1c39023dd23b322e5af/src/osemgrep/reporting/Gated_data.ml), [SARIF snapshot](https://github.com/semgrep/semgrep/blob/cab3591b5838867d870dc1c39023dd23b322e5af/cli/tests/default/e2e/snapshots/test_output/test_output_format/--sarif/results.out#L13-L15) |
| gitleaks | The ignore-file fingerprint is `` `file:rule-id:start-line` ``, with the commit first in git mode. A baseline is a previous report, compared field by field: rule, description, file, commit and its metadata, coordinates, entropy, and `Match` and `Secret` in plain text unless `--redact` is set: `(redact > 0 \|\| (finding.Match == b.Match && finding.Secret == b.Secret))` | Not in the fingerprint. A baseline made without `--redact` holds the secret | [`detect.go` L180-L186](https://github.com/gitleaks/gitleaks/blob/5f6ec56cfa6f8c67648d863582c7ae2f206d5c1c/detect/detect.go#L180-L186), [`detect.go` L712-L717](https://github.com/gitleaks/gitleaks/blob/5f6ec56cfa6f8c67648d863582c7ae2f206d5c1c/detect/detect.go#L712-L717), [`baseline.go` L12-L31](https://github.com/gitleaks/gitleaks/blob/5f6ec56cfa6f8c67648d863582c7ae2f206d5c1c/detect/baseline.go#L12-L31) |
| detect-secrets | `.secrets.baseline` stores `hashed_secret`: `hashlib.sha1(secret.encode('utf-8')).hexdigest()`, with no salt. Its design says "we didn't want the baseline to be the single file that contained all the secrets ... Therefore, we mask the secret by hashing it" | Yes, the same weakness, and one search serves every repository | [`potential_secret.py` L70-L72](https://github.com/Yelp/detect-secrets/blob/5e141933554a0b74e7341841f318be21e895339c/detect_secrets/core/potential_secret.py#L70-L72), [`design.md`](https://github.com/Yelp/detect-secrets/blob/5e141933554a0b74e7341841f318be21e895339c/docs/design.md) |

Three patterns follow. Tools that bind an entry to content hash the content, and none of them
keys the hash. gitleaks, when it redacts, stops comparing the secret and compares the other
fields, the place included. Numbering lookalike results in order is common (CodeQL action,
Semgrep).

## Options

Each option is judged against three readers:

- **R**, a reader of a report without the repository;
- **B**, a reader of a baseline without the files or the report: a shared baseline, a deleted
  secret, a copied file;
- **G**, anyone who holds a candidate list and wants to confirm a guess.

"Key" below means a value the reader does not have. A value in a file the reader can read is
no key to that reader.

### 1. Keep v1 and document it

- **Protects:** none of R, B, G. The README already says so.
- **Cost:** none.

### 2. A longer or slower hash

A full SHA-256 removes false matches but not the search. A slow hash, such as scrypt at 10 ms a
guess, makes the 6-digit search take 2.8 hours on one core, and less in parallel. Lint would
pay the same 10 ms for every finding, and one line can hold thousands of findings (#94).

- **Protects:** none; it slows the search by a constant factor.
- **Cost:** every entry changes; lint gets slower.

### 3. A salt per repository

A random value in the config or the baseline, hashed into every fingerprint. The rule id, path
and host already act as a salt per finding. To R the salt is a key only while R cannot read the
config, which is the same condition as for option 6. To B it is no key when it sits next to the
baseline.

- **Protects:** R without the config; not B; G only without the config.
- **Cost:** as option 6.

### 4. Mask the finding's own text, then hash the line

Replace the text the finding masks with its masked form, in the line and in the detail (a
`redact` match is passed twice today), and hash as before.

- **Protects:** only the masked text. In the example the masked text is the key, and the
  secret is the value beside it, so the search above still works. Other text on the line,
  such as the rest of a flow mapping, stays in the hash.
- **Cost:** masked findings change fingerprint.

### 5. A structural anchor: rule, path, key path and line context

Hash the key path from the frontmatter root and the lines around the finding, not the line.

- **Protects:** only the parts that are not file text. A key path holds keys the file chose,
  which findings mask since such a key "can hold any text, a credential included"
  (CHANGELOG). The lines around the finding are file text, as in GitHub's 100-character
  window. Made safe, this option keeps only named keys and shown text: option 8.

### 6. A keyed hash, key in the repository

HMAC-SHA256 over today's input, with a random key from the config (`fingerprint-key`).

- **Protects:** R without the config. Not B when the key sits next to a shared baseline. G
  only for those without the key.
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

The v2 anchor is the detail as printed, or a fixed text. The number `N` tells lookalike
findings apart.

- **Protects:** R and G learn nothing the report does not show. B learns at most what a report
  would show for that finding: for a masked text, its length and first 4 characters; for a
  `text-absent` rule without `redact`, the match itself, which the README already tells rule
  authors to avoid when a match can be a credential.
- **Cost:** every entry changes once. An entry binds to the shown detail and the order. It
  still hides its finding when hidden text changes but the shown detail does not, such as an
  unknown key renamed to another key of the same length, or a `download-and-run` command
  replaced by another that starts with `curl` and has the same length. A new lookalike finding
  above a reviewed one takes the number 1, so the entry hides the new one and the reviewed one
  is reported. With `--config` and several roots, an entry also hides a lookalike at the same
  relative path in another root. A change to how a detail is shown changes the fingerprint,
  so it needs a migration too.

### 9. Rule, path, host and number only

No detail: the `N`th finding of a rule in a file.

- **Protects:** R, B and G.
- **Cost:** every entry changes once, and an entry binds more loosely than in option 8. Fixing
  one unknown key and adding another moves the entry to the new one, and a shown detail that
  tells findings apart (a named field, a link path, a count) no longer counts.

### 10. Rule, path, host, line number and place on the line

- **Protects:** R, B and G.
- **Cost:** an entry stops matching when a line is added above its finding, which the README
  promises it does not ("an entry still matches after edits above it").

### Summary

| Option | Protects against | Migration cost | Complexity |
|---|---|---|---|
| 1. Keep v1, document it | nothing | none | none |
| 2. Longer or slower hash | nothing; slows a search by a constant | every entry | low; slower lint |
| 3. Salt per repository | report readers without the config | every entry | low |
| 4. Mask own text, hash the line | the masked text only | masked findings | low |
| 5. Structural anchor | named parts only; becomes 8 when made safe | every entry | medium |
| 6. HMAC, key in the repository | report readers without the config | every entry; a key per repository; again on rotation | medium |
| 7. HMAC, key outside | report and baseline readers without the key | every entry; a lost key means a new baseline | high; breaks same findings on every machine |
| 8. Hash only what is shown | report readers; baseline readers beyond what a report shows; guess confirmation | every entry, once, with `baseline migrate` | medium |
| 9. Rule, path, host, number | all three | every entry, once | low; loosest binding |
| 10. Line number | all three | every entry, and again at every edit above | low; breaks line-shift stability |

## Recommendation

Option 8. A fingerprint that hashes only what the report shows tells its holder nothing the
report would not, and it needs no secret, so the same tree still gives the same findings on
every machine. It keeps what option 9 drops: a shown detail such as a named field or a link
path still tells findings apart. It can be tested as a property of the whole output: changing
hidden text changes no byte of any report, but for whether two findings on one line are one
(see De-duplication under [Fingerprint v2](#fingerprint-v2)).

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

- **Input:** `"\0".join(("v2", rule.id, path, rule.host, anchor))`, encoded as `Finding.make`
  encodes today: UTF-8 with `surrogateescape`, or, when that fails, `0xFF` and UTF-8 with
  `surrogatepass`. A shown detail can hold a lone surrogate, such as a key `"\uD800"` that a
  schema names.
- **Anchor:** the detail as the check yields it for the message. A check passes a fixed text
  instead when its detail moves with edits that leave the finding the same: the size limits
  pass `""`, as today. It also passes one when its detail lists data the tool owns that is
  incidental to the finding: an `in-root` rule's finding lists the profile's roots, or the
  folder the host's scan skips, and a release corrects the roots as it learns how a host loads
  files (#219 added a root's own `SKILL.md` to Codex and Hermes), which leaves the finding the
  same. So an `in-root` finding hashes `not in a root`, and a change to a shipped profile's
  roots moves no `in-root` fingerprint (#232). A file gets at most one finding of such a rule,
  so no detail is needed to tell findings apart. Likewise, from 0.10.0, a `field-max-length`
  finding shows the profile's limit after the measured length, such as `61 characters, limit
  60`, but hashes only `61 characters`: a release that follows a host's new limit leaves a
  finding over both limits the same (#235). Other details that show profile data are hashed
  as shown, and move when a release changes that data: they name what the finding is about,
  such as `sibling-absent`'s file, `field-true`'s field or a schema keyword. The other size
  limits show theirs too, but hash no detail, as above. Some details show a constant of the
  tool's own code, not of a profile: `repo.not-checked`'s `over 1 MiB`, and the parse errors
  `nesting deeper than 100 levels`, `frontmatter nests deeper than 100 levels` and
  `frontmatter expands to over 10,000 nodes through aliases` (`frontmatter-parses` without
  `redact`). They are hashed as shown, so a release that changes one of these constants moves
  the fingerprints of findings that still exceed it. From 0.10.0,
  `repo.frontmatter-unchecked` hashes `frontmatter not checked`, not its detail, the parse
  error and the hosts that lost their checks (#260). The hosts are the run's selection in the
  order `--hosts` gives, so `--hosts codex,vscode` and `--hosts vscode,codex` gave one finding
  two fingerprints, and which hosts load the file follows the profiles' roots, so a release
  that changed them moved it. Neither is in the file. The parse error is dropped too: its shown
  form can hold the line number (`YAML error at line 3, column 7`), and a file whose frontmatter
  does not parse is the finding, whichever error it is, so an entry still matches when the
  error changes. Two parsers that fail on one file differently give a finding each, such as
  `text` for VS Code's instructions kind and PyYAML for a repository rule on the same file, so
  two can share a line and the 16 hex digits; they are numbered by line, then by the error as
  shown, then by the parser's name (`pyyaml`, `strictyaml`, `text`), not in the hosts' order. A
  host that a new root makes load the file can add such a second finding, which, as any new
  lookalike, can take the number of the first.
  Text added to a message after the fingerprint is made, such as ` (baseline size 648)`, is
  not hashed, as today. No anchor holds file text the message does not show.
- **Path:** the path v1 hashes: from the lint root, and for the baseline's own findings from
  the config's directory (#146). The printed path has the root in front.
- **De-duplication:** as today, two findings equal in every field are one. The comparison uses
  the unmasked detail, kept in memory and never printed or put into a fingerprint (from 0.10.0
  as a SHA-256 digest, so a finding holds no copy of a detail its message hides). So
  `[x](missing.md) [x](missing.md)` on one line stays one finding, as it is on `main`; a host
  named twice, in `--hosts` or in `hosts:`, still gives each finding once, with the same
  message; and two masked keys of one length on one line stay two (#133). From 0.10.0,
  `repo.frontmatter-unchecked` compares its detail as shown: two of its findings in one file
  name different hosts, unless a host profile is itself named `repo`, the name it gives
  repository rules. From 0.11.0, the unmasked detail of a finding about a key path, a schema
  finding (`required` included) or `duplicate-keys`, names the path by each key's type and
  text, not by the keys joined with dots, and a schema finding names each key as the file
  wrote it, not as a schema's `properties` did (`true` there matches the file's `1`). So each
  of these gives a finding of its own on one line: a key that fails `propertyNames`, or that
  `required` misses, under two parents (#168), two paths that read alike once joined, such as
  `a` > `b.c` and `a.b` > `c`, and keys `1` and `'1'`, also next to or below a null key
  (#144, #189). Two schema findings at different key paths are two, a null key included: from
  0.11.0 a path through a null key holds it, where the validator left it out, so
  `owners: {null: {x: 0}, x: 0}` gives `owners` > null > `x` and `owners` > `x` a finding each,
  and the shown path names the null key `None`, as it names keys `1` and `'1'` both `1` (#283).
  Comparing unmasked text has a cost: whether two findings on one line are one shows whether
  their hidden texts are equal, though not what they are (#188). `[x](missing.md?q=one)
  [y](missing.md?q=one)` gives one finding and `[x](missing.md?q=one) [y](missing.md?q=two)`
  two, both `link: 'missing.md'`; a key written three times in one flow mapping gives one
  `duplicate-keys` finding, and two keys of one length written twice each give two. Each such
  pair tells its reader one bit, and no value can be recovered from it. The two other ways
  cost more: numbering every occurrence gives the identical links above two findings, and
  comparing only what is shown makes two masked keys of one length one finding, which #133
  rejected.
- **Number:** after de-duplication and before a baseline hides anything, the findings of one
  root are grouped by their 16 hex digits. Members of a group share the rule, path and host, so
  each group is numbered from 1 by line, and by the order the checks yield them on one line.
  The baseline's own findings are numbered once per baseline, not per root.
- **Format:** `<16 hex digits>-<N>`. Not `:`, as GitHub writes it: YAML 1.1 reads
  `1234567890123456:1` as a base-60 integer, and `config.parse_yaml` returns
  `74074073407407361` for it. It returns a string for `1234567890123456-1` and
  `0000000000000000-1`. (A v1 fingerprint of 16 decimal digits, written without quotes, is
  read as an integer today.)
- **Schema:** `"pattern": "^[0-9a-f]{16}-[1-9][0-9]*$"` from 0.10.0. 0.9.0 to 0.9.2 accepted
  `^[0-9a-f]{16}(-[1-9][0-9]*)?$`, where the shape told v1 from v2, so no version key is
  needed. Python's `re` lets `$` match before a final newline, so the reader also rejects a
  value that ends with one.
- **SARIF:** `partialFingerprints` holds `skillchecker/v2` only. SARIF's Appendix B advises
  against partial fingerprints that a consumer could deduce from the rest of the file, which v2
  mostly is. It stays because it is the value users copy into a baseline; GitHub uses only
  `primaryLocationLineHash`.

## Migration

### The release that ships v2

- The fingerprint fields of JSON and SARIF hold v2.
- **Matching:** when a baseline holds v1 entries, the run also computes each finding's v1
  fingerprint in memory. A finding's entries are those equal to its v1 or its v2 value, and
  today's rules apply to that set unchanged: an entry without a reason hides nothing; a
  reviewed entry without a `size` hides the finding at any size; otherwise the largest `size`
  counts; a `size` hides only a size-limit finding. The sizes `repo.baseline-size` reports are
  gathered under both values, across every root that reads the baseline.
- **v1 of a location finding:** 0.8.0 hashed an `in-root` finding's message detail, `roots`
  and the profile's roots, with no line. The v1 value of a finding that lists the roots hashes
  that text with the roots each shipped `in-root` rule had in 0.8.0, kept as a constant, so a
  0.8.0 entry for a shipped rule keeps hiding its finding in the 0.9 releases whatever roots
  the profile has then (#232). Any other `in-root` rule, in a profile in `host-dirs` or in the
  config's `rules`, hashes its own roots, as 0.8.0 did, so its entries stop matching when the
  user changes those roots. 0.8.0 skipped no folder, so it did not report a file in a folder the
  host's scan skips: the v1 value of such a finding hashes its detail, which matches no 0.8.0
  entry.
- **The baseline's own findings:** for a v2 entry they print and hash its value, as today. For
  a v1 entry, `repo.baseline-reason`, `repo.baseline-unused` and `repo.baseline-size` name the
  entry by its position (`entry 3`) at its line, and hash that position, not the value. A v1
  value is a test for the hidden text, and so is any hash of it.
- **Warning:** each v1 entry also gets `repo.baseline-old-fingerprint` (warning) at its line:
  "baseline entry uses a fingerprint that hashes file text; run `skillchecker baseline
  migrate`". It does not fail a default run, so an upgrade, such as a Dependabot pull request,
  stays green; `--fail-on warning` or `info` fails until the baseline is migrated. The rule id
  is reserved with the other built-in ids (#161).
- **Mixed versions:** older releases reject a v2 entry (`"pattern": "^[0-9a-f]{16}$"` in
  `meta.schema.json`). A baseline that several projects share with different skillchecker
  versions is migrated after all of them upgrade.

### `skillchecker baseline migrate`

```text
skillchecker baseline migrate [--config FILE] [--hosts H] PATH...
```

- It takes the same roots, config and hosts as `lint` and runs the same checks.
- **Same suppression:** for each baseline, over every root that reads it, it computes the
  findings each v1 entry hides now and the findings its v2 values would hide. It rewrites an
  entry only when the two sets are equal. An entry whose v2 values would hide more, such as a
  lookalike at the same relative path in another root, is listed for a person to decide.
- **What it edits:** the `fingerprint` value of an entry, when that value is a plain or quoted
  scalar written in the entry's own block mapping, with no anchor, tag or alias, and not reached
  through a merge key (`<<`). It replaces the scalar's text and nothing else. Every other
  entry is listed, not changed: an alias, a merge, an anchored or tagged value, an entry in a
  flow sequence.
- **One entry, several findings:** a v1 entry that hides two copies of a line becomes two
  entries. The command copies the entry's lines, from its `-` to the next entry, after it, with
  only the fingerprint value changed, so `reason`, `size`, `id` and `path` are kept.
- **Checks before writing:** it parses the new text with the baseline reader (the schema, and
  the 1 MiB limit for a file in a lint root) and checks that the new baseline hides the same
  findings. Then it writes a temporary file that replaces the old one. On any failure it leaves
  the file as it was and exits `2`. After writing every baseline, it runs lint again, since a
  linted file, a link or the config can read a baseline, and when lint then reports other
  findings or fails, or a later write fails, it puts back every baseline it wrote (#214). One
  that changed since it wrote it, or that it cannot write back, is kept and named.
- **Idempotent:** v2 entries are skipped, so a second run changes nothing.
- **Output:** one line per rewritten or listed entry, with its line. Exit `0` when no v1 entry is
  left, `1` when some are, `2` for bad input.

### What a user does

1. Upgrade, then run `skillchecker baseline migrate` with the roots, config and hosts CI uses,
   and commit the baseline.
2. For each listed entry: delete it if it matches no finding (it is already reported as
   unused); rewrite it by hand from the printed v2 values if it is an alias, a merge or in a
   flow sequence; review it if its v2 values would hide more.
3. Rotate any secret that a baselined line ever held. Git history keeps the v1 fingerprints,
   and the file's own history holds the secret.
4. To upgrade past the release that ships v2, install that release first and migrate with it.

Fingerprints taken from old reports do not match new ones. On GitHub, alerts are tracked by
`primaryLocationLineHash`, not by `skillchecker/v1`, so the new key does not reopen them there.
Whether Azure DevOps Advanced Security reads `partialFingerprints` was not checked.

### The release after

v1 matching, the warning and `baseline migrate` are removed. A v1 entry then fails the
baseline schema with a message that names the last release that migrates it. Code that only
builds hashed text goes with them: `LineAnchor`, `hashing_lines_once` and the line-hash cache
of #130. `Document.error_text` and `_typed_path` stay only if de-duplication still needs them.

## Tests

- **A short token cannot be recovered from any report.** For each row of the table under
  [What the fingerprint reveals](#what-the-fingerprint-reveals), lint a tree with a 6-digit
  token on the finding's line, then the same tree with each of 20 other tokens of the same
  length. In every format (`json`, `sarif`, `text`, `github`, `azure`) the 21 outputs are
  byte for byte the same. Run it again with a baseline that holds a v1 entry for the finding.
- **Lone surrogates:** a schema that names the key `"\uD800"` gives its finding and a v2
  fingerprint, not a crash.
- **Numbering:** two unknown keys of one length in one file give `-1` and `-2`, and a third
  added above takes `-1`. With a baseline that hides `-1`, the report shows `-2`. Roots given in
  reverse order, and a root other than `.`, give the same values. YAML's `1` and `'1'` (#144)
  still give two fingerprints, also next to or below a null key (#189).
- **De-duplication:** two identical links on one line give one finding; a host named twice, in
  `--hosts` and in `hosts:`, gives each finding once with today's message; two masked keys of
  one length on one line give two, and so does one key that fails `propertyNames`, or that
  `required` misses, under two parents on one line (#168); a key that a YAML schema's
  `properties` reaches as `1` and as `true` gives one; two schema findings whose paths differ
  only by a null key give two, at several depths, under `required`, `propertyNames` and
  `additionalProperties` and next to keys `1` and `'1'`, and a finding through no null key keeps
  the 16 hex digits 0.10.1 gave it (#283).
- **Matching in the bridge release:** a v1 entry without a `size` and a v2 entry with one, for
  one size-limit finding, hide it at any size; a v1 entry without a reason hides nothing; no
  output in any format holds a v1 value.
- **Migrate:** a baseline with comments, a `size`, an entry alias, a scalar alias, a merge, an
  anchored value, a flow sequence, an entry for two copies of a line, an unused entry, and a
  shared baseline whose v2 value would hide a lookalike in a second root. After one run, the
  bytes outside the changed scalars and the copied entry are unchanged, the copies have two
  entries, the other cases are listed, the migrated baseline hides the same findings, and a
  second run changes nothing. A baseline that the rewrite would push over 1 MiB is left as it
  was.
- **Schema:** `"0123456789abcdef-1\n"` as a quoted value is rejected; `0123456789abcdef-1` and
  `1234567890123456-1` unquoted are read as strings and accepted.
- **Tests whose intent changes.** `tests/test_baseline.py`, `tests/test_cli.py` and
  `tests/test_rules.py` hold 56 literal 16-hex-digit strings (counted with
  `grep -oE "['\"][0-9a-f]{16}['\"]" tests/*.py | wc -l`). They stay as v1 vectors for the
  bridge release, and get v2 counterparts. Some v2 assertions are the reverse of today's:
  `test_redacting_a_match_keeps_its_fingerprint` (a redacted and an unredacted match hash
  alike) and `test_different_redacted_matches_on_one_line_have_distinct_fingerprints` (two
  matches that show alike, each alone in its run) in `tests/test_cli.py`.

## Delivery

Each step works and is tested on its own; steps 1 and 2 ship in one release.

1. **v2 fingerprints, v1 matching.** `Finding.make` hashes the anchor above; numbering after
   de-duplication; v2 in JSON and SARIF; the schema accepts both shapes; v1 is computed only to
   match v1 entries; the baseline's findings about v1 entries name their position;
   `repo.baseline-old-fingerprint`. README (Baseline, Frontmatter text in findings, and
   Limitations: the entry about brute force goes, one about GitHub's uploader comes in),
   `docs/security-rules.md` (Principles, where one entry "also covers an identical copy of the
   line in the same file", and Redaction) and a CHANGELOG entry that says every fingerprint
   changes. The tests above, except migrate.
2. **`skillchecker baseline migrate`.** The command, its tests and a README section. The
   CHANGELOG entry tells users to run it.
3. **Next minor release: drop v1.** Remove v1 matching, the warning, the command and the code
   that only builds hashed text. A v1 entry is a schema error that names the command's last
   release. De-duplication still needs the unmasked detail, so `_typed_path` and
   `Document.error_text` stay; a finding keeps a digest of that detail as `Finding.identity`.
   (0.11.0 replaces `_typed_path` with `_document_path` and `_key_path`, which type every key,
   #168.)

## Later

- A keyed content pin per baseline entry (option 6, opt-in), if a substitution that v2 cannot
  see is reported.

## Out of scope

- Text a finding shows today. #81 and #133 decide that; this design hashes what they show.
- The model commands (`eval trigger`, `security --judge`), which print no fingerprints.
