"""Typed AST node definitions for the Strata build-file DSL."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional, Tuple

from strata.core.errors import SourceSpan


@dataclass(frozen=True, slots=True)
class AstNode:
    """Base node carrying source span metadata."""

    span: SourceSpan


# --- Expressions ---


@dataclass(frozen=True, slots=True)
class LiteralExpr(AstNode):
    value: object


@dataclass(frozen=True, slots=True)
class IdentExpr(AstNode):
    name: str


@dataclass(frozen=True, slots=True)
class ListExpr(AstNode):
    elements: Tuple[Expr, ...]


@dataclass(frozen=True, slots=True)
class ListCompExpr(AstNode):
    element: Expr
    var_name: str
    iterable: Expr
    condition: Optional[Expr] = None


@dataclass(frozen=True, slots=True)
class DictEntry(AstNode):
    key: Expr
    value: Expr


@dataclass(frozen=True, slots=True)
class DictExpr(AstNode):
    entries: Tuple[DictEntry, ...]


@dataclass(frozen=True, slots=True)
class UnaryExpr(AstNode):
    op: str
    operand: Expr


@dataclass(frozen=True, slots=True)
class BinaryExpr(AstNode):
    left: Expr
    op: str
    right: Expr


@dataclass(frozen=True, slots=True)
class TernaryExpr(AstNode):
    true_expr: Expr
    condition: Expr
    false_expr: Expr


@dataclass(frozen=True, slots=True)
class CallArg(AstNode):
    name: Optional[str]
    value: Expr


@dataclass(frozen=True, slots=True)
class CallExpr(AstNode):
    callee: Expr
    args: Tuple[CallArg, ...]


@dataclass(frozen=True, slots=True)
class IndexExpr(AstNode):
    target: Expr
    index: Expr


@dataclass(frozen=True, slots=True)
class SliceExpr(AstNode):
    target: Expr
    start: Optional[Expr]
    stop: Optional[Expr]


@dataclass(frozen=True, slots=True)
class MemberExpr(AstNode):
    target: Expr
    member: str


@dataclass(frozen=True, slots=True)
class ParamDecl(AstNode):
    name: str
    default: Optional[Expr] = None


@dataclass(frozen=True, slots=True)
class LambdaExpr(AstNode):
    params: Tuple[ParamDecl, ...]
    body: Expr


Expr = (
    LiteralExpr
    | IdentExpr
    | ListExpr
    | ListCompExpr
    | DictExpr
    | UnaryExpr
    | BinaryExpr
    | TernaryExpr
    | CallExpr
    | IndexExpr
    | SliceExpr
    | MemberExpr
    | LambdaExpr
)


# --- Statements & Top-level Declarations ---


@dataclass(frozen=True, slots=True)
class FieldAssign(AstNode):
    name: str
    value: Expr


@dataclass(frozen=True, slots=True)
class LetStmt(AstNode):
    name: str
    value: Expr


@dataclass(frozen=True, slots=True)
class AssignStmt(AstNode):
    name: str
    op: str  # "=" or "+="
    value: Expr


@dataclass(frozen=True, slots=True)
class ReturnStmt(AstNode):
    value: Optional[Expr]


@dataclass(frozen=True, slots=True)
class ExprStmt(AstNode):
    expr: Expr


@dataclass(frozen=True, slots=True)
class BlockStmt(AstNode):
    statements: Tuple[Stmt, ...]


@dataclass(frozen=True, slots=True)
class IfStmt(AstNode):
    condition: Expr
    then_block: BlockStmt
    else_branch: Optional[BlockStmt | IfStmt] = None


@dataclass(frozen=True, slots=True)
class ForStmt(AstNode):
    var_name: str
    iterable: Expr
    body: BlockStmt


@dataclass(frozen=True, slots=True)
class FnDecl(AstNode):
    name: str
    params: Tuple[ParamDecl, ...]
    body: BlockStmt


@dataclass(frozen=True, slots=True)
class ImportStmt(AstNode):
    path: str
    alias: Optional[str] = None
    symbols: Tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class RuleDecl(AstNode):
    name: str
    fields: Tuple[FieldAssign, ...]


@dataclass(frozen=True, slots=True)
class TargetDecl(AstNode):
    name: str
    fields: Tuple[FieldAssign, ...]


Stmt = (
    LetStmt
    | AssignStmt
    | ReturnStmt
    | ExprStmt
    | BlockStmt
    | IfStmt
    | ForStmt
    | FnDecl
    | ImportStmt
    | RuleDecl
    | TargetDecl
)


@dataclass(frozen=True, slots=True)
class ModuleNode(AstNode):
    statements: Tuple[Stmt, ...]

