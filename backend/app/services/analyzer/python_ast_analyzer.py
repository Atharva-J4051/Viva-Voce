"""Deterministic Python AST-based repository analyzer for VivaVoce AI.

Inspects in-memory text contents from `IngestedRepository` without executing
submitted repository code or accessing the server filesystem.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass
from pathlib import PurePosixPath

from app.services.ingestion.repo_ingestor import IngestedFile, IngestedRepository
from app.services.viva.models import (
    CodeHotspot,
    CognitiveTier,
    RepoAnalysisOutput,
    SymbolType,
)

_MAX_FUNCTION_SNIPPET_LINES = 80
_MAX_CLASS_SNIPPET_LINES = 40
_DEFAULT_MAX_HOTSPOTS = 20

_BRANCH_NODES = (
    ast.If,
    ast.For,
    ast.AsyncFor,
    ast.While,
    ast.Try,
    ast.ExceptHandler,
    ast.With,
    ast.AsyncWith,
    ast.BoolOp,
    ast.IfExp,
)
if hasattr(ast, "Match"):
    _BRANCH_NODES = (*_BRANCH_NODES, ast.Match)  # type: ignore[assignment]

_NESTING_NODES = (
    ast.If,
    ast.For,
    ast.AsyncFor,
    ast.While,
    ast.Try,
    ast.With,
    ast.AsyncWith,
)
if hasattr(ast, "Match"):
    _NESTING_NODES = (*_NESTING_NODES, ast.Match)  # type: ignore[assignment]


@dataclass(slots=True)
class _ExtractedSymbol:
    file_path: str
    symbol_name: str
    short_name: str
    class_name: str | None
    symbol_type: SymbolType
    signature: str
    start_line: int
    end_line: int
    line_count: int
    snippet: str
    branch_count: int
    max_nesting: int
    error_handling_count: int
    arg_count: int
    raw_calls: list[str]
    internal_dependencies: list[str]
    fan_in: int = 0


def _format_arguments(args: ast.arguments) -> str:
    parts: list[str] = []

    positional = [*args.posonlyargs, *args.args]
    num_pos = len(positional)
    num_defaults = len(args.defaults)
    first_default_idx = num_pos - num_defaults

    for idx, arg in enumerate(positional):
        piece = arg.arg
        if arg.annotation is not None:
            piece += f": {ast.unparse(arg.annotation)}"
        if idx >= first_default_idx:
            default_expr = args.defaults[idx - first_default_idx]
            piece += f" = {ast.unparse(default_expr)}"
        parts.append(piece)
        if args.posonlyargs and idx == len(args.posonlyargs) - 1:
            parts.append("/")

    if args.vararg is not None:
        vararg_str = f"*{args.vararg.arg}"
        if args.vararg.annotation is not None:
            vararg_str += f": {ast.unparse(args.vararg.annotation)}"
        parts.append(vararg_str)
    elif args.kwonlyargs:
        parts.append("*")

    for kwarg, default in zip(args.kwonlyargs, args.kw_defaults):
        piece = kwarg.arg
        if kwarg.annotation is not None:
            piece += f": {ast.unparse(kwarg.annotation)}"
        if default is not None:
            piece += f" = {ast.unparse(default)}"
        parts.append(piece)

    if args.kwarg is not None:
        kwarg_str = f"**{args.kwarg.arg}"
        if args.kwarg.annotation is not None:
            kwarg_str += f": {ast.unparse(args.kwarg.annotation)}"
        parts.append(kwarg_str)

    return ", ".join(parts)


def _build_function_signature(node: ast.FunctionDef | ast.AsyncFunctionDef) -> str:
    prefix = "async def" if isinstance(node, ast.AsyncFunctionDef) else "def"
    params = _format_arguments(node.args)
    ret = f" -> {ast.unparse(node.returns)}" if node.returns is not None else ""
    return f"{prefix} {node.name}({params}){ret}:"


def _build_class_signature(node: ast.ClassDef) -> str:
    if not node.bases and not node.keywords:
        return f"class {node.name}:"
    bases = [ast.unparse(base) for base in node.bases]
    keywords = [f"{kw.arg}={ast.unparse(kw.value)}" if kw.arg else f"**{ast.unparse(kw.value)}" for kw in node.keywords]
    joined = ", ".join([*bases, *keywords])
    return f"class {node.name}({joined}):"


def _compute_metrics(
    node: ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef,
) -> tuple[int, int, int, list[str]]:
    branch_count = 0
    error_handling_count = 0
    raw_calls: list[str] = []

    def _walk(current: ast.AST, depth: int) -> int:
        nonlocal branch_count, error_handling_count
        max_depth = depth

        if current is not node and isinstance(current, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            if isinstance(node, ast.ClassDef):
                # Do not double-count method internals into the class header metrics beyond nesting=1.
                return max_depth

        if isinstance(current, _BRANCH_NODES):
            branch_count += 1
        elif isinstance(current, (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
            branch_count += sum(len(gen.ifs) for gen in current.generators)

        if isinstance(current, (ast.Raise, ast.Try, ast.ExceptHandler, ast.Assert)):
            error_handling_count += 1
        elif isinstance(current, ast.Compare):
            error_handling_count += 1

        if isinstance(current, ast.Call):
            if isinstance(current.func, ast.Name):
                raw_calls.append(current.func.id)
            elif isinstance(current.func, ast.Attribute):
                if isinstance(current.func.value, ast.Name):
                    raw_calls.append(f"{current.func.value.id}.{current.func.attr}")
                else:
                    raw_calls.append(current.func.attr)

        next_depth = depth + 1 if current is not node and isinstance(current, _NESTING_NODES) else depth
        for child in ast.iter_child_nodes(current):
            child_depth = _walk(child, next_depth)
            if child_depth > max_depth:
                max_depth = child_depth
        return max_depth

    max_nesting = _walk(node, 0)
    return branch_count, max_nesting, error_handling_count, list(dict.fromkeys(raw_calls))


def _extract_node_lines(
    node: ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef,
    lines: list[str],
    *,
    max_lines: int,
) -> tuple[int, int, str] | None:
    if not lines:
        return None
    decorator_lines = [dec.lineno for dec in node.decorator_list]
    start_line = max(1, min([node.lineno, *decorator_lines]))
    raw_end = node.end_lineno or node.lineno
    end_line = min(len(lines), raw_end, start_line + max_lines - 1)
    while end_line > start_line and not lines[end_line - 1].strip():
        end_line -= 1
    if end_line < start_line:
        return None
    snippet = "\n".join(lines[start_line - 1 : end_line])
    if not snippet.strip():
        return None
    return start_line, end_line, snippet


def _extract_symbols_from_file(file: IngestedFile) -> tuple[list[_ExtractedSymbol], str | None]:
    if not file.content.strip():
        return [], None

    try:
        tree = ast.parse(file.content, filename=file.relative_path)
    except (SyntaxError, ValueError) as exc:
        line_hint = f"line {exc.lineno}" if isinstance(exc, SyntaxError) and exc.lineno else "unknown line"
        return [], f"Skipped `{file.relative_path}` due to Python syntax error at {line_hint}."

    lines = file.content.splitlines()
    line_count = len(lines)
    if line_count == 0:
        return [], None

    extracted: list[_ExtractedSymbol] = []

    for stmt in tree.body:
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
            span = _extract_node_lines(stmt, lines, max_lines=_MAX_FUNCTION_SNIPPET_LINES)
            if span is None:
                continue
            start_line, end_line, snippet = span
            branch_count, max_nesting, err_count, raw_calls = _compute_metrics(stmt)
            arg_count = len(stmt.args.posonlyargs) + len(stmt.args.args) + len(stmt.args.kwonlyargs)
            extracted.append(
                _ExtractedSymbol(
                    file_path=file.relative_path,
                    symbol_name=stmt.name,
                    short_name=stmt.name,
                    class_name=None,
                    symbol_type=SymbolType.FUNCTION,
                    signature=_build_function_signature(stmt),
                    start_line=start_line,
                    end_line=end_line,
                    line_count=line_count,
                    snippet=snippet,
                    branch_count=branch_count,
                    max_nesting=max_nesting,
                    error_handling_count=err_count,
                    arg_count=arg_count,
                    raw_calls=raw_calls,
                    internal_dependencies=[],
                )
            )
        elif isinstance(stmt, ast.ClassDef):
            class_span = _extract_node_lines(stmt, lines, max_lines=_MAX_CLASS_SNIPPET_LINES)
            if class_span is not None:
                c_start, c_end, c_snippet = class_span
                c_branches, c_nesting, c_errs, c_calls = _compute_metrics(stmt)
                extracted.append(
                    _ExtractedSymbol(
                        file_path=file.relative_path,
                        symbol_name=stmt.name,
                        short_name=stmt.name,
                        class_name=stmt.name,
                        symbol_type=SymbolType.CLASS,
                        signature=_build_class_signature(stmt),
                        start_line=c_start,
                        end_line=c_end,
                        line_count=line_count,
                        snippet=c_snippet,
                        branch_count=c_branches,
                        max_nesting=c_nesting,
                        error_handling_count=c_errs,
                        arg_count=0,
                        raw_calls=c_calls,
                        internal_dependencies=[],
                    )
                )

            for child in stmt.body:
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    m_span = _extract_node_lines(child, lines, max_lines=_MAX_FUNCTION_SNIPPET_LINES)
                    if m_span is None:
                        continue
                    m_start, m_end, m_snippet = m_span
                    m_branches, m_nesting, m_errs, m_calls = _compute_metrics(child)
                    non_self_args = [
                        a for a in (*child.args.posonlyargs, *child.args.args, *child.args.kwonlyargs)
                        if a.arg not in {"self", "cls"}
                    ]
                    extracted.append(
                        _ExtractedSymbol(
                            file_path=file.relative_path,
                            symbol_name=f"{stmt.name}.{child.name}",
                            short_name=child.name,
                            class_name=stmt.name,
                            symbol_type=SymbolType.METHOD,
                            signature=_build_function_signature(child),
                            start_line=m_start,
                            end_line=m_end,
                            line_count=line_count,
                            snippet=m_snippet,
                            branch_count=m_branches,
                            max_nesting=m_nesting,
                            error_handling_count=m_errs,
                            arg_count=len(non_self_args),
                            raw_calls=m_calls,
                            internal_dependencies=[],
                        )
                    )

    return extracted, None


def _resolve_internal_dependencies(symbols: list[_ExtractedSymbol]) -> None:
    """Resolve calls between extracted functions/methods/classes without false positives."""
    by_file_and_name: dict[tuple[str, str], _ExtractedSymbol] = {
        (sym.file_path, sym.symbol_name): sym for sym in symbols
    }
    top_level_by_name: dict[str, list[_ExtractedSymbol]] = {}
    all_by_symbol_name: dict[str, list[_ExtractedSymbol]] = {}
    for sym in symbols:
        all_by_symbol_name.setdefault(sym.symbol_name, []).append(sym)
        if sym.symbol_type in {SymbolType.FUNCTION, SymbolType.CLASS}:
            top_level_by_name.setdefault(sym.short_name, []).append(sym)

    for caller in symbols:
        resolved: list[str] = []
        for raw_call in caller.raw_calls:
            target: _ExtractedSymbol | None = None

            if "." in raw_call:
                prefix, attr = raw_call.split(".", 1)
                if caller.class_name and prefix in {"self", "cls"}:
                    target = by_file_and_name.get(
                        (caller.file_path, f"{caller.class_name}.{attr}")
                    )
                elif raw_call in all_by_symbol_name and len(all_by_symbol_name[raw_call]) == 1:
                    target = all_by_symbol_name[raw_call][0]
                else:
                    module_matches = [
                        sym
                        for sym in top_level_by_name.get(attr, [])
                        if PurePosixPath(sym.file_path).stem == prefix
                    ]
                    if len(module_matches) == 1:
                        target = module_matches[0]
            else:
                same_file_candidate = by_file_and_name.get((caller.file_path, raw_call))
                if same_file_candidate is not None and same_file_candidate.symbol_type in {
                    SymbolType.FUNCTION,
                    SymbolType.CLASS,
                }:
                    target = same_file_candidate
                elif len(top_level_by_name.get(raw_call, [])) == 1:
                    target = top_level_by_name[raw_call][0]

            if target is not None and (target.file_path, target.symbol_name) != (
                caller.file_path,
                caller.symbol_name,
            ):
                if target.symbol_name not in resolved:
                    resolved.append(target.symbol_name)
                    target.fan_in += 1

        caller.internal_dependencies = resolved


def _score_symbol(sym: _ExtractedSymbol) -> float:
    body_lines = sym.end_line - sym.start_line + 1
    branch_score = min(sym.branch_count, 8) / 8.0 * 0.35
    nesting_score = min(sym.max_nesting, 5) / 5.0 * 0.25
    length_score = min(body_lines, 40) / 40.0 * 0.20
    dependency_score = min(len(sym.internal_dependencies) + sym.fan_in, 5) / 5.0 * 0.20
    raw_score = 0.10 + 0.90 * (branch_score + nesting_score + length_score + dependency_score)
    return round(min(0.99, max(0.10, raw_score)), 2)


def _build_hotspot_reasons(sym: _ExtractedSymbol) -> list[str]:
    reasons: list[str] = []
    if sym.branch_count > 0:
        reasons.append(f"contains {sym.branch_count} branching/control-flow construct(s)")
    if sym.max_nesting >= 2:
        reasons.append(f"reaches control-flow nesting depth {sym.max_nesting}")
    if sym.error_handling_count > 0:
        reasons.append(f"includes {sym.error_handling_count} error/comparison check(s)")
    if sym.internal_dependencies:
        reasons.append(f"calls internal symbol(s): {', '.join(sym.internal_dependencies)}")
    if sym.fan_in > 0:
        reasons.append(f"called by {sym.fan_in} other extracted symbol(s)")
    if not reasons:
        body_lines = sym.end_line - sym.start_line + 1
        reasons.append(f"extracted {sym.symbol_type.value} spanning {body_lines} line(s)")
    return reasons


def _suggest_tiers(sym: _ExtractedSymbol) -> list[CognitiveTier]:
    tiers: list[CognitiveTier] = [CognitiveTier.CODE_WALKTHROUGH]
    body_lines = sym.end_line - sym.start_line + 1

    if sym.symbol_type == SymbolType.CLASS or sym.internal_dependencies or sym.fan_in > 0 or sym.arg_count >= 2:
        tiers.append(CognitiveTier.DESIGN_RATIONALE)
    if sym.error_handling_count > 0 or sym.branch_count > 0:
        tiers.append(CognitiveTier.EDGE_CASE)
    if body_lines >= 5 or sym.branch_count >= 2 or sym.internal_dependencies or sym.symbol_type == SymbolType.CLASS:
        tiers.append(CognitiveTier.MODIFICATION_CHALLENGE)
    return tiers


class PythonASTRepoAnalyzer:
    """Deterministic static Python AST analyzer implementing RepoAnalyzer."""

    def __init__(self, *, max_hotspots: int = _DEFAULT_MAX_HOTSPOTS) -> None:
        if max_hotspots < 1:
            raise ValueError("max_hotspots must be at least 1.")
        self._max_hotspots = max_hotspots

    def analyze(self, ingested: IngestedRepository) -> RepoAnalysisOutput:
        python_files = sorted(
            (item for item in ingested.files if item.relative_path.lower().endswith(".py")),
            key=lambda item: item.relative_path,
        )
        non_python_count = len(ingested.files) - len(python_files)
        unsupported_files_count = non_python_count + ingested.skipped_files_count

        warnings = list(ingested.warnings)
        if unsupported_files_count > 0:
            warnings.append(
                f"Static AST analysis inspected Python (.py) files only; "
                f"{unsupported_files_count} non-Python or skipped file(s) were excluded."
            )

        extracted: list[_ExtractedSymbol] = []
        parsed_python_files = 0
        for py_file in python_files:
            file_symbols, syntax_warning = _extract_symbols_from_file(py_file)
            if syntax_warning is not None:
                warnings.append(syntax_warning)
                continue
            parsed_python_files += 1
            extracted.extend(file_symbols)

        _resolve_internal_dependencies(extracted)

        scored = sorted(
            extracted,
            key=lambda sym: (-_score_symbol(sym), sym.file_path, sym.start_line, sym.symbol_name),
        )
        selected = scored[: self._max_hotspots]
        if len(scored) > self._max_hotspots:
            warnings.append(
                f"Returned top {len(selected)} ranked hotspot(s) out of {len(scored)} extracted Python symbol(s)."
            )

        hotspots = [
            CodeHotspot(
                hotspot_id=f"hs_{idx}",
                file_path=sym.file_path,
                language="python",
                symbol_name=sym.symbol_name,
                symbol_type=sym.symbol_type,
                signature=sym.signature,
                start_line=sym.start_line,
                end_line=sym.end_line,
                snippet=sym.snippet,
                line_count=sym.line_count,
                hotspot_score=_score_symbol(sym),
                hotspot_reasons=_build_hotspot_reasons(sym),
                suggested_tiers=_suggest_tiers(sym),
                dependencies=sym.internal_dependencies,
            )
            for idx, sym in enumerate(selected, start=1)
        ]

        if not hotspots:
            warnings.append("No extractable Python functions, methods, or classes were found.")

        supported_languages = ["python"] if parsed_python_files > 0 else []
        return RepoAnalysisOutput(
            repo_url=ingested.repo_url,
            default_branch=ingested.default_branch,
            supported_languages=supported_languages,
            unsupported_files_count=unsupported_files_count,
            warnings=warnings,
            hotspots=hotspots,
        )
