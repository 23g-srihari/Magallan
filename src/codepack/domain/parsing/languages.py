"""Fast O(1) language registry, extension/filename index, and shebang detector."""

import re
from collections.abc import Mapping
from pathlib import PurePosixPath
from types import MappingProxyType

from codepack.domain.parsing.catalog_core import CORE_LANGUAGES
from codepack.domain.parsing.catalog_extended import EXTENDED_LANGUAGES
from codepack.domain.parsing.disambiguation import (
    AMBIGUOUS_SHARED_EXTENSIONS,
    disambiguate_extension,
)
from codepack.domain.parsing.profiles import GrammarProfile, LanguageSpec

UTF8_BOM = "\ufeff"
SHEBANG_PREFIX = "#!"
MIN_COMPOUND_SUFFIX_COUNT = 2
SINGLE_DOT_COUNT = 1
VERSION_SUFFIX_PATTERN = re.compile(r"[0-9.]+$")
DOCKER_PREFIXES = ("dockerfile.", "containerfile.")

ALL_LANGUAGE_SPECS: tuple[LanguageSpec, ...] = (*CORE_LANGUAGES, *EXTENDED_LANGUAGES)


def _register_unique(
    target_map: dict[str, str],
    key: str,
    value: str,
    label: str,
    *,
    allow_shared: bool = False,
) -> None:
    if key in target_map and target_map[key] != value:
        if allow_shared:
            return
        raise ValueError(f"Duplicate {label} mapping for {key!r}: {target_map[key]} vs {value}")
    target_map[key] = value


def _build_lookup_tables(
    specs: tuple[LanguageSpec, ...],
) -> tuple[
    Mapping[str, LanguageSpec],
    Mapping[str, str],
    Mapping[str, str],
    Mapping[str, str],
    Mapping[str, str],
]:
    spec_map: dict[str, LanguageSpec] = {}
    ext_map: dict[str, str] = {}
    compound_ext_map: dict[str, str] = {}
    filename_map: dict[str, str] = {}
    shebang_map: dict[str, str] = {}
    for spec in specs:
        if spec.language in spec_map:
            raise ValueError(f"Duplicate language specification: {spec.language!r}")
        spec_map[spec.language] = spec
        for extension in spec.extensions:
            lowered_ext = extension.lower()
            bucket = compound_ext_map if lowered_ext.count(".") > SINGLE_DOT_COUNT else ext_map
            _register_unique(
                bucket,
                lowered_ext,
                spec.language,
                "extension",
                allow_shared=lowered_ext in AMBIGUOUS_SHARED_EXTENSIONS,
            )
        for filename in spec.filenames:
            _register_unique(filename_map, filename.lower(), spec.language, "filename")
        for shebang in spec.shebangs:
            _register_unique(shebang_map, shebang.lower(), spec.language, "shebang")
    return (
        MappingProxyType(spec_map),
        MappingProxyType(ext_map),
        MappingProxyType(compound_ext_map),
        MappingProxyType(filename_map),
        MappingProxyType(shebang_map),
    )


(
    LANGUAGE_SPECS,
    EXTENSION_TO_LANGUAGE,
    COMPOUND_EXTENSION_TO_LANGUAGE,
    FILENAME_TO_LANGUAGE,
    SHEBANG_TO_LANGUAGE,
) = _build_lookup_tables(ALL_LANGUAGE_SPECS)

_SUPPORTED_LANGUAGE_SET = frozenset(LANGUAGE_SPECS.keys())


def _is_excluded_secret_file(file_name: str) -> bool:
    lowered_name = file_name.lower()
    return lowered_name == ".env" or lowered_name.startswith(".env.")


def _extract_candidate_filename(file_path: str) -> str | None:
    if not file_path or "\x00" in file_path:
        return None
    trimmed_path = file_path.strip()
    if not trimmed_path or trimmed_path.endswith(("/", "\\")):
        return None
    file_name = PurePosixPath(trimmed_path.replace("\\", "/")).name
    if not file_name or file_name in {".", ".."} or _is_excluded_secret_file(file_name):
        return None
    return file_name


def _match_filename_or_extension(file_name: str, head_text: str) -> str | None:
    lowered_name = file_name.lower()
    if lowered_name in FILENAME_TO_LANGUAGE:
        return FILENAME_TO_LANGUAGE[lowered_name]
    if lowered_name.startswith(DOCKER_PREFIXES):
        return "dockerfile"
    name_path = PurePosixPath(lowered_name)
    if len(name_path.suffixes) >= MIN_COMPOUND_SUFFIX_COUNT:
        compound_ext = "".join(name_path.suffixes[-MIN_COMPOUND_SUFFIX_COUNT:])
        if compound_ext in COMPOUND_EXTENSION_TO_LANGUAGE:
            return COMPOUND_EXTENSION_TO_LANGUAGE[compound_ext]
    if not name_path.suffix:
        return None
    disambiguated = disambiguate_extension(name_path.suffix, head_text)
    if disambiguated is not None:
        return disambiguated
    return EXTENSION_TO_LANGUAGE.get(name_path.suffix)


def _extract_command_name(raw_token: str) -> str:
    return PurePosixPath(raw_token.replace("\\", "/")).name.lower().removesuffix(".exe")


def _detect_shebang_language(head_text: str) -> str | None:
    cleaned_head = head_text.removeprefix(UTF8_BOM)
    if not cleaned_head.startswith(SHEBANG_PREFIX):
        return None
    first_line = cleaned_head.splitlines()[0][len(SHEBANG_PREFIX) :].strip()
    tokens = first_line.split()
    if not tokens:
        return None
    executable = _extract_command_name(tokens[0])
    if executable == "env":
        executable = ""
        for token in tokens[1:]:
            if token.startswith("-") or "=" in token:
                continue
            executable = _extract_command_name(token)
            break
    if not executable:
        return None
    direct_match = SHEBANG_TO_LANGUAGE.get(executable)
    if direct_match is not None:
        return direct_match
    stripped_exec = VERSION_SUFFIX_PATTERN.sub("", executable)
    return SHEBANG_TO_LANGUAGE.get(stripped_exec)


def supported_languages() -> frozenset[str]:
    """Return the immutable set of canonical language keys in the registry."""
    return _SUPPORTED_LANGUAGE_SET


def get_language_spec(language: str) -> LanguageSpec | None:
    """Return the LanguageSpec for a canonical language key, or None if unknown."""
    normalized_key = language.strip().lower()
    if not normalized_key:
        return None
    return LANGUAGE_SPECS.get(normalized_key)


def detect_language(file_path: str, head_text: str = "") -> str | None:
    """Classify a repository or workspace path into a canonical language key cleanly."""
    file_name = _extract_candidate_filename(file_path)
    if file_name is None:
        return None
    path_match = _match_filename_or_extension(file_name, head_text)
    if path_match is not None:
        return path_match
    return _detect_shebang_language(head_text)


def detect_language_spec(file_path: str, head_text: str = "") -> LanguageSpec | None:
    """Resolve a file path and optional file header directly to its LanguageSpec."""
    detected_language = detect_language(file_path, head_text)
    if detected_language is None:
        return None
    return LANGUAGE_SPECS.get(detected_language)


__all__ = [
    "ALL_LANGUAGE_SPECS",
    "COMPOUND_EXTENSION_TO_LANGUAGE",
    "EXTENSION_TO_LANGUAGE",
    "FILENAME_TO_LANGUAGE",
    "LANGUAGE_SPECS",
    "SHEBANG_TO_LANGUAGE",
    "GrammarProfile",
    "LanguageSpec",
    "detect_language",
    "detect_language_spec",
    "get_language_spec",
    "supported_languages",
]
