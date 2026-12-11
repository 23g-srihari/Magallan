"""Declarative multi-language regexes, keyword filters, and markers for Smart Short Cards."""

import re

MIN_CALL_NAME_CHARS = 3
MAX_CALL_HINTS = 5
MAX_ERROR_HINTS = 4
MIN_CODE_REMAINING_CHARS = 24
MIN_SIGNATURE_PREFIX_CHARS = 4
ALLOWED_CONTROL_CHARS = frozenset({"\n", "\t"})
FALLBACK_COMMENT_PREFIXES = ("#", "//", "/*", "*/", "* ", "--", ";", "%", "<!--")
BLOCK_COMMENT_CONTINUATIONS = ("*/", "* ", "-->", "*)")

DOC_SECTION_PATTERN = re.compile(
    r"(?:^|\n)\s*(?:#+\s*)?(?:Args|Arguments|Parameters|Params|Returns|Return|Yields|Raises|"
    r"Errors|Panics|Safety|Attributes|Notes|Note|Examples|Example|Warnings|Warning)\s*:?|"
    r"(?:^|\n)\s*(?::(?:param|type|return|returns|rtype|raises|ivar|cvar|var)\b|"
    r"@(?:param|returns?|throws?|exception|author|see|since)\b|"
    r"<(?:param|returns?|exception|remarks)\b)",
    re.IGNORECASE,
)
DOC_XML_TAG_PATTERN = re.compile(
    r"</?(?:summary|remarks|returns?|param|exception|see|para|code|c)\b[^>]*>",
    re.IGNORECASE,
)
SENTENCE_BOUNDARY_PATTERN = re.compile(r"[.!?](?:\s+|$)")
DOC_ABBREVIATION_SUFFIXES = ("e.g.", "i.e.", "etc.", "vs.", "mr.", "ms.", "dr.")
CALL_GENERIC_PATTERN = re.compile(r"(?:::)?<[^()\n<>]{1,64}>")
CALL_TARGET_PATTERN = re.compile(
    r"(?:^|[^A-Za-z0-9_])(?:[A-Za-z_$][A-Za-z0-9_]*(?:\.|::|->))?"
    r"([A-Za-z_][A-Za-z0-9_]{2,})!?(?:::<[^()\n]{1,32}>|<[^()\n]{1,32}>)?\s*\("
)
ERROR_NAME_PATTERN = re.compile(
    r"\b(?:raise|except|rescue|throw(?:\s+new)?|throws|catch\s*\()\s+([A-Za-z_][A-Za-z0-9_.:]*)"
    r"|\bErr\(\s*([A-Za-z_][A-Za-z0-9_.:]*)"
    r"|\b(Err[A-Z][A-Za-z0-9_]+)\b"
)
DECLARATION_LINE_PREFIXES = (
    "def ",
    "async def ",
    "defp ",
    "defmacro ",
    "class ",
    "module ",
    "struct ",
    "enum ",
    "trait ",
    "impl ",
    "interface ",
    "fn ",
    "func ",
    "fun ",
    "function ",
    "async function ",
    "pub ",
    "public ",
    "private ",
    "protected ",
    "internal ",
    "static ",
    "final ",
    "abstract ",
    "override ",
    "virtual ",
    "inline ",
    "extern ",
    "export ",
    "declare ",
    "suspend ",
    "local function ",
    "sub ",
    "proc ",
    "create ",
    "(defn ",
    "(defn- ",
    "(defun ",
    "(defmacro ",
)
LOG_LINE_PREFIXES = (
    "logger.",
    "logging.",
    "log.",
    "slog.",
    "console.log(",
    "console.debug(",
    "console.info(",
    "console.warn(",
    "print(",
    "println!(",
    "eprintln!(",
    "fmt.print",
    "system.out.",
    "console.write",
    "tracing::",
    "puts ",
    "echo ",
)
NON_CALL_IDENTIFIERS = frozenset(
    {
        "append",
        "assert",
        "async",
        "await",
        "bool",
        "break",
        "case",
        "catch",
        "class",
        "close",
        "continue",
        "critical",
        "debug",
        "debugf",
        "def",
        "default",
        "delete",
        "dict",
        "echo",
        "elif",
        "else",
        "enumerate",
        "eprintln",
        "err",
        "error",
        "errorf",
        "errors",
        "except",
        "fatal",
        "fatalf",
        "float",
        "fmt",
        "for",
        "format",
        "fprintf",
        "free",
        "frozenset",
        "func",
        "function",
        "getattr",
        "hasattr",
        "include",
        "info",
        "infof",
        "int",
        "isinstance",
        "issubclass",
        "len",
        "list",
        "log",
        "make",
        "malloc",
        "match",
        "max",
        "min",
        "new",
        "not",
        "null",
        "panic",
        "panicf",
        "panicln",
        "print",
        "printf",
        "println",
        "puts",
        "range",
        "recover",
        "require",
        "rescue",
        "return",
        "self",
        "set",
        "setattr",
        "sizeof",
        "sprintf",
        "sscanf",
        "std",
        "str",
        "struct",
        "sum",
        "super",
        "switch",
        "this",
        "throw",
        "throws",
        "trace",
        "tuple",
        "typeof",
        "vec",
        "warn",
        "warnf",
        "warning",
        "while",
        "with",
        "write",
        "writeline",
        "writeln",
        "yield",
        "zip",
    }
)
