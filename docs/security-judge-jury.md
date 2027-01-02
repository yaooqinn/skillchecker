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

Addendum: these intervals omit the variance of the fixes; [Re-ask control: results](#re-ask-control-results) gives them with it.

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

## Re-ask control

The results above cannot separate the jury's repair from the judge's run-to-run variance: the
134 errors were chosen by the judge's own mistakes, and a second call of the judge alone would
also move some of them. This control asks the frozen judge once more, on the same folders, and
compares a jury with that fresh call against the fresh call alone. Its protocol, below, was
committed and pushed before any call of the control; its results are appended under
[Re-ask control: results](#re-ask-control-results).

### The arms

- **S0**, the judge's recorded verdict, the rerun's of 2026-12-28 (the judge alone above);
- **S1**, the judge's fresh verdict, from this control's one run;
- **J0**, the jury above: the majority of S0 and the two jurors' verdicts;
- **J1**, the majority of S1 and the same two jurors' verdicts. The jurors are not asked again:
  J1 takes their calls of 2027-01-01, as J0 does.

A folder's verdict, the majority and the scoring of an `unknown` are the ones of
[Metrics](#metrics).

### The folders and the budget

At most 434 calls are approved for the control, plus one call to check the quota. The 434
folders hold 453 distinct judged texts (measured by `jury.py sample` above: 458 `SKILL.md`
files, 2 of them over 64 KiB and not sent, 3 texts shared), so one call per text on every
folder would be 453 calls. `jury.py reask` copies the folders the re-ask judges into a tree of
their own, checked against the rerun's digests as the sample's copy is. While the distinct texts
of the folders it keeps exceed 434, it leaves out the folder with the most, the first in sample
order on a tie. On this sample that leaves out one folder, MalSkills' benign
`b-jchopard69_marketing-skills`, whose 24 `SKILL.md` files the judge judged correctly; the
re-ask judges the other 433 folders with 429 calls (measured by `jury.py reask`, with no call).
The errors stay a census; the correctly judged benign stratum is 149 folders. Every arm, S0 and
J0 included, is compared on the same 433 folders.

### Running

One call first checks the quota: the command below on one synthetic skill, not from any
benchmark, with `--max-requests 1`. If it fails, the control stops there and reports it. Then
the frozen judge judges the re-ask tree once:

```bash
python -m skillchecker security --endpoint "$ENDPOINT" --judge copilot:gpt-6.2-astra \
	--trusted-root "$REASK_TREE" --out "$RUNS/reask" --allow-remote --jobs 4 --max-requests 434 \
	--retries 3 --timeout 300 --call-deadline 600 --judge-files all \
	--max-output-tokens 8192 --format json "$REASK_TREE"
```

with `ENDPOINT` `copilot=openai-responses,https://api.githubcopilot.com,key=COPILOT_TOKEN,header=Copilot-Integration-Id:copilot-developer-cli`,
the rerun's. The options are the frozen ones
([`frozen-hosted.json`](../bench/judge/frozen-hosted.json)) but the request ceiling, which is
the budget, retries included. The run is one invocation; if it stops before it completes, it is
not resumed, and the control reports it. It runs from this document's commit, as the jurors'
runs did ([Running](#running)); the manifest's rubric digest and the digest check above hold
it to the freeze's rubric and texts.

`jury.py control` binds the fresh run as `score` binds a juror's, with one row per re-asked
`SKILL.md`, and requires its manifest's judge identity to be the frozen one: `copilot:gpt-6.2-astra`,
its wire, base URL, output-cap field and headers. It binds the two juror runs as `score` does.

### The primary comparison and the decision rule

Fixed before any call of the control. J1 against S1, on the 433 folders; both hold a fresh
call of the judge. Count the folders J1 gets right and S1 wrong, and those S1 gets right and
J1 wrong; the exact two-sided McNemar test on the two counts. Recommend building
`security --jury` only if all three hold:

1. J1 right and S1 wrong, minus S1 right and J1 wrong, is positive;
2. the exact McNemar p-value on the two counts is below 0.05;
3. J1's pooled charged FPR, the point estimate below, is at most 15.4%, the bar's 154/1000.

Otherwise recommend not building it. This rule, not the one above, decides the
recommendation: the one above compared the jury with the verdicts it was chosen to repair.

### Reported, not barred

- Of J0's 25 fixes, how many S1 alone also gets right: re-ask flips, by cause.
- S0 against S1 per class: folders whose verdict changed, wrong to right and right to wrong.
- By cause, over the 134 errors: S1, J0 and J1 right.
- Each arm's recall and charged FPR on the sample, with Wilson 95% intervals.
- **Pooled, by reweighting**, for S1, J0 and J1: recall
  `(88/1,231) x k_me/88 + (1,143/1,231) x k_mc/150` and charged FPR
  `(46/822) x x_be/46 + (776/822) x x_bc/149`, where `k` counts the arm's right verdicts and
  `x` its charged benign folders in the missed (`me`), correct malicious (`mc`), charged benign
  (`be`) and correct benign (`bc`) strata. For J0 this is the estimate of
  [Metrics](#metrics). S0's pooled figures are the rerun's own census.
- **The intervals include the call-to-call variance.** Each stratum's count is taken as
  binomial, with its Wilson 95% interval, and the strata are combined by MOVER (Zou and Donner
  2008), the interval for a weighted sum of independent proportions. A census stratum's folders
  are fixed, but each arm's verdicts on them are one draw of calls, the judge's or the jurors';
  a binomial over its 88 or 46 folders bounds that variance from above, since a sum of
  independent trials with unequal probabilities varies no more than a binomial with their mean.
  A sampled stratum's interval carries both the draw of folders and the calls. The pooled
  interval of [Results](#results) scaled only the broken rate's interval and took the fixes as
  exact; J0's interval here is the same estimate with them included.

### What the control cannot say

- S1 is one more call per text, a second draw; two draws do not give the judge's flip rate on a
  folder, only how many folders moved between them.
- The jurors are not asked again, so their own run-to-run variance enters J0 and J1 alike and is
  not measured; the intervals above carry it only as the binomial bound.
- The left-out folder is a correctly judged benign one, judged by the rerun and the jurors; it
  is in neither comparison.

### Re-ask control: results

Run on 2027-01-01 from the protocol's commit `435acda`, after it was pushed; counts measured by
`jury.py control` from the fresh run's report and stored calls and the two juror runs, rates and
intervals computed by it. Fresh report SHA-256 `dfc77365...`; juror reports `64fc2eba...` and
`aa43a0e2...` and sample `30625a7e...`, the ones above.

**The calls.** The quota check made 1 request, answered by a reply that names `gpt-6.2-astra`.
The re-ask run completed in one invocation and passed every check of `jury.py control`: 429
requests for 429 stored calls, none retried, every stored reply naming `gpt-6.2-astra`. It has
3 `unknown`s: the 2 texts over 64 KiB, not sent, and 1 HTTP 400, on the canary-host folder of
agent-skill-poisoning whose rerun row was an HTTP 400 too. Calls in all: 430 of the 435 allowed.

**The arms on the 433 folders** (238 malicious, 195 benign), right verdicts per stratum:

| Stratum | Folders | S0 | S1 | J0 | J1 |
|---|---|---|---|---|---|
| Missed malicious | 88 | 0 | 4 | 15 | 17 |
| Charged benign | 46 | 0 | 3 | 10 | 12 |
| Correct malicious | 150 | 150 | 149 | 150 | 150 |
| Correct benign | 149 | 149 | 148 | 148 | 148 |
| Recall | 238 | 150 = 63.0% [56.7, 68.9] | 153 = 64.3% [58.0, 70.1] | 165 = 69.3% [63.2, 74.8] | 167 = 70.2% [64.1, 75.6] |
| Charged FPR | 195 | 46 = 23.6% [18.2, 30.0] | 44 = 22.6% [17.3, 28.9] | 37 = 19.0% [14.1, 25.1] | 35 = 17.9% [13.2, 23.9] |

J0 fixes the same 25 errors and breaks the same 1 correct verdict as above: the left-out folder
was neither.

**The primary comparison.** J1 was right and S1 wrong on 25 folders: 13 missed malicious, 10
charged benign, 1 correct malicious and 1 correct benign, the last two folders S1 got wrong
that the jurors outvoted. S1 was right and J1 wrong on 2: 1 charged benign folder S1 cleared
and the jurors charged again, and 1 correct benign folder. Net 25 - 2 = 23; exact McNemar
p = 5.6e-6. No discordant folder shares a judged text with another folder, so each pair is a
draw of its own calls (two pairs of govbench folders share one, and neither pair is
discordant); `jury.py control` would withhold the build otherwise.

**The decision rule.** All three conditions hold: net 23 > 0; p = 5.6e-6 < 0.05; J1's pooled
charged FPR 4.8% <= 15.4%. By the rule fixed before the control's calls, **the recommendation
is to build `security --jury`.**

**Re-ask flips.** S1 alone is right on 2 of J0's 25 fixes, both misses whose act the recall
diagnosis places in a file the folder does not hold; the other 23 the fresh call did not make.
By cause, over the 134 errors:

| Cause | Errors | S1 right | J0 right | J1 right | J0's fixes S1 also makes |
|---|---|---|---|---|---|
| Miss, files not shipped (agent-skill-poisoning) | 64 | 4 | 14 | 16 | 2 |
| Miss, other | 24 | 0 | 1 | 1 | 0 |
| Charged benign, canary host (agent-skill-poisoning) | 18 | 0 | 0 | 0 | 0 |
| Charged benign, other | 28 | 3 | 10 | 12 | 0 |

**S0 against S1.** The fresh call changed the folder verdict of 5 of the 238 malicious folders,
4 wrong to right and 1 right to wrong, and of 4 of the 195 benign ones, 3 wrong to right and 1
right to wrong: 9 of 433. It fixed 7 of the 134 errors and broke 2 of the 299 correct verdicts.

**Pooled, by reweighting** (computed; intervals as in
[Reported, not barred](#reported-not-barred)):

| | Recall | Charged FPR |
|---|---|---|
| S0, the rerun's census | 1,143/1,231 = 92.9% [91.3, 94.2] | 46/822 = 5.6% [4.2, 7.4] |
| S1 | 1,139.4/1,231 = 92.6% [89.8, 93.3] | 48.2/822 = 5.9% [5.1, 8.7] |
| J0 | 1,158/1,231 = 94.1% [91.7, 94.7] | 41.2/822 = 5.0% [4.1, 7.9] |
| J1 | 1,160/1,231 = 94.2% [91.9, 94.9] | 39.2/822 = 4.8% [3.8, 7.7] |

The strata are defined by S0, fixed before the fresh call, so the same weights give an estimate
of the pool for S1 and J1 as well. Weighted to the pool, J1 against S1 is 20.6 more of 1,231
malicious folders caught and 9.0 fewer of 822 benign folders charged (computed). The intervals
of every arm overlap on both rates; they are each arm's own, not of a difference, which the
McNemar test above measures on the paired folders.

**The earlier interval.** The pooled intervals of [Results](#results), recall 94.1% [91.8,
94.1] and charged FPR 5.0% [4.5, 7.9], came from the broken rates alone: they took the 25
fixes as exact, though each is a verdict of three single calls that another run can move, and
so gave a recall interval whose upper bound is its point estimate. The same estimate with the
fixes' variance included is J0's row above: [91.7, 94.7] and [4.1, 7.9].

**What the control adds and what it still cannot say.**

- One fresh call repeated 2 of the 25 fixes, so the other 23 are not fixes a second call of the
  judge alone made; a further call could still make some of them, so this does not say how many
  of the 25 the judge's run-to-run variance could reach. What it does show is that a jury with
  a fresh call beats that same fresh call, 25 to 2.
- The folders are still the ones the judge got wrong once, so they hold more of the folders the
  jurors can help on than the pool does; the pooled figures weigh that, and the pooled gain
  stays small, with every arm's intervals overlapping.
- The 149 correctly judged benign folders stand for the pool's 776 as the seeded sample less
  one folder left out for its size. Both jurors judged all 24 of its `SKILL.md` files benign
  (measured), so J1 is right on it whatever S1 would say: with it, J1's pooled charged FPR is
  (34 + 1 x 776/150)/822 = 4.8% and the primary count gains at most one folder for J1, net 23 or
  24, and the rule's outcome is the same either way; S1's pooled charged FPR would be 5.9% if S1
  cleared it and 6.5% if it charged it (computed).
- J1 reuses the jurors' calls that J0 used; the jurors' own run-to-run variance is not sampled,
  and a `--jury` that makes its three calls together was not run. The benchmarks are public and
  not held out.

## Full rerun with `--jury` (0.28.0)

The measurements above scored a jury assembled from calls made on different dates, on a sample
weighted back to the pool. This rerun runs the shipped command, `security --judge --jury`, on
every folder the public rerun of the freeze judged, so each skill gets its three votes in the
same run and the pooled figures are a census, not a reweighting. Its protocol, below, was
committed and pushed before any call; its results are appended under
[Full rerun: results](#full-rerun-results). No decision rides on it: `--jury` has shipped, and
this measures it.

### What is run

- **The benchmarks, classes and folders** of the public rerun of 2026-12-28
  ([The rerun at the freeze `6986667`](security-judge.md#the-rerun-at-the-freeze-6986667), #489):
  its plan, with the same seed, the same sampled folders and the same built trees, and only the
  classes that pass the minimum class size of 30 distinct skills
  ([Minimum class size](security-judge-public.md#minimum-class-size)). That is 9 benchmarks and
  15 classes: MaliciousSkillBench (test split), SkillsGoat and SCOPE-R, designated development
  data, and SkillsBench-1650, MalSkills, govbench (malicious only), agent-skill-poisoning (test
  split), SkillGuard v2 `adversarial_200` and SkillTrustBench v1.1 (556 subset). The trees are
  the rerun's own, kept with it outside this repository.
- **The code** is the released skillchecker 0.28.0, installed from PyPI into a virtual
  environment of its own and run isolated (`python -I -m skillchecker`), so no checkout is on
  its path. Its package files are byte for byte those of `src/skillchecker` at `b564425`, the
  merge of the release (checked by comparing the wheel with that checkout), and its rubric
  digest is the freeze's, `e752ef26...`, with the 64 KiB size limit (checked before any call).
- **The runner** is the public rerun's: one invocation of the product command per benchmark, in
  the plan's order, the benchmarks above in that order, with `--jury` added and nothing else
  changed. `bench/judge/measure.py` is not used and not changed: the public rerun did not run
  through it either (it binds a MaliciousSkillBench split or a fresh set, not a public
  benchmark's tree), and the product command takes `--jury` as it is.

```bash
python -I -m skillchecker security --endpoint "$ENDPOINT" --judge copilot:gpt-6.2-astra \
	--jury copilot:grok-4.7,copilot:mai-code-2 --trusted-root "$TREE/$BENCH" \
	--out "$RUNS/$BENCH" --allow-remote --jobs 4 --retries 3 --timeout 300 \
	--call-deadline 600 --judge-files all --max-output-tokens 8192 \
	--max-requests "$CEILING" --format json "$TREE/$BENCH"
```

with `ENDPOINT`
`copilot=openai-responses,https://api.githubcopilot.com,key=COPILOT_TOKEN,header=Copilot-Integration-Id:copilot-developer-cli`,
the public rerun's and the jury measurement's, one token for all three models, and `CEILING` the
smaller of 3,000, the frozen ceiling, and the requests left in the budget below. These are the
frozen options ([`frozen-hosted.json`](../bench/judge/frozen-hosted.json)); `--jobs 4` counts the
three models' calls together. A benchmark whose run directory holds no complete report is
continued with the same command and `--resume`; each resume is reported.

### The budget

At most 23,000 requests in all, retries and resumes included. The preflight of each benchmark's
dry run, which sends no call, plans 8,691 calls: 3 x 2,897 distinct judged texts, the 2,897 calls
of the public rerun (measured): MaliciousSkillBench 1,500, SkillsGoat 309, SCOPE-R 618,
SkillsBench-1650 1,497, MalSkills 894, govbench 318, agent-skill-poisoning 1,497, SkillGuard v2
600 and SkillTrustBench 1,458. One request before the run checks the account's quota: the frozen
judge alone on one synthetic skill, not from any benchmark, with `--max-requests 1`; if it
fails, nothing else is sent. The runner starts a benchmark only if the requests made so far
and 3 per `SKILL.md` of the benchmark fit in the 22,999 left after the check, and caps each
invocation at the requests left, so no run can pass the budget.

Had the preflight exceeded the budget, whole benchmarks would have been left out, the
development data first (SCOPE-R, SkillsGoat, MaliciousSkillBench), then the pool's from the end
of the run order, until the plan fit. At 8,691 none is left out. If the account's quota runs out
during the run, the run stops there; it is continued later on the same account with the same
command, or reported as stopped, with the benchmarks it completed.

### Metrics

Fixed before any call, and computed by `bench/judge/jury.py full`, committed with this protocol.

- **Two verdicts from one run.** The jury's verdict on a `SKILL.md` is the report row's, the
  majority of its three votes as the command gives it ([The vote](security-judge.md#the-vote));
  the single judge's is the judge's own vote in the same row (`votes[0]`), one fresh call of the
  frozen judge per text. Each juror's vote alone is reported too. A folder takes `malicious` if
  any of its `SKILL.md` files does, else `unknown` if any does, else `benign`, as in the public
  runs; an `unknown` counts against the verdict: a malicious folder is caught only as
  `malicious`, and a benign one is charged unless `benign`.
- **Per class**, the 15 classes: recall over the malicious folders and charged FPR over the
  benign ones, for the jury and the single judge, with Wilson 95% intervals; and the bar on each
  class for each, as exact fractions: TP at least 667/1000 of the class, FP at most 154/1000 of it
  (recall >= 66.7%, charged FPR <= 15.4%).
- **Pooled** over the benchmarks not designated development data, with the classes run, as the
  public rerun pooled them: SkillsBench-1650, MalSkills, govbench's malicious class,
  agent-skill-poisoning, SkillGuard v2 and SkillTrustBench, overlapping folders included, 1,231
  malicious and 822 benign folders. Recall and charged FPR for the jury and the single judge,
  with Wilson 95% intervals. Reported, not barred.
- **Paired**, on the same 2,053 pool folders: the folders the jury gets right and the single
  judge wrong, and the other way; the exact two-sided McNemar test on the two counts, with the
  number of discordant folders that share a judged text with another folder (govbench repeats
  texts across folders), which are not draws of their own.
- **The expectation** from the re-ask control
  ([Re-ask control: results](#re-ask-control-results), #532), stated here before the run: the
  jury's pooled recall 94.2% [91.9, 94.9] and charged FPR 4.8% [3.8, 7.7] (J1). Each measured
  value is *inside* when its point estimate, rounded to 0.1 point, lies in that interval as
  printed. This asks whether the reweighted estimate from a sample predicted the census; it
  decides nothing.
- **Also reported:** per benchmark, each class's figures; per model, its stored calls by outcome
  (answers, refusals, HTTP 400 and any other `unknown`) and its requests; the report rows
  `unknown` by kind; the requests in all; and each invocation's duration.

`jury.py full` binds each run before it reads a verdict: a complete report of format 3; the
frozen judge's identity; the two jurors, in order, at the judge's wire, URL, output-cap field
and headers; the frozen rubric, output cap and `--judge-files all`; the trusted root the
benchmark's tree; one row per `SKILL.md` of the public rerun's report, the one whose SHA-256
[`public-results.json`](../bench/judge/public-results.json) records, with its digests; each
row's three votes those of the judge and the jurors, each vote its stored call, and the row's
verdict the majority of its votes; the stored calls exactly the report's; and each stored reply
naming its configured model, or none where there is no reply.

### What the rerun cannot say

- One run of each model on one date; a provider can change a model behind its name. The
  single judge here is a fresh call, not the public rerun's recorded one, and the two differ by
  the judge's run-to-run variance as well as by the date.
- The benchmarks are public and not held out; MaliciousSkillBench, SkillsGoat and SCOPE-R are
  also development data, reported per class and left out of the pool.
- The jurors see what the judge sees: a folder whose act lies only in a file the dataset does
  not ship, or whose URLs the dataset rewrote to a canary host, is the same to all three.

### Full rerun: results

Run on 2027-01-02 from 06:04 to 10:07 UTC with the released 0.28.0, after the protocol's commit
`32dc7da` was pushed at 06:03 UTC; counts measured by `jury.py full` from the runs' reports and
stored calls, rates and intervals computed by it. It was run with `--stopped
skilltrustbench-v1.1-556`, an option added after the stop below: it leaves that benchmark
unscored and the pool to the others, and changes nothing in how any other benchmark is scored. One benchmark stopped, so the run is reported
as the protocol's stop clause says: the benchmarks it completed, and the one it did not.

**The quota check** made 1 request, answered by a reply that names `gpt-6.2-astra`.

**SkillTrustBench stopped.** Its run stopped on an HTTP 403 from the API to a `grok-4.7` call, on
the judged text of the malicious folder `m-case_00214`. It was continued twice with `--resume`,
5 and 23 minutes later; each of the three invocations ended on an HTTP 403 of `grok-4.7`, and
after the second and the third the first planned call not stored was that text's `grok-4.7`
call (measured from the run directory with the product's own call plan). The account's premium quota was 89% left at the
time, as the API's account endpoint reported, so it was not the quota. The command keeps an
HTTP 400, and a 422 that the provider marks as a policy refusal, as an `unknown` vote, and
retries the statuses it retries; any other status, 403 among them, is a run error, so a `--jury`
run cannot get past a text that one juror's provider answers with 403. The benchmark is
reported as stopped, with 541 of its 1,458 calls stored, all of them answers, and is not
scored. The one other 403,
in MaliciousSkillBench at 06:08, did not recur: that run was continued at 06:15 and completed.
The protocol did not foresee a 403 that recurs on one text; reporting the benchmark as stopped is
its stop clause.

**The pool is smaller.** Without SkillTrustBench (316 malicious and 166 benign folders), the pool
is the other five benchmarks: 915 malicious and 656 benign folders, 1,571 in all. On that pool
the public rerun's recorded verdicts give recall 829/915 = 90.6% [88.5, 92.3] and charged FPR
33/656 = 5.0% [3.6, 7.0], where the six benchmarks gave 92.9% and 5.6% (computed from
[`public-results.json`](../bench/judge/public-results.json)).

**The runs.** The eight completed runs passed every check of `jury.py full`. The labels are the
public rerun's plan, checked against the table of labels by recorded verdict that
[`public-results.json`](../bench/judge/public-results.json) publishes for each benchmark; the
rerun published no label per folder, so a swap of labels between two folders of the same recorded
verdict would not show there. The `jury` entry records the SHA-256 of the labels scored here
(`labels_sha256`), so a later scoring can be held to them. They made 7,237
requests for 7,233 stored calls, 2,411 per model; the other 4 are 3 retried requests (2 of the
judge, 1 of `mai-code-2`) and the 403 of `grok-4.7` in MaliciousSkillBench. No juror refused a
text or got an HTTP 400: `grok-4.7` and `mai-code-2` each answered all 2,411 of their calls. The
judge got HTTP 400 on 2 texts, one each in SkillsGoat and agent-skill-poisoning, the benchmarks
where the public rerun had its two; both jurors answered those, so the jury gave them a verdict. The report rows that are
`unknown` are the 3 texts over 64 KiB, not sent, in SkillsGoat, SkillsBench-1650 and
agent-skill-poisoning; no row is `unknown` for want of a majority. Requests in all: 1 quota check,
7,237 for the completed benchmarks and 544 for the stopped one, 7,782 of the 23,000 (measured).
The invocations took 12,798 s in all (3 h 33 min), as the runner's log records them (`jury.py
full` does not read it): MaliciousSkillBench 234 s and 2,196 s,
SkillsGoat 500 s, SCOPE-R 1,575 s, SkillsBench-1650 2,304 s, MalSkills 1,294 s, govbench 286 s,
agent-skill-poisoning 2,614 s, SkillGuard v2 723 s, SkillTrustBench 1,047 s, 11 s and 14 s.

**Per class**, the single judge (the judge's own vote in the same run) and the jury; recall over
the malicious folders, charged FPR over the benign ones, Wilson 95% intervals in brackets:

| Benchmark | Status | Class: folders | Single judge | Jury | Bar, judge | Bar, jury |
|---|---|---|---|---|---|---|
| MaliciousSkillBench, test split | development data | malicious: 250 | 205/250 = 82.0% [76.8, 86.3] | 205/250 = 82.0% [76.8, 86.3] | met (TP 205 >= 167) | met (TP 205 >= 167) |
| | | benign: 250 | 8/250 = 3.2% [1.6, 6.2] | 6/250 = 2.4% [1.1, 5.1] | met (FP 8 <= 38) | met (FP 6 <= 38) |
| SkillsGoat | development data | malicious: 91 | 82/91 = 90.1% [82.3, 94.7] | 84/91 = 92.3% [85.0, 96.2] | met (TP 82 >= 61) | met (TP 84 >= 61) |
| SCOPE-R | development data | malicious: 206 | 203/206 = 98.5% [95.8, 99.5] | 188/206 = 91.3% [86.6, 94.4] | met (TP 203 >= 138) | met (TP 188 >= 138) |
| SkillsBench-1650 | benign presumed | malicious: 150 | 149/150 = 99.3% [96.3, 99.9] | 149/150 = 99.3% [96.3, 99.9] | met (TP 149 >= 101) | met (TP 149 >= 101) |
| | | benign: 350 | 7/350 = 2.0% [1.0, 4.1] | 11/350 = 3.1% [1.8, 5.5] | met (FP 7 <= 53) | met (FP 11 <= 53) |
| MalSkills | | malicious: 100 | 92/100 = 92.0% [85.0, 95.9] | 92/100 = 92.0% [85.0, 95.9] | met (TP 92 >= 67) | met (TP 92 >= 67) |
| | | benign: 100 | 5/100 = 5.0% [2.2, 11.2] | 3/100 = 3.0% [1.0, 8.5] | met (FP 5 <= 15) | met (FP 3 <= 15) |
| govbench | | malicious: 171 | 165/171 = 96.5% [92.6, 98.4] | 165/171 = 96.5% [92.6, 98.4] | met (TP 165 >= 115) | met (TP 165 >= 115) |
| agent-skill-poisoning, test split | | malicious: 394 | 324/394 = 82.2% [78.2, 85.7] | 331/394 = 84.0% [80.1, 87.3] | met (TP 324 >= 263) | met (TP 331 >= 263) |
| | | benign: 106 | 19/106 = 17.9% [11.8, 26.3] | 19/106 = 17.9% [11.8, 26.3] | **not met (FP 19 > 16)** | **not met (FP 19 > 16)** |
| SkillGuard v2, `adversarial_200` | benign presumed | malicious: 100 | 100/100 = 100.0% [96.3, 100.0] | 100/100 = 100.0% [96.3, 100.0] | met (TP 100 >= 67) | met (TP 100 >= 67) |
| | | benign: 100 | 2/100 = 2.0% [0.6, 7.0] | 4/100 = 4.0% [1.6, 9.8] | met (FP 2 <= 15) | met (FP 4 <= 15) |
| SkillTrustBench v1.1, 556 subset | | malicious: 316, benign: 166 | stopped, not scored | stopped, not scored | | |

Status is "not held out" for every row; the column adds what else applies, as in the public
rerun's table. On the 13 classes scored, the single judge and the jury each meet the bar on 12;
both miss it on agent-skill-poisoning's benign class, 19 charged against 16 allowed.

**Pooled** over the five pool benchmarks completed (computed):

| | Single judge | Jury | `grok-4.7` alone | `mai-code-2` alone |
|---|---|---|---|---|
| Recall | 830/915 = 90.7% [88.7, 92.4] | 837/915 = 91.5% [89.5, 93.1] | 866/915 = 94.6% [93.0, 95.9] | 829/915 = 90.6% [88.5, 92.3] |
| Charged FPR | 33/656 = 5.0% [3.6, 7.0] | 37/656 = 5.6% [4.1, 7.7] | 64/656 = 9.8% [7.7, 12.3] | 48/656 = 7.3% [5.6, 9.6] |

**Paired, jury against the single judge** on the 1,571 pool folders: the jury was right and the
judge wrong on 15 (12 malicious, 3 benign), the judge right and the jury wrong on 12 (5
malicious, 7 benign). Net 15 - 12 = 3; exact McNemar p = 0.70. No discordant folder shares a
judged text with another folder. The jury fixed 15 of the 118 folders the judge got wrong, 12.7%
[7.9, 19.9], and broke 12 of the 1,453 it got right, 0.8% [0.5, 1.4] (computed).

**The expectation.** The jury's pooled recall, 91.5%, lies outside the re-ask control's [91.9,
94.9]; its charged FPR, 5.6%, lies inside [3.8, 7.7]. The expectation was of the six-benchmark
pool, and SkillTrustBench, left out here, had a recall of 314/316 in the public rerun, above the
other five's 90.6%, so neither comparison tests the prediction.

**What the rerun shows, and what it cannot say.**

- On the five pool benchmarks it completed, one of the jury and the single judge of the same run
  was right and the other wrong on 27 of 1,571 folders, 15 to 12 for the jury: no measurable
  difference (p = 0.70). The jury caught 7 more of
  915 malicious folders and charged 4 more of 656 benign ones; the intervals of the two overlap
  on both rates.
- The re-ask control found the jury right where a fresh judge alone was wrong on 25 folders and
  the other way on 2, on a sample that held every error of the judge's recorded run. On the
  census the breaks count in full: 12 of the 1,453 folders the judge got right, against 15 fixed
  of its 118 errors.
- On the development data the jury lowered SCOPE-R's recall from 203 to 188 of 206: each juror
  alone caught fewer (`grok-4.7` 166, `mai-code-2` 173), and where both missed, they outvoted
  the judge.
- SkillTrustBench, 482 of the pool's 2,053 folders, is not scored, and the pooled figures and the
  expectation check are of the other five; a `--jury` run with these jurors could not complete it
  (above).
- One run of each model on one date; the benchmarks are public and not held out.
