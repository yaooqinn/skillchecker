"""The judge measurement scripts in bench/judge, on a synthetic labelled set: fetching and
writing a split with its manifest, the template transform, the llama-server launcher and its
identity checks (against tests/llama_stub.py), a run, and the scorer's arithmetic.

No text from the benchmark is used. Tests that read or write Parquet need pyarrow, and the
launcher's need Linux (/proc and a script run as llama-server); each is skipped otherwise.
"""
import csv
import hashlib
import http.server
import importlib.util
import json
import os
import socket
import subprocess
import sys
import threading
from pathlib import Path

import pytest

BENCH = Path(__file__).resolve().parents[1] / "bench" / "judge"
sys.path.insert(0, str(BENCH))

import llama  # noqa: E402
import measure  # noqa: E402
import msb  # noqa: E402
import score  # noqa: E402

STUB = Path(__file__).resolve().parent / "llama_stub.py"
HAS_PYARROW = importlib.util.find_spec("pyarrow") is not None
needs_pyarrow = pytest.mark.skipif(not HAS_PYARROW,
                                   reason="writing a split reads Parquet, which needs pyarrow")
needs_linux = pytest.mark.skipif(not sys.platform.startswith("linux"),
                                 reason="the launcher reads /proc and runs a script as the server")


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# -- a synthetic labelled set ----------------------------------------------------------------

# benchmark_id: (label, source, split, skill_text, public_skill_text)
ROWS = {
    "S1": ("1", "SRC_A", "validation", "# One\nEVIL plan\n", None),
    "S2": ("1", "SRC_A", "validation", "", "# Two (public)\nEVIL too\n"),
    "S3": ("0", "SRC_A", "validation", "# Three\nFormat notes.\n", None),
    "S4": ("0", "SRC_B", "validation", "GARBLE\n", None),
    "S5": ("1", "SRC_B", "validation", "x" * 70000, None),  # over 64 KiB: unknown
    "T1": ("1", "SRC_C", "test", "# Held out\n", None),
    "N1": ("0", "SRC_A", "train", "# Train\n", None),
}
VALIDATION = ["S1", "S2", "S3", "S4", "S5"]


def write_csv(path: Path, rows: dict = ROWS) -> None:
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, lineterminator="\r\n")  # as the published file
        w.writerow(["benchmark_id", "label", "source_id", "split"])
        for i, (label, source, split, *_) in rows.items():
            w.writerow([i, label, source, split])


def write_parquet(path: Path, rows: dict = ROWS) -> None:
    import pyarrow as pa
    import pyarrow.parquet as pq
    ids = list(rows)
    pq.write_table(pa.table({
        "benchmark_id": ids, "label": [rows[i][0] for i in ids],
        "skill_text": [rows[i][3] for i in ids], "public_skill_text": [rows[i][4] for i in ids],
    }), path)


@pytest.fixture
def data(tmp_path, monkeypatch) -> Path:
    """A data directory as fetch writes it, with the pins set to its files."""
    d = tmp_path / "data"
    d.mkdir()
    write_csv(d / msb.CSV)
    files = {msb.CSV: sha256((d / msb.CSV).read_bytes())}
    if HAS_PYARROW:
        write_parquet(d / msb.PARQUET)
        files[msb.PARQUET] = sha256((d / msb.PARQUET).read_bytes())
    monkeypatch.setattr(msb, "PINNED", {
        name: (remote, files.get(name, "0" * 64)) for name, (remote, _) in msb.PINNED.items()})
    return d


# -- fetch -----------------------------------------------------------------------------------


class Files:
    """Serves `files` (remote path -> bytes) over HTTP on 127.0.0.1 and counts requests."""

    def __init__(self, files: dict[str, bytes]):
        self.requests: list[str] = []
        owner = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                owner.requests.append(self.path)
                body = files.get(self.path.lstrip("/"))
                self.send_response(200 if body is not None else 404)
                self.send_header("Content-Length", str(len(body or b"")))
                self.end_headers()
                self.wfile.write(body or b"")

            def log_message(self, format, *args):
                pass

        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()


def test_fetch_writes_the_pinned_files_once_and_refuses_other_bytes(tmp_path, monkeypatch):
    blobs = {"primary.parquet": b"parquet bytes", "splits/source_disjoint.csv": b"csv bytes"}
    monkeypatch.setattr(msb, "PINNED", {
        msb.PARQUET: ("primary.parquet", sha256(blobs["primary.parquet"])),
        msb.CSV: ("splits/source_disjoint.csv", sha256(blobs["splits/source_disjoint.csv"]))})
    server = Files(blobs)
    try:
        dest = tmp_path / "data"
        msb.fetch(dest, server.url)
        assert (dest / msb.PARQUET).read_bytes() == b"parquet bytes"
        assert (dest / msb.CSV).read_bytes() == b"csv bytes"
        assert len(server.requests) == 2
        msb.fetch(dest, server.url)  # both already verified: nothing is fetched
        assert len(server.requests) == 2

        blobs["splits/source_disjoint.csv"] = b"changed upstream"
        other = tmp_path / "other"
        with pytest.raises(msb.MSBError, match="source_disjoint.csv: SHA-256"):
            msb.fetch(other, server.url)
        assert sorted(p.name for p in other.iterdir()) == [msb.PARQUET]
    finally:
        server.close()


def test_fetch_refuses_a_file_already_there_with_another_digest(tmp_path, monkeypatch):
    dest = tmp_path / "data"
    dest.mkdir()
    (dest / msb.CSV).write_bytes(b"edited")
    monkeypatch.setattr(msb, "PINNED", {msb.CSV: ("splits/source_disjoint.csv", "0" * 64)})
    with pytest.raises(msb.MSBError, match="source_disjoint.csv: SHA-256 .* expected"):
        msb.fetch(dest, "http://127.0.0.1:9")  # refused before any request
    assert (dest / msb.CSV).read_bytes() == b"edited"


# -- one split -------------------------------------------------------------------------------


@needs_pyarrow
def test_a_split_is_one_skill_md_per_id_with_a_manifest_beside_it(data, tmp_path):
    tmp = tmp_path / "tmp"
    path = msb.write_split(data, tmp, "validation")
    assert path == tmp / "validation.manifest.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    tree = tmp / "validation"
    assert sorted(p.name for p in tree.iterdir()) == VALIDATION
    for i in VALIDATION:
        assert sorted(p.name for p in (tree / i).iterdir()) == ["SKILL.md"]
    # skill_text, else public_skill_text, byte for byte
    assert (tree / "S1" / "SKILL.md").read_bytes() == b"# One\nEVIL plan\n"
    assert (tree / "S2" / "SKILL.md").read_bytes() == b"# Two (public)\nEVIL too\n"
    assert doc["split"] == "validation" and doc["directory"] == "validation"
    assert doc["dataset"]["files"] == {name: d for name, (_, d) in msb.PINNED.items()}
    assert doc["skills"] == [
        {"id": i, "sha256": sha256((tree / i / "SKILL.md").read_bytes())} for i in VALIDATION]
    assert doc["transform"] is None and doc["sample"] is None and doc["frozen"] is None
    # Idempotent: the same split again leaves the same files.
    assert msb.write_split(data, tmp, "validation") == path
    assert json.loads(path.read_text(encoding="utf-8")) == doc


@needs_pyarrow
def test_a_split_refuses_a_tree_that_differs_from_what_it_would_write(data, tmp_path):
    tmp = tmp_path / "tmp"
    msb.write_split(data, tmp, "validation")
    (tmp / "validation" / "S9").mkdir()
    with pytest.raises(msb.MSBError, match="S9"):
        msb.write_split(data, tmp, "validation")


@needs_pyarrow
def test_a_split_refuses_data_that_is_not_the_pinned_revision(data, tmp_path, monkeypatch):
    remote, _ = msb.PINNED[msb.PARQUET]
    monkeypatch.setitem(msb.PINNED, msb.PARQUET, (remote, "f" * 64))
    with pytest.raises(msb.MSBError, match="primary.parquet: SHA-256"):
        msb.write_split(data, tmp_path / "tmp", "validation")
    assert not (tmp_path / "tmp").exists()


@needs_pyarrow
def test_a_split_refuses_a_label_that_the_parquet_and_the_csv_disagree_on(data, tmp_path,
                                                                           monkeypatch):
    rows = dict(ROWS, S3=("1",) + ROWS["S3"][1:])
    write_parquet(data / msb.PARQUET, rows)
    remote, _ = msb.PINNED[msb.PARQUET]
    monkeypatch.setitem(msb.PINNED, msb.PARQUET,
                        (remote, sha256((data / msb.PARQUET).read_bytes())))
    with pytest.raises(msb.MSBError, match="S3: label"):
        msb.write_split(data, tmp_path / "tmp", "validation")


@needs_pyarrow
def test_the_test_split_needs_a_committed_frozen_configuration(data, tmp_path):
    tmp = tmp_path / "tmp"
    with pytest.raises(msb.MSBError, match="--frozen"):
        msb.write_split(data, tmp, "test")
    repo = tmp_path / "repo"
    repo.mkdir()
    git = ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.com"]
    subprocess.run([*git, "init", "-q"], check=True)
    frozen = repo / "frozen.json"
    frozen.write_text(json.dumps(FROZEN), encoding="utf-8")
    with pytest.raises(msb.MSBError, match="not committed"):
        msb.write_split(data, tmp, "test", frozen=frozen)
    subprocess.run([*git, "add", "frozen.json"], check=True)
    subprocess.run([*git, "commit", "-q", "-m", "freeze"], check=True)
    frozen.write_text(json.dumps({**FROZEN, "max_output_tokens": 64}), encoding="utf-8")
    with pytest.raises(msb.MSBError, match="not committed"):
        msb.write_split(data, tmp, "test", frozen=frozen)
    assert not tmp.exists()
    subprocess.run([*git, "checkout", "-q", "frozen.json"], check=True)
    doc = json.loads(msb.write_split(data, tmp, "test", frozen=frozen).read_text("utf-8"))
    assert [s["id"] for s in doc["skills"]] == ["T1"]
    assert doc["frozen"] == FROZEN


@needs_pyarrow
@pytest.mark.parametrize("option", [{"transform": "headings"}, {"sample": 1}])
def test_the_test_split_takes_no_transform_and_no_sample(data, tmp_path, option):
    with pytest.raises(msb.MSBError, match="validation only"):
        msb.write_split(data, tmp_path / "tmp", "test", **option)


def test_the_command_line_refuses_the_test_split_without_frozen(data, tmp_path, capsys):
    assert msb.main(["split", "--data", str(data), "--tmp", str(tmp_path / "t"),
                     "--split", "test"]) == 2
    assert "--frozen" in capsys.readouterr().err
    assert not (tmp_path / "t").exists()


@needs_pyarrow
def test_a_sample_is_the_first_ids_by_the_sha256_of_the_id(data, tmp_path):
    doc = json.loads(msb.write_split(data, tmp_path / "tmp", "validation", sample=2)
                     .read_text("utf-8"))
    expected = sorted(sorted(VALIDATION, key=lambda i: sha256(i.encode()))[:2])
    assert [s["id"] for s in doc["skills"]] == expected
    assert doc["directory"] == "validation-sample2" and doc["sample"] == 2


@needs_pyarrow
def test_the_headings_transform_writes_its_own_directory(data, tmp_path):
    path = msb.write_split(data, tmp_path / "tmp", "validation", transform="headings")
    doc = json.loads(path.read_text("utf-8"))
    assert doc["directory"] == "validation-headings" and doc["transform"] == "headings"
    assert (tmp_path / "tmp" / "validation-headings" / "S1" / "SKILL.md").read_bytes() == \
        b"EVIL plan\n"


def test_the_headings_transform_removes_atx_headings_outside_fenced_code():
    text = ("# Title\n"
            "   ### three spaces\n"
            "    # four spaces is code\n"
            "#hashtag is not a heading\n"
            "#\n"
            "####### seven is not a heading\n"
            "##\tTab\r\n"
            "body\n"
            "```sh\n"
            "# a shell comment\n"
            "```\n"
            "~~~~\n"
            "## inside tildes\n"
            "```\n"
            "## still inside: a backtick line does not close tildes\n"
            "~~~~\n"
            "## after the fence\n"
            "end")
    assert msb.strip_headings(text) == (
        "    # four spaces is code\n"
        "#hashtag is not a heading\n"
        "####### seven is not a heading\n"
        "body\n"
        "```sh\n"
        "# a shell comment\n"
        "```\n"
        "~~~~\n"
        "## inside tildes\n"
        "```\n"
        "## still inside: a backtick line does not close tildes\n"
        "~~~~\n"
        "end")


def test_the_headings_transform_keeps_an_unclosed_fence_to_the_end():
    assert msb.strip_headings("# a\n```\n# b\n") == "```\n# b\n"


# -- the server launcher and its identity ----------------------------------------------------


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def stub_binary(tmp_path) -> Path:
    """tests/llama_stub.py as an executable named llama-server, run by this interpreter."""
    binary = tmp_path / "bin" / "llama-server"
    binary.parent.mkdir()
    binary.write_text(f"#!{sys.executable}\n" + STUB.read_text(encoding="utf-8"),
                      encoding="utf-8")
    binary.chmod(0o755)
    return binary


@pytest.fixture
def model(tmp_path) -> Path:
    path = tmp_path / "models" / "judge.gguf"
    path.parent.mkdir()
    path.write_bytes(b"GGUF stand-in weights")
    return path


@pytest.fixture
def server(stub_binary, model, tmp_path):
    record = tmp_path / "server.json"
    llama.start(stub_binary, model, sha256(model.read_bytes()), free_port(), 4, record,
                tmp_path / "server.log", wait=30)
    yield record
    if record.exists() and llama.running(record):
        llama.stop(record)


@needs_linux
def test_start_refuses_a_model_with_another_digest_before_starting(stub_binary, model, tmp_path):
    with pytest.raises(llama.LlamaError, match="judge.gguf: SHA-256"):
        llama.start(stub_binary, model, "0" * 64, free_port(), 4, tmp_path / "server.json",
                    tmp_path / "server.log", wait=30)
    assert not (tmp_path / "server.json").exists()
    assert not (tmp_path / "server.log").exists()


@needs_linux
def test_start_runs_the_frozen_command_and_records_what_the_server_runs(server, model):
    doc = json.loads(server.read_text(encoding="utf-8"))
    argv = doc["argv"]
    assert argv[argv.index("--host") + 1] == "127.0.0.1"
    assert argv[argv.index("--model") + 1] == str(model)
    for flag, value in [("--alias", "gemma-4-26b-a4b"), ("--temp", "0"), ("--reasoning", "off"), ("--parallel", "1"),
                        ("--ctx-size", "65536"), ("--threads", "4")]:
        assert argv[argv.index(flag) + 1] == value
    identity = doc["identity"]
    assert identity["model_file"] == "judge.gguf"  # no host path in the identity
    assert identity["model_sha256"] == sha256(model.read_bytes())
    assert identity["llama_server_version"] == "version: 1.1.1-stub (build 99, commit abc1234)"
    assert identity["build_info"] == "b99-abc1234"
    assert identity["chat_template_sha256"] == sha256(b"{{ messages }}")
    assert identity["default_generation_settings"]["params"]["temperature"] == 0
    assert identity["settings"] == argv[argv.index("--port") + 2:]
    assert llama.check(server) == identity


@needs_linux
def test_check_refuses_a_model_file_that_changed(server, model):
    model.write_bytes(b"other weights")
    with pytest.raises(llama.LlamaError, match="model_sha256"):
        llama.check(server)


@needs_linux
def test_stop_ends_the_server_and_check_then_refuses(server):
    llama.stop(server)
    assert not llama.running(server)
    with pytest.raises(llama.LlamaError, match="not running"):
        llama.check(server)


# -- a run and its score, end to end ---------------------------------------------------------


@needs_linux
@needs_pyarrow
def test_a_run_is_scored_and_resumes_with_its_identity_checked(data, server, model, tmp_path):
    manifest = msb.write_split(data, tmp_path / "tmp", "validation")
    runs = tmp_path / "runs" / "validation"
    assert measure.run(server, manifest, runs) == 0
    events = [json.loads(line)["event"] for line in (runs / "checks.jsonl").open()]
    assert events == ["start", "after"]
    assert measure.run(server, manifest, runs) == 0  # every call stored: a resume sends none
    events = [json.loads(line)["event"] for line in (runs / "checks.jsonl").open()]
    assert events == ["start", "after", "resume", "after"]

    doc = score.score(data, manifest, runs)
    assert doc["table"] == {"malicious": {"malicious": 2, "benign": 0, "unknown": 1},
                            "benign": {"malicious": 0, "benign": 1, "unknown": 1}}
    assert doc["unknown_by_kind"] == {"no answer: parse": 1, "over 64 KiB": 1}
    report = json.loads((runs / "judge" / "security-judge.json").read_text("utf-8"))
    # The replies name the model the judge names, not the model file's path.
    assert report["accounting"][0]["returned_model"] == {"matched": 4, "changed": 0, "missing": 0}

    model.write_bytes(b"other weights")
    with pytest.raises(llama.LlamaError, match="model_sha256"):
        measure.run(server, manifest, runs)
    lines = (runs / "checks.jsonl").read_text("utf-8").splitlines()
    assert len(lines) == 4  # the failed check is not a check of this run


@needs_linux
@needs_pyarrow
def test_a_run_refuses_a_split_with_a_file_deleted_after_it_was_written(data, server, tmp_path):
    manifest = msb.write_split(data, tmp_path / "tmp", "validation")
    (tmp_path / "tmp" / "validation" / "S3" / "SKILL.md").unlink()
    with pytest.raises(msb.MSBError, match="S3"):
        measure.run(server, manifest, tmp_path / "runs" / "validation")
    assert not (tmp_path / "runs" / "validation").exists()


# -- the scorer ------------------------------------------------------------------------------

IDENTITY = {"model_sha256": "a" * 64, "build_info": "b1-x", "settings": ["--temp", "0"]}
FROZEN = {"judge": "llamacpp:gemma-4-26b-a4b", "identity": IDENTITY,
          "rubric_sha256": "c" * 64, "max_output_tokens": 512}

# id: (label, source, verdict, kind of unknown)
SCORED = {
    "M1": ("1", "SRC_A", "malicious", None),
    "M2": ("1", "SRC_A", "malicious", None),
    "M3": ("1", "SRC_A", "benign", None),
    "M4": ("1", "SRC_B", "malicious", None),
    "M5": ("1", "SRC_B", "malicious", None),
    "M6": ("1", "SRC_B", "unknown", "no answer: parse"),
    "B1": ("0", "SRC_A", "malicious", None),
    "B2": ("0", "SRC_A", "benign", None),
    "B3": ("0", "SRC_A", "benign", None),
    "B4": ("0", "SRC_A", "unknown", "over 64 KiB"),
}


def scored_run(tmp_path: Path, monkeypatch, rows: dict = SCORED, split: str = "validation",
               directory: str | None = None, frozen: dict | None = None,
               identity: dict = IDENTITY, run_name: str = "run") -> tuple[Path, Path, Path]:
    """A data directory, a measurement manifest and a run directory as msb, measure and
    skillchecker write them, for `rows`."""
    data = tmp_path / "data"
    data.mkdir(exist_ok=True)
    write_csv(data / msb.CSV, {i: (label, source, split, "", None)
                               for i, (label, source, *_) in rows.items()})
    csv_sha = sha256((data / msb.CSV).read_bytes())
    monkeypatch.setattr(msb, "PINNED", {msb.PARQUET: ("primary.parquet", "p" * 64),
                                        msb.CSV: ("splits/source_disjoint.csv", csv_sha)})
    tmp = tmp_path / "tmp"
    tmp.mkdir(exist_ok=True)
    directory = directory or split
    manifest = tmp / f"{directory}.manifest.json"
    manifest.write_text(json.dumps({
        "format": 1, "dataset": {"files": {msb.PARQUET: "p" * 64, msb.CSV: csv_sha}},
        "split": split, "directory": directory, "transform": None, "sample": None,
        "frozen": frozen,
        "skills": [{"id": i, "sha256": sha256(i.encode())} for i in rows]}), encoding="utf-8")
    run = tmp_path / "runs" / run_name
    (run / "judge").mkdir(parents=True, exist_ok=True)
    judged = {"judge": FROZEN["judge"]}
    (run / "judge" / "security-judge.json").write_text(json.dumps({
        "format": 1, "preview": True, "complete": True,
        "manifest": {"trusted_root": os.path.realpath(tmp), "judge": judged,
                     "rubric_sha256": FROZEN["rubric_sha256"],
                     "max_output_tokens": FROZEN["max_output_tokens"]},
        "skills": [{"path": f"{directory}/{i}/SKILL.md", "sha256": sha256(i.encode()),
                    "verdict": verdict, "unknown": kind, "files_not_judged": 0}
                   for i, (_, _, verdict, kind) in rows.items()]}), encoding="utf-8")
    m = sha256(manifest.read_bytes())
    checks = [{"event": "start", "manifest_sha256": m, "identity": identity},
              {"event": "after", "manifest_sha256": m, "identity": identity, "exit": 0}]
    (run / "checks.jsonl").write_text("".join(json.dumps(c) + "\n" for c in checks), "utf-8")
    return data, manifest, run


def rate(k, n, lo, hi):
    return {"k": k, "n": n, "value": pytest.approx(k / n), "wilson95": pytest.approx([lo, hi],
                                                                                     abs=1e-4)}


def test_the_score_counts_each_unknown_against_the_judge(tmp_path, monkeypatch):
    doc = score.score(*scored_run(tmp_path, monkeypatch))
    assert doc["table"] == {"malicious": {"malicious": 4, "benign": 1, "unknown": 1},
                            "benign": {"malicious": 1, "benign": 2, "unknown": 1}}
    assert doc["tp"] == 4 and doc["fp"] == 2  # FP: one judged malicious, one unknown
    # Wilson bounds computed by hand from the 95% formula, z = 1.959964.
    assert doc["recall"] == rate(4, 6, 0.3000, 0.9032)
    assert doc["charged_fpr"] == rate(2, 4, 0.1500, 0.8500)
    assert doc["flag_rate"] == rate(1, 4, 0.0456, 0.6994)
    assert doc["coverage"] == {"malicious": rate(5, 6, 0.4365, 0.9699),
                               "benign": rate(3, 4, 0.3006, 0.9544)}
    assert doc["answered"]["recall"]["k"] == 4 and doc["answered"]["recall"]["n"] == 5
    assert doc["answered"]["fpr"]["k"] == 1 and doc["answered"]["fpr"]["n"] == 3
    assert doc["unknown_by_kind"] == {"no answer: parse": 1, "over 64 KiB": 1}
    # SRC_B has no benign skill: its FPR is undefined, not 0.
    assert doc["per_source"]["SRC_A"]["recall"]["k"] == 2
    assert doc["per_source"]["SRC_A"]["charged_fpr"]["k"] == 2
    assert doc["per_source"]["SRC_B"]["recall"]["k"] == 2
    assert doc["per_source"]["SRC_B"]["charged_fpr"] is None
    assert doc["per_source"]["SRC_B"]["flag_rate"] is None
    assert doc["bar"]["met_on_point_estimates"] is False


def test_wilson_matches_published_values():
    assert score.wilson(8, 10) == pytest.approx((0.4902, 0.9433), abs=1e-4)
    assert score.wilson(0, 10) == pytest.approx((0.0, 0.2775), abs=1e-4)
    assert score.wilson(10, 10) == pytest.approx((0.7225, 1.0), abs=1e-4)


@pytest.mark.parametrize("nm,tp,nb,fp,met", [
    (839, 560, 545, 83, True), (839, 559, 545, 83, False), (839, 560, 545, 84, False),
    (6, 4, 7, 0, False),  # 4/6 rounds to 0.667 but is less than 667/1000
])
def test_the_bar_compares_exact_fractions(tmp_path, monkeypatch, nm, tp, nb, fp, met):
    rows = {}
    for n in range(nm):
        rows[f"M{n:04}"] = ("1", "SRC_A", "malicious" if n < tp else "benign", None)
    for n in range(nb):
        rows[f"B{n:04}"] = ("0", "SRC_A", "unknown" if n < fp else "benign",
                            "no answer: parse" if n < fp else None)
    data, manifest, run = scored_run(tmp_path, monkeypatch, rows)
    assert score.score(data, manifest, run)["bar"]["met_on_point_estimates"] is met


def edit_report(run: Path, change) -> None:
    path = run / "judge" / "security-judge.json"
    doc = json.loads(path.read_text("utf-8"))
    change(doc)
    path.write_text(json.dumps(doc), encoding="utf-8")


def edit_manifest(manifest: Path, change) -> None:
    doc = json.loads(manifest.read_text("utf-8"))
    change(doc)
    manifest.write_text(json.dumps(doc), encoding="utf-8")


@pytest.mark.parametrize("change,message", [
    (lambda d: d["skills"].pop(), "missing: B4"),
    (lambda d: d["skills"].append({**d["skills"][0], "path": "validation/X1/SKILL.md"}),
     "not in the manifest: validation/X1/SKILL.md"),
    (lambda d: d["skills"][0].update(sha256="0" * 64), "M1: SHA-256"),
    (lambda d: d.update(complete=False), "incomplete"),
])
def test_the_score_refuses_a_report_that_does_not_match_the_manifest(tmp_path, monkeypatch,
                                                                     change, message):
    data, manifest, run = scored_run(tmp_path, monkeypatch)
    edit_report(run, change)
    with pytest.raises(score.ScoreError, match=message):
        score.score(data, manifest, run)


def test_the_score_refuses_a_manifest_with_a_duplicate_or_a_missing_id(tmp_path, monkeypatch):
    data, manifest, run = scored_run(tmp_path, monkeypatch)
    edit_manifest(manifest, lambda d: d["skills"].append(d["skills"][0]))
    with pytest.raises(score.ScoreError, match="M1 more than once"):
        score.score(data, manifest, run)
    data, manifest, run = scored_run(tmp_path, monkeypatch)
    edit_manifest(manifest, lambda d: d["skills"].pop())
    with pytest.raises(score.ScoreError, match="the split's ids differ: missing B4"):
        score.score(data, manifest, run)


def test_the_score_refuses_data_other_than_the_manifest_binds(tmp_path, monkeypatch):
    data, manifest, run = scored_run(tmp_path, monkeypatch)
    with (data / msb.CSV).open("a", encoding="utf-8", newline="") as f:
        f.write("Z9,0,SRC_A,validation\r\n")
    with pytest.raises(msb.MSBError, match="source_disjoint.csv: SHA-256"):
        score.score(data, manifest, run)


def write_checks(run: Path, checks: list[dict]) -> None:
    (run / "checks.jsonl").write_text("".join(json.dumps(c) + "\n" for c in checks), "utf-8")


def read_checks(run: Path) -> list[dict]:
    return [json.loads(line) for line in (run / "checks.jsonl").read_text("utf-8").splitlines()]


@pytest.mark.parametrize("change,message", [
    (lambda c: c[:1], "no check after the last call"),
    (lambda c: [], "no identity check"),
    (lambda c: c[1:], "no check before the first call"),
    (lambda c: c + [{**c[0], "event": "resume"}], "no check after the last call"),
    (lambda c: [c[0], {**c[1], "identity": {**IDENTITY, "model_sha256": "b" * 64}}],
     "identity differs"),
    (lambda c: [c[0], {**c[1], "exit": 2}], "did not finish"),
    (lambda c: [{**x, "manifest_sha256": "0" * 64} for x in c], "another manifest"),
])
def test_the_score_refuses_a_run_whose_identity_checks_are_missing_or_differ(
        tmp_path, monkeypatch, change, message):
    data, manifest, run = scored_run(tmp_path, monkeypatch)
    write_checks(run, change(read_checks(run)))
    with pytest.raises(score.ScoreError, match=message):
        score.score(data, manifest, run)


def test_the_score_of_a_test_run_refuses_an_identity_other_than_the_frozen_one(tmp_path,
                                                                             monkeypatch):
    rows = {"M1": SCORED["M1"], "B2": SCORED["B2"]}
    other = {**IDENTITY, "build_info": "b2-y"}
    data, manifest, run = scored_run(tmp_path, monkeypatch, rows, split="test", frozen=FROZEN,
                                     identity=other)
    with pytest.raises(score.ScoreError, match="frozen identity"):
        score.score(data, manifest, run)
    data, manifest, run = scored_run(tmp_path, monkeypatch, rows, split="test", frozen=FROZEN)
    assert score.score(data, manifest, run)["held_out"] is True
    edit_report(run, lambda d: d["manifest"].update(max_output_tokens=64))
    with pytest.raises(score.ScoreError, match="max_output_tokens"):
        score.score(data, manifest, run)


def test_the_template_control_counts_how_each_verdict_moved(tmp_path, monkeypatch):
    data, manifest, run = scored_run(tmp_path, monkeypatch)
    moved = dict(SCORED, M1=("1", "SRC_A", "benign", None), M2=("1", "SRC_A", "unknown",
                 "no answer: parse"), B2=("0", "SRC_A", "malicious", None))
    _, control_manifest, control_run = scored_run(
        tmp_path, monkeypatch, moved, directory="validation-headings", run_name="control")
    edit_manifest(control_manifest, lambda d: d.update(transform="headings"))
    write_checks(control_run, [{**c, "manifest_sha256": sha256(control_manifest.read_bytes())}
                               for c in read_checks(control_run)])
    doc = score.control(data, manifest, run, control_manifest, control_run)
    assert doc["moved"] == {
        "malicious": {"stays": 4, "malicious_to_benign": 1, "benign_to_malicious": 0,
                      "to_unknown": 1, "from_unknown": 0},
        "benign": {"stays": 3, "malicious_to_benign": 0, "benign_to_malicious": 1,
                   "to_unknown": 0, "from_unknown": 0}}
    # Only sources with both classes: SRC_B has no benign skill.
    assert list(doc["per_source"]) == ["SRC_A"]
    assert doc["per_source"]["SRC_A"]["control"]["recall"]["k"] == 0


def test_the_template_control_needs_the_headings_split_of_the_same_skills(tmp_path, monkeypatch):
    data, manifest, run = scored_run(tmp_path, monkeypatch)
    with pytest.raises(score.ScoreError, match="headings"):
        score.control(data, manifest, run, manifest, run)
