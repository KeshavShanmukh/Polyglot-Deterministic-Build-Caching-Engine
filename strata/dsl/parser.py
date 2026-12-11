"""Recursive-descent and Pratt parser for the Strata build-file DSL."""

from __future__ import annotations

from typing import Optional

from strata.core.errors import ParseError, SourceSpan
from strata.dsl.ast_nodes import (
    AssignStmt,
    BinaryExpr,
    BlockStmt,
    CallArg,
    CallExpr,
    DictEntry,
    DictExpr,
    Expr,
    ExprStmt,
    FieldAssign,
    FnDecl,
    ForStmt,
    IdentExpr,
    IfStmt,
    ImportStmt,
    IndexExpr,
    LambdaExpr,
    LetStmt,
    ListCompExpr,
    ListExpr,
    LiteralExpr,
    MemberExpr,
    ModuleNode,
    ParamDecl,
    ReturnStmt,
    RuleDecl,
    SliceExpr,
    Stmt,
    TargetDecl,
    TernaryExpr,
    UnaryExpr,
)
from strata.dsl.lexer import Lexer
from strata.dsl.tokens import Token, TokenKind


class Parser:
    """Parses a token stream into a typed Strata DSL ModuleNode."""

    def __init__(self, tokens: list[Token], source_text: str = "") -> None:
        self._tokens = tokens
        self._source = source_text
        self._pos = 0

    def parse_module(self) -> ModuleNode:
        """Parse top-level statements until EOF."""
        self._skip_separators()
        stmts: list[Stmt] = []
        start_span = self._peek().span
        while not self._check(TokenKind.EOF):
            stmts.append(self._parse_statement())
            self._skip_separators()
        end_span = self._previous().span if stmts else start_span
        return ModuleNode(span=start_span.merge(end_span), statements=tuple(stmts))

    # --- Token helpers ---

    def _peek(self, offset: int = 0) -> Token:
        idx = self._pos + offset
        if idx >= len(self._tokens):
            return self._tokens[-1]
        return self._tokens[idx]

    def _previous(self) -> Token:
        return self._tokens[max(0, self._pos - 1)]

    def _check(self, kind: TokenKind) -> bool:
        return self._peek().kind == kind

    def _advance(self) -> Token:
        tok = self._tokens[self._pos]
        if tok.kind != TokenKind.EOF:
            self._pos += 1
        return tok

    def _match(self, *kinds: TokenKind) -> Optional[Token]:
        if self._peek().kind in kinds:
            return self._advance()
        return None

    def _consume(self, kind: TokenKind, message: str, *, hint: Optional[str] = None) -> Token:
        if self._check(kind):
            return self._advance()
        tok = self._peek()
        raise ParseError(
            f"{message} (got {tok.kind.name} {tok.lexeme!r})",
            span=tok.span,
            hint=hint,
            source_text=self._source,
        )

    def _skip_separators(self) -> None:
        while self._peek().kind in (TokenKind.NEWLINE, TokenKind.SEMICOLON):
            self._advance()

    def _consume_stmt_end(self) -> None:
        if self._peek().kind in (TokenKind.NEWLINE, TokenKind.SEMICOLON, TokenKind.EOF, TokenKind.RBRACE):
            if self._peek().kind in (TokenKind.NEWLINE, TokenKind.SEMICOLON):
                self._advance()
            return
        tok = self._peek()
        raise ParseError(
            f"Expected end of statement, found {tok.lexeme!r}",
            span=tok.span,
            source_text=self._source,
        )

    # --- Statements ---

    def _parse_statement(self) -> Stmt:
        tok = self._peek()
        if tok.kind == TokenKind.LET:
            return self._parse_let()
        if tok.kind == TokenKind.FN:
            return self._parse_fn_decl()
        if tok.kind == TokenKind.IF:
            return self._parse_if()
        if tok.kind == TokenKind.FOR:
            return self._parse_for()
        if tok.kind == TokenKind.RETURN:
            return self._parse_return()
        if tok.kind == TokenKind.IMPORT:
            return self._parse_import()
        if tok.kind == TokenKind.RULE:
            return self._parse_rule_decl()
        if tok.kind == TokenKind.TARGET:
            return self._parse_target_decl()

        if tok.kind == TokenKind.IDENT and self._peek(1).kind in (TokenKind.EQ, TokenKind.PLUS_EQ):
            ident = self._advance()
            op_tok = self._advance()
            val = self._parse_expression()
            self._consume_stmt_end()
            return AssignStmt(
                span=ident.span.merge(val.span),
                name=ident.lexeme,
                op=op_tok.lexeme,
                value=val,
            )

        expr = self._parse_expression()
        self._consume_stmt_end()
        return ExprStmt(span=expr.span, expr=expr)

    def _parse_let(self) -> LetStmt:
        kw = self._advance()
        name_tok = self._consume(TokenKind.IDENT, "Expected variable name after 'let'")
        self._consume(TokenKind.EQ, "Expected '=' after variable name in 'let' declaration")
        val = self._parse_expression()
        self._consume_stmt_end()
        return LetStmt(span=kw.span.merge(val.span), name=name_tok.lexeme, value=val)

    def _parse_return(self) -> ReturnStmt:
        kw = self._advance()
        if self._peek().kind in (TokenKind.NEWLINE, TokenKind.SEMICOLON, TokenKind.EOF, TokenKind.RBRACE):
            self._consume_stmt_end()
            return ReturnStmt(span=kw.span, value=None)
        val = self._parse_expression()
        self._consume_stmt_end()
        return ReturnStmt(span=kw.span.merge(val.span), value=val)

    def _parse_block(self) -> BlockStmt:
        open_brace = self._consume(TokenKind.LBRACE, "Expected '{' to open block")
        self._skip_separators()
        stmts: list[Stmt] = []
        while not self._check(TokenKind.RBRACE):
            if self._check(TokenKind.EOF):
                raise ParseError(
                    "Unterminated block; expected '}'",
                    span=open_brace.span,
                    source_text=self._source,
                )
            stmts.append(self._parse_statement())
            self._skip_separators()
        close_brace = self._advance()
        return BlockStmt(span=open_brace.span.merge(close_brace.span), statements=tuple(stmts))

    def _parse_params(self) -> tuple[ParamDecl, ...]:
        self._consume(TokenKind.LPAREN, "Expected '(' before parameter list")
        params: list[ParamDecl] = []
        seen_default = False
        while not self._check(TokenKind.RPAREN):
            name_tok = self._consume(TokenKind.IDENT, "Expected parameter name")
            default_expr: Optional[Expr] = None
            end_span = name_tok.span
            if self._match(TokenKind.EQ):
                seen_default = True
                default_expr = self._parse_expression()
                end_span = default_expr.span
            elif seen_default:
                raise ParseError(
                    f"Non-default parameter '{name_tok.lexeme}' cannot follow a default parameter",
                    span=name_tok.span,
                    source_text=self._source,
                )
            params.append(ParamDecl(span=name_tok.span.merge(end_span), name=name_tok.lexeme, default=default_expr))
            if not self._match(TokenKind.COMMA):
                break
        self._consume(TokenKind.RPAREN, "Expected ')' after parameter list")
        return tuple(params)

    def _parse_fn_decl(self) -> FnDecl:
        kw = self._advance()
        name_tok = self._consume(TokenKind.IDENT, "Expected function name after 'fn'")
        params = self._parse_params()
        body = self._parse_block()
        return FnDecl(span=kw.span.merge(body.span), name=name_tok.lexeme, params=params, body=body)

    def _parse_if(self) -> IfStmt:
        kw = self._advance()
        cond = self._parse_expression()
        then_blk = self._parse_block()
        else_branch: Optional[BlockStmt | IfStmt] = None
        end_span = then_blk.span
        if self._match(TokenKind.ELSE):
            if self._check(TokenKind.IF):
                else_branch = self._parse_if()
                end_span = else_branch.span
            else:
                else_branch = self._parse_block()
                end_span = else_branch.span
        return IfStmt(span=kw.span.merge(end_span), condition=cond, then_block=then_blk, else_branch=else_branch)

    def _parse_for(self) -> ForStmt:
        kw = self._advance()
        var_tok = self._consume(TokenKind.IDENT, "Expected loop variable after 'for'")
        self._consume(TokenKind.IN, "Expected 'in' after loop variable")
        iterable = self._parse_expression()
        body = self._parse_block()
        return ForStmt(span=kw.span.merge(body.span), var_name=var_tok.lexeme, iterable=iterable, body=body)

    def _parse_import(self) -> ImportStmt:
        kw = self._advance()
        path_tok = self._consume(TokenKind.STRING, "Expected string path after 'import'")
        alias: Optional[str] = None
        symbols: list[str] = []
        end_span = path_tok.span
        if self._match(TokenKind.AS):
            alias_tok = self._consume(TokenKind.IDENT, "Expected alias identifier after 'as'")
            alias = alias_tok.lexeme
            end_span = alias_tok.span
        elif self._match(TokenKind.LPAREN):
            while not self._check(TokenKind.RPAREN):
                sym_tok = self._consume(TokenKind.IDENT, "Expected symbol name in import list")
                symbols.append(sym_tok.lexeme)
                if not self._match(TokenKind.COMMA):
                    break
            close_paren = self._consume(TokenKind.RPAREN, "Expected ')' after import symbol list")
            end_span = close_paren.span
        self._consume_stmt_end()
        return ImportStmt(
            span=kw.span.merge(end_span),
            path=str(path_tok.literal),
            alias=alias,
            symbols=tuple(symbols),
        )

    def _parse_field_block(self, context: str) -> tuple[tuple[FieldAssign, ...], SourceSpan]:
        open_brace = self._consume(TokenKind.LBRACE, f"Expected '{{' to open {context} body")
        self._skip_separators()
        fields: list[FieldAssign] = []
        while not self._check(TokenKind.RBRACE):
            if self._check(TokenKind.EOF):
                raise ParseError(
                    f"Unterminated {context} block; expected '}}'",
                    span=open_brace.span,
                    source_text=self._source,
                )
            if self._peek().kind in (TokenKind.IDENT, TokenKind.RULE, TokenKind.TARGET):
                key_tok = self._advance()
            else:
                key_tok = self._consume(TokenKind.IDENT, f"Expected field name in {context}")
            self._consume(TokenKind.EQ, f"Expected '=' after field '{key_tok.lexeme}'")
            val = self._parse_expression()
            fields.append(FieldAssign(span=key_tok.span.merge(val.span), name=key_tok.lexeme, value=val))
            self._match(TokenKind.COMMA)
            self._skip_separators()
        close_brace = self._advance()
        return tuple(fields), open_brace.span.merge(close_brace.span)

    def _parse_rule_decl(self) -> RuleDecl:
        kw = self._advance()
        name_tok = self._consume(TokenKind.IDENT, "Expected rule name after 'rule'")
        fields, block_span = self._parse_field_block(f"rule '{name_tok.lexeme}'")
        return RuleDecl(span=kw.span.merge(block_span), name=name_tok.lexeme, fields=fields)

    def _parse_target_decl(self) -> TargetDecl:
        kw = self._advance()
        if self._check(TokenKind.STRING):
            name_tok = self._advance()
            target_name = str(name_tok.literal)
        elif self._check(TokenKind.IDENT):
            name_tok = self._advance()
            target_name = name_tok.lexeme
        else:
            tok = self._peek()
            raise ParseError(
                "Expected target name (string or identifier) after 'target'",
                span=tok.span,
                source_text=self._source,
            )
        fields, block_span = self._parse_field_block(f"target '{target_name}'")
        return TargetDecl(span=kw.span.merge(block_span), name=target_name, fields=fields)

    # --- Expressions (precedence climbing) ---

    def _parse_expression(self) -> Expr:
        return self._parse_ternary()

    def _parse_ternary(self) -> Expr:
        expr = self._parse_or()
        if self._match(TokenKind.IF):
            cond = self._parse_or()
            self._consume(TokenKind.ELSE, "Expected 'else' in conditional expression")
            false_expr = self._parse_ternary()
            return TernaryExpr(
                span=expr.span.merge(false_expr.span),
                true_expr=expr,
                condition=cond,
                false_expr=false_expr,
            )
        return expr

    def _parse_or(self) -> Expr:
        expr = self._parse_and()
        while self._match(TokenKind.OR):
            right = self._parse_and()
            expr = BinaryExpr(span=expr.span.merge(right.span), left=expr, op="or", right=right)
        return expr

    def _parse_and(self) -> Expr:
        expr = self._parse_not()
        while self._match(TokenKind.AND):
            right = self._parse_not()
            expr = BinaryExpr(span=expr.span.merge(right.span), left=expr, op="and", right=right)
        return expr

    def _parse_not(self) -> Expr:
        if kw := self._match(TokenKind.NOT):
            operand = self._parse_not()
            return UnaryExpr(span=kw.span.merge(operand.span), op="not", operand=operand)
        return self._parse_comparison()

    def _parse_comparison(self) -> Expr:
        expr = self._parse_additive()
        while True:
            if tok := self._match(
                TokenKind.EQ_EQ,
                TokenKind.BANG_EQ,
                TokenKind.LT,
                TokenKind.LT_EQ,
                TokenKind.GT,
                TokenKind.GT_EQ,
                TokenKind.IN,
            ):
                right = self._parse_additive()
                expr = BinaryExpr(span=expr.span.merge(right.span), left=expr, op=tok.lexeme, right=right)
                continue
            if self._check(TokenKind.NOT) and self._peek(1).kind == TokenKind.IN:
                self._advance()
                self._advance()
                right = self._parse_additive()
                expr = BinaryExpr(span=expr.span.merge(right.span), left=expr, op="not in", right=right)
                continue
            break
        return expr

    def _parse_additive(self) -> Expr:
        expr = self._parse_multiplicative()
        while tok := self._match(TokenKind.PLUS, TokenKind.MINUS):
            right = self._parse_multiplicative()
            expr = BinaryExpr(span=expr.span.merge(right.span), left=expr, op=tok.lexeme, right=right)
        return expr

    def _parse_multiplicative(self) -> Expr:
        expr = self._parse_unary()
        while tok := self._match(TokenKind.STAR, TokenKind.SLASH, TokenKind.PERCENT):
            right = self._parse_unary()
            expr = BinaryExpr(span=expr.span.merge(right.span), left=expr, op=tok.lexeme, right=right)
        return expr

    def _parse_unary(self) -> Expr:
        if tok := self._match(TokenKind.MINUS, TokenKind.PLUS):
            operand = self._parse_unary()
            return UnaryExpr(span=tok.span.merge(operand.span), op=tok.lexeme, operand=operand)
        return self._parse_postfix()

    def _parse_postfix(self) -> Expr:
        expr = self._parse_primary()
        while True:
            if self._match(TokenKind.LPAREN):
                args = self._parse_call_args()
                close_paren = self._consume(TokenKind.RPAREN, "Expected ')' after call arguments")
                expr = CallExpr(span=expr.span.merge(close_paren.span), callee=expr, args=args)
            elif self._match(TokenKind.LBRACKET):
                expr = self._parse_index_or_slice(expr)
            elif self._match(TokenKind.DOT):
                member_tok = self._consume(TokenKind.IDENT, "Expected member name after '.'")
                expr = MemberExpr(span=expr.span.merge(member_tok.span), target=expr, member=member_tok.lexeme)
            else:
                break
        return expr

    def _parse_call_args(self) -> tuple[CallArg, ...]:
        args: list[CallArg] = []
        seen_keyword = False
        while not self._check(TokenKind.RPAREN):
            if self._check(TokenKind.IDENT) and self._peek(1).kind == TokenKind.EQ:
                seen_keyword = True
                name_tok = self._advance()
                self._advance()
                val = self._parse_expression()
                args.append(CallArg(span=name_tok.span.merge(val.span), name=name_tok.lexeme, value=val))
            else:
                val = self._parse_expression()
                if seen_keyword:
                    raise ParseError(
                        "Positional argument cannot follow keyword argument",
                        span=val.span,
                        source_text=self._source,
                    )
                args.append(CallArg(span=val.span, name=None, value=val))
            if not self._match(TokenKind.COMMA):
                break
        return tuple(args)

    def _parse_index_or_slice(self, target: Expr) -> Expr:
        if self._match(TokenKind.COLON):
            stop = None if self._check(TokenKind.RBRACKET) else self._parse_expression()
            close_br = self._consume(TokenKind.RBRACKET, "Expected ']' after slice")
            return SliceExpr(span=target.span.merge(close_br.span), target=target, start=None, stop=stop)

        first = self._parse_expression()
        if self._match(TokenKind.COLON):
            stop = None if self._check(TokenKind.RBRACKET) else self._parse_expression()
            close_br = self._consume(TokenKind.RBRACKET, "Expected ']' after slice")
            return SliceExpr(span=target.span.merge(close_br.span), target=target, start=first, stop=stop)

        close_br = self._consume(TokenKind.RBRACKET, "Expected ']' after index")
        return IndexExpr(span=target.span.merge(close_br.span), target=target, index=first)

    def _parse_primary(self) -> Expr:
        tok = self._peek()
        if tok.kind in (TokenKind.INT, TokenKind.FLOAT, TokenKind.STRING, TokenKind.TRUE, TokenKind.FALSE, TokenKind.NULL):
            self._advance()
            return LiteralExpr(span=tok.span, value=tok.literal)
        if tok.kind == TokenKind.IDENT:
            self._advance()
            return IdentExpr(span=tok.span, name=tok.lexeme)
        if tok.kind == TokenKind.FN:
            kw = self._advance()
            params = self._parse_params()
            self._consume(TokenKind.FAT_ARROW, "Expected '=>' in lambda expression")
            body = self._parse_expression()
            return LambdaExpr(span=kw.span.merge(body.span), params=params, body=body)
        if tok.kind == TokenKind.LPAREN:
            self._advance()
            inner = self._parse_expression()
            self._consume(TokenKind.RPAREN, "Expected ')' after parenthesized expression")
            return inner
        if tok.kind == TokenKind.LBRACKET:
            return self._parse_list_or_comp()
        if tok.kind == TokenKind.LBRACE:
            return self._parse_dict()

        raise ParseError(
            f"Unexpected token {tok.lexeme or tok.kind.name!r} in expression",
            span=tok.span,
            source_text=self._source,
        )

    def _parse_list_or_comp(self) -> Expr:
        open_br = self._advance()
        if self._match(TokenKind.RBRACKET):
            close_br = self._previous()
            return ListExpr(span=open_br.span.merge(close_br.span), elements=())

        first = self._parse_expression()
        if self._match(TokenKind.FOR):
            var_tok = self._consume(TokenKind.IDENT, "Expected loop variable in list comprehension")
            self._consume(TokenKind.IN, "Expected 'in' in list comprehension")
            iterable = self._parse_or()
            condition: Optional[Expr] = None
            if self._match(TokenKind.IF):
                condition = self._parse_or()
            close_br = self._consume(TokenKind.RBRACKET, "Expected ']' after list comprehension")
            return ListCompExpr(
                span=open_br.span.merge(close_br.span),
                element=first,
                var_name=var_tok.lexeme,
                iterable=iterable,
                condition=condition,
            )

        elements = [first]
        while self._match(TokenKind.COMMA):
            if self._check(TokenKind.RBRACKET):
                break
            elements.append(self._parse_expression())
        close_br = self._consume(TokenKind.RBRACKET, "Expected ']' after list literal")
        return ListExpr(span=open_br.span.merge(close_br.span), elements=tuple(elements))

    def _parse_dict(self) -> DictExpr:
        open_br = self._advance()
        entries: list[DictEntry] = []
        while not self._check(TokenKind.RBRACE):
            if self._check(TokenKind.IDENT) and self._peek(1).kind == TokenKind.COLON:
                key_tok = self._advance()
                key_expr: Expr = LiteralExpr(span=key_tok.span, value=key_tok.lexeme)
            else:
                key_expr = self._parse_expression()
            self._consume(TokenKind.COLON, "Expected ':' between dictionary key and value")
            val_expr = self._parse_expression()
            entries.append(DictEntry(span=key_expr.span.merge(val_expr.span), key=key_expr, value=val_expr))
            if not self._match(TokenKind.COMMA):
                break
        close_br = self._consume(TokenKind.RBRACE, "Expected '}' after dictionary literal")
        return DictExpr(span=open_br.span.merge(close_br.span), entries=tuple(entries))


def parse_source(source: str, file_path: str = "<memory>") -> ModuleNode:
    """Convenience helper to lex and parse DSL source text in one call."""
    tokens = Lexer(source, file_path).tokenize()
    return Parser(tokens, source_text=source).parse_module()

