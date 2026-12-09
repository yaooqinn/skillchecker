"""Skill trees for the GitHub Copilot CLI skill-list captures.

Plain data, standard library only: tests/copilot_golden.py runs the pinned Copilot CLI on each
tree and records the skill list it sends its model. Each case maps a path below a fresh base
directory to a file's text (written as UTF-8) or a Link. `repo/` becomes a git repository; `home/`
is the session's HOME. The session starts in `cwd`, below the base.

`renderer` says what the eval trigger renderer does with the case's arm: "render" it byte for
byte; "refuse" it (exit 2), because it holds input the renderer cannot render exactly; or
nothing, for "outside": a session the renderer does not model (started in a subfolder, with
personal skills or a budget setting), recorded so that a new CLI version that changes it shows
up when the captures are regenerated. For "refuse", `refusals` maps each refused SKILL.md ("."
for the arm as a whole) to the reason: the renderer refuses each of them alone, with the case's
other files. `section` says whether the request has a skill section.
"""
from dataclasses import dataclass, field

# The pinned Copilot CLI: the npm package of the Linux x64 build, and the sha256 of the
# `package/copilot` executable inside it.
CLI_VERSION = "1.0.123"
CLI_PACKAGE = "@github/copilot-linux-x64"
CLI_TARBALL = "https://registry.npmjs.org/@github/copilot-linux-x64/-/copilot-linux-x64-1.0.123.tgz"
CLI_INTEGRITY = (
    "sha512-kbSksDyFLEId44E/rfwhpTQpzLyDmEKlUxf4l04UO0sd1f3WJs+GKqaJzmylG55WBNLQ4o6HS2YAgAVFzU4Ghw==")
CLI_SHA256 = "5b37a27c8437e7ccde6a8c2d6b570a4fe1d5f235aa234faec509bff7f37783ce"
# The text the pinned CLI writes into the skill part of its request, by id: the SHA-256 of its
# UTF-8 bytes and its length in UTF-16 code units. The text itself is not kept here: the CLI is
# under its own license. The ids are those of tests/copilot_golden.py.
CLI_TEXT = {
    "skill/description": {
        "sha256": "a24818d95bec4ca96e9cb00836a568f391a894a6d288320274a4c6711ec1ac97",
        "utf16_len": 762},
    "skill/parameters/properties/skill/description": {
        "sha256": "c6d9b442ff5ddee9d13a74191ca60c6a3599f14880f5ca1779eccc98e6cd3158",
        "utf16_len": 56},
    "builtin/customize-cloud-agent/description": {
        "sha256": "b96d547993e3bf5142f5c01773688c2cad8c12a4cfddd3ca54cddf43838b101f",
        "utf16_len": 329},
    "builtin/github-pr-media/description": {
        "sha256": "6911e8b48dad09cfe8ed00b26792dc96939bc2ec9ab7b523d1d41e1109d8c444",
        "utf16_len": 211},
    "builtin/pr-stack/description": {
        "sha256": "13d8211a1ba58bcc468dc604fcf86112a43ae3221b97ee759a72b846929359f0",
        "utf16_len": 278},
    "names-line/prefix": {
        "sha256": "5c7fe5372b7f10e989048d283816ce42b1cbfa79cad93b6baaa3b544085ab0cf",
        "utf16_len": 46},
}


@dataclass(frozen=True)
class Link:
    """A symbolic link to `target`, relative to the link's directory."""
    target: str


@dataclass(frozen=True)
class Case:
    files: dict
    cwd: str = "repo"
    renderer: str = "render"
    refusals: dict = field(default_factory=dict)
    section: bool = True
    env: dict = field(default_factory=dict)


def skill(name: str | None, description: str | None, extra: str = "", body: str = "Body.\n") -> str:
    front = (f"name: {name}\n" if name is not None else "") + (
        f"description: {description}\n" if description is not None else "") + extra
    return f"---\n{front}---\n{body}"


GH, AG, CL = "repo/.github/skills", "repo/.agents/skills", "repo/.claude/skills"

ROOTS = {
    # The same name in two or three project roots: .github wins, then .agents, then .claude.
    f"{GH}/shared/SKILL.md": skill("shared", "shared from .github/skills."),
    f"{AG}/shared/SKILL.md": skill("shared", "shared from .agents/skills."),
    f"{CL}/shared/SKILL.md": skill("shared", "shared from .claude/skills."),
    f"{AG}/agents-vs-claude/SKILL.md": skill("agents-vs-claude", "from .agents/skills."),
    f"{CL}/agents-vs-claude/SKILL.md": skill("agents-vs-claude", "from .claude/skills."),
    # One skill only in each root: all three are listed in one list, sorted by name.
    f"{AG}/beta/SKILL.md": skill("beta", "Beta from .agents/skills."),
    f"{CL}/gamma/SKILL.md": skill("gamma", "Gamma from .claude/skills."),
    # No cut at 60 characters; a description of exactly 1,024 characters is listed whole.
    f"{GH}/alpha/SKILL.md": skill("alpha", "Alpha from .github/skills, longer than sixty "
                                  "characters, to show that nothing is cut."),
    f"{GH}/d1024/SKILL.md": skill("d1024", ("len1024 " + "x" * 1100)[:1024]),
    f"{GH}/bmp1024/SKILL.md": skill("bmp1024", "b" * 1023 + "\u00e9"),
    # Names: the folder name when the name is missing; a name unlike its folder; capitals sort
    # first; '.' and ':' are allowed.
    f"{GH}/folder-name/SKILL.md": skill(None, "No name field."),
    f"{GH}/renamed-folder/SKILL.md": skill("renamed", "Name differs from its folder."),
    f"{GH}/upper/SKILL.md": skill("Upper-Case", "Name has capitals."),
    f"{GH}/dotted/SKILL.md": skill("dot.ted:colon_under", "Name has a dot, a colon and an "
                                   "underscore."),
    # disable-model-invocation: true hides a skill; user-invocable: false does not.
    f"{GH}/hidden/SKILL.md": skill("hidden", "Hidden from the model.",
                                   "disable-model-invocation: true\n"),
    f"{GH}/dmi-false/SKILL.md": skill("dmi-false", "Shown.", "disable-model-invocation: false\n"),
    f"{GH}/nocmd/SKILL.md": skill("nocmd", "No slash command.", "user-invocable: false\n"),
    # Text: &, < and > are escaped and quotes are not; a folded value is one line; tabs, runs
    # of spaces, leading and trailing spaces and line breaks in the value stay; an empty
    # description; CRLF line ends; keys the CLI does not check.
    f"{GH}/special/SKILL.md": skill("special", "'Escapes <b>bold</b> & \"quotes\" "
                                    "</available_skills> {braces}.'"),
    f"{GH}/multiline/SKILL.md": skill("multiline", ">\n  Folded line one\n  and line two."),
    f"{GH}/tabs/SKILL.md": skill("tabs", '"Tab\\there and  two  spaces and trailing  "'),
    f"{GH}/emptydesc/SKILL.md": skill("emptydesc", '""'),
    f"{GH}/unicode/SKILL.md": skill("unicode", "Caf\u00e9 \u2014 r\u00e9sum\u00e9 \U0001F600 ok"),
    f"{GH}/extra-keys/SKILL.md": skill("extra-keys", "Unknown keys.",
                                       "allowed-tools: [bash]\nmetadata: {a: b}\nfoo: bar\n"),
    f"{GH}/odd-keys/SKILL.md": skill("odd-keys", "Values of other keys are not checked.",
                                     "metadata: {a: 1, b: [x]}\nlicense: 42\ntags: [a, b]\n"
                                     f"compatibility: {'c' * 600}\n"),
    f"{GH}/lead-space/SKILL.md": skill("lead-space", '"  leading spaces"'),
    # A name is trimmed; a null argument-hint is allowed.
    f"{GH}/padded/SKILL.md": skill('"  padded  "', "Name with spaces around it."),
    f"{GH}/hint-null/SKILL.md": skill("hint-null", "Null hint.", "argument-hint:\n"),
    f"{GH}/fold-first/SKILL.md": ("---\ndescription: >\n  Folded one\n  and two.\n"
                                  "name: fold-first\n---\n"),
    # Fences: a byte order mark before the first, and spaces or a tab after either, are fine;
    # a blank line before the first, no closing fence, and a fence of four dashes are not (not
    # loaded). Anchors, aliases and tags resolve.
    f"{GH}/bom/SKILL.md": "\ufeff" + skill("bom", "Byte order mark first."),
    f"{GH}/fence-spaces/SKILL.md": "---  \nname: fence-spaces\ndescription: d.\n---\t\nBody.\n",
    f"{GH}/blank-first/SKILL.md": "\n" + skill("blank-first", "Blank line first."),
    f"{GH}/unterminated/SKILL.md": ("---\nname: unterminated\ndescription: No closing fence.\n"
                                    "Body.\n"),
    f"{GH}/four-dashes/SKILL.md": "----\nname: four-dashes\ndescription: d.\n----\nBody.\n",
    f"{GH}/anchor/SKILL.md": "---\nname: anchor\nx: &a Anchored text.\ndescription: *a\n---\n",
    f"{GH}/tagged/SKILL.md": skill("tagged", "!!str Tagged."),
    # Names are trimmed of spaces, tabs, line breaks and U+00A0.
    f"{GH}/tab-name/SKILL.md": skill('"\\ttab-name\\t"', "Tabs around the name."),
    f"{GH}/nl-name/SKILL.md": skill('"nl-name\\n"', "Line break after the name."),
    f"{GH}/nbsp-name/SKILL.md": skill('"\\u00a0nbsp-name"', "No-break space before the name."),
    f"{GH}/quoted-nl/SKILL.md": skill("quoted-nl", '"ends with a line break\\n"'),
    # The YAML text ends before the line break that precedes the closing '---', so a block
    # value's final line break is kept only when a blank line follows it.
    f"{GH}/literal/SKILL.md": skill("literal", "|\n  line one\n  line two"),
    f"{GH}/literal-blank/SKILL.md": skill("literal-blank", "|\n  line one\n  line two\n"),
    f"{GH}/folded-keep/SKILL.md": skill("folded-keep", ">+\n  kept one\n  kept two\n"),
    f"{GH}/crlf/SKILL.md": "---\r\nname: crlf\r\ndescription: CRLF lines.\r\n---\r\nBody.\r\n",
    # Nesting: a skill below a grouping folder is found; a skill inside a skill's folder and
    # a SKILL.md under references/ are not; a directory link is followed.
    f"{GH}/group/sub/deeper/SKILL.md": skill("deeper", "Two levels below the root."),
    # A folder whose name starts with '.' is not walked; node_modules and references outside a
    # skill's folder are.
    f"{GH}/.dot/k/SKILL.md": skill("dot-dir", "Below a dot folder."),
    f"{GH}/node_modules/k/SKILL.md": skill("node-dir", "Below node_modules."),
    f"{GH}/references/k/SKILL.md": skill("ref-dir", "Below a top-level references folder."),
    f"{GH}/outer/SKILL.md": skill("outer", "Holds a nested skill."),
    f"{GH}/outer/inner/SKILL.md": skill("inner", "Inside another skill's folder."),
    f"{GH}/refs/SKILL.md": skill("refs", "Has a references folder."),
    f"{GH}/refs/references/ref-skill/SKILL.md": skill("ref-skill", "Under references."),
    "repo/shared/linked/SKILL.md": skill("linked", "Reached through a directory link."),
    f"{GH}/linked": Link("../../shared/linked"),
    # A project skill with a built-in skill's name replaces it.
    f"{CL}/pr-stack/SKILL.md": skill("pr-stack", "Project pr-stack."),
    # Not loaded: each is a load error in the CLI's log, and the skill is not listed.
    f"{GH}/d1025/SKILL.md": skill("d1025", ("len1025 " + "x" * 1100)[:1025]),
    f"{GH}/astral1024/SKILL.md": skill("astral1024", "a" * 1023 + "\U0001F600"),
    f"{GH}/long-name/SKILL.md": skill("n" * 65, "Name of 65 characters."),
    f"{GH}/dash/SKILL.md": skill("-dash-first", "Name starts with a dash."),
    f"{GH}/under/SKILL.md": skill("_under", "Name starts with an underscore."),
    f"{GH}/desc-number/SKILL.md": skill("desc-number", "42"),
    f"{GH}/name-number/SKILL.md": skill("123", "Name is a YAML number."),
    f"{GH}/desc-null/SKILL.md": skill("desc-null", ""),
    f"{GH}/dmi-string/SKILL.md": skill("dmi-string", "String flag.",
                                       'disable-model-invocation: "true"\n'),
    f"{GH}/ui-string/SKILL.md": skill("ui-string", "String flag.", 'user-invocable: "false"\n'),
    f"{GH}/tools-number/SKILL.md": skill("tools-number", "Number.", "allowed-tools: 42\n"),
    f"{GH}/hint-number/SKILL.md": skill("hint-number", "Number.", "argument-hint: 42\n"),
    f"{GH}/dup-key/SKILL.md": "---\nname: dup-key\ndescription: first\ndescription: second\n---\n",
    f"{GH}/tools-int/SKILL.md": skill("tools-int", "List of a number.", "allowed-tools: [123]\n"),
    f"{GH}/hint-list/SKILL.md": skill("hint-list", "List.", "argument-hint: [arg]\n"),
    f"{GH}/blank-name/SKILL.md": skill('"   "', "Name of spaces only."),
    f"{GH}/_bad-folder/SKILL.md": skill(None, "No name, and the folder name is not valid."),
    f"{GH}/no-frontmatter/SKILL.md": "# Just markdown\n\nNo frontmatter.\n",
}


def budget(last: int, last_text: str = "") -> dict:
    """13 skills whose list entries are 1,098 characters each (14,274 in all), a 14th whose
    entry is 98 + `last` characters, and a short 15th. `last_text` replaces the end of the
    14th description, so that its escaped or UTF-16 length differs from its length."""
    files = {}
    for i in range(1, 14):
        files[f"{GH}/s{i:03d}/SKILL.md"] = skill(f"s{i:03d}", (f"s{i:03d} " + "x" * 1100)[:1000])
    text = ("s014 " + "x" * 1100)[:last - len(last_text)] + last_text
    files[f"{GH}/s014/SKILL.md"] = skill("s014", text)
    files[f"{GH}/s015/SKILL.md"] = skill("s015", "tail")
    return files


LEVELS = {
    # Started in repo/sub: the nearest folder wins only within one kind of root, and a kind
    # wins over a nearer folder of a later kind; personal roots come after the project ones.
    "repo/sub/.github/skills/near-vs-far/SKILL.md": skill("near-vs-far", "from sub .github."),
    f"{GH}/near-vs-far/SKILL.md": skill("near-vs-far", "from repo .github."),
    "repo/sub/.agents/skills/kind-vs-near/SKILL.md": skill("kind-vs-near", "from sub .agents."),
    f"{GH}/kind-vs-near/SKILL.md": skill("kind-vs-near", "from repo .github."),
    f"{GH}/m1/SKILL.md": skill("m1", "from repo .github."),
    "repo/sub/.agents/skills/q2/SKILL.md": skill("q2", "from sub .agents."),
    f"{AG}/a1/SKILL.md": skill("a1", "from repo .agents."),
    f"{CL}/b1/SKILL.md": skill("b1", "from repo .claude."),
    ".github/skills/above-root/SKILL.md": skill("above-root", "above the repository."),
    "home/.copilot/skills/zz-p/SKILL.md": skill("zz-p", "from ~/.copilot/skills."),
    "home/.copilot/skills/aa-p/SKILL.md": skill("aa-p", "from ~/.copilot/skills."),
    "home/.copilot/skills/pshared/SKILL.md": skill("pshared", "from ~/.copilot/skills."),
    "home/.agents/skills/pshared/SKILL.md": skill("pshared", "from ~/.agents/skills."),
    "home/.agents/skills/mm-p/SKILL.md": skill("mm-p", "from ~/.agents/skills."),
    "home/.copilot/skills/m1/SKILL.md": skill("m1", "from ~/.copilot/skills."),
}

CASES = {
    "project-roots": Case(ROOTS),
    # A SKILL.md at the top of a root makes the root one skill; its subfolders are not skills.
    # Without a name, a root skill is named after the root folder, `skills`.
    "top-skill": Case({f"{GH}/SKILL.md": skill("rootfile", "At the top of .github/skills."),
                        f"{GH}/below/SKILL.md": skill("below", "Below a root skill."),
                        f"{AG}/kept/SKILL.md": skill("kept", "Another root."),
                        f"{CL}/SKILL.md": skill(None, "Root skill with no name.")}),
    # The list holds entries while their total length stays within 15,000 characters.
    "budget-fit": Case(budget(628)),  # 14,274 + 726 = 15,000
    "budget-over": Case(budget(629)),  # 15,001
    "budget-escaped": Case(budget(628, "&")),  # 15,000 as written, 15,004 escaped
    "budget-bmp": Case(budget(628, "\u00e9")),  # one UTF-16 unit
    "budget-astral": Case(budget(628, "\U0001F600")),  # two UTF-16 units
    # The budget is a setting; the renderer uses the default.
    "budget-env": Case(budget(628), env={"SKILL_CHAR_BUDGET": "3294"}, renderer="outside"),
    # Whether a hidden skill, or one that fails to load, in an earlier root takes its name
    # from a skill in a later root or from a built-in one.
    "shadow": Case({
        f"{GH}/hid/SKILL.md": skill("hid", "hidden in .github.",
                                    "disable-model-invocation: true\n"),
        f"{AG}/hid/SKILL.md": skill("hid", "listed in .agents."),
        f"{GH}/broken/SKILL.md": skill("broken", ("x" * 1100)),
        f"{AG}/broken/SKILL.md": skill("broken", "listed in .agents."),
        f"{GH}/pr-stack/SKILL.md": skill("pr-stack", "hidden project pr-stack.",
                                         "disable-model-invocation: true\n"),
        f"{GH}/github-pr-media/SKILL.md": skill("github-pr-media", "x" * 1100),
        # A hidden skill that fails to load is not loaded: it takes nothing.
        f"{GH}/hidbad/SKILL.md": skill("hidbad", "x" * 1100, "disable-model-invocation: true\n"),
        f"{AG}/hidbad/SKILL.md": skill("hidbad", "listed in .agents."),
    }),
    # YAML the CLI cannot parse: the skill is not loaded. The renderer exits 2 on YAML that
    # PyYAML cannot read instead, since the two parsers need not fail on the same input.
    # PyYAML reads a lone surrogate escape, which the CLI's parser does not, and applies a
    # merge key, which the CLI does not (it lists the skill with a description from the body).
    "parse-error": Case({
        f"{GH}/colon/SKILL.md": skill("colon", "Plain value: with a colon and a space."),
        f"{GH}/surrogate/SKILL.md": skill("surrogate", '"a\\uD800b"'),
        f"{GH}/merged/SKILL.md": ("---\nname: merged\n<<: {description: From merge.}\n---\n"
                                  "A body.\n"),
        f"{GH}/ok/SKILL.md": skill("ok", "Loads."),
    }, renderer="refuse", refusals={
        f"{GH}/colon/SKILL.md": "YAML that PyYAML cannot read",
        f"{GH}/surrogate/SKILL.md": "a lone surrogate escape",
        f"{GH}/merged/SKILL.md": "a merge key",
    }),
    # The CLI reads `yes` and `on` as strings, as YAML 1.2 does, so a flag spelled `yes` is a
    # load error and a name or description spelled so is text. PyYAML reads them as booleans,
    # as YAML 1.1 does; the renderer exits 2 on them.
    "yaml-1.2": Case({
        f"{GH}/ui-yes/SKILL.md": skill("ui-yes", "Flag yes.", "user-invocable: yes\n"),
        f"{GH}/dmi-yes/SKILL.md": skill("dmi-yes", "Flag yes.", "disable-model-invocation: yes\n"),
        f"{GH}/desc-yes/SKILL.md": skill("desc-yes", "yes"),
        f"{GH}/name-on/SKILL.md": skill("on", "Name on."),
    }, renderer="refuse", refusals={
        f"{GH}/{n}/SKILL.md": "a YAML 1.1 boolean" for n in ("ui-yes", "dmi-yes", "desc-yes",
                                                               "name-on")}),
    # With no skill to list, the request has no skill section and no skill tool.
    "empty": Case({f"{GH}/{n}/SKILL.md": skill(n, "Hidden.", "disable-model-invocation: true\n")
                   for n in ("customize-cloud-agent", "github-pr-media", "pr-stack")},
                  renderer="refuse", refusals={".": "no skill to list"}, section=False),
    "levels": Case(LEVELS, cwd="repo/sub", renderer="outside"),
    # With no description, the CLI takes one from the body: headings dropped, lines joined,
    # cut at 1,024 characters. Frontmatter that is a list or a scalar counts as no fields.
    "body-description": Case({
        f"{GH}/body-heading/SKILL.md": skill("body-heading", None, body="# Heading\n\nFirst "
                                             "para line one\nline two\n\nSecond para.\n"),
        f"{GH}/body-long/SKILL.md": skill("body-long", None, body=" ".join(
            f"w{i:04d}" for i in range(400)) + "\n"),
        f"{GH}/body-only-heading/SKILL.md": skill("body-only-heading", None,
                                                  body="# Only a heading\n"),
        f"{GH}/front-list/SKILL.md": "---\n- one\n- two\n---\nBody of a list.\n",
        f"{GH}/front-scalar/SKILL.md": "---\njust text\n---\nBody of a scalar.\n",
    }, renderer="refuse", refusals={
        **{f"{GH}/{n}/SKILL.md": "no description key"
           for n in ("body-heading", "body-long", "body-only-heading")},
        **{f"{GH}/{n}/SKILL.md": "frontmatter that is not a mapping"
           for n in ("front-list", "front-scalar")}}),
}
