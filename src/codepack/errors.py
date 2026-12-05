"""Typed domain and infrastructure error hierarchy for CodePack."""

from collections.abc import Mapping


class CodePackError(Exception):
    """Base error carrying stable error code, context metadata, and retryability."""

    default_code = "codepack_error"
    default_retryable = False

    def __init__(
        self,
        message: str,
        *,
        code: str | None = None,
        context: Mapping[str, object] | None = None,
        retryable: bool | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.code = code or self.default_code
        self.context: dict[str, object] = dict(context or {})
        self.retryable = self.default_retryable if retryable is None else retryable


class ConfigurationError(CodePackError):
    """Raised when configuration values violate invariant boundaries."""

    default_code = "configuration_error"


class TokenizationError(CodePackError):
    """Raised when a token encoder cannot be loaded or applied."""

    default_code = "tokenization_error"


class ParsingError(CodePackError):
    """Raised when a source file cannot be decoded, validated, or parsed."""

    default_code = "parsing_error"


class UnsupportedLanguageError(ParsingError):
    """Raised when a file language or container format cannot be parsed."""

    default_code = "unsupported_language"


class EncodingError(ParsingError):
    """Raised when a source payload is binary or fails character decoding."""

    default_code = "encoding_error"


class LimitExceededError(ParsingError):
    """Raised when a source payload exceeds configured structural or byte limits."""

    default_code = "limit_exceeded"


class StorageError(CodePackError):
    """Raised when local index database operations fail."""

    default_code = "storage_error"
    default_retryable = True


class ModelUnavailableError(CodePackError):
    """Raised when optional ONNX embedding or reranker models cannot be loaded."""

    default_code = "model_unavailable"
    default_retryable = True


class McpToolError(CodePackError):
    """Raised when an MCP tool call receives invalid input or fails execution."""

    default_code = "mcp_tool_error"
