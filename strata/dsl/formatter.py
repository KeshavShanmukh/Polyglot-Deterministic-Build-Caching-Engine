"""Canonical AST pretty-printer / formatter for BUILD.strata files."""

from __future__ import annotations

import json

from strata.dsl.ast_nodes import (
    AssignStmt,
    BinaryExpr,
    BlockStmt,
    CallArg,
    CallExpr,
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


def format_module(module: ModuleNode, indent_size: int = 2) -> str:
    """Format a parsed ModuleNode into canonical Strata DSL source text."""
    fmt = _Formatter(indent_size=indent_size)
    return fmt.format_module(module)


class _Formatter:
    def __init__(self, indent_size: int = 2) -> None:
        self._indent = " " * indent_size

    def format_module(self, module: ModuleNode) -> str:
        lines: list[str] = []
        for idx, stmt in enumerate(module.statements):
            if idx > 0 and isinstance(stmt, (FnDecl, RuleDecl, TargetDecl)):
                lines.append("")
            lines.append(self._fmt_stmt(stmt, level=0))
        return "\n".join(lines).rstrip() + ("\n" if lines else "")

    def _pad(self, level: int) -> str:
        return self._indent * level

    def _fmt_stmt(self, stmt: Stmt, level: int) -> str:
        pad = self._pad(level)
        if isinstance(stmt, LetStmt):
            return f"{pad}let {stmt.name} = {self._fmt_expr(stmt.value, level)}"
        if isinstance(stmt, AssignStmt):
            return f"{pad}{stmt.name} {stmt.op} {self._fmt_expr(stmt.value, level)}"
        if isinstance(stmt, ReturnStmt):
            if stmt.value is None:
                return f"{pad}return"
            return f"{pad}return {self._fmt_expr(stmt.value, level)}"
        if isinstance(stmt, ExprStmt):
            return f"{pad}{self._fmt_expr(stmt.expr, level)}"
        if isinstance(stmt, ImportStmt):
            if stmt.alias:
                return f"{pad}import {json.dumps(stmt.path)} as {stmt.alias}"
            if stmt.symbols:
                syms = ", ".join(stmt.symbols)
                return f"{pad}import {json.dumps(stmt.path)} ({syms})"
            return f"{pad}import {json.dumps(stmt.path)}"
        if isinstance(stmt, FnDecl):
            params = ", ".join(self._fmt_param(p) for p in stmt.params)
            body = self._fmt_block(stmt.body, level)
            return f"{pad}fn {stmt.name}({params}) {body}"
        if isinstance(stmt, IfStmt):
            return self._fmt_if(stmt, level, is_else=False)
        if isinstance(stmt, ForStmt):
            body = self._fmt_block(stmt.body, level)
            return f"{pad}for {stmt.var_name} in {self._fmt_expr(stmt.iterable, level)} {body}"
        if isinstance(stmt, RuleDecl):
            fields = self._fmt_fields(stmt.fields, level + 1)
            return f"{pad}rule {stmt.name} {{\n{fields}\n{pad}}}"
        if isinstance(stmt, TargetDecl):
            fields = self._fmt_fields(stmt.fields, level + 1)
            return f"{pad}target {json.dumps(stmt.name)} {{\n{fields}\n{pad}}}"
        if isinstance(stmt, BlockStmt):
            return f"{pad}{self._fmt_block(stmt, level)}"
        raise TypeError(f"Unsupported AST statement node: {type(stmt).__name__}")

    def _fmt_if(self, stmt: IfStmt, level: int, *, is_else: bool) -> str:
        pad = "" if is_else else self._pad(level)
        out = f"{pad}if {self._fmt_expr(stmt.condition, level)} {self._fmt_block(stmt.then_block, level)}"
        if isinstance(stmt.else_branch, IfStmt):
            out += f" else {self._fmt_if(stmt.else_branch, level, is_else=True)}"
        elif isinstance(stmt.else_branch, BlockStmt):
            out += f" else {self._fmt_block(stmt.else_branch, level)}"
        return out

    def _fmt_block(self, block: BlockStmt, level: int) -> str:
        if not block.statements:
            return "{}"
        inner = "\n".join(self._fmt_stmt(s, level + 1) for s in block.statements)
        return f"{{\n{inner}\n{self._pad(level)}}}"

    def _fmt_fields(self, fields: tuple[FieldAssign, ...], level: int) -> str:
        pad = self._pad(level)
        return "\n".join(f"{pad}{f.name} = {self._fmt_expr(f.value, level)}," for f in fields)

    def _fmt_param(self, param: ParamDecl) -> str:
        if param.default is None:
            return param.name
        return f"{param.name} = {self._fmt_expr(param.default, 0)}"

    def _fmt_expr(self, expr: Expr, level: int) -> str:
        if isinstance(expr, LiteralExpr):
            if expr.value is True:
                return "true"
            if expr.value is False:
                return "false"
            if expr.value is None:
                return "null"
            if isinstance(expr.value, str):
                return json.dumps(expr.value)
            return repr(expr.value)
        if isinstance(expr, IdentExpr):
            return expr.name
        if isinstance(expr, ListExpr):
            if not expr.elements:
                return "[]"
            rendered = [self._fmt_expr(el, level) for el in expr.elements]
            inline = "[" + ", ".join(rendered) + "]"
            if len(inline) <= 72 and "\n" not in inline:
                return inline
            pad = self._pad(level + 1)
            body = ",\n".join(f"{pad}{self._fmt_expr(el, level + 1)}" for el in expr.elements)
            return f"[\n{body},\n{self._pad(level)}]"
        if isinstance(expr, ListCompExpr):
            cond = f" if {self._fmt_expr(expr.condition, level)}" if expr.condition else ""
            return f"[{self._fmt_expr(expr.element, level)} for {expr.var_name} in {self._fmt_expr(expr.iterable, level)}{cond}]"
        if isinstance(expr, DictExpr):
            if not expr.entries:
                return "{}"
            items = [f"{self._fmt_expr(e.key, level)}: {self._fmt_expr(e.value, level)}" for e in expr.entries]
            inline = "{" + ", ".join(items) + "}"
            if len(inline) <= 72 and "\n" not in inline:
                return inline
            pad = self._pad(level + 1)
            body = ",\n".join(
                f"{pad}{self._fmt_expr(e.key, level + 1)}: {self._fmt_expr(e.value, level + 1)}"
                for e in expr.entries
            )
            return f"{{\n{body},\n{self._pad(level)}}}"
        if isinstance(expr, UnaryExpr):
            sep = " " if expr.op == "not" else ""
            return f"{expr.op}{sep}{self._fmt_expr(expr.operand, level)}"
        if isinstance(expr, BinaryExpr):
            return f"({self._fmt_expr(expr.left, level)} {expr.op} {self._fmt_expr(expr.right, level)})"
        if isinstance(expr, TernaryExpr):
            return (
                f"{self._fmt_expr(expr.true_expr, level)} "
                f"if {self._fmt_expr(expr.condition, level)} "
                f"else {self._fmt_expr(expr.false_expr, level)}"
            )
        if isinstance(expr, CallExpr):
            callee = self._fmt_expr(expr.callee, level)
            args = ", ".join(self._fmt_arg(a, level) for a in expr.args)
            return f"{callee}({args})"
        if isinstance(expr, IndexExpr):
            return f"{self._fmt_expr(expr.target, level)}[{self._fmt_expr(expr.index, level)}]"
        if isinstance(expr, SliceExpr):
            start = self._fmt_expr(expr.start, level) if expr.start else ""
            stop = self._fmt_expr(expr.stop, level) if expr.stop else ""
            return f"{self._fmt_expr(expr.target, level)}[{start}:{stop}]"
        if isinstance(expr, MemberExpr):
            return f"{self._fmt_expr(expr.target, level)}.{expr.member}"
        if isinstance(expr, LambdaExpr):
            params = ", ".join(self._fmt_param(p) for p in expr.params)
            return f"fn({params}) => {self._fmt_expr(expr.body, level)}"
        raise TypeError(f"Unsupported AST expression node: {type(expr).__name__}")

    def _fmt_arg(self, arg: CallArg, level: int) -> str:
        val = self._fmt_expr(arg.value, level)
        return f"{arg.name} = {val}" if arg.name else val

