"""Parse a file into its lines and its YAML frontmatter, with the file line of every key."""
import re
from bisect import bisect_right
from collections.abc import Callable, Hashable
from dataclasses import dataclass, field

import yaml

KeyPath = tuple[Hashable, ...]  # mapping keys as built, and sequence item indexes
_MERGE, _VALUE = "tag:yaml.org,2002:merge", "tag:yaml.org,2002:value"

# Aliases let a few lines expand into a huge or endless tree; real frontmatter is far smaller.
MAX_NODES = 10_000
# Deeper nesting, in the text or through aliases, would exhaust Python's recursion limit.
MAX_DEPTH = 100

# CR, LF and CRLF end a line, as in YAML 1.2, editors and CI annotations. str.splitlines()
# also splits on U+2028, NEL, form feed and others, which would move every later line.
_LINE_BREAK = re.compile(r"\r\n|\r|\n")


def split_lines(text: str) -> list[str]:
    lines = _LINE_BREAK.split(text)
    if lines[-1] == "":
        lines.pop()
    return lines


def line_numbers(text: str) -> Callable[[int], int]:
    """The 1-based line of the character at an index in `text`; finds the line breaks once."""
    ends = [match.end() for match in _LINE_BREAK.finditer(text)]
    return lambda index: bisect_right(ends, index) + 1


def position(text: str, index: int) -> tuple[int, int]:
    """The 1-based line and column of the character at an index in `text`."""
    ends = [match.end() for match in _LINE_BREAK.finditer(text)]
    above = bisect_right(ends, index)  # the lines that end at or before the index
    return above + 1, index - (ends[above - 1] if above else 0) + 1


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
    # The parser's own message when `error` shows another: it may quote the file, so it is
    # hashed into fingerprints, as before it was hidden, but never shown.
    error_text: str | None = None

    def line_of(self, path: tuple) -> int:
        """Line of the key at `path`, else of its nearest parent key, else line 1 (the '---')."""
        keys = tuple(path)
        while keys:
            if keys in self.key_lines:
                return self.key_lines[keys]
            keys = keys[:-1]
        return 1


class Unwalkable(ValueError):
    """The node graph has a cycle, or exceeds MAX_NODES or MAX_DEPTH; `line` is the file line."""

    def __init__(self, message: str, line: int):
        super().__init__(message)
        self.line = line


def key_lines(node: yaml.Node | None, line_of: Callable[[yaml.Mark], int],
              repeats: list[tuple[KeyPath, int]] | None = None,
              key_of: Callable[[yaml.Node], Hashable] = lambda k: k.value) -> dict[KeyPath, int]:
    """Map each mapping key and sequence item index under `node` to its file line,
    `line_of(mark)`. `key_of` builds a key from its node, as the loader does, so the paths
    match the built value. A key seen twice in one mapping maps to its last line, the value
    YAML keeps; `repeats` collects every occurrence after the first, once, where the mapping
    is written rather than where an alias reuses it. The keys of a mapping merged with a '<<'
    merge key (tag:yaml.org,2002:merge) are keys of the mapping it is merged into; a quoted
    '<<' is an ordinary key. Which merged value wins differs between PyYAML versions, so the
    lines of merged keys are only right on nodes PyYAML has built: building replaces each '<<'
    with the pairs it keeps. Raises Unwalkable on a cycle, an alias bomb or too deep a
    nesting."""
    out: dict[KeyPath, int] = {}
    count = 0

    def walk(n: yaml.Node, path: KeyPath, ancestors: frozenset[int], at: int, report: bool) -> None:
        # `at`: file line of the key or item that leads to `n`. `report`: `n` is written here,
        # not reached through an alias (an alias node starts where its anchor is written).
        nonlocal count
        count += 1
        if count > MAX_NODES:
            raise Unwalkable(f"frontmatter expands to over {MAX_NODES:,} nodes through aliases", at)
        if id(n) in ancestors:
            raise Unwalkable("frontmatter has a recursive alias", at)
        if len(ancestors) > MAX_DEPTH:  # a merged mapping nests without extending the path
            raise Unwalkable(f"frontmatter nests deeper than {MAX_DEPTH} levels", at)
        inside = ancestors | {id(n)}
        if isinstance(n, yaml.MappingNode):
            merges = [(k, v) for k, v in n.value if k.tag == _MERGE]
            for k, v in merges:
                for merged in v.value if isinstance(v, yaml.SequenceNode) else [v]:
                    walk(merged, path, inside, line_of(k.start_mark),
                         report and merged.start_mark.index > k.start_mark.index)
            if report:
                repeats.extend((path + ("<<",), line_of(k.start_mark)) for k, _ in merges[1:])
            pairs = [(key_of(k), k, v) for k, v in n.value if k.tag != _MERGE]
            kept = {name: v for name, _, v in pairs}
            seen: set[Hashable] = set()
            for name, k, v in pairs:
                key, line = path + (name,), line_of(k.start_mark)
                if name in seen and report:
                    repeats.append((key, line))
                seen.add(name)
                if kept[name] is v:
                    out[key] = line
                    walk(v, key, inside, line, report and v.start_mark.index > k.start_mark.index)
        elif isinstance(n, yaml.SequenceNode):
            end = n.start_mark.index  # where the last item written here ends
            for i, item in enumerate(n.value):
                here = item.start_mark.index >= end
                if here:
                    end = item.end_mark.index
                line = line_of(item.start_mark)
                out[path + (i,)] = line
                walk(item, path + (i,), inside, line, report and here)

    if node is not None:
        walk(node, (), frozenset(), line_of(node.start_mark), repeats is not None)
    return out


def _built_key(loader: yaml.BaseLoader, node: yaml.Node) -> Hashable:
    """A mapping key as `loader` builds it: 1 and true are not '1' and 'true' to PyYAML."""
    if isinstance(node, yaml.ScalarNode):
        if node.tag == _VALUE:  # resolved while the mapping is built, not as a value
            return node.value
        key = loader.construct_object(node)
        if isinstance(key, Hashable):  # a tag can build a list from a scalar: !!seq abc
            return key
    raise yaml.constructor.ConstructorError(None, None, "found unhashable key", node.start_mark)


class _Bounded:
    _depth = 0

    def compose_node(self, parent, index):
        # PyYAML composes nested nodes recursively; stop before Python's recursion limit.
        self._depth += 1
        try:
            if self._depth > MAX_DEPTH:
                raise yaml.composer.ComposerError(
                    None, None, f"nesting deeper than {MAX_DEPTH} levels",
                    self.peek_event().start_mark)
            return super().compose_node(parent, index)
        finally:
            self._depth -= 1

    def construct_object(self, node, deep=False):
        # Valid YAML can still fail to build (2024-02-31 as a date): report it with its mark.
        # PyYAML raises a LookupError or an AttributeError for some tagged values (!!bool x,
        # !!int 0x, !!timestamp x).
        try:
            return super().construct_object(node, deep)
        except yaml.YAMLError:
            raise
        except (ValueError, OverflowError, LookupError, AttributeError) as exc:
            raise yaml.constructor.ConstructorError(None, None, str(exc), node.start_mark) from exc

    def fetch_more_tokens(self):
        # The scanner converts some text with chr() or int() before any node is built: an
        # escape past U+10FFFF ("\U00110000") raises a ValueError, or an OverflowError past
        # 0x7FFFFFFF on Python 3.10, and a %YAML version number past Python's digit limit a
        # ValueError. Report each as the scanner reports a bad escape, where it stopped.
        try:
            return super().fetch_more_tokens()
        except (ValueError, OverflowError):
            raise yaml.scanner.ScannerError(
                None, None, "found a value the scanner cannot convert", self.get_mark()) from None


class _WrittenInt(int):
    """An int with more decimal digits than Python prints (sys.get_int_max_str_digits), such as
    a long 0x... scalar: it prints as written, so a finding or a schema message can name it."""

    text: str

    def __repr__(self) -> str:
        return self.text

    __str__ = __repr__


class _PyYAMLLoader(_Bounded, yaml.SafeLoader):
    """YAML 1.1 types, as PyYAML's safe_load builds them."""

    empty_value = None  # of a document without a node, as safe_load returns it

    def construct_yaml_int(self, node):
        value = super().construct_yaml_int(node)
        try:
            str(value)
        except ValueError:
            value = _WrittenInt(value)
            value.text = self.construct_scalar(node)  # node may be a mapping with a "=" entry
        return value


_PyYAMLLoader.add_constructor("tag:yaml.org,2002:int", _PyYAMLLoader.construct_yaml_int)


class _StrictYAMLLoader(_Bounded, yaml.BaseLoader):
    """A schema-less strictyaml 1.7.3 load: every scalar a string, and flow style, anchors,
    aliases, tags and sibling mappings indented differently are errors. A plain '<<' key is a
    merge key, as in the YAML parser strictyaml ships."""

    # strictyaml.load returns the text itself, a string, for a document without a node.
    empty_value = ""
    _root: yaml.Node | None = None

    def construct_document(self, node):
        self._root = node
        return super().construct_document(node)

    def construct_mapping(self, node, deep=False):
        own = [(k, v) for k, v in node.value if k.tag != _MERGE]
        merged = [m for k, v in node.value if k.tag == _MERGE
                  for m in (v.value if isinstance(v, yaml.SequenceNode) else [v])]
        for m in merged:
            if not isinstance(m, yaml.MappingNode):
                raise yaml.constructor.ConstructorError(
                    None, None, "strictyaml merges only a mapping or a list of mappings ('<<')",
                    m.start_mark)
            self.construct_object(m)  # replaces the '<<' entries of m with what m keeps
        # The values of one mapping that are mappings must start in the same column; what a
        # '<<' merges is not compared.
        mappings = [v for _, v in own if isinstance(v, yaml.MappingNode)]
        for v in mappings:
            if v.start_mark.column != mappings[0].start_mark.column:
                raise yaml.constructor.ConstructorError(
                    None, None, "strictyaml does not allow sibling mappings indented differently",
                    v.start_mark)
        # strictyaml builds the root mapping, then what it merges, so the root merges nothing.
        # Any other mapping keeps its own keys, then those of the first mapping merged. As
        # PyYAML's flatten_mapping, replace the '<<' entries with the pairs kept, last wins.
        node.value = ([] if node is self._root
                      else [pair for m in reversed(merged) for pair in m.value]) + own
        return super().construct_mapping(node, deep)

    def forward(self, length=1):
        # As the YAML 1.2 reader strictyaml ships (ruamel/reader.py Reader.forward): NEL, U+2028
        # and U+2029 do not start a line, so the scanner reads what follows them as the same
        # line. Otherwise PyYAML's Reader.forward.
        if self.pointer + length + 1 >= len(self.buffer):
            self.update(length + 1)
        while length:
            ch = self.buffer[self.pointer]
            self.pointer += 1
            self.index += 1
            if ch == "\n" or (ch == "\r" and self.buffer[self.pointer] != "\n"):
                self.line += 1
                self.column = 0
            elif ch != "\ufeff":
                self.column += 1
            length -= 1

    def parse_block_mapping_key(self):
        # As ruamel/parser.py parse_block_mapping_key: unless the document says %YAML 1.1, a
        # ':' where a key should be has an empty key.
        if self.yaml_version != (1, 1) and self.check_token(yaml.ValueToken):
            self.state = self.parse_block_mapping_value
            return self.process_empty_scalar(self.peek_token().start_mark)
        return super().parse_block_mapping_key()

    def parse_document_end(self):
        # As the parser strictyaml ships (ruamel/parser.py parse_document_end): unless the
        # document says %YAML 1.1, a document end marker '...' after another starts a document.
        event = super().parse_document_end()
        if self.yaml_version != (1, 1):
            self.state = self.parse_implicit_document_start
        return event

    def compose_node(self, parent, index):
        event = self.peek_event()
        problem = ("an alias" if isinstance(event, yaml.AliasEvent)
                   else "an anchor" if event.anchor is not None
                   else "a tag" if getattr(event, "tag", None) is not None
                   else "flow style ({...} or [...])" if getattr(event, "flow_style", False)
                   else None)
        if problem:
            raise yaml.composer.ComposerError(None, None, f"strictyaml does not allow {problem}",
                                              event.start_mark)
        return super().compose_node(parent, index)


_StrictYAMLLoader.add_implicit_resolver(_MERGE, re.compile(r"^(?:<<)$"), ["<"])


@dataclass(frozen=True)
class TaggedScalar:
    """A plain '<<' that is not a key, as strictyaml builds it: its tag has no constructor, so
    the value is a ruamel TaggedScalar, not a string (ruamel/constructor.py
    construct_undefined)."""
    value: str


_StrictYAMLLoader.add_constructor(_MERGE, lambda loader, node: TaggedScalar(node.value))


class _TextScalarLoader(_Bounded, yaml.BaseLoader):
    """Every scalar its text, tags ignored, as VS Code's YAML parser keeps the text of a scalar
    (https://github.com/microsoft/vscode/blob/a0a27bd31de88356f7d2987455c630a646d66462/src/vs/base/common/yaml.ts#L123-L125)."""

    # VS Code reads a header without a node as one with no fields
    # (https://github.com/microsoft/vscode/blob/a0a27bd31de88356f7d2987455c630a646d66462/src/vs/workbench/contrib/chat/common/promptSyntax/promptFileParser.ts#L139).
    empty_value = None


# A host profile's or kind's `yaml`: the parser whose behaviour its rules follow.
PARSERS = {"pyyaml": _PyYAMLLoader, "strictyaml": _StrictYAMLLoader, "text": _TextScalarLoader}


def _load(block: str, parser: str) -> tuple[object, dict[KeyPath, int], list[tuple[KeyPath, int]]]:
    """(value, key lines, repeated keys). Repeats come from the nodes as written, lines from
    the nodes as built, where each '<<' merge key is replaced with the pairs PyYAML keeps."""
    loader = PARSERS[parser](block)
    line_in_block = line_numbers(block)  # counting from the start for each mark is quadratic

    def line_of(mark: yaml.Mark) -> int:
        return line_in_block(mark.index) + 1  # the block starts on file line 2

    def key_of(key: yaml.Node) -> Hashable:
        return _built_key(loader, key)

    try:
        node = loader.get_single_node()
        repeats: list[tuple[KeyPath, int]] = []
        # Raises before any value is built if the graph has a cycle or an alias bomb.
        key_lines(node, line_of, repeats, key_of)
        value = loader.construct_document(node) if node is not None else loader.empty_value
        return value, key_lines(node, line_of, key_of=key_of), repeats
    finally:
        loader.dispose()


def _file_line(block: str, index: int) -> int:
    """File line of a character in the YAML block, which starts on file line 2. From the
    index, not the mark's line: PyYAML also counts U+2028, U+2029 and NEL as line breaks."""
    return block.count("\n", 0, index) + 2


def _error_at(exc: Exception, block: str) -> tuple[int, int | None]:
    """The file line and 1-based column of a parse error; no column when it has no mark."""
    if isinstance(exc, Unwalkable):
        return exc.line, None
    mark = getattr(exc, "problem_mark", None) or getattr(exc, "context_mark", None)
    index = mark.index if mark is not None else getattr(exc, "position", None)
    if index is None:
        return 1, None
    return _file_line(block, index), index - block.rfind("\n", 0, index)


# The parse errors a finding quotes: each PyYAML and Python message that holds no text of the
# file but one character (%c), a token (%t) or node (%n) kind, a number (%d) or a character
# code (%x), and the ones this module raises. Any other message may quote the file, an alias,
# a tag or a value, in full or cut short, so a finding shows only where the error is.
_SLOTS = {"%c": r"""(?:'[^'\\]'|"'"|'\\(?:[\\tnr]|x[0-9a-f]{2}|u[0-9a-f]{4}|U[0-9a-f]{8})')""",
          "%t": "(?:" + "|".join(re.escape(repr(t.id)) for t in yaml.tokens.Token.__subclasses__())
                + ")",
          "%n": "(?:scalar|sequence|mapping)", "%d": "[0-9]+", "%x": "[0-9a-f]{4,}"}
_SAFE_ERRORS = [
    "could not find expected ':'", "sequence entries are not allowed here",
    "mapping keys are not allowed here", "mapping values are not allowed here",
    "found character %c that cannot start any token", "found unknown escape character %c",
    "expected alphabetic or numeric character, but found %c",
    "expected a digit or '.', but found %c", "expected a digit or ' ', but found %c",
    "expected a digit, but found %c", "expected ' ', but found %c", "expected '>', but found %c",
    "expected a comment or a line break, but found %c", "expected '!', but found %c",
    "expected chomping or indentation indicators, but found %c", "expected URI, but found %c",
    "expected indentation indicator in the range 1-9, but found 0",
    "expected escape sequence of %d hexadecimal numbers, but found %c",
    "expected URI escape sequence of 2 hexadecimal numbers, but found %c",
    "found unexpected end of stream", "found unexpected document separator",
    "found duplicate YAML directive", "found incompatible YAML document (version 1.* is required)",
    "expected '<document start>', but found %t", "expected the node content, but found %t",
    "expected <block end>, but found %t", "expected ',' or ']', but got %t",
    "expected ',' or '}', but got %t", "but found another document", "second occurrence",
    "expected a %n node, but found %n", "found unhashable key",
    "found unconstructable recursive node",
    "expected a mapping for merging, but found %n",
    "expected a mapping or list of mappings for merging, but found %n",
    "unacceptable character #x%x: special characters are not allowed\n"
    '  in "<unicode string>", position %d',
    f"nesting deeper than {MAX_DEPTH} levels", "strictyaml does not allow an alias",
    "strictyaml does not allow an anchor", "strictyaml does not allow a tag",
    "strictyaml does not allow flow style ({...} or [...])",
    "strictyaml does not allow sibling mappings indented differently",
    "strictyaml merges only a mapping or a list of mappings ('<<')",
]
_SAFE_ERROR = re.compile("|".join(
    "".join(_SLOTS.get(part, re.escape(part)) for part in re.split("(%[ctndx])", shape))
    for shape in _SAFE_ERRORS))


def _shown_error(exc: Exception, block: str) -> tuple[str, int, str]:
    """(the message a finding shows, file line, the parser's own message)."""
    problem = getattr(exc, "problem", None) or str(exc)
    line, column = _error_at(exc, block)
    if isinstance(exc, Unwalkable) or _SAFE_ERROR.fullmatch(problem):
        return problem, line, problem
    at = f"line {line}, column {column}" if column is not None else f"line {line}"
    return f"YAML error at {at}", line, problem


def parse_bytes(data: bytes, parser: str = "pyyaml") -> Document:
    """A file's bytes as a Document. Bytes that are not UTF-8 text (a NUL byte, an invalid
    sequence) give no lines, so text rules skip the file, and an error at the bad byte's line,
    so a manifest that needs its frontmatter cannot pass."""
    first = re.split(rb"\r\n|\r|\n", data, maxsplit=1)[0].removeprefix(b"\xef\xbb\xbf").rstrip()
    if b"\0" in data:
        offset, problem = data.index(b"\0"), "not text: NUL byte"
    else:
        try:
            return parse(data.decode("utf-8"), parser)
        except UnicodeDecodeError as exc:
            offset, problem = exc.start, f"not UTF-8: byte 0x{data[exc.start]:02x}"
    line = len(re.findall(rb"\r\n|\r|\n", data[:offset])) + 1
    return Document([], {}, error=(problem, line), present=first == b"---")


def parse(text: str, parser: str = "pyyaml") -> Document:
    """`parser`: a key of PARSERS, the YAML parser to follow."""
    lines = split_lines(text)
    # A BOM is part of the text (rules may look for it) but does not hide the frontmatter.
    if not lines or lines[0].lstrip("\ufeff").rstrip() != "---":
        return Document(lines, {})
    end = next((i for i in range(1, len(lines)) if lines[i].rstrip() == "---"), None)
    if end is None:
        return Document(lines, {}, error=("frontmatter has no closing '---'", 1), present=True,
                        unclosed=True)
    block, body_line = "\n".join(lines[1:end]), end + 2
    try:
        data, lines_of_keys, repeats = _load(block, parser)
    except (yaml.YAMLError, Unwalkable) as exc:
        shown, line, problem = _shown_error(exc, block)
        return Document(lines, {}, error=(shown, line), error_text=problem, present=True,
                        body_line=body_line)
    if data is None:
        data = {}
    if not isinstance(data, dict):
        return Document(lines, {}, error=("frontmatter is not a mapping", 2), present=True,
                        body_line=body_line)
    return Document(lines, data, lines_of_keys, None, tuple(repeats), present=True,
                    body_line=body_line)
