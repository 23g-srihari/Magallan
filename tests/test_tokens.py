"""Exhaustive edge-case tests for TokenCounter, FastTokenEstimator, and TiktokenCounter."""

import time

import pytest
import tiktoken

from codepack import CodePackError, ConfigurationError, TokenizationError, load_settings
from codepack.adapters.tokens import TiktokenCounter
from codepack.adapters.tokens.tiktoken_counter import _load_cached_encoding
from codepack.domain.tokenization import FastTokenEstimator, estimate_tokens_fast
from codepack.ports import TokenCounter


def test_counters_implement_token_counter_protocol() -> None:
    """Verify TiktokenCounter and FastTokenEstimator match TokenCounter -> expect True for both."""
    tiktoken_counter = TiktokenCounter()
    fast_estimator = FastTokenEstimator()
    assert isinstance(tiktoken_counter, TokenCounter)
    assert isinstance(fast_estimator, TokenCounter)


def test_settings_token_encoding_defaults_strips_and_rejects_blank() -> None:
    """Validate token_encoding setting -> expect cl100k_base default, trimmed text, blank error."""
    default_settings = load_settings()
    trimmed_settings = load_settings({"token_encoding": "  cl100k_base  "})
    assert default_settings.token_encoding == "cl100k_base"
    assert trimmed_settings.token_encoding == "cl100k_base"
    with pytest.raises(ConfigurationError):
        load_settings({"token_encoding": "   "})


def test_empty_string_returns_exact_zero_tokens() -> None:
    """Count tokens on empty string '' -> expect exact 0 (never 1-2) on both counters."""
    tiktoken_counter = TiktokenCounter()
    fast_estimator = FastTokenEstimator()
    assert tiktoken_counter.count_tokens("") == 0
    assert fast_estimator.count_tokens("") == 0
    assert estimate_tokens_fast("") == 0


@pytest.mark.parametrize("whitespace_text", [" ", "\n", "\t", "    " * 10])
def test_whitespace_only_strings_count_positively_without_errors(whitespace_text: str) -> None:
    """Count tokens on whitespace-only text -> expect positive int >= 1 on both counters."""
    tiktoken_counter = TiktokenCounter()
    fast_estimator = FastTokenEstimator()
    assert tiktoken_counter.count_tokens(whitespace_text) >= 1
    assert fast_estimator.count_tokens(whitespace_text) >= 1


def test_truncate_zero_budget_returns_empty_string() -> None:
    """Truncate non-empty code with max_tokens=0 -> expect '' on both counters."""
    sample_code = "def authenticate(user_id: int) -> bool:\n    return user_id > 0"
    assert TiktokenCounter().truncate_to_tokens(sample_code, 0) == ""
    assert FastTokenEstimator().truncate_to_tokens(sample_code, 0) == ""


@pytest.mark.parametrize("invalid_budget", [-1, -100, True, False])
def test_truncate_rejects_negative_or_boolean_budget(invalid_budget: int) -> None:
    """Pass negative or boolean max_tokens -> expect ValueError on both counters."""
    with pytest.raises(ValueError, match="max_tokens"):
        TiktokenCounter().truncate_to_tokens("def f(): pass", invalid_budget)
    with pytest.raises(ValueError, match="max_tokens"):
        FastTokenEstimator().truncate_to_tokens("def f(): pass", invalid_budget)


@pytest.mark.parametrize("invalid_ratio", [0, -3, True, False])
def test_fast_estimator_rejects_invalid_chars_per_token(invalid_ratio: int) -> None:
    """Pass <=0 or boolean chars_per_token -> expect ValueError immediately."""
    with pytest.raises(ValueError, match="chars_per_token"):
        estimate_tokens_fast("abc", chars_per_token=invalid_ratio)
    with pytest.raises(ValueError, match="chars_per_token"):
        FastTokenEstimator(chars_per_token=invalid_ratio)


@pytest.mark.parametrize("bad_encoding", ["", "   ", "nonexistent_bpe_encoding_xyz"])
def test_unknown_or_blank_encoding_raises_tokenization_error(bad_encoding: str) -> None:
    """Initialize TiktokenCounter with blank or unknown encoding -> expect TokenizationError."""
    with pytest.raises(TokenizationError) as exc_info:
        TiktokenCounter(bad_encoding)
    assert isinstance(exc_info.value, CodePackError)


def test_tiktoken_counter_handles_special_token_literals_safely() -> None:
    """Count and truncate <|endoftext|> and <|fim_prefix|> code literals -> expect no crash."""
    prompt_code = (
        'PROMPT = "<|endoftext|> <|fim_prefix|> def f(): pass <|fim_suffix|> <|im_start|>"'
    )
    counter = TiktokenCounter()
    token_count = counter.count_tokens(prompt_code)
    truncated = counter.truncate_to_tokens(prompt_code, 6)
    assert token_count > 6
    assert counter.count_tokens(truncated) <= 6


@pytest.mark.parametrize("budget", [1, 2, 3, 4, 5, 6])
def test_tiktoken_truncate_handles_multibyte_emoji_and_unicode_cleanly(budget: int) -> None:
    """Cut multi-byte emoji and UTF-8 text at tiny budgets -> expect valid UTF-8 and <= budget."""
    unicode_code = "hello 🚀🔥💻 café über 日本語 world"
    counter = TiktokenCounter()
    truncated = counter.truncate_to_tokens(unicode_code, budget)
    assert "\ufffd" not in truncated
    truncated.encode("utf-8")
    assert counter.count_tokens(truncated) <= budget


def test_truncate_preserves_exact_string_when_already_within_budget() -> None:
    """Truncate text containing literal \\ufffd that fits budget -> expect identical string."""
    original = "prefix \ufffd <|endoftext|> suffix"
    counter = TiktokenCounter()
    exact_tokens = counter.count_tokens(original)
    assert counter.truncate_to_tokens(original, exact_tokens) == original
    assert FastTokenEstimator().truncate_to_tokens(original, 100) == original


def test_tiktoken_exact_fit_and_minus_one_boundary() -> None:
    """Test N vs N-1 budget on code snippet -> expect full text at N and trimmed at N-1."""
    code_snippet = "def verify_jwt(token: str) -> dict[str, str]:\n    return {'sub': token}"
    counter = TiktokenCounter()
    exact_count = counter.count_tokens(code_snippet)
    assert counter.truncate_to_tokens(code_snippet, exact_count) == code_snippet
    trimmed = counter.truncate_to_tokens(code_snippet, exact_count - 1)
    assert counter.count_tokens(trimmed) <= exact_count - 1
    assert len(trimmed) < len(code_snippet)


@pytest.mark.parametrize(
    "dense_text",
    [
        "0123456789abcdef" * 15,
        "a=b.c(d);e->f(g);h=i??j;" * 15,
    ],
)
def test_tiktoken_bpe_boundary_reencoding_never_exceeds_budget(dense_text: str) -> None:
    """Truncate dense digits/punctuation across budgets 1..12 -> expect count <= budget always."""
    counter = TiktokenCounter()
    for budget in range(1, 13):
        truncated = counter.truncate_to_tokens(dense_text, budget)
        assert counter.count_tokens(truncated) <= budget


def test_tiktoken_truncates_12k_token_giant_function_to_3000_budget_quickly() -> None:
    """Truncate ~12,000-token giant function to 3,000 budget -> expect <=3000 tokens and <100ms."""
    lines = [f"    step_{idx} = compute_step(arg_{idx}, retry={idx})" for idx in range(950)]
    giant_function = "def run_giant_pipeline():\n" + "\n".join(lines)
    counter = TiktokenCounter()
    full_tokens = counter.count_tokens(giant_function)
    started_at = time.perf_counter()
    quarter_fit = counter.truncate_to_tokens(giant_function, 3000)
    elapsed_ms = (time.perf_counter() - started_at) * 1000.0
    kept_tokens = counter.count_tokens(quarter_fit)
    assert full_tokens > 10000
    assert elapsed_ms < 100.0
    assert 2900 <= kept_tokens <= 3000
    assert quarter_fit.startswith("def run_giant_pipeline():")


def test_tiktoken_counter_reuses_cached_encoding_instance() -> None:
    """Create two TiktokenCounter instances -> expect identical cached Rust Encoding object."""
    first_counter = TiktokenCounter("cl100k_base")
    second_counter = TiktokenCounter("cl100k_base")
    assert first_counter.encoding_name == "cl100k_base"
    assert _load_cached_encoding("cl100k_base") is _load_cached_encoding("cl100k_base")
    assert first_counter.count_tokens("hello") == second_counter.count_tokens("hello")


def test_fast_estimator_counts_and_truncates_12k_function_under_5ms() -> None:
    """Run FastTokenEstimator on ~12,000-token function -> expect <5ms and count <= 3000."""
    lines = [f"    step_{idx} = compute_step(arg_{idx}, retry={idx})" for idx in range(950)]
    giant_function = "def run_giant_pipeline():\n" + "\n".join(lines)
    estimator = FastTokenEstimator()
    started_at = time.perf_counter()
    trimmed = estimator.truncate_to_tokens(giant_function, 3000)
    elapsed_ms = (time.perf_counter() - started_at) * 1000.0
    assert elapsed_ms < 5.0
    assert estimator.count_tokens(trimmed) <= 3000


def test_tiktoken_offline_loader_failure_raises_tokenization_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Simulate offline OSError during encoding fetch -> expect TokenizationError."""
    _load_cached_encoding.cache_clear()

    def _raise_offline(encoding_name: str) -> tiktoken.Encoding:
        raise OSError(f"Offline cache miss for {encoding_name}")

    monkeypatch.setattr(tiktoken, "get_encoding", _raise_offline)
    try:
        with pytest.raises(TokenizationError, match="Unable to load tiktoken encoding"):
            TiktokenCounter("cl100k_base")
    finally:
        _load_cached_encoding.cache_clear()
