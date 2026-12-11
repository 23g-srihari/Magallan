"""Unit tests for Step 4.4 bit + int8 quantization math, contracts, and settings."""

import json
import math
import sqlite3
import struct
from pathlib import Path

import pytest
import sqlite_vec

from magallan.adapters.storage import SqliteVectorIndex
from magallan.config import ConfigurationError, load_settings
from magallan.domain.contracts import QuantizedVectorPair, SymbolVectorInput, VectorSearchHit
from magallan.domain.retrieval import (
    clamp_cosine_similarity,
    quantize_float_vector,
    validate_and_normalize_vector,
)
from magallan.ports import VectorIndex


def _dot_cosine(vec_a: tuple[float, ...], vec_b: tuple[float, ...]) -> float:
    dot_ab = sum(left * right for left, right in zip(vec_a, vec_b, strict=True))
    norm_a = math.sqrt(sum(val_a * val_a for val_a in vec_a))
    norm_b = math.sqrt(sum(val_b * val_b for val_b in vec_b))
    return dot_ab / (norm_a * norm_b)


def test_quantize_bit_vector_matches_sqlite_vec_binary_layout() -> None:
    """Compare pack_bit_vector against sqlite-vec vec_quantize_binary -> byte-for-byte identical."""
    sample = [0.0, -0.0, 1e-9, -1e-9, 0.75, -0.25, 0.5, 1.25] * 2
    pair = quantize_float_vector(sample, expected_dim=16)

    conn = sqlite3.connect(":memory:")
    conn.enable_load_extension(True)
    sqlite_vec.load(conn)
    conn.enable_load_extension(False)
    try:
        sqlite_bit = conn.execute(
            "SELECT vec_quantize_binary(?)", (json.dumps(sample),)
        ).fetchone()[0]
    finally:
        conn.close()

    assert pair.bit_vector == sqlite_bit
    assert len(pair.bit_vector) == 2
    assert len(pair.int8_vector) == 16


def test_quantize_int8_preserves_384_dim_unit_precision() -> None:
    """Scale 384-dim unit vectors by max-abs -> peak uses 127 and cosine stays within 0.005."""
    raw_a = tuple(math.sin((idx + 1) * 0.13) for idx in range(384))
    raw_b = tuple(math.sin((idx + 1) * 0.13) + 0.12 * math.cos(idx * 0.37) for idx in range(384))
    unit_a = validate_and_normalize_vector(raw_a, expected_dim=384)
    unit_b = validate_and_normalize_vector(raw_b, expected_dim=384)
    pair_a = quantize_float_vector(unit_a, expected_dim=384)
    pair_b = quantize_float_vector(unit_b, expected_dim=384)

    unpacked_a = struct.unpack("<384b", pair_a.int8_vector)
    unpacked_b = struct.unpack("<384b", pair_b.int8_vector)
    assert max(abs(element) for element in unpacked_a) == 127

    exact_cos = _dot_cosine(unit_a, unit_b)
    int8_cos = _dot_cosine(tuple(float(x) for x in unpacked_a), tuple(float(x) for x in unpacked_b))
    assert abs(exact_cos - int8_cos) < 0.005


def test_quantize_rejects_zero_norm_bad_dim_nan_inf_and_booleans() -> None:
    """Reject zero-norm, wrong dimension, NaN/Inf, and bool elements -> raises ValueError."""
    with pytest.raises(ValueError, match="Zero-norm"):
        quantize_float_vector([0.0] * 16, expected_dim=16)
    with pytest.raises(ValueError, match="Zero-norm"):
        quantize_float_vector([1e-15] * 16, expected_dim=16)
    with pytest.raises(ValueError, match="dimension"):
        quantize_float_vector([1.0] * 15, expected_dim=16)
    with pytest.raises(ValueError, match="divisible by 8"):
        quantize_float_vector([1.0] * 12, expected_dim=12)
    for bad_value in (float("nan"), float("inf"), float("-inf")):
        with pytest.raises(ValueError, match="finite"):
            quantize_float_vector([bad_value] + [0.1] * 7, expected_dim=8)
    with pytest.raises(ValueError, match="bool"):
        quantize_float_vector([True] + [0.1] * 7, expected_dim=8)
    assert clamp_cosine_similarity(-1e-9) == 1.0
    assert clamp_cosine_similarity(2.0000001) == -1.0


def test_quantized_contracts_protocol_and_settings_validation(tmp_path: Path) -> None:
    """Verify VectorIndex protocol, vector contracts, and Step 4.4 settings bounds -> pass."""
    with SqliteVectorIndex(tmp_path) as vec_index:
        assert isinstance(vec_index, VectorIndex)
    with pytest.raises(ConfigurationError, match="multiple of 8"):
        load_settings({"embedding_dim": 12})
    with pytest.raises(ConfigurationError):
        load_settings({"vector_oversample_factor": 0})
    with pytest.raises(ValueError, match="bit_vector"):
        QuantizedVectorPair(bit_vector=b"\x00", int8_vector=b"\x01" * 16, dimension=16)
    with pytest.raises(ValueError, match="bool"):
        SymbolVectorInput(symbol_id="a.py::fn", values=(True, 1.0))
    with pytest.raises(ValueError, match="cosine_similarity"):
        VectorSearchHit(symbol_id="a.py::fn", cosine_similarity=1.2, hamming_distance=0)
