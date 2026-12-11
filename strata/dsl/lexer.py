"""Single-pass lexer for BUILD.strata DSL source files."""

from __future__ import annotations

from strata.core.errors import LexError, SourceSpan
from strata.dsl.tokens import KEYWORDS, Token, TokenKind

_SIMPLE_ESCAPES: dict[str, str] = {
    "n": "\n",
    "r": "\r",
    "t": "\t",
    "\\": "\\",
    '"': '"',
    "'": "'",
    "0": "\0",
}

_SINGLE_CHAR_TOKENS: dict[str, TokenKind] = {
    "(": TokenKind.LPAREN,
    ")": TokenKind.RPAREN,
    "{": TokenKind.LBRACE,
    "}": TokenKind.RBRACE,
    "[": TokenKind.LBRACKET,
    "]": TokenKind.RBRACKET,
    ",": TokenKind.COMMA,
    ":": TokenKind.COLON,
    ";": TokenKind.SEMICOLON,
    ".": TokenKind.DOT,
    "*": TokenKind.STAR,
    "/": TokenKind.SLASH,
    "%": TokenKind.PERCENT,
}


class Lexer:
    """Tokenizes Strata build DSL text with exact source locations."""

    def __init__(self, source: str, file_path: str = "<memory>", *, include_comments: bool = False) -> None:
        self._src = source
        self._file = file_path
        self._include_comments = include_comments
        self._len = len(source)
        self._pos = 0
        self._line = 1
        self._col = 1
        self._bracket_depth = 0

    def tokenize(self) -> list[Token]:
        """Scan the entire source string into a list of tokens ending with EOF."""
        tokens: list[Token] = []
        while not self._at_end():
            ch = self._peek()
            if ch in (" ", "\t", "\r"):
                self._advance()
                continue
            if ch == "\n":
                span = self._make_span(self._line, self._col, self._line, self._col + 1)
                self._advance()
                if self._bracket_depth == 0 and tokens and tokens[-1].kind != TokenKind.NEWLINE:
                    tokens.append(Token(TokenKind.NEWLINE, "\n", None, span))
                continue
            if ch == "#":
                tok = self._scan_comment()
                if self._include_comments:
                    tokens.append(tok)
                continue
            if ch == "r" and self._peek(1) in ('"', "'"):
                tokens.append(self._scan_string(raw=True))
                continue
            if ch in ('"', "'"):
                tokens.append(self._scan_string(raw=False))
                continue
            if ch.isdigit():
                tokens.append(self._scan_number())
                continue
            if ch.isalpha() or ch == "_":
                tokens.append(self._scan_identifier())
                continue

            tok = self._scan_operator_or_punct()
            if tok.kind in (TokenKind.LPAREN, TokenKind.LBRACKET, TokenKind.LBRACE):
                self._bracket_depth += 1
            elif tok.kind in (TokenKind.RPAREN, TokenKind.RBRACKET, TokenKind.RBRACE):
                self._bracket_depth = max(0, self._bracket_depth - 1)
            tokens.append(tok)

        eof_span = self._make_span(self._line, self._col, self._line, self._col)
        tokens.append(Token(TokenKind.EOF, "", None, eof_span))
        return tokens

    def _at_end(self, offset: int = 0) -> bool:
        return self._pos + offset >= self._len

    def _peek(self, offset: int = 0) -> str:
        idx = self._pos + offset
        if idx >= self._len:
            return "\0"
        return self._src[idx]

    def _advance(self) -> str:
        ch = self._src[self._pos]
        self._pos += 1
        if ch == "\n":
            self._line += 1
            self._col = 1
        else:
            self._col += 1
        return ch

    def _match(self, expected: str) -> bool:
        if self._peek() != expected:
            return False
        self._advance()
        return True

    def _make_span(self, start_line: int, start_col: int, end_line: int, end_col: int) -> SourceSpan:
        return SourceSpan(self._file, start_line, start_col, end_line, end_col)

    def _scan_comment(self) -> Token:
        s_line, s_col = self._line, self._col
        start = self._pos
        while not self._at_end() and self._peek() != "\n":
            self._advance()
        lexeme = self._src[start:self._pos]
        return Token(
            TokenKind.COMMENT,
            lexeme,
            lexeme[1:].strip(),
            self._make_span(s_line, s_col, self._line, self._col),
        )

    def _scan_identifier(self) -> Token:
        s_line, s_col = self._line, self._col
        start = self._pos
        while not self._at_end() and (self._peek().isalnum() or self._peek() == "_"):
            self._advance()
        lexeme = self._src[start:self._pos]
        kind = KEYWORDS.get(lexeme, TokenKind.IDENT)
        literal: object = None
        if kind == TokenKind.TRUE:
            literal = True
        elif kind == TokenKind.FALSE:
            literal = False
        return Token(kind, lexeme, literal, self._make_span(s_line, s_col, self._line, self._col))

    def _scan_number(self) -> Token:
        s_line, s_col = self._line, self._col
        start = self._pos
        base = 10
        if self._peek() == "0" and self._peek(1) in ("x", "X", "b", "B", "o", "O"):
            prefix = self._peek(1).lower()
            base = {"x": 16, "b": 2, "o": 8}[prefix]
            self._advance()
            self._advance()
            digits_start = self._pos
            valid = "0123456789abcdefABCDEF_" if base == 16 else ("01_" if base == 2 else "01234567_")
            while not self._at_end() and self._peek() in valid:
                self._advance()
            raw = self._src[digits_start:self._pos].replace("_", "")
            if not raw:
                raise LexError(
                    "Invalid integer literal after base prefix",
                    span=self._make_span(s_line, s_col, self._line, self._col),
                    source_text=self._src,
                )
            return Token(
                TokenKind.INT,
                self._src[start:self._pos],
                int(raw, base),
                self._make_span(s_line, s_col, self._line, self._col),
            )

        while not self._at_end() and (self._peek().isdigit() or self._peek() == "_"):
            self._advance()

        is_float = False
        if self._peek() == "." and self._peek(1).isdigit():
            is_float = True
            self._advance()
            while not self._at_end() and (self._peek().isdigit() or self._peek() == "_"):
                self._advance()

        if self._peek() in ("e", "E"):
            is_float = True
            self._advance()
            if self._peek() in ("+", "-"):
                self._advance()
            if not self._peek().isdigit():
                raise LexError(
                    "Expected exponent digits in float literal",
                    span=self._make_span(s_line, s_col, self._line, self._col),
                    source_text=self._src,
                )
            while not self._at_end() and (self._peek().isdigit() or self._peek() == "_"):
                self._advance()

        lexeme = self._src[start:self._pos]
        clean = lexeme.replace("_", "")
        kind = TokenKind.FLOAT if is_float else TokenKind.INT
        value: object = float(clean) if is_float else int(clean, 10)
        return Token(kind, lexeme, value, self._make_span(s_line, s_col, self._line, self._col))

    def _scan_string(self, *, raw: bool) -> Token:
        s_line, s_col = self._line, self._col
        start = self._pos
        if raw:
            self._advance()
        quote = self._advance()
        triple = False
        if self._peek() == quote and self._peek(1) == quote:
            triple = True
            self._advance()
            self._advance()

        chars: list[str] = []
        while not self._at_end():
            if triple:
                if self._peek() == quote and self._peek(1) == quote and self._peek(2) == quote:
                    self._advance()
                    self._advance()
                    self._advance()
                    lexeme = self._src[start:self._pos]
                    return Token(
                        TokenKind.STRING,
                        lexeme,
                        "".join(chars),
                        self._make_span(s_line, s_col, self._line, self._col),
                    )
            else:
                if self._peek() == quote:
                    self._advance()
                    lexeme = self._src[start:self._pos]
                    return Token(
                        TokenKind.STRING,
                        lexeme,
                        "".join(chars),
                        self._make_span(s_line, s_col, self._line, self._col),
                    )
                if self._peek() == "\n":
                    raise LexError(
                        "Unterminated string literal",
                        span=self._make_span(s_line, s_col, self._line, self._col),
                        hint="Use triple quotes (\"\"\"...\"\"\") for multiline strings.",
                        source_text=self._src,
                    )

            ch = self._advance()
            if ch == "\\" and not raw:
                chars.append(self._scan_escape(s_line, s_col))
            else:
                chars.append(ch)

        raise LexError(
            "Unterminated string literal at end of file",
            span=self._make_span(s_line, s_col, self._line, self._col),
            source_text=self._src,
        )

    def _scan_escape(self, s_line: int, s_col: int) -> str:
        if self._at_end():
            raise LexError(
                "Incomplete escape sequence at end of file",
                span=self._make_span(s_line, s_col, self._line, self._col),
                source_text=self._src,
            )
        esc = self._advance()
        if esc in _SIMPLE_ESCAPES:
            return _SIMPLE_ESCAPES[esc]
        if esc == "x":
            hex_digits = self._read_hex(2, s_line, s_col)
            return chr(int(hex_digits, 16))
        if esc == "u":
            hex_digits = self._read_hex(4, s_line, s_col)
            return chr(int(hex_digits, 16))
        raise LexError(
            f"Unknown escape sequence '\\{esc}'",
            span=self._make_span(s_line, s_col, self._line, self._col),
            source_text=self._src,
        )

    def _read_hex(self, count: int, s_line: int, s_col: int) -> str:
        buf: list[str] = []
        for _ in range(count):
            if self._at_end() or self._peek() not in "0123456789abcdefABCDEF":
                raise LexError(
                    f"Expected {count} hex digits in escape sequence",
                    span=self._make_span(s_line, s_col, self._line, self._col),
                    source_text=self._src,
                )
            buf.append(self._advance())
        return "".join(buf)

    def _scan_operator_or_punct(self) -> Token:
        s_line, s_col = self._line, self._col
        ch = self._advance()

        if ch in _SINGLE_CHAR_TOKENS:
            return Token(
                _SINGLE_CHAR_TOKENS[ch],
                ch,
                None,
                self._make_span(s_line, s_col, self._line, self._col),
            )

        if ch == "+":
            if self._match("="):
                return Token(TokenKind.PLUS_EQ, "+=", None, self._make_span(s_line, s_col, self._line, self._col))
            return Token(TokenKind.PLUS, "+", None, self._make_span(s_line, s_col, self._line, self._col))
        if ch == "-":
            if self._match(">"):
                return Token(TokenKind.ARROW, "->", None, self._make_span(s_line, s_col, self._line, self._col))
            return Token(TokenKind.MINUS, "-", None, self._make_span(s_line, s_col, self._line, self._col))
        if ch == "=":
            if self._match("="):
                return Token(TokenKind.EQ_EQ, "==", None, self._make_span(s_line, s_col, self._line, self._col))
            if self._match(">"):
                return Token(TokenKind.FAT_ARROW, "=>", None, self._make_span(s_line, s_col, self._line, self._col))
            return Token(TokenKind.EQ, "=", None, self._make_span(s_line, s_col, self._line, self._col))
        if ch == "!":
            if self._match("="):
                return Token(TokenKind.BANG_EQ, "!=", None, self._make_span(s_line, s_col, self._line, self._col))
            raise LexError(
                "Unexpected '!' operator; use 'not' for boolean negation",
                span=self._make_span(s_line, s_col, self._line, self._col),
                source_text=self._src,
            )
        if ch == "<":
            if self._match("="):
                return Token(TokenKind.LT_EQ, "<=", None, self._make_span(s_line, s_col, self._line, self._col))
            return Token(TokenKind.LT, "<", None, self._make_span(s_line, s_col, self._line, self._col))
        if ch == ">":
            if self._match("="):
                return Token(TokenKind.GT_EQ, ">=", None, self._make_span(s_line, s_col, self._line, self._col))
            return Token(TokenKind.GT, ">", None, self._make_span(s_line, s_col, self._line, self._col))

        raise LexError(
            f"Unexpected character {ch!r}",
            span=self._make_span(s_line, s_col, self._line, self._col),
            source_text=self._src,
        )

