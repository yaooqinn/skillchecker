"""Parse a file into its lines and its YAML frontmatter, with the file line of every key."""
from dataclasses import dataclass, field

import yaml

KeyPath = tuple[str, ...]


@dataclass(frozen=True)
class Document:
    lines: list[str]
    frontmatter: dict  # {} when the file has no frontmatter or it does not parse
    key_lines: dict[KeyPath, int] = field(default_factory=dict)
    error: tuple[str, int] | None = None  # (message, line) when the frontmatter is invalid
    # Repeats of a mapping key (PyYAML keeps the last value silently): (key path, line).
    duplicate_keys: tuple[tuple[KeyPath, int], ...] = ()
    present: bool = False  # line 1 is '---' (after an optional UTF-8 BOM)
    unclosed: bool = False  # present, but no closing '---'

    def line_of(self, path: tuple) -> int:
        """Line of the key at `path`, else of its nearest parent key, else line 1 (the '---')."""
        keys = tuple(str(p) for p in path)
        while keys:
            if keys in self.key_lines:
                return self.key_lines[keys]
            keys = keys[:-1]
        return 1


def key_lines(node: yaml.Node | None, offset: int,
              repeats: list[tuple[KeyPath, int]] | None = None) -> dict[KeyPath, int]:
    """Map each mapping key and sequence item under `node` to its 1-based line plus `offset`.
    A key seen twice in one mapping keeps its first line; `repeats` collects the later ones."""
    out: dict[KeyPath, int] = {}

    def walk(n: yaml.Node | None, path: KeyPath) -> None:
        if isinstance(n, yaml.MappingNode):
            for k, v in n.value:
                key, line = path + (str(k.value),), k.start_mark.line + 1 + offset
                if key in out and repeats is not None:
                    repeats.append((key, line))
                out.setdefault(key, line)
                walk(v, path + (str(k.value),))
        elif isinstance(n, yaml.SequenceNode):
            for i, item in enumerate(n.value):
                out[path + (str(i),)] = item.start_mark.line + 1 + offset
                walk(item, path + (str(i),))

    walk(node, ())
    return out


def parse(text: str) -> Document:
    lines = text.splitlines()
    # A BOM is part of the text (rules may look for it) but does not hide the frontmatter.
    if not lines or lines[0].lstrip("\ufeff").rstrip() != "---":
        return Document(lines, {})
    end = next((i for i in range(1, len(lines)) if lines[i].rstrip() == "---"), None)
    if end is None:
        return Document(lines, {}, error=("frontmatter has no closing '---'", 1), present=True,
                        unclosed=True)
    block = "\n".join(lines[1:end])
    try:
        # Two passes over a few lines: compose keeps the marks, load builds typed values.
        node = yaml.compose(block, Loader=yaml.SafeLoader)
        data = yaml.load(block, Loader=yaml.SafeLoader)
    except yaml.MarkedYAMLError as exc:
        mark = exc.problem_mark or exc.context_mark
        return Document(lines, {}, error=(str(exc.problem), mark.line + 2 if mark else 1),
                        present=True)
    if data is None:
        data = {}
    if not isinstance(data, dict):
        return Document(lines, {}, error=("frontmatter is not a mapping", 2), present=True)
    # Block line 0 is file line 2 (after the opening '---').
    repeats: list[tuple[KeyPath, int]] = []
    return Document(lines, data, key_lines(node, offset=1, repeats=repeats), None, tuple(repeats),
                    present=True)
