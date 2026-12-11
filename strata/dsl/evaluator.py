"""Deterministic evaluator for Strata build-file ASTs."""

from __future__ import annotations

import operator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

from strata.core.errors import EvalError, SourceSpan
from strata.core.types import ResourceSpec, RuleSpec, TargetId, TargetSpec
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
from strata.dsl.builtins import BuiltinFn, create_builtins
from strata.dsl.parser import parse_source

_BINARY_OPS: dict[str, Callable[[Any, Any], Any]] = {
    "+": operator.add,
    "-": operator.sub,
    "*": operator.mul,
    "/": operator.truediv,
    "%": operator.mod,
    "==": operator.eq,
    "!=": operator.ne,
    "<": operator.lt,
    "<=": operator.le,
    ">": operator.gt,
    ">=": operator.ge,
}


class _ReturnSignal(Exception):
    def __init__(self, value: Any) -> None:
        self.value = value


class _Environment:
    """Lexically scoped variable environment."""

    def __init__(self, parent: Optional[_Environment] = None) -> None:
        self.parent = parent
        self.values: dict[str, Any] = {}

    def define(self, name: str, value: Any) -> None:
        self.values[name] = value

    def get(self, name: str, span: SourceSpan) -> Any:
        if name in self.values:
            return self.values[name]
        if self.parent is not None:
            return self.parent.get(name, span)
        raise EvalError(f"Undefined identifier '{name}'", span=span)

    def assign(self, name: str, op: str, value: Any, span: SourceSpan) -> None:
        env: Optional[_Environment] = self
        while env is not None:
            if name in env.values:
                if op == "=":
                    env.values[name] = value
                elif op == "+=":
                    env.values[name] = env.values[name] + value
                else:
                    raise EvalError(f"Unsupported assignment operator '{op}'", span=span)
                return
            env = env.parent
        raise EvalError(f"Cannot assign to undeclared identifier '{name}' (use 'let {name} = ...')", span=span)


@dataclass(frozen=True, slots=True)
class _UserFunction:
    name: str
    params: tuple[ParamDecl, ...]
    body: BlockStmt | Expr
    closure: _Environment
    is_lambda: bool = False


@dataclass(frozen=True, slots=True)
class _ModuleNamespace:
    path: str
    exports: dict[str, Any]


@dataclass(frozen=True, slots=True)
class _RuleTemplate:
    spec: RuleSpec
    defaults: dict[str, Any]


@dataclass(slots=True)
class EvaluationResult:
    """Output produced by evaluating a workspace or single build file."""

    targets: dict[str, TargetSpec] = field(default_factory=dict)
    rules: dict[str, RuleSpec] = field(default_factory=dict)
    exports: dict[str, Any] = field(default_factory=dict)


class Evaluator:
    """Executes parsed BUILD.strata modules into normalized TargetSpec objects."""

    def __init__(
        self,
        workspace_root: Path,
        *,
        max_steps: int = 100_000,
        max_depth: int = 64,
    ) -> None:
        self.workspace_root = workspace_root.resolve()
        self.max_steps = max_steps
        self.max_depth = max_depth
        self._steps = 0
        self._depth = 0
        self._import_stack: list[Path] = []
        self._module_cache: dict[Path, dict[str, Any]] = {}
        self._source_cache: dict[str, str] = {}

    def evaluate_file(self, build_file: Path, package_name: Optional[str] = None) -> EvaluationResult:
        """Evaluate a BUILD.strata file in a package directory."""
        resolved = build_file.resolve()
        package_dir = resolved.parent
        if package_name is None:
            try:
                rel_pkg = package_dir.relative_to(self.workspace_root).as_posix()
                package_name = "" if rel_pkg == "." else rel_pkg
            except ValueError:
                package_name = ""

        source = resolved.read_text(encoding="utf-8")
        self._source_cache[str(resolved)] = source
        module = parse_source(source, str(resolved))
        return self.evaluate_module(module, package_dir=package_dir, package_name=package_name, source_file=str(resolved))

    def evaluate_module(
        self,
        module: ModuleNode,
        *,
        package_dir: Path,
        package_name: str = "",
        source_file: str = "<memory>",
    ) -> EvaluationResult:
        """Evaluate an already-parsed ModuleNode."""
        env = _Environment()
        builtins = create_builtins(package_dir, self.workspace_root, self._invoke_callable)
        for name, fn in builtins.items():
            env.define(name, fn)

        result = EvaluationResult()
        prev_ctx = getattr(self, "_current_context", None)
        self._current_context = {
            "package_dir": package_dir,
            "package_name": package_name,
            "source_file": source_file,
            "result": result,
        }
        try:
            self._exec_statements(
                module.statements,
                env,
                package_dir=package_dir,
                package_name=package_name,
                source_file=source_file,
                result=result,
            )
        finally:
            if prev_ctx is not None:
                self._current_context = prev_ctx
        result.exports = dict(env.values)
        return result

    def _tick(self, span: SourceSpan) -> None:
        self._steps += 1
        if self._steps > self.max_steps:
            raise EvalError(
                f"Build-file evaluation exceeded step budget ({self.max_steps} steps)",
                span=span,
                hint="Check for infinite loops or excessively large comprehensions in your BUILD.strata file.",
                source_text=self._source_cache.get(span.file),
            )

    def _exec_statements(
        self,
        statements: tuple[Stmt, ...],
        env: _Environment,
        *,
        package_dir: Path,
        package_name: str,
        source_file: str,
        result: EvaluationResult,
    ) -> None:
        for stmt in statements:
            self._exec_stmt(
                stmt,
                env,
                package_dir=package_dir,
                package_name=package_name,
                source_file=source_file,
                result=result,
            )

    def _exec_stmt(
        self,
        stmt: Stmt,
        env: _Environment,
        *,
        package_dir: Path,
        package_name: str,
        source_file: str,
        result: EvaluationResult,
    ) -> None:
        self._tick(stmt.span)
        if isinstance(stmt, LetStmt):
            val = self._eval_expr(stmt.value, env)
            env.define(stmt.name, val)
            return

        if isinstance(stmt, AssignStmt):
            val = self._eval_expr(stmt.value, env)
            env.assign(stmt.name, stmt.op, val, stmt.span)
            return

        if isinstance(stmt, ReturnStmt):
            val = self._eval_expr(stmt.value, env) if stmt.value is not None else None
            raise _ReturnSignal(val)

        if isinstance(stmt, ExprStmt):
            self._eval_expr(stmt.expr, env)
            return

        if isinstance(stmt, BlockStmt):
            inner = _Environment(env)
            self._exec_statements(
                stmt.statements,
                inner,
                package_dir=package_dir,
                package_name=package_name,
                source_file=source_file,
                result=result,
            )
            return

        if isinstance(stmt, IfStmt):
            cond = self._eval_expr(stmt.condition, env)
            if cond:
                self._exec_stmt(
                    stmt.then_block,
                    env,
                    package_dir=package_dir,
                    package_name=package_name,
                    source_file=source_file,
                    result=result,
                )
            elif stmt.else_branch is not None:
                self._exec_stmt(
                    stmt.else_branch,
                    env,
                    package_dir=package_dir,
                    package_name=package_name,
                    source_file=source_file,
                    result=result,
                )
            return

        if isinstance(stmt, ForStmt):
            iterable = self._eval_expr(stmt.iterable, env)
            if not isinstance(iterable, (list, tuple, str)):
                raise EvalError(
                    f"Cannot iterate over value of type '{type(iterable).__name__}'",
                    span=stmt.iterable.span,
                    source_text=self._source_cache.get(stmt.span.file),
                )
            for item in iterable:
                loop_env = _Environment(env)
                loop_env.define(stmt.var_name, item)
                self._exec_statements(
                    stmt.body.statements,
                    loop_env,
                    package_dir=package_dir,
                    package_name=package_name,
                    source_file=source_file,
                    result=result,
                )
            return

        if isinstance(stmt, FnDecl):
            fn_obj = _UserFunction(name=stmt.name, params=stmt.params, body=stmt.body, closure=env)
            env.define(stmt.name, fn_obj)
            return

        if isinstance(stmt, ImportStmt):
            self._exec_import(stmt, env, package_dir=package_dir)
            return

        if isinstance(stmt, RuleDecl):
            self._exec_rule_decl(stmt, env, package_name=package_name, source_file=source_file, result=result)
            return

        if isinstance(stmt, TargetDecl):
            fields = self._eval_fields(stmt.fields, env)
            self._register_target(
                name=stmt.name,
                fields=fields,
                span=stmt.span,
                package_name=package_name,
                source_file=source_file,
                result=result,
            )
            return

        raise EvalError(f"Unsupported statement node: {type(stmt).__name__}", span=stmt.span)

    def _exec_import(self, stmt: ImportStmt, env: _Environment, *, package_dir: Path) -> None:
        raw_path = stmt.path.strip()
        if raw_path.startswith("//"):
            target_path = (self.workspace_root / raw_path[2:]).resolve()
        else:
            target_path = (package_dir / raw_path).resolve()

        if not target_path.is_relative_to(self.workspace_root):
            raise EvalError(
                f"Import path escapes workspace root: {stmt.path!r}",
                span=stmt.span,
                source_text=self._source_cache.get(stmt.span.file),
            )
        if not target_path.is_file():
            raise EvalError(
                f"Imported build file not found: {target_path}",
                span=stmt.span,
                source_text=self._source_cache.get(stmt.span.file),
            )
        if target_path in self._import_stack:
            cycle = " -> ".join(str(p) for p in (*self._import_stack, target_path))
            raise EvalError(f"Cyclic import detected: {cycle}", span=stmt.span)

        if target_path in self._module_cache:
            exports = self._module_cache[target_path]
        else:
            self._import_stack.append(target_path)
            try:
                sub_res = self.evaluate_file(target_path)
                exports = {k: v for k, v in sub_res.exports.items() if not isinstance(v, BuiltinFn)}
                self._module_cache[target_path] = exports
            finally:
                self._import_stack.pop()

        if stmt.alias:
            env.define(stmt.alias, _ModuleNamespace(path=stmt.path, exports=exports))
        elif stmt.symbols:
            for sym in stmt.symbols:
                if sym not in exports:
                    raise EvalError(f"Symbol '{sym}' not exported by {stmt.path!r}", span=stmt.span)
                env.define(sym, exports[sym])
        else:
            for k, v in exports.items():
                env.define(k, v)

    def _exec_rule_decl(
        self,
        stmt: RuleDecl,
        env: _Environment,
        *,
        package_name: str,
        source_file: str,
        result: EvaluationResult,
    ) -> None:
        fields = self._eval_fields(stmt.fields, env)
        cmd = _coerce_str_tuple(fields.get("cmd", ()), "rule.cmd", stmt.span)
        env_pairs = _coerce_env_pairs(fields.get("env", {}), "rule.env", stmt.span)
        res = _coerce_resources(fields.get("resources", {}), stmt.span)
        spec = RuleSpec(
            name=stmt.name,
            command=cmd,
            env=env_pairs,
            resources=res,
            toolchain=str(fields["toolchain"]) if fields.get("toolchain") is not None else None,
            deterministic=bool(fields.get("deterministic", True)),
            doc=str(fields.get("doc", "")),
        )
        result.rules[stmt.name] = spec
        env.define(stmt.name, _RuleTemplate(spec=spec, defaults=fields))

    def _eval_fields(self, fields: tuple[FieldAssign, ...], env: _Environment) -> dict[str, Any]:
        evaluated: dict[str, Any] = {}
        for f in fields:
            evaluated[f.name] = self._eval_expr(f.value, env)
        return evaluated

    def _register_target(
        self,
        *,
        name: str,
        fields: dict[str, Any],
        span: SourceSpan,
        package_name: str,
        source_file: str,
        result: EvaluationResult,
        caller_span: Optional[SourceSpan] = None,
    ) -> TargetSpec:
        err_span = caller_span or span
        target_id = TargetId(package=package_name, name=name)
        canonical = target_id.canonical
        if canonical in result.targets:
            raise EvalError(f"Duplicate target declaration '{canonical}'", span=err_span)

        rule_obj = fields.get("rule")
        rule_spec: Optional[RuleSpec] = None
        if isinstance(rule_obj, _RuleTemplate):
            rule_spec = rule_obj.spec
        elif isinstance(rule_obj, RuleSpec):
            rule_spec = rule_obj
        elif isinstance(rule_obj, str):
            rule_spec = result.rules.get(rule_obj)
            if rule_spec is None:
                raise EvalError(f"Unknown rule '{rule_obj}' on target '{canonical}'", span=err_span)

        srcs = _coerce_str_tuple(fields.get("srcs", ()), "srcs", err_span)
        outs = _coerce_str_tuple(fields.get("outs", ()), "outs", err_span)
        raw_deps = _coerce_str_tuple(fields.get("deps", ()), "deps", err_span)
        deps = tuple(TargetId.parse(d, current_package=package_name) for d in raw_deps)

        raw_cmd = fields.get("cmd", rule_spec.command if rule_spec else ())
        cmd_tuple = _coerce_str_tuple(raw_cmd, "cmd", err_span)
        expanded_cmd = _expand_command_placeholders(
            cmd_tuple,
            name=name,
            package=package_name,
            srcs=srcs,
            outs=outs,
        )

        merged_env: dict[str, str] = {}
        if rule_spec is not None:
            merged_env.update(dict(rule_spec.env))
        if "env" in fields and fields["env"] is not None:
            merged_env.update(dict(_coerce_env_pairs(fields["env"], "env", err_span)))
        env_pairs = tuple(sorted(merged_env.items()))

        resources = _coerce_resources(
            fields.get("resources", {}),
            err_span,
            base=rule_spec.resources if rule_spec else None,
        )
        tools = _coerce_str_tuple(fields.get("tools", ()), "tools", err_span)
        tags = _coerce_str_tuple(fields.get("tags", ()), "tags", err_span)
        visibility = _coerce_str_tuple(fields.get("visibility", ("public",)), "visibility", err_span)

        spec = TargetSpec(
            id=target_id,
            rule_name=rule_spec.name if rule_spec else str(fields.get("rule_name", "custom")),
            srcs=srcs,
            outs=outs,
            deps=deps,
            command=expanded_cmd,
            env=env_pairs,
            tools=tools,
            tags=tags,
            resources=resources,
            cacheable=bool(fields.get("cacheable", True)),
            deterministic=bool(fields.get("deterministic", rule_spec.deterministic if rule_spec else True)),
            source_file=source_file,
            source_line=err_span.line,
            visibility=visibility,
        )
        result.targets[canonical] = spec
        return spec

    def _eval_expr(self, expr: Expr, env: _Environment) -> Any:
        self._tick(expr.span)
        if isinstance(expr, LiteralExpr):
            return expr.value
        if isinstance(expr, IdentExpr):
            return env.get(expr.name, expr.span)
        if isinstance(expr, ListExpr):
            return [self._eval_expr(el, env) for el in expr.elements]
        if isinstance(expr, ListCompExpr):
            iterable = self._eval_expr(expr.iterable, env)
            if not isinstance(iterable, (list, tuple, str)):
                raise EvalError(
                    f"Cannot comprehend over '{type(iterable).__name__}'",
                    span=expr.iterable.span,
                )
            out: list[Any] = []
            for item in iterable:
                comp_env = _Environment(env)
                comp_env.define(expr.var_name, item)
                if expr.condition is not None and not self._eval_expr(expr.condition, comp_env):
                    continue
                out.append(self._eval_expr(expr.element, comp_env))
            return out
        if isinstance(expr, DictExpr):
            out_dict: dict[Any, Any] = {}
            for entry in expr.entries:
                k = self._eval_expr(entry.key, env)
                v = self._eval_expr(entry.value, env)
                out_dict[k] = v
            return out_dict
        if isinstance(expr, UnaryExpr):
            val = self._eval_expr(expr.operand, env)
            if expr.op == "-":
                return -val
            if expr.op == "+":
                return +val
            if expr.op == "not":
                return not bool(val)
            raise EvalError(f"Unknown unary operator '{expr.op}'", span=expr.span)
        if isinstance(expr, BinaryExpr):
            if expr.op == "and":
                left = self._eval_expr(expr.left, env)
                return self._eval_expr(expr.right, env) if left else left
            if expr.op == "or":
                left = self._eval_expr(expr.left, env)
                return left if left else self._eval_expr(expr.right, env)
            left = self._eval_expr(expr.left, env)
            right = self._eval_expr(expr.right, env)
            if expr.op == "in":
                return left in right
            if expr.op == "not in":
                return left not in right
            op_fn = _BINARY_OPS.get(expr.op)
            if op_fn is None:
                raise EvalError(f"Unknown operator '{expr.op}'", span=expr.span)
            try:
                return op_fn(left, right)
            except Exception as exc:
                raise EvalError(f"Operator '{expr.op}' failed: {exc}", span=expr.span) from exc
        if isinstance(expr, TernaryExpr):
            cond = self._eval_expr(expr.condition, env)
            return self._eval_expr(expr.true_expr if cond else expr.false_expr, env)
        if isinstance(expr, LambdaExpr):
            return _UserFunction(name="<lambda>", params=expr.params, body=expr.body, closure=env, is_lambda=True)
        if isinstance(expr, IndexExpr):
            target = self._eval_expr(expr.target, env)
            idx = self._eval_expr(expr.index, env)
            try:
                return target[idx]
            except Exception as exc:
                raise EvalError(f"Index lookup failed: {exc}", span=expr.span) from exc
        if isinstance(expr, SliceExpr):
            target = self._eval_expr(expr.target, env)
            start = self._eval_expr(expr.start, env) if expr.start is not None else None
            stop = self._eval_expr(expr.stop, env) if expr.stop is not None else None
            try:
                return target[start:stop]
            except Exception as exc:
                raise EvalError(f"Slice failed: {exc}", span=expr.span) from exc
        if isinstance(expr, MemberExpr):
            target = self._eval_expr(expr.target, env)
            return self._resolve_member(target, expr.member, expr.span)
        if isinstance(expr, CallExpr):
            callee = self._eval_expr(expr.callee, env)
            pos_args: list[Any] = []
            kw_args: dict[str, Any] = {}
            for arg in expr.args:
                val = self._eval_expr(arg.value, env)
                if arg.name is None:
                    pos_args.append(val)
                else:
                    if arg.name in kw_args:
                        raise EvalError(f"Duplicate keyword argument '{arg.name}'", span=arg.span)
                    kw_args[arg.name] = val
            return self._invoke_callable(callee, pos_args, kw_args, expr.span)

        raise EvalError(f"Unsupported expression node: {type(expr).__name__}", span=expr.span)

    def _resolve_member(self, target: Any, member: str, span: SourceSpan) -> Any:
        if isinstance(target, _ModuleNamespace):
            if member not in target.exports:
                raise EvalError(f"Module '{target.path}' has no member '{member}'", span=span)
            return target.exports[member]

        if isinstance(target, str):
            str_methods = {
                "split": target.split,
                "join": target.join,
                "replace": target.replace,
                "startswith": target.startswith,
                "endswith": target.endswith,
                "strip": target.strip,
                "upper": target.upper,
                "lower": target.lower,
            }
            if member in str_methods:
                return BuiltinFn(f"str.{member}", str_methods[member])

        if isinstance(target, list):
            list_methods = {
                "append": target.append,
                "extend": target.extend,
                "copy": target.copy,
            }
            if member in list_methods:
                return BuiltinFn(f"list.{member}", list_methods[member])

        if isinstance(target, dict):
            if member in ("get", "keys", "values", "items", "copy"):
                fn_map = {
                    "get": target.get,
                    "keys": lambda: list(target.keys()),
                    "values": lambda: list(target.values()),
                    "items": lambda: [[k, v] for k, v in target.items()],
                    "copy": target.copy,
                }
                return BuiltinFn(f"dict.{member}", fn_map[member])
            if member in target:
                return target[member]

        raise EvalError(f"Object of type '{type(target).__name__}' has no attribute '{member}'", span=span)

    def _invoke_callable(self, callee: Any, args: list[Any], kwargs: dict[str, Any], span: SourceSpan) -> Any:
        if isinstance(callee, BuiltinFn):
            return callee(args, kwargs, span)

        if isinstance(callee, _RuleTemplate):
            if args:
                if len(args) > 1:
                    raise EvalError(f"Rule '{callee.spec.name}' accepts at most 1 positional argument (name)", span=span)
                if "name" in kwargs:
                    raise EvalError(f"Rule '{callee.spec.name}' received duplicate 'name'", span=span)
                kwargs = {"name": args[0], **kwargs}
            if "name" not in kwargs or not isinstance(kwargs["name"], str):
                raise EvalError(f"Rule '{callee.spec.name}' requires a string 'name' argument", span=span)
            merged = dict(callee.defaults)
            merged.update(kwargs)
            merged["rule"] = callee
            ctx = self._current_context
            return self._register_target(
                name=str(kwargs["name"]),
                fields=merged,
                span=span,
                package_name=ctx["package_name"],
                source_file=ctx["source_file"],
                result=ctx["result"],
                caller_span=span,
            )

        if isinstance(callee, _UserFunction):
            if self._depth >= self.max_depth:
                raise EvalError(f"Maximum function call depth ({self.max_depth}) exceeded", span=span)
            self._depth += 1
            try:
                fn_env = _Environment(callee.closure)
                self._bind_params(callee, args, kwargs, fn_env, span)
                if isinstance(callee.body, BlockStmt):
                    try:
                        ctx = self._current_context
                        self._exec_statements(
                            callee.body.statements,
                            fn_env,
                            package_dir=ctx["package_dir"],
                            package_name=ctx["package_name"],
                            source_file=ctx["source_file"],
                            result=ctx["result"],
                        )
                    except _ReturnSignal as ret:
                        return ret.value
                    return None
                return self._eval_expr(callee.body, fn_env)
            finally:
                self._depth -= 1

        raise EvalError(f"Object of type '{type(callee).__name__}' is not callable", span=span)

    def _bind_params(
        self,
        fn: _UserFunction,
        args: list[Any],
        kwargs: dict[str, Any],
        fn_env: _Environment,
        span: SourceSpan,
    ) -> None:
        if len(args) > len(fn.params):
            raise EvalError(
                f"Function '{fn.name}' takes at most {len(fn.params)} arguments, got {len(args)}",
                span=span,
            )
        remaining_kw = dict(kwargs)
        for idx, param in enumerate(fn.params):
            if idx < len(args):
                if param.name in remaining_kw:
                    raise EvalError(f"Multiple values for parameter '{param.name}'", span=span)
                fn_env.define(param.name, args[idx])
            elif param.name in remaining_kw:
                fn_env.define(param.name, remaining_kw.pop(param.name))
            elif param.default is not None:
                fn_env.define(param.name, self._eval_expr(param.default, fn.closure))
            else:
                raise EvalError(f"Missing required argument '{param.name}' in call to '{fn.name}'", span=span)
        if remaining_kw:
            unknown = ", ".join(sorted(remaining_kw))
            raise EvalError(f"Unexpected keyword argument(s) for '{fn.name}': {unknown}", span=span)




def _coerce_str_tuple(value: Any, field_name: str, span: SourceSpan) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, str):
        return (value,)
    if isinstance(value, (list, tuple)):
        return tuple(str(v) for v in value)
    raise EvalError(f"Field '{field_name}' must be a list of strings, got {type(value).__name__}", span=span)


def _coerce_env_pairs(value: Any, field_name: str, span: SourceSpan) -> tuple[tuple[str, str], ...]:
    if value is None:
        return ()
    if not isinstance(value, dict):
        raise EvalError(f"Field '{field_name}' must be a dict, got {type(value).__name__}", span=span)
    return tuple(sorted((str(k), str(v)) for k, v in value.items()))


def _coerce_resources(
    value: Any,
    span: SourceSpan,
    *,
    base: Optional[ResourceSpec] = None,
) -> ResourceSpec:
    defaults = base or ResourceSpec()
    if value is None:
        return defaults
    if not isinstance(value, dict):
        raise EvalError(f"Field 'resources' must be a dict, got {type(value).__name__}", span=span)
    try:
        return ResourceSpec(
            cpu_slots=int(value.get("cpu_slots", defaults.cpu_slots)),
            memory_mb=int(value.get("memory_mb", defaults.memory_mb)),
            timeout_seconds=float(value.get("timeout_seconds", defaults.timeout_seconds)),
            exclusive_lock=value.get("exclusive_lock", defaults.exclusive_lock),
            allow_undeclared_outputs=bool(value.get("allow_undeclared_outputs", defaults.allow_undeclared_outputs)),
        )
    except ValueError as exc:
        raise EvalError(f"Invalid resource specification: {exc}", span=span) from exc


def _expand_command_placeholders(
    cmd: tuple[str, ...],
    *,
    name: str,
    package: str,
    srcs: tuple[str, ...],
    outs: tuple[str, ...],
) -> tuple[str, ...]:
    replacements = {
        "{name}": name,
        "{package}": package,
        "{srcs}": " ".join(srcs),
        "{outs}": " ".join(outs),
        "{src0}": srcs[0] if srcs else "",
        "{out0}": outs[0] if outs else "",
    }
    expanded: list[str] = []
    for token in cmd:
        if token == "{srcs_args}":
            expanded.extend(srcs)
            continue
        if token == "{outs_args}":
            expanded.extend(outs)
            continue
        updated = token
        for placeholder, val in replacements.items():
            if placeholder in updated:
                updated = updated.replace(placeholder, val)
        expanded.append(updated)
    return tuple(expanded)


_IGNORED_DIRS = frozenset({".git", ".strata", "strata-out", "__pycache__", "node_modules", ".venv", "venv"})


def load_workspace_targets(
    workspace_root: Path,
    build_filename: str = "BUILD.strata",
) -> EvaluationResult:
    """Discover and evaluate all BUILD.strata files in a workspace."""
    root = workspace_root.resolve()
    evaluator = Evaluator(root)
    combined = EvaluationResult()

    build_files: list[Path] = []
    for dirpath, dirnames, filenames in _walk_filtered(root):
        if build_filename in filenames:
            build_files.append(dirpath / build_filename)

    build_files.sort()
    for bf in build_files:
        res = evaluator.evaluate_file(bf)
        for tid, spec in res.targets.items():
            if tid in combined.targets:
                raise EvalError(f"Duplicate target '{tid}' discovered across packages")
            combined.targets[tid] = spec
        combined.rules.update(res.rules)

    return combined


def _walk_filtered(root: Path) -> list[tuple[Path, list[str], list[str]]]:
    import os

    entries: list[tuple[Path, list[str], list[str]]] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in _IGNORED_DIRS and not d.startswith(".strata"))
        entries.append((Path(dirpath), dirnames, filenames))
    return entries
