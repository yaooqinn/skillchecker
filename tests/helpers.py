import os
import shutil
from pathlib import Path

import pytest

needs_symlinks = pytest.mark.skipif(os.name == "nt", reason="creating a symlink on Windows needs a "
                                                            "privilege or developer mode")
needs_fifo = pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="Windows has no FIFOs")
needs_openssl = pytest.mark.skipif(shutil.which("openssl") is None,
                                   reason="making test certificates needs the openssl command")


def link_chain(link: Path, target: str, length: int = 50) -> None:
    """`link` -> `link`.1 -> ... -> `target`, `length` links in all: more than the kernel follows
    (40 on Linux, 32 on macOS), which fails with ELOOP, though Python's realpath resolves it."""
    names = [link.name] + [f"{link.name}.{i}" for i in range(1, length)]
    for name, to in zip(names, names[1:] + [target]):
        os.symlink(to, link.with_name(name))


def skill(name: str, *extra: str, body: str = "# Skill\n") -> str:
    """SKILL.md text with a name, a short description, `extra` frontmatter lines and `body`."""
    head = [f"name: {name}", "description: Use when testing. Short."] + list(extra)
    return "---\n" + "\n".join(head) + "\n---\n" + body
