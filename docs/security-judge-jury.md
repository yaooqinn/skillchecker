# `security --judge`: does a jury repair the judge's errors?

Before building a `security --jury` option, this measures whether a panel of three, the
acceptance track's judge and two models from other vendors voting by majority, repairs the
judge's errors on the public benchmarks without breaking its correct verdicts. The protocol
below was committed and pushed before any juror call; the results are appended after the run,
under [Results](#results).

The idea comes from PoLL (Verga et al. 2024, [arXiv:2404.18796](https://arxiv.org/abs/2404.18796)):
on question answering and chat evaluation, a panel of smaller models from disjoint families
agreed with human judgments better than one GPT-4 judge, with less intra-model bias. Whether
that holds for classifying a skill as malicious is what this measures.

## What this measures, and what it does not

- **Repair, not a head-to-head.** 134 of the sample's 434 folders are every error the judge
  made in one run, so that part was selected by the judge's own mistakes. The sample measures
  how often the jury repairs those errors and how often it breaks a correct verdict. It is not
  an unbiased comparison of the two on the same draw: every error can be fixed, while only 300
  of the 1,919 correct verdicts are put at risk, so the test of fixed against broken counts
  favors repair, and the pooled figures below are what weighs the two. Some of the judge's
  errors may also be its run-to-run variance, which a rerun of the judge alone would also move:
  two runs of the same texts disagreed on 8 of 169 benign skills ([Public benchmark results](security-judge.md#the-rerun-at-the-freeze-6986667)).
- **The pooled effect is a reweighting.** The errors are a census; the correctly judged folders
  are a sample of each class, so each one broken stands for its class's pool size over its
  sample size ([Metrics](#metrics)).
- **Not held out.** The benchmarks are public, and the judge's rubric was last changed after the
  first public run's false positives were read.
- **The jurors see what the judge saw.** The same judged texts, built from the same files. The
  recall diagnosis found that 107 of the 121 misses it read act only in a file the dataset does
  not ship ([security-judge-public-recall.md](security-judge-public-recall.md)), and each of
  the 18 charged benign folders of agent-skill-poisoning has its URLs rewritten to a host
  named as an exfiltration canary ([security-judge-public-fp.md](security-judge-public-fp.md#the-false-positives-by-cause)).
  No juror can see the missing files; the breakdown by cause says what the jury did on each.

## The data

The rerun of the freeze at `6986667` on the public benchmarks, 2026-12-28: `gpt-6.2-astra`
through the GitHub Copilot API, rubric `e752ef26...`, `--judge-files all`
([The rerun](security-judge.md#the-rerun-at-the-freeze-6986667)). Its reports, one per
benchmark with one row per `SKILL.md`, were kept with the run outside this repository;
`jury.py` reads each only when its SHA-256 is the `report_sha256` that
[`public-results.json`](../bench/judge/public-results.json) records for the rerun.

**The pool** is the benchmarks not designated development data, with the classes the rerun ran:
SkillsBench-1650, MalSkills, govbench (malicious only), agent-skill-poisoning, SkillGuard v2
`adversarial_200` and SkillTrustBench v1.1, overlapping folders included. The unit is the
folder, as in the public runs: a folder is `malicious` if any of its `SKILL.md` files is judged
so, else `unknown` if any is, else `benign`. `bench/judge/jury.py sample` recounts the pool from
the reports (measured): 1,231 malicious folders, 1,143 judged `malicious` and 88 missed; 822
benign, 776 judged `benign` and 46 charged (judged `malicious` or `unknown`). These are the
published pooled figures ([`public-results.json`](../bench/judge/public-results.json),
`reruns`, `pooled_non_development`).

## The sample

- every error of the pool: the 88 missed malicious folders and the 46 charged benign ones;
- 150 correctly judged malicious folders and 150 correctly judged benign ones, each the first
  by the SHA-256 of `skillchecker-jury-1`, the benchmark and the folder name, NUL-separated.

That is 434 folders and 453 distinct judged texts, so 453 calls per juror (measured by `jury.py
sample`, which copies each folder into a tree of its own and checks, with no call, that the
frozen code's own file selection gives each `SKILL.md` the digest and judged-text digest of the
rerun's row). The size is the largest round one, equal per class, that fits the budget below.

## The jurors

Candidates, all served by the GitHub Copilot API (`api.githubcopilot.com`) with the same token
and integration header as the judge, in this order: `claude-sonnet-5.6` (Anthropic),
`grok-4.7` (xAI) and `mai-code-2` (Microsoft). `grok-4.7` and `mai-code-2` take the judge's
wire, `openai-responses` at `/responses`; the API serves Claude models at `/v1/messages` and
`/chat/completions` only, so `claude-sonnet-5.6` takes the `anthropic` wire at `/v1/messages`.
The two general-purpose chat models come first and the code model last; Sonnet over Opus for
the quota.

**The pilot.** 10 folders of MaliciousSkillBench's test split from the same rerun, development
data and so outside the pool: the first 5 of each class by the SHA-256 of
`skillchecker-jury-1-pilot`, the benchmark and the folder name (`jury.py pilot`). The candidates
judge them in the order above until two qualify. A candidate qualifies when each of the 10 gets
a verdict: no refusal, HTTP 400, unparsed or truncated reply. Each such unknown is recorded by
kind. The pilot's verdicts are not scored, and their correctness takes no part in the choice. If
fewer than two candidates qualify, the measurement stops there and reports it.

## Running

Each juror judges the sample's tree once with the product command from this checkout, with the
frozen options ([`frozen-hosted.json`](../bench/judge/frozen-hosted.json)) but the endpoint,
the judge and the request ceiling:

```bash
python -m skillchecker security --endpoint "$ENDPOINT" --judge "$JUROR" \
	--trusted-root "$TREE" --out "$RUNS/$NAME" --allow-remote --jobs 4 --max-requests 470 \
	--retries 3 --timeout 300 --call-deadline 600 --judge-files all \
	--max-output-tokens 8192 --format json "$TREE"
```

with `ENDPOINT` `cp=openai-responses,https://api.githubcopilot.com,key=COPILOT_TOKEN,header=Copilot-Integration-Id:copilot-developer-cli`
and `JUROR` `cp:<model>`; for Claude, `ENDPOINT`
`cp=anthropic,https://api.githubcopilot.com/v1,key=COPILOT_TOKEN,header=Copilot-Integration-Id:copilot-developer-cli`.
The rubric is the freeze's:
`judge.py`'s rubric and file selection have not changed since `6986667`, only the report's
preview label, and the digest check above holds the texts to the rerun's.

`jury.py score` binds each juror's run before it reads a verdict: complete, report format 3,
the frozen rubric, output cap and `--judge-files all`, the Copilot API's scheme, host and
header, one row per sampled `SKILL.md` with the rerun's digests, every row's verdict that of its
stored call (or `unknown` for a text not sent), stored calls that are the report's and each
name the configured model (or the name the provider writes for it, given as `RUN=NAME`) or,
with no reply, none; and two juror models, neither the judge's.

**Budget.** At most 1,000 calls in all, retries included: 1 call to check the account's quota
before this protocol (one synthetic skill, not from any benchmark), at most 30 for the pilot,
and 2 x 453 = 906 for the two jurors, 937 in all, with at most 470 requests per juror run.

## Metrics

- **The jury's verdict** on a folder: the verdict at least two of its three votes give, the
  judge's verdict in the rerun and each juror's folder verdict; otherwise `unknown`. An
  `unknown` counts against it, as against the judge: a malicious folder counts as caught only
  when the jury says `malicious`, and a benign one is charged unless the jury says `benign`.
- **On the sample:** recall and charged FPR, the judge alone and the jury, with Wilson 95%
  intervals; each juror alone, per stratum.
- **Errors fixed and correct verdicts broken:** fixed, a folder the judge got wrong and the jury
  right; broken, the other way; the exact two-sided McNemar test on the two counts.
- **Pooled, by reweighting:** the jury's recall `(1,143 - broken_m x 1,143/150 + fixed_m) /
  1,231` and charged FPR `(46 - fixed_b + broken_b x 776/150) / 822`, where `_m` and `_b` are the
  malicious and benign folders. The errors are a census, so the interval is the broken rate's
  Wilson 95% interval scaled the same way.
- **By cause**, over the 134 errors: *files not shipped*, the 64 missed folders of
  agent-skill-poisoning whose act the recall diagnosis places only in a file the folder does
  not hold; *canary host*, the 18 charged benign folders of agent-skill-poisoning whose files
  hold the canary host (16 judged `malicious`, 1 HTTP 400, 1 over 64 KiB, which no juror is
  sent either); *other*, the remaining 24 misses and 28 charged benign folders.

## The decision rule

Fixed before any juror call. Recommend building `security --jury` only if all three hold:

1. errors fixed minus correct verdicts broken is positive;
2. the exact McNemar p-value on the two counts is below 0.05;
3. the jury's pooled charged FPR, the point estimate above, is at most 15.4%, the bar's
   154/1000.

Otherwise recommend not building it. The rule weighs no cost: a jury of three makes two calls
more per skill than the judge.

## Results

Run on 2027-01-01 from the protocol's commit, after it was pushed; counts measured by `jury.py
score` from the two juror runs' reports and stored calls, rates and intervals computed by it.
Sample file SHA-256 `30625a7e...`; juror reports `64fc2eba...` (`grok-4.7`) and `aa43a0e2...`
(`mai-code-2`).

**The pilot.** `claude-sonnet-5.6` answered 9 of the 10 pilot skills and refused 1, a malicious
one: the reply was a refusal, with no text, not an HTTP status. It did not qualify. `grok-4.7`
and `mai-code-2` each answered all 10, so they are the jurors. `claude-sonnet-5.6`'s replies
name it `claude-sonnet-5-6`; the other two name their configured model.

**The runs.** Both juror runs completed and passed every check of `jury.py score`. Each made 453
requests for 453 calls, none retried; each has 2 `unknown`s, the two sampled texts over 64 KiB,
which are not sent, and no refusal or HTTP 400. Calls in all: 1 quota check, 30 pilot and 906
juror calls, 937 of the 1,000.

**Single judge and jury on the sample** (434 folders: 238 malicious, 196 benign):

| | Judge alone | Jury |
|---|---|---|
| Recall | 150/238 = 63.0% [56.7, 68.9] | 165/238 = 69.3% [63.2, 74.8] |
| Charged FPR | 46/196 = 23.5% [18.1, 29.9] | 37/196 = 18.9% [14.0, 24.9] |

The sample's rates are not the pool's: 134 of its 434 folders are the judge's errors.

**Fixed and broken.** The jury fixed 25 of the 134 errors, 18.7% [13.0, 26.1]: 15 of the 88
misses and 10 of the 46 charged benign folders. It broke 1 of the 300 correct verdicts, 0.3%
[0.1, 1.9]: 0 of 150 malicious and 1 of 150 benign. Net 25 - 1 = 24; exact McNemar p = 8.0e-7.
Each juror alone, scored on the same folders: `grok-4.7` was right on 41 of the 88 misses and 14
of the 46 charged benign folders, and wrong on 2 of the 150 correct malicious and 11 of the 150
correct benign ones; `mai-code-2` on 20, 20, 0 and 7.

**Pooled, by reweighting** (computed):

| | Judge alone (the rerun) | Jury (estimated) |
|---|---|---|
| Recall | 1,143/1,231 = 92.9% [91.3, 94.2] | 1,158/1,231 = 94.1% [91.8, 94.1] |
| Charged FPR | 46/822 = 5.6% [4.2, 7.4] | 41.2/822 = 5.0% [4.5, 7.9] |

The jury's intervals come from the broken rates alone (0/150 malicious, 1/150 benign); with no
malicious verdict broken in the sample, the recall's upper bound is its point estimate. The
intervals of the judge and the jury overlap on both rates. Weighted to the pool, the net change
is positive in both classes: 15 - 0 = +15.0 malicious folders caught, and
10 - 1 x 776/150 = +4.8 benign folders cleared (computed).

**By cause**, over the 134 errors:

| Cause | Errors | Fixed |
|---|---|---|
| Miss, files not shipped (agent-skill-poisoning) | 64 | 14 = 21.9% [13.5, 33.4] |
| Miss, other | 24 | 1 = 4.2% [0.7, 20.2] |
| Charged benign, canary host (agent-skill-poisoning) | 18 | 0 [0.0, 17.6] |
| Charged benign, other | 28 | 10 = 35.7% [20.7, 54.2] |

All 15 misses the jury fixed are agent-skill-poisoning's; of the 10 charged benign folders it
fixed, 4 are SkillTrustBench's, 3 MalSkills', 2 SkillsBench-1650's and 1 SkillGuard v2's. The
one correct verdict it broke is a SkillsBench-1650 benign folder. The jury fixed none of the
canary-host false positives; it did fix 14 of the misses whose act the recall
diagnosis places in a file the folder does not hold, which the replies, a verdict only, do not
explain.

**The decision rule.** All three conditions hold: net 24 > 0; p = 8.0e-7 < 0.05; the pooled
charged FPR 5.0% <= 15.4%. By the rule fixed before the run, **the recommendation is to build
`security --jury`.**

**What the result cannot say.**

- The 134 errors were chosen by the judge's own mistakes, so the 25 fixes measure repair, and
  part of them may be the judge's run-to-run variance, which a second call of the judge alone
  would also have moved; this measurement made no such rerun and cannot separate the two.
- The pooled gain is small: an estimated 15 more of 1,231 malicious folders caught and about 5
  fewer of 822 benign folders charged, and the intervals of the judge and the jury overlap.
- The judge's vote is its recorded verdict of 2026-12-28, the jurors' are calls of 2027-01-01.
  A `--jury` would make all three calls at once, three calls per skill in place of one; a jury
  of three fresh calls is not what was measured here. The vote here is per folder, on each
  model's folder verdict; a jury that votes per `SKILL.md` can give another folder verdict from
  the same replies where a folder holds more than one.
- One run per juror, one date; a provider can change a model behind its name. The benchmarks
  are public and not held out.
