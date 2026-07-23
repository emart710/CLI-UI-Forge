from __future__ import annotations

from .models import EvaluationResult
from .repository import BrainRepository


class EvaluationService:
    def __init__(self, repository: BrainRepository) -> None:
        self.repository = repository

    def evaluate(self, candidate_id: str, dataset_version: str = "local-v1") -> EvaluationResult:
        return self.repository.evaluate_candidate(candidate_id, dataset_version)

    def promotion_allowed(self, candidate_id: str) -> bool:
        evaluation = self.repository.evaluate_candidate(candidate_id)
        return evaluation.passed
