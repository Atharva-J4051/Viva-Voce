"""Unit and integration tests for PythonASTRepoAnalyzer."""

from __future__ import annotations

import sys
from pathlib import Path

_BACKEND_DIR = str(Path(__file__).resolve().parents[1])
if _BACKEND_DIR not in sys.path:
    sys.path.insert(0, _BACKEND_DIR)

from app.main import create_app
from app.services.analyzer.python_ast_analyzer import PythonASTRepoAnalyzer
from app.services.ingestion.repo_ingestor import IngestedFile, IngestedRepository
from app.services.viva.evidence_validator import validate_code_evidence
from app.services.viva.models import (
    CodeEvidence,
    CognitiveTier,
    RepoAnalysisOutput,
    SessionStatus,
    SymbolType,
)
from app.services.viva.session_engine import VivaSessionEngine

REPO_URL = "https://github.com/example-team/sample-app"


def _make_file(path: str, content: str) -> IngestedFile:
    return IngestedFile(
        relative_path=path,
        size_bytes=len(content.encode("utf-8")),
        line_count=len(content.splitlines()),
        content=content,
    )


def _make_ingested(
    files: list[IngestedFile],
    *,
    skipped_files_count: int = 0,
    warnings: list[str] | None = None,
) -> IngestedRepository:
    return IngestedRepository(
        repo_url=REPO_URL,
        default_branch="main",
        files=files,
        skipped_files_count=skipped_files_count,
        skipped_oversized_count=0,
        warnings=warnings or [],
    )


def test_real_function_and_async_extraction_with_exact_lines_and_signatures() -> None:
    source = (
        "# header comment\n"
        "def verify_token(token: str, strict: bool = True) -> dict:\n"
        "    if not token:\n"
        "        raise ValueError('Missing token')\n"
        "    return {'sub': token}\n"
        "\n"
        "@staticmethod\n"
        "async def fetch_status(url: str) -> int:\n"
        "    return 200\n"
    )
    ingested = _make_ingested([_make_file("app/auth.py", source)])
    analysis = PythonASTRepoAnalyzer().analyze(ingested)

    assert isinstance(analysis, RepoAnalysisOutput)
    assert analysis.supported_languages == ["python"]
    assert len(analysis.hotspots) == 2

    by_name = {hs.symbol_name: hs for hs in analysis.hotspots}
    vt = by_name["verify_token"]
    assert vt.symbol_type == SymbolType.FUNCTION
    assert vt.file_path == "app/auth.py"
    assert vt.signature == "def verify_token(token: str, strict: bool = True) -> dict:"
    assert vt.start_line == 2
    assert vt.end_line == 5
    assert vt.line_count == 9
    assert "raise ValueError('Missing token')" in vt.snippet
    assert CognitiveTier.CODE_WALKTHROUGH in vt.suggested_tiers
    assert CognitiveTier.EDGE_CASE in vt.suggested_tiers

    fs = by_name["fetch_status"]
    assert fs.symbol_type == SymbolType.FUNCTION
    assert fs.signature == "async def fetch_status(url: str) -> int:"
    assert fs.start_line == 7  # includes @staticmethod decorator
    assert fs.end_line == 9


def test_class_and_method_extraction() -> None:
    source = (
        "class OrderService(BaseService):\n"
        "    def validate(self, order: dict) -> bool:\n"
        "        return 'id' in order\n"
        "\n"
        "    def process(self, order: dict) -> str:\n"
        "        if not self.validate(order):\n"
        "            raise ValueError('Invalid order')\n"
        "        return 'ok'\n"
    )
    ingested = _make_ingested([_make_file("app/orders.py", source)])
    analysis = PythonASTRepoAnalyzer().analyze(ingested)

    by_name = {hs.symbol_name: hs for hs in analysis.hotspots}
    assert "OrderService" in by_name
    assert by_name["OrderService"].symbol_type == SymbolType.CLASS
    assert by_name["OrderService"].signature == "class OrderService(BaseService):"
    assert by_name["OrderService"].start_line == 1
    assert by_name["OrderService"].end_line == 8

    assert "OrderService.validate" in by_name
    val = by_name["OrderService.validate"]
    assert val.symbol_type == SymbolType.METHOD
    assert val.signature == "def validate(self, order: dict) -> bool:"
    assert val.start_line == 2
    assert val.end_line == 3

    assert "OrderService.process" in by_name
    proc = by_name["OrderService.process"]
    assert proc.symbol_type == SymbolType.METHOD
    assert proc.start_line == 5
    assert proc.end_line == 8
    assert "OrderService.validate" in proc.dependencies


def test_hotspot_ranking_and_internal_dependencies() -> None:
    source = (
        "def get_version() -> str:\n"
        "    return '1.0'\n"
        "\n"
        "def validate_item(item: dict) -> bool:\n"
        "    if not item:\n"
        "        return False\n"
        "    return 'id' in item\n"
        "\n"
        "def process_batch(items: list[dict], dry_run: bool = False) -> int:\n"
        "    count = 0\n"
        "    for item in items:\n"
        "        if validate_item(item):\n"
        "            if not dry_run:\n"
        "                count += 1\n"
        "        else:\n"
        "            raise ValueError('Bad item')\n"
        "    return count\n"
    )
    ingested = _make_ingested([_make_file("app/batch.py", source)])
    analysis = PythonASTRepoAnalyzer().analyze(ingested)

    assert [hs.hotspot_id for hs in analysis.hotspots] == ["hs_1", "hs_2", "hs_3"]
    top = analysis.hotspots[0]
    bottom = analysis.hotspots[-1]
    assert top.symbol_name == "process_batch"
    assert bottom.symbol_name == "get_version"
    assert top.hotspot_score > bottom.hotspot_score
    assert "validate_item" in top.dependencies
    assert any("branching" in reason for reason in top.hotspot_reasons)
    assert any("calls internal symbol" in reason for reason in top.hotspot_reasons)
    assert CognitiveTier.DESIGN_RATIONALE in top.suggested_tiers
    assert CognitiveTier.EDGE_CASE in top.suggested_tiers
    assert CognitiveTier.MODIFICATION_CHALLENGE in top.suggested_tiers


def test_syntax_errors_empty_files_and_code_never_executed() -> None:
    broken_py = "def broken(x:\n    return x\n"
    empty_py = "   \n\t\n"
    # Would crash the test process if ever executed
    untrusted_py = (
        "raise RuntimeError('Submitted code must NEVER be executed!')\n"
        "\n"
        "def safe_parse_target(x: int) -> int:\n"
        "    if x < 0:\n"
        "        raise ValueError('negative')\n"
        "    return x * 2\n"
    )
    ingested = _make_ingested(
        [
            _make_file("app/broken.py", broken_py),
            _make_file("app/empty.py", empty_py),
            _make_file("app/untrusted.py", untrusted_py),
        ]
    )
    analysis = PythonASTRepoAnalyzer().analyze(ingested)

    assert analysis.supported_languages == ["python"]
    assert len(analysis.hotspots) == 1
    assert analysis.hotspots[0].symbol_name == "safe_parse_target"
    assert any("app/broken.py" in w and "syntax error" in w.lower() for w in analysis.warnings)


def test_unsupported_files_and_no_extractable_symbols_handled_gracefully() -> None:
    # Case 1: Only unsupported files (JS + Markdown)
    non_py = _make_ingested(
        [
            _make_file("web/index.js", "export function main() { return 1; }\n"),
            _make_file("README.md", "# Sample\n"),
        ],
        skipped_files_count=2,
    )
    res_non_py = PythonASTRepoAnalyzer().analyze(non_py)
    assert res_non_py.supported_languages == []
    assert res_non_py.unsupported_files_count == 4
    assert res_non_py.hotspots == []
    assert any("Python (.py) files only" in w for w in res_non_py.warnings)
    assert any("No extractable Python" in w for w in res_non_py.warnings)

    # Case 2: Python file with only constants/comments (no functions/classes)
    constants_only = _make_ingested([_make_file("app/constants.py", "# only constants\nMAX_RETRIES = 3\n")])
    res_const = PythonASTRepoAnalyzer().analyze(constants_only)
    assert res_const.supported_languages == ["python"]
    assert res_const.hotspots == []
    assert any("No extractable Python" in w for w in res_const.warnings)


def test_output_passes_evidence_validator_viva_engine_and_create_app_default() -> None:
    files = [
        _make_file(
            f"app/mod_{i}.py",
            (
                f"def handle_case_{i}(value: int) -> int:\n"
                f"    if value <= 0:\n"
                f"        raise ValueError('must be positive')\n"
                f"    return value + {i}\n"
            ),
        )
        for i in range(1, 4)
    ]
    ingested = _make_ingested(files)
    analysis = PythonASTRepoAnalyzer().analyze(ingested)

    assert len(analysis.hotspots) == 3
    for hs in analysis.hotspots:
        ev = CodeEvidence(
            hotspot_id=hs.hotspot_id,
            file_path=hs.file_path,
            symbol_name=hs.symbol_name,
            start_line=hs.start_line,
            end_line=hs.end_line,
            snippet=hs.snippet,
        )
        assert validate_code_evidence(ev, analysis, expected_repo_url=REPO_URL).is_valid is True

    session = VivaSessionEngine().create_session(analysis, session_id="sess-ast")
    assert session.status == SessionStatus.IN_PROGRESS
    assert len(session.questions) == 3

    # Default create_app uses PythonASTRepoAnalyzer; custom analyzer injection still works
    default_app = create_app()
    assert isinstance(default_app.state.repo_analyzer, PythonASTRepoAnalyzer)

    class CustomAnalyzer:
        def analyze(self, repo: IngestedRepository) -> RepoAnalysisOutput:
            return RepoAnalysisOutput(repo_url=repo.repo_url, hotspots=[])

    custom_app = create_app(repo_analyzer=CustomAnalyzer())
    assert isinstance(custom_app.state.repo_analyzer, CustomAnalyzer)


def test_capped_snippet_with_blank_boundary_preserves_exact_line_alignment() -> None:
    # Build a 90-line decorated function where line 80 (the 80th line of the span) is blank
    body_lines = ["    x = 1" for _ in range(77)]
    body_lines.append("")  # line 80 of the decorated function
    body_lines.extend(["    x += 2" for _ in range(10)])
    source = "@staticmethod\ndef long_runner(x: int) -> int:\n" + "\n".join(body_lines) + "\n    return x\n"

    ingested = _make_ingested([_make_file("app/long_mod.py", source)])
    analysis = PythonASTRepoAnalyzer().analyze(ingested)

    hs = analysis.hotspots[0]
    assert hs.start_line == 1
    assert hs.end_line == 79  # blank line 80 trimmed cleanly so snippet lines match span
    assert len(hs.snippet.splitlines()) == hs.end_line - hs.start_line + 1

    ev = CodeEvidence(
        hotspot_id=hs.hotspot_id,
        file_path=hs.file_path,
        symbol_name=hs.symbol_name,
        start_line=hs.start_line,
        end_line=hs.end_line,
        snippet=hs.snippet,
    )
    assert validate_code_evidence(ev, analysis, expected_repo_url=REPO_URL).is_valid is True


def test_class_metrics_exclude_method_internals() -> None:
    source = (
        "class PlainService:\n"
        "    def complex_method(self, items: list[int]) -> int:\n"
        "        total = 0\n"
        "        for item in items:\n"
        "            if item > 0:\n"
        "                try:\n"
        "                    total += item\n"
        "                except Exception:\n"
        "                    raise ValueError('bad')\n"
        "        return total\n"
    )
    ingested = _make_ingested([_make_file("app/svc.py", source)])
    analysis = PythonASTRepoAnalyzer().analyze(ingested)

    by_name = {hs.symbol_name: hs for hs in analysis.hotspots}
    cls_hs = by_name["PlainService"]
    method_hs = by_name["PlainService.complex_method"]

    assert method_hs.hotspot_score > cls_hs.hotspot_score
    assert not any("branching" in reason for reason in cls_hs.hotspot_reasons)
    assert not any("nesting" in reason for reason in cls_hs.hotspot_reasons)


def test_no_false_or_self_dependencies() -> None:
    file_a = _make_file(
        "app/client.py",
        (
            "def fetch_data(url: str) -> str:\n"
            "    resp = requests.get(url)\n"
            "    validate(resp)\n"
            "    return resp.text\n"
            "\n"
            "def countdown(n: int) -> int:\n"
            "    if n <= 0:\n"
            "        return 0\n"
            "    return countdown(n - 1)\n"
        ),
    )
    file_b = _make_file(
        "app/cache.py",
        (
            "class Cache:\n"
            "    def get(self, key: str) -> str:\n"
            "        return key\n"
            "\n"
            "class Validator:\n"
            "    def validate(self, data: object) -> bool:\n"
            "        return data is not None\n"
        ),
    )
    ingested = _make_ingested([file_a, file_b])
    analysis = PythonASTRepoAnalyzer().analyze(ingested)
    by_name = {hs.symbol_name: hs for hs in analysis.hotspots}

    # requests.get must NOT falsely match Cache.get; bare validate() must NOT match Validator.validate
    assert by_name["fetch_data"].dependencies == []
    # Recursive call must NOT produce a self-dependency
    assert "countdown" not in by_name["countdown"].dependencies


def test_deterministic_ranking_and_hotspot_cap() -> None:
    files = [
        _make_file(
            f"app/mod_{i}.py",
            f"def fn_{i}(x: int) -> int:\n    if x > {i}:\n        return x\n    return 0\n",
        )
        for i in range(1, 7)
    ]
    res1 = PythonASTRepoAnalyzer(max_hotspots=4).analyze(_make_ingested(files))
    res2 = PythonASTRepoAnalyzer(max_hotspots=4).analyze(_make_ingested(list(reversed(files))))

    assert len(res1.hotspots) == 4
    assert [(h.hotspot_id, h.symbol_name, h.hotspot_score) for h in res1.hotspots] == [
        (h.hotspot_id, h.symbol_name, h.hotspot_score) for h in res2.hotspots
    ]
    assert any("top 4 ranked hotspot(s) out of 6" in w for w in res1.warnings)
