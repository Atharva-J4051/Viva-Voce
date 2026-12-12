"""Repository analyzer interface defining the contract between ingestion and code analysis."""

from __future__ import annotations

from typing import Protocol

from app.services.ingestion.repo_ingestor import IngestedRepository
from app.services.viva.models import RepoAnalysisOutput


class RepoAnalyzer(Protocol):
    """Contract boundary between repository ingestion and code analysis."""

    def analyze(self, ingested: IngestedRepository) -> RepoAnalysisOutput:
        """Produce RepoAnalysisOutput from an isolated IngestedRepository."""
