"""Content-based language disambiguation for ambiguous file extensions (.m, .v, .h)."""

from collections.abc import Callable

OBJC_MARKERS = (
    "@interface",
    "@implementation",
    "@protocol",
    "@class ",
    "@end",
    "#import ",
    "#import<",
)
VERILOG_MARKERS = (
    "endmodule",
    "`include",
    "`define",
    "`timescale",
    "always ",
    "always_ff",
    "always_comb",
    "input ",
    "output ",
    "inout ",
)
V_MARKERS = ("fn ", "pub fn ", "pub struct ", "module main", "import ")
CPP_HEADER_MARKERS = (
    "namespace ",
    "class ",
    "template<",
    "template <",
    "public:",
    "private:",
    "protected:",
    "typename ",
    "constexpr ",
    "std::",
    "::",
    "#include <iostream>",
    "#include <vector>",
    "#include <string>",
)


def _contains_any(head_text: str, markers: tuple[str, ...]) -> bool:
    return any(marker in head_text for marker in markers)


def _disambiguate_dot_m(head_text: str) -> str:
    if _contains_any(head_text, OBJC_MARKERS):
        return "objc"
    return "matlab"


def _disambiguate_dot_v(head_text: str) -> str:
    if _contains_any(head_text, VERILOG_MARKERS):
        return "verilog"
    if _contains_any(head_text, V_MARKERS):
        return "v"
    return "verilog"


def _disambiguate_dot_h(head_text: str) -> str:
    if _contains_any(head_text, OBJC_MARKERS):
        return "objc"
    if _contains_any(head_text, CPP_HEADER_MARKERS):
        return "cpp"
    return "c"


EXTENSION_DISAMBIGUATORS: dict[str, Callable[[str], str]] = {
    ".m": _disambiguate_dot_m,
    ".v": _disambiguate_dot_v,
    ".h": _disambiguate_dot_h,
}
AMBIGUOUS_SHARED_EXTENSIONS = frozenset({".m", ".v"})


def disambiguate_extension(suffix: str, head_text: str) -> str | None:
    """Resolve an ambiguous extension using source header markers when available."""
    resolver = EXTENSION_DISAMBIGUATORS.get(suffix)
    if resolver is None:
        return None
    return resolver(head_text)
