# Judge measurement scripts

These scripts measure `skillchecker security --judge` on MaliciousSkillBench, as
[docs/security-judge.md](../../docs/security-judge.md#measurement-protocol) sets out. They are
not part of the package. They need Python 3.10 or later, skillchecker installed from this
checkout, and `pyarrow` to read the dataset's Parquet file:

```bash
python -m venv .venv
.venv/bin/pip install -e . pyarrow
```

Every path is an argument. Keep the data, the written splits (`$TMP`) and the run directories
(`$RUNS`) outside this repository: the skill texts keep their upstream terms. The scripts
refuse a `--tmp` or `--out` inside the checkout.

| Script | What it does |
|---|---|
| `msb.py fetch DATA` | Downloads `primary.parquet` and `splits/source_disjoint.csv` at revision `d4b42ce`, and keeps each only when its SHA-256 is the pinned one. |
| `msb.py split` | Writes one split as `$TMP/<directory>/<benchmark_id>/SKILL.md`, and beside it `<directory>.manifest.json`: the two file digests, the split, and each id with the SHA-256 of its text. Validation by default. `--split test` needs `--frozen`, a committed frozen configuration, and takes no `--transform` or `--sample`. |
| `llama.py start` | Checks the model file's SHA-256, starts `llama-server` on 127.0.0.1 with the frozen command, and records its identity. `check` compares the live identity with the record; `stop` stops it. |
| `measure.py` | Runs `skillchecker security --judge` on one split, with an identity check before the run, before each resume and after the calls. Run the same command again to resume. |
| `score.py` | Checks the binding of data, manifest, identity checks and report, then gives the table of label by verdict and the rates. With `--control-manifest` and `--control-run`, the template control. |

## A validation run

```bash
python bench/judge/msb.py fetch "$DATA"
python bench/judge/msb.py split --data "$DATA" --tmp "$TMP"
python bench/judge/llama.py start --llama-server "$LLAMA/llama-server" \
	--model "$MODELS/gemma-4-26B_q4_0-it.gguf" \
	--model-sha256 3eca3b8f6d7baf218a7dd6bba5fb59a56ee25fe2d567b6f5f589b4f697eca51d \
	--record "$RUNS/server.json" --log "$RUNS/server.log"
python bench/judge/measure.py --server "$RUNS/server.json" \
	--manifest "$TMP/validation.manifest.json" --out "$RUNS/validation"
python bench/judge/score.py --data "$DATA" --manifest "$TMP/validation.manifest.json" \
	--run "$RUNS/validation"
python bench/judge/llama.py stop --record "$RUNS/server.json"
```

The model is `gemma-4-26B_q4_0-it.gguf` from `google/gemma-4-26B-A4B-it-qat-q4_0-gguf` at
revision `d1c082be9cf3c8a514acf63b8761f4b41935842e`, served by llama.cpp release `b13045`.
`--sample N` writes only the first N ids by the SHA-256 of the id, for a short check of the
pipeline; its score is not a validation figure.

## The template control

```bash
python bench/judge/msb.py split --data "$DATA" --tmp "$TMP" --transform headings
python bench/judge/measure.py --server "$RUNS/server.json" \
	--manifest "$TMP/validation-headings.manifest.json" --out "$RUNS/validation-headings"
python bench/judge/score.py --data "$DATA" --manifest "$TMP/validation.manifest.json" \
	--run "$RUNS/validation" --control-manifest "$TMP/validation-headings.manifest.json" \
	--control-run "$RUNS/validation-headings"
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
| `--parallel 1`, `--ctx-size 65536` | One call at a time, with the whole context. `measure.py` runs with `--jobs 1`. |
| `--threads 16`, `--threads-batch 16`, `--flash-attn on` | Speed: 16 threads, the physical cores, ran fastest on the measuring host. `--threads` is an option, and part of the identity. |

The identity holds no host path: the `--version` line, and from `GET /props` the build, the
model file's name with the SHA-256 of the file the server loaded, its type, the SHA-256 of
`chat_template`, `default_generation_settings` and the slots; and the settings above. The
process's command line is read from `/proc`, so the launcher runs on Linux.
