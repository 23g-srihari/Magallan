"""Pure bit and row-wise max-abs int8 quantization for two-pass semantic vector search."""

import math
import struct
from collections.abc import Sequence

from magallan.domain.contracts import QuantizedVectorPair

BITS_PER_BYTE = 8
INT8_QUANT_SCALE = 127
ZERO_NORM_EPSILON = 1e-12


def validate_and_normalize_vector(values: Sequence[float], expected_dim: int) -> tuple[float, ...]:
    """Validate vector dimension, finite components, and non-zero norm, returning L2 unit tuple."""
    if isinstance(expected_dim, bool) or expected_dim < BITS_PER_BYTE:
        raise ValueError("expected_dim must be an integer >= 8.")
    if expected_dim % BITS_PER_BYTE != 0:
        raise ValueError("expected_dim must be divisible by 8.")
    if len(values) != expected_dim:
        raise ValueError(f"Expected vector dimension {expected_dim}, got {len(values)}.")
    cleaned: list[float] = []
    norm_sq = 0.0
    for component in values:
        if isinstance(component, bool) or not isinstance(component, (int, float)):
            raise ValueError("Vector components must be int or float, never bool.")
        numeric = float(component)
        if not math.isfinite(numeric):
            raise ValueError("Vector components must be finite numbers.")
        cleaned.append(numeric)
        norm_sq += numeric * numeric
    norm = math.sqrt(norm_sq)
    if norm <= ZERO_NORM_EPSILON or not math.isfinite(norm):
        raise ValueError("Zero-norm vectors cannot be indexed or queried.")
    return tuple(numeric / norm for numeric in cleaned)


def pack_bit_vector(unit_values: Sequence[float]) -> bytes:
    """Pack >0 signs LSB-first into bytes matching sqlite-vec vec_quantize_binary layout."""
    packed = bytearray(len(unit_values) // BITS_PER_BYTE)
    for index, component in enumerate(unit_values):
        if component > 0.0:
            packed[index // BITS_PER_BYTE] |= 1 << (index % BITS_PER_BYTE)
    return bytes(packed)


def pack_int8_vector(unit_values: Sequence[float]) -> bytes:
    """Quantize a non-zero unit vector using row-wise max-abs scaling into [-127, 127]."""
    max_abs = max(abs(component) for component in unit_values)
    scale = INT8_QUANT_SCALE / max_abs
    scaled = [
        max(-INT8_QUANT_SCALE, min(INT8_QUANT_SCALE, round(component * scale)))
        for component in unit_values
    ]
    return struct.pack(f"<{len(scaled)}b", *scaled)


def quantize_float_vector(values: Sequence[float], expected_dim: int) -> QuantizedVectorPair:
    """Normalize and quantize one floating-point vector into packed bit and int8 payloads."""
    unit_values = validate_and_normalize_vector(values, expected_dim)
    return QuantizedVectorPair(
        bit_vector=pack_bit_vector(unit_values),
        int8_vector=pack_int8_vector(unit_values),
        dimension=expected_dim,
    )


def clamp_cosine_similarity(cosine_distance: float) -> float:
    """Convert sqlite-vec cosine distance in [0, 2] to clamped similarity in [-1.0, 1.0]."""
    if not math.isfinite(cosine_distance):
        raise ValueError("cosine_distance must be finite.")
    raw_similarity = 1.0 - cosine_distance
    return max(-1.0, min(1.0, raw_similarity))
