"""Token definitions for the Strata build-file DSL."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum, auto

from strata.core.errors import SourceSpan


class TokenKind(Enum):
    """All lexical token kinds produced by the Strata DSL lexer."""

    # Literals & identifiers
    IDENT = auto()
    INT = auto()
    FLOAT = auto()
    STRING = auto()

    # Keywords
    LET = auto()
    FN = auto()
    RETURN = auto()
    IF = auto()
    ELSE = auto()
    FOR = auto()
    IN = auto()
    IMPORT = auto()
    AS = auto()
    RULE = auto()
    TARGET = auto()
    TRUE = auto()
    FALSE = auto()
    NULL = auto()
    AND = auto()
    OR = auto()
    NOT = auto()

    # Operators & punctuation
    PLUS = auto()
    MINUS = auto()
    STAR = auto()
    SLASH = auto()
    PERCENT = auto()
    EQ = auto()
    EQ_EQ = auto()
    BANG_EQ = auto()
    LT = auto()
    LT_EQ = auto()
    GT = auto()
    GT_EQ = auto()
    ARROW = auto()       # ->
    FAT_ARROW = auto()   # =>
    LPAREN = auto()
    RPAREN = auto()
    LBRACE = auto()
    RBRACE = auto()
    LBRACKET = auto()
    RBRACKET = auto()
    COMMA = auto()
    COLON = auto()
    SEMICOLON = auto()
    DOT = auto()
    PLUS_EQ = auto()

    # Special
    NEWLINE = auto()
    COMMENT = auto()
    EOF = auto()


KEYWORDS: dict[str, TokenKind] = {
    "let": TokenKind.LET,
    "fn": TokenKind.FN,
    "return": TokenKind.RETURN,
    "if": TokenKind.IF,
    "else": TokenKind.ELSE,
    "for": TokenKind.FOR,
    "in": TokenKind.IN,
    "import": TokenKind.IMPORT,
    "as": TokenKind.AS,
    "rule": TokenKind.RULE,
    "target": TokenKind.TARGET,
    "true": TokenKind.TRUE,
    "false": TokenKind.FALSE,
    "null": TokenKind.NULL,
    "and": TokenKind.AND,
    "or": TokenKind.OR,
    "not": TokenKind.NOT,
}


@dataclass(frozen=True, slots=True)
class Token:
    """Single lexical token with value and exact source span."""

    kind: TokenKind
    lexeme: str
    literal: object
    span: SourceSpan

    def __repr__(self) -> str:
        return f"Token({self.kind.name}, {self.lexeme!r}, {self.span.line}:{self.span.column})"

