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

- **Repair, not a head-to-head.** Half of the sample is every error the judge made in one run,
  so it was selected by the judge's own mistakes. The sample measures how often the jury
  repairs those errors and how often it breaks a correct verdict. It is not an unbiased
  comparison of the two on the same draw, and some of the judge's errors may be its run-to-run
  variance, which a rerun of the judge alone would also move: two runs of the same texts
  disagreed on 8 of 169 benign skills ([Public benchmark results](security-judge.md#the-rerun-at-the-freeze-6986667)).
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
benchmark with one row per `SKILL.md`, were kept with the run outside this repository.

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
(or `anthropic,https://api.githubcopilot.com/v1` for Claude). The rubric is the freeze's:
`judge.py`'s rubric and file selection have not changed since `6986667`, only the report's
preview label, and the digest check above holds the texts to the rerun's.

`jury.py score` binds each juror's run before it reads a verdict: complete, report format 3,
the frozen rubric, output cap and `--judge-files all`, the Copilot API's host and header, one
row per sampled `SKILL.md` with the rerun's digests, and stored calls that are the report's and
each name the configured model (or the name the provider writes for it, given as `RUN=NAME`) or,
with no reply, none.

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

Not yet run.
