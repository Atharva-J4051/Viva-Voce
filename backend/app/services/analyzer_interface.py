"""Minimal repository analyzer interface and temporary stub pending Krishna's module."""

from __future__ import annotations

from pathlib import PurePosixPath
from typing import Protocol

from app.services.ingestion.repo_ingestor import IngestedRepository
from app.services.viva.models import (
    CodeHotspot,
    CognitiveTier,
    RepoAnalysisOutput,
    SymbolType,
)

_PREVIEW_MAX_LINES = 25
_TIER_ROTATION: tuple[CognitiveTier, ...] = (
    CognitiveTier.CODE_WALKTHROUGH,
    CognitiveTier.DESIGN_RATIONALE,
    CognitiveTier.EDGE_CASE,
    CognitiveTier.MODIFICATION_CHALLENGE,
)


class RepoAnalyzer(Protocol):
    """Contract boundary between Aryan's ingestion and Krishna's code intelligence."""

    def analyze(self, ingested: IngestedRepository) -> RepoAnalysisOutput:
        """Produce RepoAnalysisOutput from an isolated IngestedRepository."""


class StubRepoAnalyzer:
    """Minimal non-AST stub producing verified Python file previews until Krishna's analyzer merges.

    Does NOT perform AST parsing, symbol extraction, or complexity ranking; it only
    surfaces real line-bounded previews from ingested `.py` files so the vertical slice
    can run end-to-end without fabricating file paths or line numbers.
    """

    def analyze(self, ingested: IngestedRepository) -> RepoAnalysisOutput:
        python_files = [f for f in ingested.files if f.relative_path.endswith(".py")]
        unsupported_count = len(ingested.files) - len(python_files) + ingested.skipped_files_count

        warnings = list(ingested.warnings)
        warnings.append(
            "Using temporary analyzer stub: full AST/function extraction awaits Krishna's code analyzer."
        )
        if unsupported_count > 0:
            warnings.append(
                f"Only Python files were inspected by the stub; {unsupported_count} non-Python/skipped file(s) were excluded."
            )

        hotspots: list[CodeHotspot] = []
        for idx, item in enumerate(python_files, start=1):
            lines = item.content.splitlines()
            if not lines:
                continue

            end_line = min(len(lines), _PREVIEW_MAX_LINES)
            snippet = "\n".join(lines[:end_line])
            if not snippet.strip():
                continue

            tier = _TIER_ROTATION[(idx - 1) % len(_TIER_ROTATION)]
            symbol_name = PurePosixPath(item.relative_path).stem or "module"
            hotspots.append(
                CodeHotspot(
                    hotspot_id=f"hs_{idx}",
                    file_path=item.relative_path,
                    language="python",
                    symbol_name=symbol_name,
                    symbol_type=SymbolType.MODULE_BLOCK,
                    signature=None,
                    start_line=1,
                    end_line=end_line,
                    snippet=snippet,
                    line_count=len(lines),
                    hotspot_score=round(max(0.1, 0.9 - (idx - 1) * 0.05), 2),
                    hotspot_reasons=["temporary stub preview from verified Python source lines"],
                    suggested_tiers=[tier],
                    dependencies=[],
                )
            )

        supported_languages = ["python"] if python_files else []
        return RepoAnalysisOutput(
            repo_url=ingested.repo_url,
            default_branch=ingested.default_branch,
            supported_languages=supported_languages,
            unsupported_files_count=unsupported_count,
            warnings=warnings,
            hotspots=hotspots,
        )
