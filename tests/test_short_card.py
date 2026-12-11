"""Exhaustive edge-case tests for Step 5.1 Smart Short-Card formatting and extraction."""

from hashlib import sha256

import pytest

from magallan.domain.contracts import SymbolChunk, SymbolKind
from magallan.domain.retrieval import format_query_embedding_text, format_symbol_embedding_text
from magallan.domain.retrieval.short_card_hints import compact_path_for_card

DIGEST_A = sha256(b"short-card-sample").hexdigest()


def _card_symbol(
    name: str = "verify_access_token",
    *,
    file_path: str = "src/magallan/adapters/auth/jwt_guard.py",
    language: str = "python",
    kind: SymbolKind = SymbolKind.METHOD,
    qname: str | None = None,
    signature: str = "def verify_access_token(self, raw_token: str) -> Claims",
    docstring: str = "",
    body: str = "def verify_access_token(self, raw_token: str) -> Claims:\n    return Claims()",
) -> SymbolChunk:
    return SymbolChunk(
        symbol_id=f"{file_path}::{qname or name}",
        file_path=file_path,
        language=language,
        kind=kind,
        name=name,
        qualified_name=qname or name,
        signature=signature,
        docstring=docstring,
        body=body,
        start_line=1,
        end_line=20,
        content_hash=DIGEST_A,
        token_count=45,
    )


def test_huge_docstring_args_wall_summarizes_preserving_calls_errors_and_code() -> None:
    """Cap multi-paragraph Args docstrings to 1st sentence so Calls, Errors, Code stay intact."""
    huge_doc = (
        "Charge saved card idempotently using v1.5 API.\n\n"
        "Args:\n"
        "    customer_id: Internal customer UUID across shards.\n"
        "    amount_cents: Positive integer cents.\n"
        ":param currency: ISO-417.\n"
        "@throws PaymentDeclinedError when issuer declines.\n"
        "Additional second sentence that should not leak when short."
    )
    body = (
        "def charge_card(customer_id: str, amount_cents: int) -> Receipt:\n"
        '    """Charge saved card idempotently."""\n'
        "    logger.debug('charging card')\n"
        "    card = fetch_saved_card(customer_id)\n"
        "    if amount_cents <= 0:\n"
        "        raise ValueError('bad amount')\n"
        "    return execute_stripe_charge(card, amount_cents)\n"
    )
    symbol = _card_symbol(
        "charge_card",
        signature="def charge_card(customer_id: str, amount_cents: int) -> Receipt",
        docstring=huge_doc,
        body=body,
    )
    card = format_symbol_embedding_text(symbol, max_chars=400)
    assert len(card) <= 400
    assert "Docstring: Charge saved card idempotently using v1.5 API." in card
    assert "Args:" not in card
    assert ":param" not in card
    assert "Calls: fetch_saved_card, execute_stripe_charge" in card
    assert "Errors: ValueError" in card
    assert "Code:\n" in card
    assert "logger.debug" not in card


def test_abbreviations_and_multiline_signatures_normalize_cleanly() -> None:
    """Keep abbreviations intact while collapsing multiline signature whitespace."""
    symbol = _card_symbol(
        signature="def verify(\n    self,\n    raw_token: str,\n) -> Claims:",
        docstring=(
            "Parse headers, e.g. Authorization bearer tokens, cleanly. Ignore trailing notes."
        ),
    )
    card = format_symbol_embedding_text(symbol, max_chars=400)
    assert "Signature: def verify( self, raw_token: str, ) -> Claims:" in card
    assert "Docstring: Parse headers, e.g. Authorization bearer tokens, cleanly." in card
    assert "Ignore trailing notes." not in card


def test_deep_calls_and_errors_pulled_up_and_explicit_calls_hint_prioritized() -> None:
    """Extract bottom-of-function calls and exceptions, honoring explicit dependency edges."""
    long_boilerplate = "\n".join(f"    value_{idx} = step_{idx}()" for idx in range(1, 20))
    body = (
        "def process_batch(batch_items):\n"
        f"{long_boilerplate}\n"
        "    try:\n"
        "        return build_ranked_results(batch_items)\n"
        "    except sqlite3.Error as exc:\n"
        "        raise StorageError('failed') from exc\n"
    )
    symbol = _card_symbol("process_batch", body=body)
    inferred_card = format_symbol_embedding_text(symbol, max_chars=400)
    assert len(inferred_card) <= 400
    assert "Errors: Error, StorageError" in inferred_card

    edge_card = format_symbol_embedding_text(
        symbol,
        max_chars=400,
        calls_hint=("upsert_parsed_file_tx", "build_ranked_results", "process_batch"),
    )
    assert "Calls: upsert_parsed_file_tx, build_ranked_results" in edge_card
    assert "Calls: process_batch" not in edge_card


def test_oversized_path_and_signature_stay_bounded_and_keep_language_tag() -> None:
    """Compact oversized deep paths and signatures cleanly without blowing max_chars."""
    long_path = "services/billing/europe/west/adapters/payment_gateways/stripe/v3/retry_handler.py"
    long_sig = (
        "def execute_retryable_payment_transaction("
        + ", ".join(f"arg_{i}: CustomLongTypeName" for i in range(8))
        + ") -> PaymentTransactionSettlementResult"
    )
    symbol = _card_symbol(
        "execute_retryable_payment_transaction",
        file_path=long_path,
        signature=long_sig,
        docstring="Retry failed payment calls.",
    )
    card = format_symbol_embedding_text(
        symbol,
        max_chars=400,
        calls_hint=("dispatch_webhook", "persist_receipt"),
    )
    assert len(card) <= 400
    assert "File: .../" in card
    assert "retry_handler.py" in card
    assert "Docstring: Retry failed payment calls." in card

    micro_card = format_symbol_embedding_text(symbol, max_chars=64)
    assert len(micro_card) <= 64
    assert micro_card.startswith("Language: python")


def test_boilerplate_comment_log_and_declaration_stripping_with_fallback() -> None:
    """Strip comments and repeated defs while falling back cleanly when body is log-only."""
    body = (
        "@classmethod\n"
        "def sync_now(cls, repo_id: str) -> None:\n"
        "    # leading comment\n"
        "    logger.info('sync started')\n"
        "    write_wal_checkpoint(repo_id)\n"
    )
    symbol = _card_symbol(
        "sync_now",
        signature="def sync_now(cls, repo_id: str) -> None",
        body=body,
    )
    card = format_symbol_embedding_text(symbol, max_chars=400)
    assert "# leading comment" not in card
    assert "@classmethod" not in card
    assert "write_wal_checkpoint(repo_id)" in card

    log_only = _card_symbol(
        "emit_heartbeat",
        signature="def emit_heartbeat() -> None",
        body="def emit_heartbeat() -> None:\n    logger.info('alive')\n",
    )
    fallback_card = format_symbol_embedding_text(log_only, max_chars=400)
    assert "logger.info('alive')" in fallback_card


def test_multiline_signature_and_multiline_docstring_skipped_in_code() -> None:
    """Skip wrapped parameter lines and multi-line triple-quoted docstrings in Code:."""
    sig = (
        "def normalize_vector(\n"
        "    raw_vector: list[float],\n"
        "    expected_dim: int,\n"
        ") -> tuple[float, ...]:"
    )
    doc = "Normalize numeric floats.\n\nArgs:\n    raw_vector: Unscaled floats."
    body = (
        "def normalize_vector(\n"
        "    raw_vector: list[float],\n"
        "    expected_dim: int,\n"
        ") -> tuple[float, ...]:\n"
        '    """Normalize numeric floats.\n\n'
        "    Args:\n"
        "        raw_vector: Unscaled floats.\n"
        '    """\n'
        "    return scale_unit_vector(raw_vector, expected_dim)\n"
    )
    card = format_symbol_embedding_text(
        _card_symbol("normalize_vector", signature=sig, docstring=doc, body=body),
        max_chars=400,
    )
    assert "Docstring: Normalize numeric floats." in card
    code_section = card.split("Code:\n", maxsplit=1)[1]
    assert "raw_vector: list[float]" not in code_section
    assert "Args:" not in code_section
    assert "scale_unit_vector" in code_section


def test_inline_docstring_trailing_comment_and_raw_prefix_keep_body_code() -> None:
    """Ensure trailing comments on inline docstrings and raw r\"\"\" prefixes keep body lines."""
    body_trailing_comment = (
        "def parse_regex(pattern: str) -> str:\n"
        '    """Compile strict regex."""  # inline note\n'
        "    compiled = build_matcher(pattern)\n"
        "    return compiled.pattern\n"
    )
    card_a = format_symbol_embedding_text(
        _card_symbol(
            "parse_regex",
            signature="def parse_regex(pattern: str) -> str",
            docstring="Compile strict regex.",
            body=body_trailing_comment,
        ),
        max_chars=400,
    )
    code_a = card_a.split("Code:\n", maxsplit=1)[1]
    assert "build_matcher(pattern)" in code_a
    assert "inline note" not in code_a

    body_raw = (
        "def escape_glob(glob_text: str) -> str:\n"
        '    r"""Keep backslashes literal."""\n'
        "    return sanitize_glob_tokens(glob_text)\n"
    )
    card_b = format_symbol_embedding_text(
        _card_symbol(
            "escape_glob",
            signature="def escape_glob(glob_text: str) -> str",
            docstring="Keep backslashes literal.",
            body=body_raw,
        ),
        max_chars=400,
    )
    code_b = card_b.split("Code:\n", maxsplit=1)[1]
    assert "Keep backslashes literal" not in code_b
    assert "sanitize_glob_tokens(glob_text)" in code_b


def test_noise_only_docstring_and_comment_only_body_behave_cleanly() -> None:
    """Omit blank Docstring: on tag-only docs and handle whitespace or comment-only bodies."""
    for noisy_doc in ("/// <summary></summary>", "/** @param id user identifier */", "   \n  "):
        symbol = _card_symbol(
            "empty_shell",
            language="csharp",
            signature="public void EmptyShell()",
            docstring=noisy_doc,
            body="public void EmptyShell() {\n    // TODO implement\n}",
        )
        card = format_symbol_embedding_text(symbol, max_chars=400)
        assert len(card) <= 400
        assert "Docstring:" not in card


def test_tight_budget_word_safe_hints_and_unc_or_giant_paths() -> None:
    """Drop partial Calls items cleanly under tight limits and normalize UNC/giant filenames."""
    unc_compact = compact_path_for_card("\\\\fileserver\\monorepo\\team\\services\\auth.py", 28)
    assert "\\" not in unc_compact
    assert unc_compact == ".../team/services/auth.py"

    symbol = _card_symbol(
        "dispatch_event",
        file_path="services/team/events/dispatcher.py",
        signature="def dispatch_event(event_id: str) -> bool",
        docstring="Dispatch webhook payload for tenant_日本語.",
        body="def dispatch_event(event_id: str) -> bool:\n    return send_payload(event_id)\n",
    )
    compact = format_symbol_embedding_text(
        symbol,
        max_chars=230,
        calls_hint=("alpha_handler_long", "beta_handler_extremely_long_name", "gamma_step"),
    )
    assert len(compact) <= 230
    assert "Calls: alpha_handler_long\n" in (compact + "\n")
    assert "beta_handler_extremely_long_name" not in compact

    giant_single_file = ("very_long_single_filename_" * 5) + ".py"
    giant_card = format_symbol_embedding_text(
        _card_symbol("run_ok", file_path=giant_single_file),
        max_chars=400,
    )
    assert len(giant_card) <= 400
    assert ".py" in giant_card


def test_noisy_calls_hint_dedupes_filters_self_and_caps_at_five() -> None:
    """Strip empty, null-byte, self-qualified, and builtin hints while capping at 5."""
    noisy_hints = (
        "",
        "   \x00  ",
        "mod.TokenGuard.verify_access_token",
        "self",
        "len",
        "print",
        "fetch_claims",
        "fetch_claims",
        "validate_signature",
        "audit_log",
        "load_signing_key",
        "check_revocation",
        "sixth_extra_call",
        "seventh_extra_call",
    )
    card = format_symbol_embedding_text(
        _card_symbol("verify_access_token", qname="TokenGuard.verify_access_token"),
        max_chars=400,
        calls_hint=noisy_hints,
    )
    assert (
        "Calls: fetch_claims, validate_signature, audit_log, load_signing_key, check_revocation"
        in card
    )
    assert "sixth_extra_call" not in card


@pytest.mark.parametrize("bad_limit", [0, -1, 63, True, False, "400"])
def test_short_card_and_query_reject_invalid_max_chars_and_non_str(bad_limit: object) -> None:
    """Reject non-int, bool, or under-minimum max_chars plus non-str inputs."""
    symbol = _card_symbol()
    with pytest.raises(ValueError, match="max_chars"):
        format_symbol_embedding_text(symbol, max_chars=bad_limit)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="max_chars"):
        format_query_embedding_text("valid query", max_chars=bad_limit)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        format_query_embedding_text(123)  # type: ignore[arg-type]
