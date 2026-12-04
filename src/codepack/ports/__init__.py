"""Abstract protocol interfaces decoupling core logic from external adapters."""

from codepack.ports.parsing import CodeParser, ParsedFile
from codepack.ports.tokens import TokenCounter

__all__ = ["CodeParser", "ParsedFile", "TokenCounter"]
