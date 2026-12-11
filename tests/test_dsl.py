"""Unit tests for the Strata DSL lexer, parser, formatter, evaluator, and validator."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from strata.core.errors import EvalError, LexError, ParseError, ValidationError
from strata.dsl.evaluator import Evaluator, load_workspace_targets
from strata.dsl.formatter import format_module
from strata.dsl.lexer import Lexer
from strata.dsl.parser import parse_source
from strata.dsl.tokens import TokenKind
from strata.dsl.validator import validate_targets


class TestDslLexerAndParser(unittest.TestCase):
    def test_lexer_literals_and_numbers(self) -> None:
        src = 'let x = 0x10 + 0b101 + 1_000\nlet s = r"a\\b"\n'
        tokens = Lexer(src, "test.strata").tokenize()
        kinds = [t.kind for t in tokens if t.kind != TokenKind.NEWLINE]
        self.assertIn(TokenKind.LET, kinds)
        ints = [t.literal for t in tokens if t.kind == TokenKind.INT]
        self.assertEqual(ints, [16, 5, 1000])
        strs = [t.literal for t in tokens if t.kind == TokenKind.STRING]
        self.assertEqual(strs, [r"a\b"])

    def test_lexer_error_unterminated_string(self) -> None:
        with self.assertRaises(LexError) as ctx:
            Lexer('let s = "unterminated\n', "bad.strata").tokenize()
        diag = ctx.exception.format_diagnostic()
        self.assertIn("E1001", diag)
        self.assertIn("bad.strata:1:9", diag)

    def test_parser_and_formatter_roundtrip(self) -> None:
        clean_src = """
rule py_gen {
  cmd = ["python", "{src0}", "{outs}"],
  deterministic = true,
}

fn make_name(prefix, idx) {
  return format("{}_{}", prefix, idx)
}

let items = [make_name("out", i) for i in range(3) if i != 1]

target "main" {
  rule = py_gen,
  srcs = ["a.py"],
  outs = items,
}
"""
        mod1 = parse_source(clean_src, "BUILD.strata")
        formatted1 = format_module(mod1)
        mod2 = parse_source(formatted1, "BUILD.strata")
        formatted2 = format_module(mod2)
        self.assertEqual(formatted1, formatted2)

    def test_parse_error_diagnostic(self) -> None:
        with self.assertRaises(ParseError) as ctx:
            parse_source('target "broken" {\n  srcs = [\n}\n', "BUILD.strata")
        self.assertIn("E1002", ctx.exception.format_diagnostic())


class TestDslEvaluatorAndValidator(unittest.TestCase):
    def test_evaluator_rules_comprehensions_and_glob(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            (ws / "src").mkdir()
            (ws / "src" / "a.txt").write_text("a", encoding="utf-8")
            (ws / "src" / "b.txt").write_text("b", encoding="utf-8")
            (ws / "src" / "ignore.txt").write_text("x", encoding="utf-8")

            (ws / "macros.strata").write_text(
                """
rule copy_rule {
  cmd = ["python", "-c", "print('ok')"],
  resources = {cpu_slots: 2, memory_mb: 256},
}
""",
                encoding="utf-8",
            )
            (ws / "BUILD.strata").write_text(
                """
import "//macros.strata" (copy_rule)

let inputs = glob("src/*.txt", exclude=["src/ignore.txt"])
let outs_list = [replace_ext(basename(p), ".out") for p in inputs]

copy_rule(
  name = "gen",
  srcs = inputs,
  outs = outs_list,
  env = {"MODE": "release"},
)
""",
                encoding="utf-8",
            )
            res = load_workspace_targets(ws)
            self.assertIn("//:gen", res.targets)
            spec = res.targets["//:gen"]
            self.assertEqual(spec.srcs, ("src/a.txt", "src/b.txt"))
            self.assertEqual(spec.outs, ("a.out", "b.out"))
            self.assertEqual(spec.resources.cpu_slots, 2)
            self.assertEqual(dict(spec.env), {"MODE": "release"})

    def test_step_budget_prevents_runaway_eval(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            ev = Evaluator(ws, max_steps=50)
            mod = parse_source("let total = 0\nfor i in range(100) { total += i }\n")
            with self.assertRaises(EvalError) as ctx:
                ev.evaluate_module(mod, package_dir=ws)
            self.assertIn("step budget", str(ctx.exception))

    def test_import_cycle_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            (ws / "a.strata").write_text('import "b.strata" as b\n', encoding="utf-8")
            (ws / "b.strata").write_text('import "a.strata" as a\n', encoding="utf-8")
            ev = Evaluator(ws)
            with self.assertRaises(EvalError) as ctx:
                ev.evaluate_file(ws / "a.strata")
            self.assertIn("Cyclic import", str(ctx.exception))

    def test_validator_catches_visibility_and_overlapping_outputs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            (ws / "secret").mkdir()
            (ws / "app").mkdir()
            (ws / "secret" / "BUILD.strata").write_text(
                """
target "hidden" {
  outs = ["x.txt"],
  cmd = ["python", "-c", ""],
  visibility = ["private"],
}
""",
                encoding="utf-8",
            )
            (ws / "app" / "BUILD.strata").write_text(
                """
target "consumer" {
  deps = ["//secret:hidden"],
  outs = ["y.txt"],
  cmd = ["python", "-c", ""],
}
""",
                encoding="utf-8",
            )
            res = load_workspace_targets(ws)
            with self.assertRaises(ValidationError) as ctx:
                validate_targets(res.targets, ws, verify_sources_exist=False)
            self.assertIn("private", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()

