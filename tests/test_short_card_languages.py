"""Chaotic 118-language and multi-family edge-case tests for Smart Short Cards."""

from hashlib import sha256

import pytest

from magallan.domain.contracts import SymbolChunk, SymbolKind
from magallan.domain.parsing import ALL_LANGUAGE_SPECS, LanguageSpec
from magallan.domain.retrieval import format_symbol_embedding_text

CHAOS_DIGEST = sha256(b"short-card-chaos").hexdigest()


def _make_chaos_symbol(
    *,
    language: str,
    file_path: str,
    name: str,
    signature: str,
    docstring: str,
    body: str,
    kind: SymbolKind = SymbolKind.FUNCTION,
) -> SymbolChunk:
    normalized_path = file_path.replace("\\", "/")
    return SymbolChunk(
        symbol_id=f"{normalized_path}::{name}",
        file_path=file_path,
        language=language,
        kind=kind,
        name=name,
        qualified_name=name,
        signature=signature,
        docstring=docstring,
        body=body,
        start_line=1,
        end_line=25,
        content_hash=CHAOS_DIGEST,
        token_count=60,
    )


def test_registry_covers_all_118_languages() -> None:
    """Verify the language sweep tests the full 118-language registry -> zero gaps."""
    assert len(ALL_LANGUAGE_SPECS) == 118


@pytest.mark.parametrize("spec", ALL_LANGUAGE_SPECS, ids=lambda spec: spec.language)
def test_chaotic_short_card_across_all_118_languages(spec: LanguageSpec) -> None:
    """Stress all 118 languages with messy comments, control chars, deep paths, and tight caps."""
    marker = spec.profile.comment_prefixes[0]
    ext = spec.extensions[0] if spec.extensions else ".txt"
    deep_path = f"services\\core\\regional\\eu\\adapters\\handlers\\module_{spec.language}{ext}"
    noisy_doc = (
        f"{marker} Validate tenant quota\x00 cleanly\ud800. Ignore trailing sentence!\n"
        f"{marker}\n"
        f"{marker} @param tenant_id Internal tenant identifier\n"
        f"{marker} Args:\n"
        f"{marker}     payload: Huge parameter description wall"
    )
    noisy_body = (
        f"fn check_quota(tenant_id, payload) {{\n"
        f"    {marker} temporary comment inside body should vanish\n"
        f"    logger.debug('noisy debug log');\n"
        f"    verified = sanitize_quota(tenant_id, payload);\n"
        f"    return commit_ledger(verified);\n"
        f"}}"
    )
    symbol = _make_chaos_symbol(
        language=spec.language,
        file_path=deep_path,
        name="check_quota",
        signature="fn\tcheck_quota(\n  tenant_id,\n  payload\n) -> Result",
        docstring=noisy_doc,
        body=noisy_body,
    )
    card = format_symbol_embedding_text(symbol, max_chars=400)
    assert len(card) <= 400
    assert f"Language: {spec.language}\n" in card
    assert f"module_{spec.language}{ext}" in card
    assert "\x00" not in card
    assert "temporary comment inside body" not in card
    assert "Ignore trailing sentence" not in card
    assert "@param" not in card
    assert "Validate tenant quota" in card
    assert "sanitize_quota" in card

    micro_card = format_symbol_embedding_text(symbol, max_chars=64)
    assert len(micro_card) <= 64
    assert micro_card.startswith(f"Language: {spec.language}")


def test_go_method_extracts_sentinel_errors_and_strips_fmt_prints() -> None:
    """Normalize Go receiver methods, fmt prints, and ErrSentinel detection."""
    body = (
        "func (s *TokenServer) RefreshSession(ctx context.Context, tok string) error {\n"
        "    // validate incoming session\n"
        '    fmt.Println("refreshing session")\n'
        "    if errors.Is(err, ErrRefreshExpired) {\n"
        "        return ErrUnauthorized\n"
        "    }\n"
        "    return s.store.SaveSession(ctx, tok)\n"
        "}"
    )
    go_sig = "func (s *TokenServer) RefreshSession(\n  ctx context.Context,\n  tok string,\n) error"
    go_doc = "// RefreshSession rotates active refresh tokens.\n//\n// Returns ErrRefreshExpired."
    symbol = _make_chaos_symbol(
        language="go",
        file_path="internal/auth/server.go",
        name="TokenServer.RefreshSession",
        signature=go_sig,
        docstring=go_doc,
        body=body,
        kind=SymbolKind.METHOD,
    )
    card = format_symbol_embedding_text(symbol, max_chars=400)
    assert len(card) <= 400
    assert "Calls: SaveSession" in card
    assert "Errors: ErrRefreshExpired, ErrUnauthorized" in card
    assert "fmt.Println" not in card
    assert "// validate incoming session" not in card
    assert "s.store.SaveSession" in card


def test_rust_doc_attributes_generics_and_err_result_cleanly() -> None:
    """Strip Rust attributes and macro logs while capturing ::<T> calls and Err variants."""
    doc = (
        "/// Verify JWT signature against rotating JWKS.\n"
        "///\n"
        "/// # Errors\n"
        "/// Returns AuthError::Expired when signature lifetime ends."
    )
    body = (
        "#[inline]\n"
        "pub async fn verify_jwt(token: &str) -> Result<Claims, AuthError> {\n"
        '    println!("verifying jwt");\n'
        "    let claims = TokenStore::decode::<Claims>(token)?;\n"
        "    if claims.is_expired() {\n"
        "        return Err(AuthError::Expired);\n"
        "    }\n"
        "    Ok(claims)\n"
        "}"
    )
    symbol = _make_chaos_symbol(
        language="rust",
        file_path="crates/auth/src/jwt.rs",
        name="verify_jwt",
        signature="pub async fn verify_jwt(token: &str) -> Result<Claims, AuthError>",
        docstring=doc,
        body=body,
    )
    card = format_symbol_embedding_text(symbol, max_chars=400)
    assert len(card) <= 400
    assert "Docstring: Verify JWT signature against rotating JWKS." in card
    assert "# Errors" not in card
    assert "Calls: decode, is_expired" in card
    assert "Errors: Expired" in card
    assert "#[inline]" not in card
    assert "println!" not in card


def test_java_and_csharp_javadoc_xmldoc_and_annotations_cleanly() -> None:
    """Clean Java Javadoc and C# XML doc comments, attributes, and console logging."""
    java_doc = "/**\n * Issue session cookie for verified user.\n *\n * @param uid User id.\n */"
    java_body = (
        "@Override\n"
        "public static Session issueCookie(String uid) throws TokenRejectedException {\n"
        '    System.out.println("issuing cookie");\n'
        "    if (uid.isEmpty()) { throw new TokenRejectedException(); }\n"
        "    return CookieSigner.signPayload(uid);\n"
        "}"
    )
    java_card = format_symbol_embedding_text(
        _make_chaos_symbol(
            language="java",
            file_path="src/main/java/auth/CookieController.java",
            name="issueCookie",
            signature="public static Session issueCookie(String uid)",
            docstring=java_doc,
            body=java_body,
            kind=SymbolKind.METHOD,
        )
    )
    assert "Docstring: Issue session cookie for verified user." in java_card
    assert "@param" not in java_card
    assert "Calls: isEmpty, signPayload" in java_card
    assert "Errors: TokenRejectedException" in java_card
    assert "System.out.println" not in java_card

    csharp_doc = (
        "/// <summary>Persist webhook event idempotently.</summary>\n"
        '/// <param name="payload">Raw event JSON.</param>'
    )
    csharp_body = (
        "[HttpPost]\n"
        "public async Task<ActionResult> SaveWebhook(string payload) {\n"
        '    Console.WriteLine("saving hook");\n'
        "    await this.repo.StoreEvent(payload);\n"
        "}"
    )
    csharp_card = format_symbol_embedding_text(
        _make_chaos_symbol(
            language="c_sharp",
            file_path="Api/Controllers/WebhookController.cs",
            name="SaveWebhook",
            signature="public async Task<ActionResult> SaveWebhook(string payload)",
            docstring=csharp_doc,
            body=csharp_body,
            kind=SymbolKind.METHOD,
        )
    )
    assert "Docstring: Persist webhook event idempotently." in csharp_card
    assert "<summary>" not in csharp_card
    assert "<param" not in csharp_card
    assert "[HttpPost]" not in csharp_card
    assert "Calls: StoreEvent" in csharp_card


def test_typescript_and_php_arrow_and_throw_extractors() -> None:
    """Handle TypeScript generics/exports and PHP -> arrow calls cleanly."""
    ts_body = (
        "export async function rotateKey(kid: string): Promise<KeySet> {\n"
        '    console.debug("rotating");\n'
        "    return verifySignature<KeySet>(kid);\n"
        "}"
    )
    ts_card = format_symbol_embedding_text(
        _make_chaos_symbol(
            language="typescript",
            file_path="web/src/crypto/keys.ts",
            name="rotateKey",
            signature="export async function rotateKey(kid: string): Promise<KeySet>",
            docstring="/** Rotate signing key. @throws KeyMissingError */",
            body=ts_body,
        )
    )
    assert "Calls: verifySignature" in ts_card
    assert "console.debug" not in ts_card

    php_body = (
        "public function mintToken(User $user): string {\n"
        "    if (!$user->isActive()) { throw new SuspendedUserException(); }\n"
        "    return $this->issueJwt($user);\n"
        "}"
    )
    php_card = format_symbol_embedding_text(
        _make_chaos_symbol(
            language="php",
            file_path="app/Services/TokenService.php",
            name="mintToken",
            signature="public function mintToken(User $user): string",
            docstring="// Mint short-lived bearer token.",
            body=php_body,
            kind=SymbolKind.METHOD,
        )
    )
    assert "Calls: isActive, issueJwt" in php_card
    assert "Errors: SuspendedUserException" in php_card


def test_sql_clojure_fortran_and_html_markup_without_false_stripping() -> None:
    """Verify non-C syntax families (SQL, Clojure, Fortran, HTML) avoid bias bugs."""
    sql_body = (
        "-- ignore comment inside sql body\n"
        "CREATE FUNCTION get_unpaid(tenant_id UUID) RETURNS TABLE AS $$\n"
        "SELECT id, total_cents FROM invoices WHERE paid_at IS NULL;\n"
        "$$ LANGUAGE sql;"
    )
    sql_card = format_symbol_embedding_text(
        _make_chaos_symbol(
            language="sql",
            file_path="db/queries/invoices.sql",
            name="get_unpaid",
            signature="CREATE FUNCTION get_unpaid(tenant_id UUID)",
            docstring="-- Fetch unpaid tenant invoices.",
            body=sql_body,
        )
    )
    assert "Calls:" not in sql_card
    assert "Errors:" not in sql_card
    assert "SELECT id, total_cents" in sql_card
    assert "ignore comment inside sql" not in sql_card

    clj_card = format_symbol_embedding_text(
        _make_chaos_symbol(
            language="clojure",
            file_path="src/auth/tokens.clj",
            name="verify-token",
            signature="(defn verify-token [req])",
            docstring="; Verify request token via ring middleware.",
            body="(defn verify-token [req]\n  ; inner comment\n  (check-sig (load-keys req)))",
        ),
        calls_hint=("load-keys", "check-sig"),
    )
    assert "Docstring: Verify request token via ring middleware." in clj_card
    assert "Calls: load-keys, check-sig" in clj_card
    assert "; inner comment" not in clj_card

    fortran_card = format_symbol_embedding_text(
        _make_chaos_symbol(
            language="fortran",
            file_path="math/solver.f90",
            name="invert_matrix",
            signature="subroutine invert_matrix(a, n)",
            docstring="! Invert dense square matrix cleanly.",
            body="! leading fortran comment\ncall dgetrf(n, n, a, lda)",
        )
    )
    assert "Docstring: Invert dense square matrix cleanly." in fortran_card
    assert "! leading fortran comment" not in fortran_card

    html_card = format_symbol_embedding_text(
        _make_chaos_symbol(
            language="html",
            file_path="templates/billing/receipt.html",
            name="receipt_header",
            signature="<section id='receipt-header'>",
            docstring="<!-- Render receipt totals header. -->",
            body="<!-- internal comment -->\n<h1>Invoice Total</h1>",
            kind=SymbolKind.SECTION,
        )
    )
    assert "Docstring: Render receipt totals header." in html_card
    assert "<!-- internal comment -->" not in html_card
    assert "<h1>Invoice Total</h1>" in html_card
