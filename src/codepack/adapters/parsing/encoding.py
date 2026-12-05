"""BOM-aware encoding detection, binary payload guards, and lossless-diagnostic decoding."""

import codecs
from dataclasses import dataclass

from codepack.config import EncodingError, UnsupportedLanguageError

ZIP_LOCAL_HEADER_MAGIC = b"PK\x03\x04"


@dataclass(frozen=True, slots=True)
class DecodedPayload:
    """UTF-8 normalized source bytes with explicit encoding and fallback telemetry."""

    utf8_bytes: bytes
    encoding_used: str
    encoding_fallback: bool
    line_count: int


def _decode_with_bom(source_bytes: bytes, file_path: str) -> tuple[str, str] | None:
    bom_table = (
        (codecs.BOM_UTF32_LE, "utf-32-le"),
        (codecs.BOM_UTF32_BE, "utf-32-be"),
        (codecs.BOM_UTF16_LE, "utf-16-le"),
        (codecs.BOM_UTF16_BE, "utf-16-be"),
    )
    for bom_bytes, encoding_name in bom_table:
        if source_bytes.startswith(bom_bytes):
            payload = source_bytes[len(bom_bytes) :]
            try:
                decoded = payload.decode(encoding_name, errors="strict")
            except UnicodeDecodeError as exc:
                raise EncodingError(
                    f"Malformed {encoding_name} sequence in {file_path!r}: {exc}",
                    context={"file_path": file_path, "encoding": encoding_name},
                ) from exc
            if "\x00" in decoded:
                raise EncodingError(
                    f"Embedded NUL byte detected after decoding {file_path!r}.",
                    context={"file_path": file_path, "encoding": encoding_name},
                )
            return decoded, encoding_name
    return None


def decode_source_payload(source_bytes: bytes, file_path: str) -> DecodedPayload:
    """Validate binary safety and transcode BOM-prefixed payloads into UTF-8 bytes."""
    if source_bytes.startswith(ZIP_LOCAL_HEADER_MAGIC) and file_path.casefold().endswith(".mlx"):
        raise UnsupportedLanguageError(
            f"Unsupported binary MATLAB Live Script archive {file_path!r}.",
            context={"file_path": file_path},
        )
    bom_result = _decode_with_bom(source_bytes, file_path)
    if bom_result is not None:
        decoded_text, encoding_name = bom_result
        return DecodedPayload(
            utf8_bytes=decoded_text.encode("utf-8"),
            encoding_used=encoding_name,
            encoding_fallback=False,
            line_count=len(decoded_text.splitlines()),
        )
    if b"\x00" in source_bytes:
        raise EncodingError(
            f"Binary NUL byte detected in source file {file_path!r}.",
            context={"file_path": file_path},
        )
    encoding_used = "utf-8-sig" if source_bytes.startswith(codecs.BOM_UTF8) else "utf-8"
    payload = source_bytes[len(codecs.BOM_UTF8) :] if encoding_used == "utf-8-sig" else source_bytes
    try:
        payload.decode("utf-8", errors="strict")
        utf8_bytes = source_bytes if encoding_used == "utf-8" else payload
        return DecodedPayload(
            utf8_bytes=utf8_bytes,
            encoding_used=encoding_used,
            encoding_fallback=False,
            line_count=len(source_bytes.splitlines()),
        )
    except UnicodeDecodeError:
        replaced_text = payload.decode("utf-8", errors="replace")
        return DecodedPayload(
            utf8_bytes=replaced_text.encode("utf-8"),
            encoding_used=encoding_used,
            encoding_fallback=True,
            line_count=len(source_bytes.splitlines()),
        )
