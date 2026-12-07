"""The run machinery shared by the commands that call models: sending a run's calls."""
import errno
import json
from dataclasses import dataclass

from llm_server import Server
from skillchecker.llm.client import Client, Endpoint
from skillchecker.llm.run import Exchange, Model, RunFiles, accounting, send
from skillchecker.llm.transport import Attempts, BaseURL, Keyring
from skillchecker.llm.wire import Wire
from test_eval_trigger import chat


@dataclass(frozen=True)
class Probe:
    n: int
    ref: str = "local:m"

    @property
    def name(self) -> str:
        return f"{self.n}.json"

    def log_fields(self) -> dict:
        return {"n": self.n}


def test_a_prompt_that_raises_stops_the_run_like_a_failed_call(tmp_path):
    def prompt(call: Probe) -> tuple[str, str]:
        if call.n == 0:  # such as a prompt read from a file that is gone
            raise OSError(errno.ENOENT, "No such file or directory")
        return "system", f"user {call.n}"

    keyring = Keyring()
    (tmp_path / "run").mkdir()
    files = RunFiles(tmp_path / "run", keyring, None, None)
    files.create({})
    with Server(answer=lambda request: chat("ok")) as server:
        endpoint = Endpoint("local", Wire.OPENAI_CHAT, BaseURL.parse(server.url + "/v1"), None,
                            "max_tokens")
        client = Client(endpoint, "m", keyring, Attempts())
        errors = send([Probe(0), Probe(1)], {"local:m": client}, Exchange(prompt, str, "value"),
                      files, jobs=1)
    assert [(call.n, getattr(exc, "errno", None)) for call, exc in errors] == [(0, errno.ENOENT)]
    assert server.requests == []  # no call starts after the first error
    assert files.stored() == set()


def test_the_records_a_report_reads_hold_no_reply_text_or_model_string(tmp_path):
    files = RunFiles(tmp_path / "run", Keyring(), None, None)
    (tmp_path / "run").mkdir()
    files.create({})
    endpoint = Endpoint("local", Wire.OPENAI_CHAT, BaseURL.parse("http://127.0.0.1:9/v1"), None,
                        "max_tokens")
    usage = {"input_tokens": 1, "output_tokens": 2}
    for n, model in enumerate(["m", "x" * 4096, None]):
        files.store(Probe(n), {"outcome": "answer", "text": "x" * 4096, "value": "v",
                               "usage": usage, "model": model})
    files.store(Probe(3), {"outcome": "no answer: key", "reason": "reply holds a key"})
    got = files.records([Probe(n) for n in range(5)], "value", [Model("local:m", endpoint, "m")])
    assert "x" * 4096 not in json.dumps(got)
    assert got == {
        "0.json": {"outcome": "answer", "value": "v", "usage": usage, "model": "matched"},
        "1.json": {"outcome": "answer", "value": "v", "usage": usage, "model": "changed"},
        "2.json": {"outcome": "answer", "value": "v", "usage": usage, "model": "missing"},
        "3.json": {"outcome": "no answer: key", "value": None, "usage": None, "model": "missing"}}


def test_the_accounting_counts_each_models_own_calls(tmp_path):
    endpoint = Endpoint("local", Wire.OPENAI_CHAT, BaseURL.parse("http://127.0.0.1:9/v1"), None,
                        "max_tokens")
    models = [Model("local:a", endpoint, "a"), Model("local:b", endpoint, "b")]
    plan = [Probe(0, "local:a"), Probe(1, "local:a"), Probe(2, "local:b")]
    records = {"0.json": {"outcome": "answer", "usage": {"input_tokens": 10, "output_tokens": 2},
                          "model": "changed"},
               "2.json": {"outcome": "no answer: key", "usage": None, "model": "missing"}}
    rows = accounting(models, "judge", plan, records, [Probe(1, "local:a")],
                      RunFiles(tmp_path, Keyring(), None, None))
    assert [(r["judge"], r["planned"], r["stored"], r["unanswered"], r["prompt_tokens"],
             r["usage_unknown"], r["returned_model"]) for r in rows] == [
        ("local:a", 2, 1, 1, 10, 0, {"matched": 0, "changed": 1, "missing": 0}),
        ("local:b", 1, 1, 0, 0, 1, {"matched": 0, "changed": 0, "missing": 1})]
