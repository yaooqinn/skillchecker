import os

import pytest

needs_symlinks = pytest.mark.skipif(os.name == "nt", reason="creating a symlink on Windows needs a "
                                                            "privilege or developer mode")
needs_fifo = pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="Windows has no FIFOs")


def skill(name: str, *extra: str, body: str = "# Skill\n") -> str:
    """SKILL.md text with a name, a short description, `extra` frontmatter lines and `body`."""
    head = [f"name: {name}", "description: Use when testing. Short."] + list(extra)
    return "---\n" + "\n".join(head) + "\n---\n" + body
