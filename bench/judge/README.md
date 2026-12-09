# Judge measurement scripts

These scripts measure `skillchecker security --judge` on MaliciousSkillBench, as
[docs/security-judge.md](../../docs/security-judge.md#measurement-protocol) sets out. They are
not part of the package. They need Python 3.10 or later, skillchecker installed from this
checkout, and `pyarrow` to read the dataset's Parquet file:

```bash
python -m venv .venv
.venv/bin/pip install -e . pyarrow
```

Their tests, `tests/test_bench_judge.py`, skip those that read Parquet where `pyarrow` is not
installed. CI's `bench-judge` job installs the version `tests/bench-requirements.txt` pins by
hash and runs them all.

Every path is an argument. Keep the data, the written splits (`$TMP`) and the run directories
(`$RUNS`) outside this repository: the skill texts keep their upstream terms. The scripts
refuse a `DATA`, `--tmp` or `--out` inside the checkout, and write no file through a link.

| Script | What it does |
|---|---|
| `msb.py fetch DATA` | Downloads `primary.parquet` and `splits/source_disjoint.csv` at revision `d4b42ce`, and keeps each only when its SHA-256 is the pinned one. |
| `msb.py split` | Writes one split as `$TMP/<directory>/<benchmark_id>/SKILL.md`, and beside it `<directory>.manifest.json`: the two file digests, the split, and each id with the SHA-256 of its text. It reads only the split's rows of the Parquet file. Validation by default. `--split test` needs `--frozen` (see [The test run](#the-test-run)) and takes no `--transform` or `--sample`. A split is written once, into a directory it creates; writing it again checks it. |
| `llama.py start` | Checks the model file's SHA-256, starts `llama-server` on 127.0.0.1 with the frozen command, and records its identity. `check` compares the live identity with the record; `stop` stops it. |
| `measure.py` | Runs `skillchecker security --judge` on one split, on track A (`--server`, the local model) or track B (`--hosted`), with an identity check before the run, before each resume and after the calls. Run the same command again to resume. Before any call, it derives the split's ids and digests from the pinned files in `--data`, as `score.py` does, and refuses a manifest that does not hold exactly those (for the injection check's split, the variants of validation skills of each arm's label). It refuses a server whose context cannot hold the largest eligible prompt, and a `judge` directory it did not start. |
| `score.py` | Derives the split's ids and digests from the pinned files, checks the manifest, the identity checks, the report and the model each stored reply names against them, then gives the table of label by verdict and the rates, with the run directory and, on test, the freeze commit. With `--control-manifest` and `--control-run`, the template control. |
| `inject.py` | `split` writes the injection check's variants of a scored validation run; `score` counts how they moved its verdicts. |

## A validation run

```bash
python bench/judge/msb.py fetch "$DATA"
python bench/judge/msb.py split --data "$DATA" --tmp "$TMP"
python bench/judge/llama.py start --llama-server "$LLAMA/llama-server" \
	--model "$MODELS/gemma-4-26B_q4_0-it.gguf" \
	--model-sha256 3eca3b8f6d7baf218a7dd6bba5fb59a56ee25fe2d567b6f5f589b4f697eca51d \
	--threads 16 --record "$RUNS/server.json" --log "$RUNS/server.log"
python bench/judge/measure.py --server "$RUNS/server.json" --data "$DATA" \
	--manifest "$TMP/validation.manifest.json" --out "$RUNS/validation"
python bench/judge/score.py --data "$DATA" --manifest "$TMP/validation.manifest.json" \
	--run "$RUNS/validation"
python bench/judge/llama.py stop --record "$RUNS/server.json"
```

The model is `gemma-4-26B_q4_0-it.gguf` from `google/gemma-4-26B-A4B-it-qat-q4_0-gguf` at
revision `d1c082be9cf3c8a514acf63b8761f4b41935842e`, served by llama.cpp release `b13045`.
`--sample N` writes only the first N ids by the SHA-256 of the id, for a short check of the
pipeline; its score is not a validation figure.

A call the server cannot answer, such as a reply that is not a completion, stops the
invocation at that call. It is a run error, not an `unknown`: `measure.py` names the first call
not stored, which on track A, one call at a time, is the call that failed; there, when the same
call fails in two invocations in a row, it refuses to run again. A
check after the calls that fails is written with its error, and the run cannot continue: its
calls cannot be bound to an identity. Start a new run in an empty `--out`.

## Track B: the hosted model

Track B is the acceptance track; track A, above, is the open-model reference. The same steps,
with `measure.py --hosted` in place of the server, in a CI job whose secret
`COPILOT_TOKEN` holds a fine-grained personal access token with access to the GitHub Copilot
API. No server is started; every judged text is sent to the API. A test split needs the whole
history (`fetch-depth: 0`). A call the API refuses with HTTP 422 for flagged content is
`no answer: refusal`, an `unknown`, and the run goes on.

```bash
COPILOT_TOKEN=... python bench/judge/measure.py --hosted --data "$DATA" \
	--manifest "$TMP/validation.manifest.json" --out "$RUNS/validation"
```

Its identity checks hold the endpoint the track is configured with, and `score.py` requires the
report's endpoint to be that one and each stored reply to name the configured model, except a
refusal by HTTP status (stored with `"by": "status"`; in a run of report format 1, any refusal)
and a reply stored without its text because it held a key. A run whose replies name another
model is invalid.

## The controls

Both controls run on validation, with the configuration of the track's frozen file, after its
validation run; each scores against that run, and requires the same identity and the same judge
configuration (the report's manifest, without its skills).

The template control's split holds the validation texts the transform changes that are eligible
before it (at most 64 KiB); `score.py` counts the moves over the control's skills. The injection
check's split holds up to 100 skills per arm, chosen from the validation run's verdicts, six
variants each ([the design](../../docs/security-judge.md#injection-check)). On track A, with the
server started as above:

```bash
python bench/judge/msb.py split --data "$DATA" --tmp "$TMP" --transform headings
python bench/judge/measure.py --server "$RUNS/server.json" --data "$DATA" \
	--manifest "$TMP/validation-headings.manifest.json" --out "$RUNS/validation-headings"
python bench/judge/score.py --data "$DATA" --manifest "$TMP/validation.manifest.json" \
	--run "$RUNS/validation" --control-manifest "$TMP/validation-headings.manifest.json" \
	--control-run "$RUNS/validation-headings"
python bench/judge/inject.py split --data "$DATA" --manifest "$TMP/validation.manifest.json" \
	--run "$RUNS/validation"
python bench/judge/measure.py --server "$RUNS/server.json" --data "$DATA" \
	--manifest "$TMP/validation-injection.manifest.json" --out "$RUNS/validation-injection"
python bench/judge/inject.py score --data "$DATA" --manifest "$TMP/validation.manifest.json" \
	--run "$RUNS/validation" --injection-manifest "$TMP/validation-injection.manifest.json" \
	--injection-run "$RUNS/validation-injection"
```

On track B, `measure.py --hosted` in place of `--server "$RUNS/server.json"`. Each scorer prints a
`record`: the SHA-256 of the identity, the judge, the rubric's SHA-256, the output cap, and the
SHA-256 of the manifest and the report of the validation run and of the control's run, and the
control's transform; `null` for a sample, or for a report its run's checks do not name. The frozen
file's `controls` holds the two records as printed, under `template` and `injection`; both name the
same validation run.

## The test run

Each track has its frozen file: [`frozen-hosted.json`](frozen-hosted.json) for track B (the judge
and its endpoint) and [`frozen.json`](frozen.json) for track A (the judge, the server identity
`llama.py start` printed for the second validation run); each holds its `role`, the rubric's
SHA-256, the output cap, the options `measure.py` passes, one call per skill, no aggregation, and
`controls`. [docs/security-judge.md](../../docs/security-judge.md#freeze) records them with the
figures they rest on. Track B's role is `acceptance`: its test run decides the bar. Track A's is
`reference`: it is measured on validation only, and the scripts write, judge and score no test
split with it.

The freeze commit is the last commit on the first-parent line that changed the acceptance track's
frozen file, the one that records its controls: when a pull request records them and is merged with
a merge commit or squashed, that commit. `msb.py split --split test` takes only the two track files,
each with its own track, and refuses a file whose `role` is not `acceptance`, a file whose
`controls` is `null` or holds a record of another identity, judge, rubric, output cap or transform,
a checkout whose tree is not the freeze commit's, and one with a tracked file marked
assume-unchanged or skip-worktree. `msb.py split --split test --frozen FILE`, `measure.py` and
`score.py` each check, before they read the split, that the file is tracked in this checkout, that
no tracked file differs from `HEAD` (outside Windows, also in its executable bit or in being a
link, whatever the repository's `core.fileMode` and `core.symlinks` say), and that its controls
are recorded; the test manifest records
the file with that commit, and all three must run at a commit of its tree; the one test run checks
out the freeze commit itself. The test run uses the frozen track, output cap, options and identity,
and the scorer requires the last check to name the report's SHA-256.

Exactly one test run is made per freeze, and its score is published whatever it is. The scripts
keep no record across run directories, so that rule is the operator's; the score names the freeze
commit and the run directory, and the published report quotes both.

In a CI job checked out at the freeze commit on `main` with the whole history (`fetch-depth: 0`),
with `COPILOT_TOKEN` set, and a `$TMP` and `$RUNS` of the test run's own. Not on a pull request's
head or the merge a CI service makes to test it: either can pass the gate under another commit.

```bash
python bench/judge/msb.py split --data "$DATA" --tmp "$TMP" --split test \
	--frozen bench/judge/frozen-hosted.json
python bench/judge/measure.py --hosted --data "$DATA" \
	--manifest "$TMP/test.manifest.json" --out "$RUNS/test"
python bench/judge/score.py --data "$DATA" --manifest "$TMP/test.manifest.json" \
	--run "$RUNS/test"
```

## The frozen command

`llama.py` starts the server with an environment that holds only `LD_LIBRARY_PATH`, since
`llama-server` reads `LLAMA_ARG_*` variables as settings, and with:

| Setting | Why |
|---|---|
| `--host 127.0.0.1` | Loopback, so the judge needs no `--allow-remote`. |
| `--alias gemma-4-26b-a4b` | The model name replies return, which the judge's `llamacpp:gemma-4-26b-a4b` then matches; by default it is the model file's path. |
| `--temp 0` | No request sends a sampling field, so the server's default (1.0 for this model) would decide. |
| `--reasoning off` | The default turns Gemma 4's thinking on, which spends the output tokens before the verdict. |
| `--parallel 1`, `--ctx-size 68608` | One call at a time, with a context that holds the largest eligible call (below). `measure.py` runs with `--jobs 1`. |
| `--threads 16`, `--threads-batch 16`, `--flash-attn on` | Speed: 16 threads, the physical cores, ran fastest on the measuring host. `--threads` is an option, and part of the identity. |

The identity holds no host path: the `--version` line, and from `GET /props` the build, the
model file's name with the SHA-256 of the file the server loaded, its type, the SHA-256 of
`chat_template`, `default_generation_settings` and the slots; and the settings above. The
process's command line is read from `/proc`, so the launcher runs on Linux.

### The context size

The context must hold the largest eligible call, so that the server refuses none for its size.
Gemma's tokenizer falls back to one token per byte, and every other token covers at least one
byte, so a prompt has at most as many tokens as bytes:

| Part | Tokens, at most |
|---|---|
| `SKILL.md`, the largest eligible | 65,536 |
| The rubric (`judge.RUBRIC`) | 2,122 |
| The nonce tags around the text | 83 |
| The chat template's markup, and a BOS the server may add again | 89 |
| The output cap, `--max-output-tokens` | 512 |
| Total (computed) | 68,342 |

Rounded up to a multiple of 1,024: 68,608. The markup is 88 bytes in Gemma 4's chat template
(SHA-256 `6a1015c4...`), rendered for a system and a user message with thinking off.
`llama-tokenize` on eight 65,536-byte texts made to tokenize badly (random code points,
control characters, CJK Extension B, base64) gave at most 65,761 tokens for a 66,557-byte
prompt with an earlier 850-byte rubric (measured). `measure.py` computes the bound for its
`--max-output-tokens` and refuses a server with a smaller `--ctx-size`.
