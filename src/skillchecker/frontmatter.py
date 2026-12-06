"""Parse a file into its lines and its YAML frontmatter, with the file line of every key."""
from dataclasses import dataclass, field

import yaml

KeyPath = tuple[str, ...]

# Aliases let a few lines expand into a huge or endless tree; real frontmatter is far smaller.
MAX_NODES = 10_000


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
    body_line: int = 1  # first line after the frontmatter (1 when there is none)

    def line_of(self, path: tuple) -> int:
        """Line of the key at `path`, else of its nearest parent key, else line 1 (the '---')."""
        keys = tuple(str(p) for p in path)
        while keys:
            if keys in self.key_lines:
                return self.key_lines[keys]
            keys = keys[:-1]
        return 1


class Unwalkable(ValueError):
    """The node graph has a cycle or expands past MAX_NODES; `line` is 0-based in the YAML."""

    def __init__(self, message: str, line: int):
        super().__init__(message)
        self.line = line


def key_lines(node: yaml.Node | None, offset: int,
              repeats: list[tuple[KeyPath, int]] | None = None) -> dict[KeyPath, int]:
    """Map each mapping key and sequence item under `node` to its 1-based line plus `offset`.
    A key seen twice in one mapping maps to its last line, the value YAML keeps; `repeats`
    collects every occurrence after the first. Raises Unwalkable on a cycle or an alias bomb."""
    out: dict[KeyPath, int] = {}
    count = 0

    def walk(n: yaml.Node, path: KeyPath, ancestors: frozenset[int], at: int) -> None:
        # `at`: 0-based line of the key or item that leads to `n`.
        nonlocal count
        count += 1
        if count > MAX_NODES:
            raise Unwalkable(f"frontmatter expands to over {MAX_NODES:,} nodes through aliases", at)
        if id(n) in ancestors:
            raise Unwalkable("frontmatter has a recursive alias", at)
        inside = ancestors | {id(n)}
        if isinstance(n, yaml.MappingNode):
            kept = {str(k.value): v for k, v in n.value}
            seen: set[str] = set()
            for k, v in n.value:
                name = str(k.value)
                key, line = path + (name,), k.start_mark.line + 1 + offset
                if name in seen and repeats is not None:
                    repeats.append((key, line))
                seen.add(name)
                if kept[name] is v:
                    out[key] = line
                    walk(v, key, inside, k.start_mark.line)
        elif isinstance(n, yaml.SequenceNode):
            for i, item in enumerate(n.value):
                out[path + (str(i),)] = item.start_mark.line + 1 + offset
                walk(item, path + (str(i),), inside, item.start_mark.line)

    if node is not None:
        walk(node, (), frozenset(), node.start_mark.line)
    return out


class _MarkedErrors:
    def construct_object(self, node, deep=False):
        # Valid YAML can still fail to build (2024-02-31 as a date): report it with its mark.
        try:
            return super().construct_object(node, deep)
        except yaml.YAMLError:
            raise
        except (ValueError, OverflowError) as exc:
            raise yaml.constructor.ConstructorError(None, None, str(exc), node.start_mark) from exc


class _TypedLoader(_MarkedErrors, yaml.SafeLoader):
    """YAML 1.1 types, as PyYAML's safe_load builds them."""


class _StringLoader(_MarkedErrors, yaml.BaseLoader):
    """Every scalar a string, as a schema-less strictyaml load gives them."""


SCALARS = {"typed": _TypedLoader, "strings": _StringLoader}


def _load(block: str, scalars: str) -> tuple[object, dict[KeyPath, int], list[tuple[KeyPath, int]]]:
    """(value, key lines, repeated keys). Lines come from the nodes before construction:
    building a value expands '<<' merge keys in place, which would read as repeats."""
    loader = SCALARS[scalars](block)
    try:
        node = loader.get_single_node()
        repeats: list[tuple[KeyPath, int]] = []
        # Block line 0 is file line 2 (after the opening '---'). Raises before any value is
        # built if the graph has a cycle or an alias bomb.
        lines = key_lines(node, offset=1, repeats=repeats)
        return (loader.construct_document(node) if node is not None else None), lines, repeats
    finally:
        loader.dispose()


def _error_line(exc: Exception, block: str) -> int:
    """File line of an error in the YAML block, which starts on file line 2."""
    if isinstance(exc, Unwalkable):
        return exc.line + 2
    mark = getattr(exc, "problem_mark", None) or getattr(exc, "context_mark", None)
    if mark is not None:
        return mark.line + 2
    if isinstance(exc, yaml.reader.ReaderError):
        return block.count("\n", 0, exc.position) + 2
    return 1


def parse_bytes(data: bytes, scalars: str = "typed") -> Document:
    """A file's bytes as a Document. Bytes that are not UTF-8 text (a NUL byte, an invalid
    sequence) give no lines, so text rules skip the file, and an error at the bad byte's line,
    so a manifest that needs its frontmatter cannot pass."""
    first = data.split(b"\n", 1)[0].removeprefix(b"\xef\xbb\xbf").rstrip()
    if b"\0" in data:
        offset, problem = data.index(b"\0"), "not text: NUL byte"
    else:
        try:
            return parse(data.decode("utf-8"), scalars)
        except UnicodeDecodeError as exc:
            offset, problem = exc.start, f"not UTF-8: byte 0x{data[exc.start]:02x}"
    return Document([], {}, error=(problem, data.count(b"\n", 0, offset) + 1),
                    present=first == b"---")


def parse(text: str, scalars: str = "typed") -> Document:
    """`scalars`: "typed" builds YAML 1.1 values (PyYAML), "strings" keeps every scalar a string."""
    lines = text.splitlines()
    # A BOM is part of the text (rules may look for it) but does not hide the frontmatter.
    if not lines or lines[0].lstrip("\ufeff").rstrip() != "---":
        return Document(lines, {})
    end = next((i for i in range(1, len(lines)) if lines[i].rstrip() == "---"), None)
    if end is None:
        return Document(lines, {}, error=("frontmatter has no closing '---'", 1), present=True,
                        unclosed=True)
    block, body_line = "\n".join(lines[1:end]), end + 2
    try:
        data, lines_of_keys, repeats = _load(block, scalars)
    except (yaml.YAMLError, Unwalkable) as exc:
        problem = getattr(exc, "problem", None) or str(exc)
        return Document(lines, {}, error=(problem, _error_line(exc, block)), present=True,
                        body_line=body_line)
    if data is None:
        data = {}
    if not isinstance(data, dict):
        return Document(lines, {}, error=("frontmatter is not a mapping", 2), present=True,
                        body_line=body_line)
    return Document(lines, data, lines_of_keys, None, tuple(repeats), present=True,
                    body_line=body_line)
