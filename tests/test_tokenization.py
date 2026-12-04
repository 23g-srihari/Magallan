"""Exhaustive edge-case and regression tests for code tokenization and line-shift hashing."""

import time

import pytest

from codepack.domain.tokenization import (
    compute_file_hash,
    compute_symbol_hash,
    normalize_code_block,
    split_identifier,
    tokenize_code_text,
)


@pytest.mark.parametrize(
    ("identifier", "expected_tokens"),
    [
        ("", ()),
        ("   ", ()),
        ("___", ()),
        ("::..->", ()),
        ("!@#$%^&*()", ()),
        ("x", ("x",)),
        ("ID", ("id",)),
        ("a1", ("a1",)),
        ("fn2", ("fn2",)),
        ("snake_case_name", ("snake", "case", "name")),
        ("SCREAMING_SNAKE_CASE", ("screaming", "snake", "case")),
        ("kebab-case-name", ("kebab", "case", "name")),
        ("camelCaseName", ("camel", "case", "name")),
        ("PascalCaseName", ("pascal", "case", "name")),
        ("__init__", ("init",)),
        ("__aenter__", ("aenter",)),
        ("HTTPException", ("http", "exception")),
        ("parseJSONResponse", ("parse", "json", "response")),
        ("URLParser", ("url", "parser")),
        ("oauth2Client", ("oauth2", "client")),
        ("sha256Hex", ("sha256", "hex")),
        ("HTTP2Server", ("http2", "server")),
        ("v1_api", ("v1", "api")),
        ("2fa_code", ("2fa", "code")),
        ("do_stuff_v3_FINAL", ("do", "stuff", "v3", "final")),
        ("tmp99Obj", ("tmp99", "obj")),
    ],
)
def test_split_identifier_handles_conventions_acronyms_digits_and_noise(
    identifier: str,
    expected_tokens: tuple[str, ...],
) -> None:
    """Split one identifier across naming styles and noise -> expect exact lowercased tuple."""
    assert split_identifier(identifier) == expected_tokens


@pytest.mark.parametrize(
    ("raw_text", "expected_tokens"),
    [
        ("", ()),
        ("   \t\n  ", ()),
        ("___", ()),
        ("getUser", ("getuser", "get", "user")),
        ("user user USER", ("user",)),
        ("SET_NX", ("set_nx", "set", "nx")),
        ("HTTPException", ("httpexception", "http", "exception")),
        ("auth.verify_jwt", ("auth", "verify_jwt", "verify", "jwt")),
        ("std::unordered_map", ("std", "unordered_map", "unordered", "map")),
        ("src/store/sqlite_vec.py", ("src", "store", "sqlite_vec", "sqlite", "vec", "py")),
        ("client->sendRequest()", ("client", "sendrequest", "send", "request")),
    ],
)
def test_tokenize_code_text_splits_chains_without_duplicate_inflation(
    raw_text: str,
    expected_tokens: tuple[str, ...],
) -> None:
    """Tokenize chains and mixed-case names -> expect unique ordered tokens without duplicates."""
    tokens = tokenize_code_text(raw_text)
    assert tokens == expected_tokens
    assert len(tokens) == len(set(tokens))


def test_tokenize_code_text_eliminates_uppercase_fts5_reserved_operators() -> None:
    """Pass FTS5 operator words NOT_FOUND/AND_GATE/OR_ELSE/NEAR_MATCH -> expect lowercase only."""
    tokens = tokenize_code_text("NOT_FOUND AND_GATE OR_ELSE NEAR_MATCH AND OR NOT NEAR")
    assert tokens == (
        "not_found",
        "not",
        "found",
        "and_gate",
        "and",
        "gate",
        "or_else",
        "or",
        "else",
        "near_match",
        "near",
        "match",
    )
    assert all(token == token.lower() for token in tokens)


def test_tokenize_code_text_handles_messy_poorly_named_and_dense_code() -> None:
    """Tokenize dense one-liners, SQL strings, TODO comments, and unicode -> expect key terms."""
    messy_snippet = (
        "def fn1(x, a1):  # TODO: fix httpsTimeout retry\n"
        "    tmp99 = db.exec('SELECT user_id FROM orders WHERE status=\"RETRY_NEEDED\"');\n"
        "    a=b.c(d);e->f(g);h=i??j;  # café_manager überValue 🚀\n"
    )
    tokens = tokenize_code_text(messy_snippet)
    for expected_term in (
        "fn1",
        "httpstimeout",
        "https",
        "timeout",
        "tmp99",
        "user_id",
        "retry_needed",
        "café_manager",
        "übervalue",
        "über",
        "value",
    ):
        assert expected_term in tokens


@pytest.mark.parametrize(
    ("stress_input", "expected_tokens"),
    [
        ("a" * 5000, ("a" * 5000,)),
        ("A" * 5000, ("a" * 5000,)),
        ("a_" * 2500, ("a_" * 2499 + "a", "a")),
        ("aB" * 2500, ("ab" * 2500, "a", "ba", "b")),
    ],
)
def test_tokenize_code_text_runs_linear_time_without_redos_hangs(
    stress_input: str,
    expected_tokens: tuple[str, ...],
) -> None:
    """Run 5000-char ReDoS stress strings -> expect <50ms linear run and exact output."""
    started_at = time.perf_counter()
    tokens = tokenize_code_text(stress_input)
    elapsed_ms = (time.perf_counter() - started_at) * 1000.0
    assert elapsed_ms < 50.0
    assert tokens == expected_tokens


def test_tokenize_code_text_extracts_tail_signals_in_12k_token_function() -> None:
    """Tokenize a ~12,000-token giant function -> expect tail signal in last 1/4th and <100ms."""
    filler_lines = [f"    var_{idx} = compute_step_{idx}(arg_{idx})" for idx in range(900)]
    tail_lines = [
        "    if fallback_mode:",
        "        raise GatewayTimeoutError('SET_NX lock expired during httpsRetry')",
    ]
    giant_body = "\n".join([*filler_lines, *tail_lines])
    started_at = time.perf_counter()
    tokens = tokenize_code_text(giant_body)
    elapsed_ms = (time.perf_counter() - started_at) * 1000.0
    assert elapsed_ms < 100.0
    for tail_term in ("gatewaytimeouterror", "gateway", "timeout", "set_nx", "https", "retry"):
        assert tail_term in tokens


def test_normalize_code_block_unifies_newlines_trims_outer_blanks_keeps_indent() -> None:
    """Normalize CRLF/CR/LF and trailing spaces -> expect clean LF output with leading indent."""
    windows_code = "\r\n\r\n  def run(x):   \r\n    return x + 1\t\r\n\r\n"
    old_mac_code = "\r  def run(x):\r    return x + 1\r"
    expected_normalized = "  def run(x):\n    return x + 1"
    assert normalize_code_block(windows_code) == expected_normalized
    assert normalize_code_block(old_mac_code) == expected_normalized


def test_compute_symbol_hash_is_immune_to_line_shifts_and_os_newlines() -> None:
    """Hash identical function across CRLF vs LF and blank padding -> expect exact same SHA-256."""
    lf_body = "def login(user):\n    return check_pw(user)"
    crlf_padded_body = "\r\n\r\ndef login(user):   \r\n    return check_pw(user)\r\n\r\n"
    hash_one = compute_symbol_hash("Auth.login", "def login(user):", lf_body)
    hash_two = compute_symbol_hash("Auth.login", "def login(user):  \r\n", crlf_padded_body)
    assert len(hash_one) == 64
    assert hash_one == hash_two


def test_compute_symbol_hash_detects_indentation_and_signature_changes() -> None:
    """Change leading indent (2 vs 4 spaces, tab vs space) or name -> expect distinct hashes."""
    base_hash = compute_symbol_hash("Auth.login", "def login(user):", "    return True")
    two_space_hash = compute_symbol_hash("Auth.login", "def login(user):", "  return True")
    tab_indent_hash = compute_symbol_hash("Auth.login", "def login(user):", "\treturn True")
    renamed_hash = compute_symbol_hash("Auth.logout", "def login(user):", "    return True")
    assert len({base_hash, two_space_hash, tab_indent_hash, renamed_hash}) == 4


def test_compute_symbol_hash_detects_single_char_edit_in_last_quarter_of_giant_function() -> None:
    """Edit 1 character in the final lines of a 12,000-token function -> expect different hash."""
    prefix_lines = [f"    step_{idx} = idx_val_{idx} + {idx}" for idx in range(900)]
    original_body = "\n".join([*prefix_lines, "    timeout_seconds = 30"])
    edited_body = "\n".join([*prefix_lines, "    timeout_seconds = 60"])
    original_hash = compute_symbol_hash("Worker.run", "def run(self):", original_body)
    edited_hash = compute_symbol_hash("Worker.run", "def run(self):", edited_body)
    assert original_hash != edited_hash


def test_compute_symbol_hash_resists_length_boundary_collisions() -> None:
    """Move characters across qualified_name/signature/body boundaries -> expect distinct hashes."""
    hash_left = compute_symbol_hash("ab", "c", "d")
    hash_right = compute_symbol_hash("a", "bc", "d")
    hash_body = compute_symbol_hash("a", "b", "cd")
    assert len({hash_left, hash_right, hash_body}) == 3


def test_compute_file_hash_handles_empty_and_binary_bytes() -> None:
    """Hash empty bytes and NUL-containing binary payload -> expect valid distinct 64-char hex."""
    empty_hash = compute_file_hash(b"")
    binary_hash = compute_file_hash(b"\x00\xff\xfe\x01")
    assert empty_hash == "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
    assert len(binary_hash) == 64
    assert empty_hash != binary_hash
