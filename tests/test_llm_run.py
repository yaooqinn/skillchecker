"""The run machinery shared by the commands that call models: sending a run's calls."""
import errno
from dataclasses import dataclass

from llm_server import Server
from skillchecker.llm.client import Client, Endpoint
from skillchecker.llm.run import Exchange, RunFiles, send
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
