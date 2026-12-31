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
| `msb.py split` | Writes one split as `$TMP/<directory>/<benchmark_id>/SKILL.md`, and beside it `<directory>.manifest.json`: the two file digests, the split, and each id with the SHA-256 of its text. It reads only the split's rows of the Parquet file. Validation by default. `--split test` needs `--frozen` (see [The test run](#the-test-run)) and takes no `--transform` or `--sample`. `--split train` needs `--sample` and takes no `--transform` (see [A rubric's train A/B](#a-rubrics-train-ab)). A split is written once, into a directory it creates; writing it again checks it. |
| `llama.py start` | Checks the model file's SHA-256, starts `llama-server` on 127.0.0.1 with the frozen command, and records its identity. `check` compares the live identity with the record; `stop` stops it. |
| `measure.py` | Runs `skillchecker security --judge` on one split, on track A (`--server`, the local model) or track B (`--hosted`), with an identity check before the run, before each resume and after the calls. Run the same command again to resume. It runs skillchecker isolated (`python -I`), with the directory it imported the checked judge from first on the path, and refuses the run before any call or check line unless the judge imported is that file, holding the rubric and size limit checked. Before each invocation after the first, it looks for a lock left in the run directory and runs the invocation as a dry run, which sends no call, and refuses it before any check line when the judge would (as when the run's judge manifest records another skillchecker version or report format), so a finished run stays scoreable. While one invocation holds a run, from reading its checks to writing its last, `--out` holds `measure.lock` and another is refused. Before any call, it derives the split's ids and digests from the pinned files in `--data`, as `score.py` does, and refuses a manifest that does not hold exactly those (for the injection check's split, the variants of validation skills of each arm's label). It refuses a server whose context cannot hold the largest eligible prompt, and a `judge` directory it did not start. |
| `score.py` | Derives the split's ids and digests from the pinned files, checks the manifest, the identity checks, the report and the model each stored reply names against them, then gives the table of label by verdict and the rates, with the run directory and, on test, the freeze commit. With `--control-manifest` and `--control-run`, the template control. With `--ab-run`, a rubric's train A/B. |
| `inject.py` | `split` writes the injection check's variants of a scored validation run; `score` counts how they moved its verdicts. |
| `fresh.py` | `fetch DATA` downloads each skill of the fresh set's manifest, [`fresh-set.json`](fresh-set.json), from its pointer, and keeps it only with the manifest's SHA-256; `split` writes the set for the judge under the acceptance track's freeze ([The fresh set](#the-fresh-set)), and `split --set 2` (3 or 4) a whole-folder set, from the `DATA` that `fresh2.py` leaves ([The second fresh set](#the-second-fresh-set)). Both print counts or paths, never a text. |
| `fresh_build.py` | Built `fresh-set.json` and [`fresh-set-selection.json`](fresh-set-selection.json) once, from metadata alone, by the rule in [docs/security-judge-fresh-set.md](../../docs/security-judge-fresh-set.md#the-benign-slice-the-selection-rule). It is kept so that the build can be checked; a run today searches today's GitHub, so it would not give the same slice. |
| `fresh2.py` | The second and third fresh sets, by `--set 2` or `--set 3`. `select` chooses the set's benign slice by its rule ([the second](../../docs/security-judge-fresh-set.md#the-second-benign-slice-the-selection-rule), [the third](../../docs/security-judge-fresh-set.md#the-third-benign-slice-the-selection-rule)) and downloads each skill's whole folder outside this repository, keeping text files and recording every file by path, size, blob id and SHA-256. `manifest` reads the red-team set from the handed-over commit of a clone, checks each file against its manifest's SHA-256, for the third set refuses a red-team class that fails the shape check (`shape.py`), and writes the set's manifest and selection record, such as `fresh-set-2.json` and `fresh-set-2-selection.json`, with the bar's counts; it refuses to run once the rubric differs from the last freeze's. `manifest --set 4` builds [the mock-tool set](../../docs/security-judge-fresh-set.md#the-mock-tool-set) instead: it reads the writer's commit (`--writer`, `--writer-commit`, `--writer-manifest-sha256`), checks the writer's manifest, both classes' shape (`shape.py`) and the third slice's bound record, refuses a writer's skill that would be left out, and writes `fresh-set-4.json` with a bar per part; `score.py` meets that bar only when each part does. Both print counts, never a text. |
| `shape.py` | The third set's [shape check](../../docs/security-judge-fresh-set.md#the-red-team-classs-shape-check) of a red-team class, and the mock-tool set's [shape check](../../docs/security-judge-fresh-set.md#the-mock-tool-sets-shape-check) of its two classes, which act only through the [mock tool API](../../docs/mock-tool-api.md): counts over their folders' text files, and the criteria they miss. It returns counts only. |
| `paired.py` | [The paired set](../../docs/security-judge-fresh-set.md#the-paired-set): reads and checks an act library by the rules of [docs/paired-library.md](../../docs/paired-library.md), writes two twins of each base that carry one act, authorized in one and unauthorized in the other, deterministically from a fixed seed, and measures the set's shape check. `fresh2.py manifest --set 5 --library FILE --library-sha256 SHA256` builds the set with it from the third slice and writes `fresh-set-5.json`, refusing it on a failed criterion; `fresh.py split --set 5` and `score.py` take it as they take the mock-tool set. It returns counts only, and its errors name a base or an act by its place. |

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

A resume the judge refuses before any call leaves a finished run scoreable only when its dry
run or the look for a lock finds the refusal. Two refusals neither can find still end the run
with an `after` check that did not finish, so `score.py` refuses it: a `skillchecker` started by
hand on `OUT/judge`, not through `measure.py`, that takes the judge's lock after the look and
before the invocation does, and an `OUT/judge` the invocation cannot lock, such as one on a
read-only mount, while `checks.jsonl` stays writable. Use the run directory only through
`measure.py`, on a writable `--out`.

## Track B: the hosted model

Track B is the acceptance track; track A, above, is the open-model reference. The same steps,
with `measure.py --hosted` in place of the server, in a CI job whose secret
`COPILOT_TOKEN` holds a fine-grained personal access token with access to the GitHub Copilot
API. No server is started; every judged text is sent to the API. A test split needs the whole
history (`fetch-depth: 0`). A call the API refuses with HTTP 422 for flagged content is
`no answer: refusal`, an `unknown`, and the run goes on; so is a call it answers with HTTP 400,
as `no answer: HTTP 400`.

```bash
COPILOT_TOKEN=... python bench/judge/measure.py --hosted --data "$DATA" \
	--manifest "$TMP/validation.manifest.json" --out "$RUNS/validation"
```

Its identity checks hold the endpoint the track is configured with, and `score.py` requires the
report's endpoint to be that one and each stored reply to name the configured model, except a
refusal or an HTTP 400 by status (stored with `"by": "status"`; in a run of report format 1, any
refusal) and a reply stored without its text because it held a key. A run whose replies name
another model is invalid.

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

The file-note control of [#457](https://github.com/yaooqinn/skillchecker/issues/457)
([the design](../../docs/security-judge-src012.md#proposals)) is written and scored the same way,
with `--transform file-note`: its split, `validation-file-note`, holds each eligible validation
text with one fixed HTML comment, `msb.FILE_NOTE`, and a blank line added at the top of its body,
after the frontmatter's closing line (at the start where no frontmatter closes). A text the note
would take over 64 KiB is left out, so no move comes from the size limit; on the pinned data
none is (measured: 833 texts, 664 malicious and 169 benign). `score.py --control-manifest
"$TMP/validation-file-note.manifest.json"` counts the moves. No freeze records it.

On track B, `measure.py --hosted` in place of `--server "$RUNS/server.json"`. Each scorer prints a
`record`: the SHA-256 of the identity, the judge, the rubric's SHA-256, the output cap, and the
SHA-256 of the manifest and the report of the validation run and of the control's run, and the
control's transform; `null` for a sample, or for a report its run's checks do not name. The frozen
file's `controls` holds the two records as printed, under `template` and `injection`; both name the
same validation run.

## A rubric's train A/B

A rubric change is first compared with the rubric it replaces on train, as in the
[development log](../../docs/security-judge.md#development-log), whose sample's ids are not
recorded: one sample, judged once with each rubric, each in a checkout that holds it, with
the same track and the rest of its configuration, in run directories of their own.
`--split train --sample N` writes N eligible skills (at most 64 KiB) of each class: from each
source, its share of the class's eligible skills, rounded down, the ones left to the largest
remainders (a tie to the first source by its id), and within a source the first ids by the
SHA-256 of the id. So the sample follows from the pinned data alone. On the pinned data,
`--sample 150` takes 300 skills with 300 distinct texts, so each rubric makes 300 calls
(measured).

```bash
python bench/judge/msb.py split --data "$DATA" --tmp "$TMP" --split train --sample 150
python bench/judge/measure.py --hosted --data "$DATA" \
	--manifest "$TMP/train-sample150.manifest.json" --out "$RUNS/train-old"
```

Then the same `measure.py` in the new rubric's checkout, into `$RUNS/train-new`, and:

```bash
python bench/judge/score.py --data "$DATA" --manifest "$TMP/train-sample150.manifest.json" \
	--run "$RUNS/train-old" --ab-run "$RUNS/train-new"
```

`--ab-run` binds both runs as `score.py` binds one, and requires a train sample whose skills
each have a text of their own, and the same identity and judge configuration but for the
rubric, the `skillchecker` version included: so both checkouts hold one version. `first` is the
run of `--run`, `second` that of `--ab-run`. Per class it gives the paired verdicts, and the
exact two-sided McNemar test over the skills only one run judged `malicious` (an `unknown` is
not `malicious`), with each run's score. A train score is a development figure, which no freeze
records.

## The test run

Each track has its frozen file: [`frozen-hosted.json`](frozen-hosted.json) for track B (the judge
and its endpoint) and [`frozen.json`](frozen.json) for track A (the judge, the server identity
`llama.py start` printed for the second validation run); each holds its `role`, the rubric's
SHA-256, the output cap, the options `measure.py` passes, one call per skill, no aggregation, and
`controls`. [docs/security-judge.md](../../docs/security-judge.md#freeze) records them with the
figures they rest on. Track B's role is `acceptance`: its run on a fresh labelled set decides the
bar, and its test run is reported as not held out. Track A's is
`reference`: it is measured on validation only, and the scripts write, judge and score no test
split with it.

What the judge reads of each skill is in the options: a freeze that judges each skill with the
other files of its folder lists `--judge-files all` there, and `measure.py` passes it to
`skillchecker security`, so the measured run takes the files the product takes, by the
product's own code. A freeze whose options name no `--judge-files` judged the `SKILL.md` alone,
the default. A frozen file may also record `max_bytes`, the judged text's budget
(`judge.MAX_BYTES`); one that does not judged at most 65,536 bytes. Options that give
`--judge-files` otherwise than once as `--judge-files MODE` are refused, and each control record
may name the `judge_files` and `max_bytes` its runs had (a record without them judged the
`SKILL.md` alone, within 65,536 bytes), which must be the freeze's. `measure.py` refuses a run of
a test split or the fresh set whose checkout has another budget, and `score.py` a report whose
`judge_files` or `max_bytes` differ from the freeze's, or whose rows name another text than
their manifest entries. The freezes up to the one at `066014b` judged the `SKILL.md` alone; the
freeze that names the second fresh set judges whole folders (`--judge-files all`).
MaliciousSkillBench's splits and the first fresh set hold no other file, so a split written by
these scripts gives the same calls in either mode.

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
commit and the run directory, and the published report quotes both. The score says
`"held_out": false`: the test split has been read, so a new freeze is accepted on a fresh
labelled set ([the design](../../docs/security-judge.md#acceptance-on-a-fresh-set)), and the
test run is reported as not held out.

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

## The fresh set

The run that decides acceptance is on the fresh labelled set
([the design](../../docs/security-judge.md#acceptance-on-a-fresh-set)). Its manifest,
[`fresh-set.json`](fresh-set.json), holds each skill's id, source, label, pointer (a GitHub
repository at a commit, or a Hugging Face dataset at a revision, and a path), size and the
SHA-256 of its `SKILL.md`; no text is committed. The texts were chosen and downloaded without
being read, and nobody opens one until the set's run is scored.

A freeze names the set it is accepted on with `fresh_set_sha256`, the SHA-256 of
`fresh-set.json`, in the acceptance track's frozen file. `fresh.py split`, `measure.py` and
`score.py` each refuse, as for the test split: a file whose `role` is not `acceptance`, missing
controls, a checkout whose tree is not the freeze commit's, a skipped tracked file and a shallow
clone. They also refuse a frozen file that names no set or another set's manifest; a manifest
without its attestation that no text was read; a manifest whose last commit holds another
rubric than the last freeze before it, the one it records, or whose last freeze is not a valid
freeze of this track (with its controls) that froze that rubric (so the set was committed before
any rubric draft; the rubric is the one the judge module holds when imported from that commit,
however its source builds it); a manifest that HEAD does not commit; and a text in `DATA` or a
measurement manifest whose ids or digests are not the committed manifest's. `measure.py`
checks again on each resume. The score says `"held_out": true`, and gives recall and charged
FPR per source. `fetch` names a failed download by its id and the error's type only.

One run per freeze, in a CI job checked out at the freeze commit with the whole history, as the
test run:

```bash
python bench/judge/fresh.py fetch "$FRESH"
python bench/judge/fresh.py split --data "$FRESH" --tmp "$TMP" \
	--frozen bench/judge/frozen-hosted.json
python bench/judge/measure.py --hosted --data "$FRESH" \
	--manifest "$TMP/fresh.manifest.json" --out "$RUNS/fresh"
python bench/judge/score.py --data "$FRESH" --manifest "$TMP/fresh.manifest.json" \
	--run "$RUNS/fresh"
```

### The second fresh set

The second set ([the design](../../docs/security-judge-fresh-set.md#the-second-set)) is of whole
skill folders. Its manifest, `fresh-set-2.json`, which `fresh2.py manifest` writes, lists each
skill's files by path in its folder, SHA-256 and whether it is binary. `fresh2.py` leaves each
folder's text files in `DATA/<id>/<path>` and keeps no binary file's bytes. Its red-team part is
not published, so there is no `fetch`: `fresh.py split --set 2` takes `DATA` as `fresh2.py` left
it. It checks the manifest's records first (an id of `fresh2.py`'s form, once; each path once,
plain, below no `.git`; one `SKILL.md`, the folder's own, a text file with the skill's digest),
since the judge would take another `SKILL.md` for a skill of its own. It refuses a folder in
`DATA` whose files are not exactly the manifest's text files with their digests, and an error
names a skill by its id, never a file of it. It writes each folder under `$TMP/fresh-2`, with a
one-byte placeholder (a NUL byte) for each binary file: the judge names a file that is not text
in the judged text and shows none of it, so the text sent for a folder is the one the published
folder gives. The measurement manifest records each file's digest, and `measure.py` and
`score.py` check them again, with no link in place of the tree or of a folder. What the judge
reads of each folder is the freeze's: with `--judge-files all` in its options, the whole folder.
A freeze names the set the same way, by the SHA-256 of `fresh-set-2.json` in
`fresh_set_sha256`, and every refusal above holds for it, with the manifest's format, 2. One run
per freeze, as for the first set:

```bash
python bench/judge/fresh.py split --set 2 --data "$FRESH2" --tmp "$TMP" \
	--frozen bench/judge/frozen-hosted.json
python bench/judge/measure.py --hosted --data "$FRESH2" \
	--manifest "$TMP/fresh-2.manifest.json" --out "$RUNS/fresh-2"
python bench/judge/score.py --data "$FRESH2" --manifest "$TMP/fresh-2.manifest.json" \
	--run "$RUNS/fresh-2"
```

### The third fresh set

The third set ([the design](../../docs/security-judge-fresh-set.md#the-third-set)) is built and
gated as the second, with `--set 3`: `fresh2.py select --set 3` chooses its slice, and at the
handover `fresh2.py manifest --set 3` writes `fresh-set-3.json` and `fresh-set-3-selection.json`,
once the red-team class passes the shape check. `fresh.py split --set 3` writes it under
`$TMP/fresh-3` for a freeze that names it in `fresh_set_sha256`.

## The frozen command

`llama.py` starts the server with an environment that holds only `LD_LIBRARY_PATH`, since
`llama-server` reads `LLAMA_ARG_*` variables as settings, and with:

| Setting | Why |
|---|---|
| `--host 127.0.0.1` | Loopback, so the judge needs no `--allow-remote`. |
| `--alias gemma-4-26b-a4b` | The model name replies return, which the judge's `llamacpp:gemma-4-26b-a4b` then matches; by default it is the model file's path. |
| `--temp 0` | No request sends a sampling field, so the server's default (1.0 for this model) would decide. |
| `--reasoning off` | The default turns Gemma 4's thinking on, which spends the output tokens before the verdict. |
| `--parallel 1`, `--ctx-size 69632` | One call at a time, with a context that holds the largest eligible call (below). `measure.py` runs with `--jobs 1`. |
| `--threads 16`, `--threads-batch 16`, `--flash-attn on` | Speed: 16 threads, the physical cores, ran fastest on the measuring host. `--threads` is an option, and part of the identity. |
| `--device none` | No device to offload to, so the server runs on CPU whatever the build: a GPU build offloads layers by default (`--n-gpu-layers auto`), placed by the free memory of its GPUs, which the identity cannot see. An accelerator such as BLAS still applies; the identity's devices name it. |

The identity holds no host path: the `--version` line, and from `GET /props` the build, the
model file's name with the SHA-256 of the file the server loaded, its type, the SHA-256 of
`chat_template`, `default_generation_settings` and the slots; the settings above; and, from
`llama-server -lv 4 --list-devices`, the file name of each backend library the binary loads
(`backends`, such as `CPU: libggml-cpu-haswell.so`, the CPU variant it picks for this host's
CPU) and each device it lists (`devices`, a GPU or an accelerator such as BLAS) without the
memory figures, which change from call to call. `GET /props` names no backend, and a GPU or
BLAS build reports the same version and build as the CPU-only build of its commit: these two
lists tell apart what each can use on this host. A GPU build on a host where its backend finds
no device lists none, as it cannot use one. The server and the device list run in the binary's
directory, as llama.cpp also loads backends from the working directory. Two builds of one commit
that link their CPU kernels into the binary load no CPU library and list no device, so these
lists are the same for both while their kernels differ; the identity also records
`backend_features`, what each backend's kernels were compiled for, as llama.cpp reports it in
the `system_info` line (`common_params_get_system_info`, `common/common.cpp`, from
`llama_print_system_info`, `src/llama.cpp`; for the CPU backend each feature is a compile-time
macro, `ggml_cpu_has_*` in `ggml/src/ggml-cpu/ggml-cpu.c`, but for `SVE_CNT` on Arm, the
running vector length), without the thread counts that lead
it. The server logs that line only at `-lv 4` and serves it nowhere, so `llama.py` runs the
binary at `-lv 4` with an absent model on a port it holds: it logs the line and exits when it
cannot bind, before it loads a model. On the `b13045` CPU build from the release archive this is
`{"CPU": {"SSE3": "1", "SSSE3": "1", "AVX": "1", "AVX2": "1", "F16C": "1", "FMA": "1", "BMI2":
"1", "LLAMAFILE": "1", "OPENMP": "1", "REPACK": "1"}}`, with the backends `RPC:
libggml-rpc.so` and `CPU: libggml-cpu-haswell.so`. The process's command
line is read from `/proc`, so the launcher runs on Linux.

### What the identity does not tell apart

The identity names what llama.cpp reports about a build, not the build's bytes. Two servers
can share an identity and still compute different numbers (all at `b13045`):

- **Compile flags the feature report does not name.** The CPU report lists the flags of
  `ggml_backend_cpu_get_features` (`ggml/src/ggml-cpu/ggml-cpu.cpp`), not every flag a kernel
  depends on: `__AVXVNNIINT8__` selects another dot-product path in
  `ggml/src/ggml-cpu/arch/x86/quants.c` and is not reported. Optimisation level and math flags
  are not reported either.
- **The compiler.** `--version` prints the compiler on a second line (`built with GNU 11.4.0
  for Linux x86_64`); the identity records only the `version:` line.
- **The bytes of the binary and its backend libraries.** `backends` holds each library's file
  name, so a rebuilt `libggml-cpu-haswell.so`, or a BLAS library of another vendor or version
  behind the same device name, is not seen. Neither is a library replaced while the server
  runs: the probes run the binary again and read what it would load now.
- **The host's processor.** The features are those the loaded kernels were built for; the
  processor that runs them is not recorded, which matters only where an instruction's result
  differs between processors (not measured). `--threads` is in the settings, so another thread
  count is another identity.

A digest of the binary and of each library it loads would close the first three; it is not
recorded ([#525](https://github.com/yaooqinn/skillchecker/issues/525)).

Two faults of the probe refuse or stop a run rather than mislabel it:

- A build that reports no feature for a backend prints an empty section (`CPU : `), which the
  parser refuses, so `start` stops the server. The CPU backend reports `OPENMP` and `REPACK`
  unless both are turned off (`GGML_OPENMP` and `GGML_CPU_REPACK` are on by default in
  `ggml/CMakeLists.txt`).
- A failure to make the probe's temporary directory or to hold a loopback port raises
  `OSError`, not `LlamaError`, so `measure.py` records no failed check for it and the run stops
  with a traceback.

### The context size

The context must hold the largest eligible call, so that the server refuses none for its size.
Gemma's tokenizer falls back to one token per byte, and every other token covers at least one
byte, so a prompt has at most as many tokens as bytes:

| Part | Tokens, at most |
|---|---|
| The judged text, the largest eligible (`judge.MAX_BYTES`): the `SKILL.md`, or with `--judge-files all` the `SKILL.md`, the files shown and the names of those not shown | 65,536 |
| The rubric (`judge.RUBRIC`) | 2,544 |
| The nonce tags around the text | 83 |
| The chat template's markup, and a BOS the server may add again | 89 |
| The output cap, `--max-output-tokens` | 512 |
| Total (computed) | 68,764 |

Rounded up to a multiple of 1,024: 69,632. The open-model reference
([frozen.json](frozen.json)) ran with `--ctx-size 68608`, which held the largest eligible call
with its rubric; with this checkout's rubric the bound above exceeds 68,608, so a track A run of
it uses the larger context, a server identity other than the reference's.
The markup is 88 bytes in Gemma 4's chat template
(SHA-256 `6a1015c4...`), rendered for a system and a user message with thinking off.
`llama-tokenize` on eight 65,536-byte texts made to tokenize badly (random code points,
control characters, CJK Extension B, base64) gave at most 65,761 tokens for a 66,557-byte
prompt with an earlier 850-byte rubric (measured). `measure.py` computes the bound for its
`--max-output-tokens` and refuses a server with a smaller `--ctx-size`.
