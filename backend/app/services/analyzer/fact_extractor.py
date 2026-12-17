"""Deterministic Python AST fact extractor for fact-checking viva answers."""

from __future__ import annotations

import ast
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

from app.services.ingestion.repo_ingestor import IngestedFile, IngestedRepository


class FactKind(str, Enum):
    CALL = "call"
    ASYNC = "async"
    RAISE = "raise"
    EXCEPT = "except"
    EARLY_RETURN = "early_return"
    CHECK = "check"
    SIGNATURE = "signature"


@dataclass(frozen=True, slots=True)
class CodeFact:
    """Single verifiable AST fact extracted deterministically from Python source."""

    fact_id: str
    module: str
    file_path: str
    function_name: str
    kind: FactKind
    value: dict[str, Any]
    start_line: int
    end_line: int
    sentence: str


@dataclass(frozen=True, slots=True)
class FunctionFactProfile:
    """Complete verified AST fact profile for one Python function or method."""

    module: str
    file_path: str
    function_name: str
    start_line: int
    end_line: int
    plain_english_summary: str
    facts: list[CodeFact] = field(default_factory=list)


def _call_name(call: ast.Call) -> str:
    if isinstance(call.func, ast.Name):
        return call.func.id
    if isinstance(call.func, ast.Attribute):
        if isinstance(call.func.value, ast.Name):
            return f"{call.func.value.id}.{call.func.attr}"
        return call.func.attr
    return ast.unparse(call.func)


def _exc_name(exc: ast.expr | None) -> str:
    if exc is None:
        return "re-raised exception"
    if isinstance(exc, ast.Call):
        return _call_name(exc)
    if isinstance(exc, ast.Name):
        return exc.id
    return ast.unparse(exc)


def _extract_signature_value(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> dict[str, Any]:
    positional = [*fn.args.posonlyargs, *fn.args.args]
    num_pos = len(positional)
    num_defaults = len(fn.args.defaults)
    first_default_idx = num_pos - num_defaults

    params: list[dict[str, str | None]] = []
    for idx, arg in enumerate(positional):
        default_str: str | None = None
        if idx >= first_default_idx:
            default_str = ast.unparse(fn.args.defaults[idx - first_default_idx])
        params.append({"name": arg.arg, "default": default_str})

    for kwarg, default in zip(fn.args.kwonlyargs, fn.args.kw_defaults):
        params.append(
            {
                "name": kwarg.arg,
                "default": ast.unparse(default) if default is not None else None,
            }
        )

    decorators = [ast.unparse(dec) for dec in fn.decorator_list]
    return {"params": params, "decorators": decorators}


def _extract_facts_for_function(
    fn: ast.FunctionDef | ast.AsyncFunctionDef,
    *,
    file_path: str,
    function_name: str,
    module: str,
    fact_counter: list[int],
) -> FunctionFactProfile:
    decorator_lines = [dec.lineno for dec in fn.decorator_list]
    start_line = max(1, min([fn.lineno, *decorator_lines]))
    end_line = fn.end_lineno or fn.lineno
    facts: list[CodeFact] = []

    def add_fact(
        kind: FactKind,
        value: dict[str, Any],
        f_start: int,
        f_end: int,
        sentence: str,
    ) -> None:
        fact_counter[0] += 1
        facts.append(
            CodeFact(
                fact_id=f"fact_{fact_counter[0]}",
                module=module,
                file_path=file_path,
                function_name=function_name,
                kind=kind,
                value=value,
                start_line=f_start,
                end_line=max(f_start, f_end),
                sentence=sentence,
            )
        )

    # 1. Signature fact
    sig_val = _extract_signature_value(fn)
    param_desc = ", ".join(
        f"{p['name']} (defaults to {p['default']})" if p["default"] is not None else str(p["name"])
        for p in sig_val["params"]
    )
    sig_sentence = (
        f"Function `{function_name}` takes parameters: {param_desc}."
        if param_desc
        else f"Function `{function_name}` takes no parameters."
    )
    if sig_val["decorators"]:
        sig_sentence += f" Decorated with {', '.join(sig_val['decorators'])}."
    add_fact(FactKind.SIGNATURE, sig_val, fn.lineno, fn.lineno, sig_sentence)

    # 2. Async fact
    is_async = isinstance(fn, ast.AsyncFunctionDef)
    add_fact(
        FactKind.ASYNC,
        {"is_async": is_async},
        fn.lineno,
        fn.lineno,
        f"Function `{function_name}` is {'async' if is_async else 'synchronous (not async)'}.",
    )

    # Walk statements inside function body (skipping nested function/class defs).
    check_order = 0
    terminal_stmt = fn.body[-1] if fn.body else None

    def walk_block(stmts: list[ast.stmt], enclosing_if: tuple[str, int] | None = None) -> None:
        nonlocal check_order
        for stmt in stmts:
            if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                continue

            if isinstance(stmt, ast.If):
                check_order += 1
                cond_src = ast.unparse(stmt.test)
                c_line = stmt.lineno
                add_fact(
                    FactKind.CHECK,
                    {"condition": cond_src, "order": check_order, "line": c_line},
                    c_line,
                    c_line,
                    f"Checks `{cond_src}` at line {c_line} (check #{check_order}).",
                )
                walk_expressions(stmt.test)
                walk_block(stmt.body, enclosing_if=(cond_src, c_line))
                walk_block(stmt.orelse, enclosing_if=enclosing_if)
                continue

            if isinstance(stmt, ast.Raise):
                exc_type = _exc_name(stmt.exc)
                r_line = stmt.lineno
                f_start = enclosing_if[1] if enclosing_if is not None else r_line
                cond_text = enclosing_if[0] if enclosing_if is not None else None
                sentence = (
                    f"Raises `{exc_type}` when `{cond_text}` at lines {f_start}-{r_line}."
                    if cond_text
                    else f"Raises `{exc_type}` at line {r_line}."
                )
                add_fact(
                    FactKind.RAISE,
                    {
                        "type": exc_type,
                        "line": r_line,
                        "condition": cond_text,
                        "condition_line": enclosing_if[1] if enclosing_if else None,
                    },
                    f_start,
                    r_line,
                    sentence,
                )
                if stmt.exc is not None:
                    walk_expressions(stmt.exc)
                continue

            if isinstance(stmt, ast.Return):
                is_terminal = stmt is terminal_stmt and enclosing_if is None
                if not is_terminal:
                    r_line = stmt.lineno
                    f_start = enclosing_if[1] if enclosing_if is not None else r_line
                    cond_text = enclosing_if[0] if enclosing_if is not None else "always"
                    add_fact(
                        FactKind.EARLY_RETURN,
                        {"condition": cond_text, "line": r_line},
                        f_start,
                        r_line,
                        f"Returns early when `{cond_text}` at line {r_line}.",
                    )
                if stmt.value is not None:
                    walk_expressions(stmt.value)
                continue

            if isinstance(stmt, ast.Try):
                walk_block(stmt.body, enclosing_if=enclosing_if)
                for handler in stmt.handlers:
                    if handler.type is None:
                        exc_types = ["Exception"]
                    elif isinstance(handler.type, ast.Tuple):
                        exc_types = [_exc_name(elt) for elt in handler.type.elts]
                    else:
                        exc_types = [_exc_name(handler.type)]
                    h_line = handler.lineno
                    add_fact(
                        FactKind.EXCEPT,
                        {"types": exc_types, "line": h_line},
                        h_line,
                        h_line,
                        f"Catches {', '.join(exc_types)} at line {h_line}.",
                    )
                    walk_block(handler.body, enclosing_if=enclosing_if)
                walk_block(stmt.orelse, enclosing_if=enclosing_if)
                walk_block(stmt.finalbody, enclosing_if=enclosing_if)
                continue

            if isinstance(stmt, (ast.For, ast.AsyncFor, ast.While)):
                if isinstance(stmt, ast.While):
                    check_order += 1
                    cond_src = ast.unparse(stmt.test)
                    add_fact(
                        FactKind.CHECK,
                        {"condition": cond_src, "order": check_order, "line": stmt.lineno},
                        stmt.lineno,
                        stmt.lineno,
                        f"Loops while `{cond_src}` at line {stmt.lineno} (check #{check_order}).",
                    )
                    walk_expressions(stmt.test)
                else:
                    walk_expressions(stmt.iter)
                walk_block(stmt.body, enclosing_if=enclosing_if)
                walk_block(stmt.orelse, enclosing_if=enclosing_if)
                continue

            if isinstance(stmt, (ast.With, ast.AsyncWith)):
                for item in stmt.items:
                    walk_expressions(item.context_expr)
                walk_block(stmt.body, enclosing_if=enclosing_if)
                continue

            # Generic statement (Assign, Expr, Assert, etc.)
            walk_expressions(stmt)

    def walk_expressions(node: ast.AST) -> None:
        for child in ast.walk(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                continue
            if isinstance(child, ast.Call):
                name = _call_name(child)
                c_line = child.lineno
                add_fact(
                    FactKind.CALL,
                    {"name": name, "line": c_line},
                    c_line,
                    c_line,
                    f"Calls `{name}` at line {c_line}.",
                )

    walk_block(fn.body)

    summary = _build_plain_english_summary(function_name, facts)
    return FunctionFactProfile(
        module=module,
        file_path=file_path,
        function_name=function_name,
        start_line=start_line,
        end_line=end_line,
        plain_english_summary=summary,
        facts=facts,
    )


def _build_plain_english_summary(function_name: str, facts: list[CodeFact]) -> str:
    checks = [f.value["condition"] for f in facts if f.kind == FactKind.CHECK]
    raises = [f.value["type"] for f in facts if f.kind == FactKind.RAISE]
    calls = [f.value["name"] for f in facts if f.kind == FactKind.CALL]
    excepts = [t for f in facts if f.kind == FactKind.EXCEPT for t in f.value.get("types", [])]

    parts = [f"`{function_name}`"]
    if checks:
        parts.append(f"checks {', '.join(checks[:2])}")
    if raises:
        parts.append(f"can raise {', '.join(dict.fromkeys(raises))}")
    if excepts:
        parts.append(f"catches {', '.join(dict.fromkeys(excepts))}")
    if calls:
        parts.append(f"calls {', '.join(list(dict.fromkeys(calls))[:3])}")
    if len(parts) == 1:
        return f"Function `{function_name}` executes sequentially without branches or error handlers."
    return ", ".join(parts) + "."


def extract_facts_from_python_source(
    source: str,
    *,
    file_path: str,
    module: str | None = None,
) -> list[FunctionFactProfile]:
    """Extract AST fact profiles for all top-level functions and class methods in Python source."""
    if not source.strip():
        return []
    try:
        tree = ast.parse(source, filename=file_path)
    except (SyntaxError, ValueError):
        return []

    mod_name = module or file_path
    counter = [0]
    profiles: list[FunctionFactProfile] = []

    for stmt in tree.body:
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
            profiles.append(
                _extract_facts_for_function(
                    stmt,
                    file_path=file_path,
                    function_name=stmt.name,
                    module=mod_name,
                    fact_counter=counter,
                )
            )
        elif isinstance(stmt, ast.ClassDef):
            for child in stmt.body:
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    profiles.append(
                        _extract_facts_for_function(
                            child,
                            file_path=file_path,
                            function_name=f"{stmt.name}.{child.name}",
                            module=mod_name,
                            fact_counter=counter,
                        )
                    )
    return profiles


def extract_repository_facts(
    ingested: IngestedRepository,
) -> tuple[dict[tuple[str, str], FunctionFactProfile], list[str]]:
    """Build fact profiles keyed by `(file_path, function_name)` plus repo vocabulary list."""
    profiles: dict[tuple[str, str], FunctionFactProfile] = {}
    vocab: list[str] = []
    seen_vocab: set[str] = set()

    def add_vocab(word: str) -> None:
        cleaned = word.strip()
        if cleaned and cleaned not in seen_vocab:
            seen_vocab.add(cleaned)
            vocab.append(cleaned)

    for item in ingested.files:
        if not item.relative_path.lower().endswith(".py"):
            continue
        try:
            tree = ast.parse(item.content, filename=item.relative_path)
        except (SyntaxError, ValueError):
            continue

        # Collect imports and symbols for Whisper repo-aware prompt (Section 6.2)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    add_vocab(alias.name.split(".")[0])
            elif isinstance(node, ast.ImportFrom):
                if node.module:
                    add_vocab(node.module.split(".")[0])
                for alias in node.names:
                    add_vocab(alias.name)
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                add_vocab(node.name)

        for profile in extract_facts_from_python_source(item.content, file_path=item.relative_path):
            profiles[(profile.file_path, profile.function_name)] = profile
            for fact in profile.facts:
                if fact.kind == FactKind.CALL:
                    add_vocab(str(fact.value.get("name", "")))
                elif fact.kind == FactKind.RAISE:
                    add_vocab(str(fact.value.get("type", "")))
                elif fact.kind == FactKind.EXCEPT:
                    for exc_t in fact.value.get("types", []):
                        add_vocab(str(exc_t))

    return profiles, vocab
