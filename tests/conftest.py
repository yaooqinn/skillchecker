import os
from pathlib import Path

import pytest
import yaml

from netguard.sitecustomize import install as install_network_guard

FIXTURES = Path(__file__).resolve().parent / "fixtures"
NETGUARD = Path(__file__).resolve().parent / "netguard"


@pytest.fixture
def tree(tmp_path):
    """Write {relative path: text} under tmp_path; a dict value is dumped as YAML."""
    def make(files: dict) -> Path:
        for rel, text in files.items():
            path = tmp_path / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(yaml.safe_dump(text, sort_keys=False) if isinstance(text, dict) else text,
                            encoding="utf-8")
        return tmp_path
    return make


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    """Fail any name lookup or connection to an address that is not loopback, in every test and
    in each Python process it starts with its environment (see netguard/sitecustomize.py)."""
    install_network_guard(monkeypatch.setattr)
    monkeypatch.setenv("PYTHONPATH", str(NETGUARD), prepend=os.pathsep)
