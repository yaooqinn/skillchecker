from pathlib import Path

import pytest
import yaml

FIXTURES = Path(__file__).resolve().parent / "fixtures"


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
