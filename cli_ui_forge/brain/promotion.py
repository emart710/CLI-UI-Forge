from __future__ import annotations

from .repository import BrainRepository


class PromotionService:
    def __init__(self, repository: BrainRepository) -> None:
        self.repository = repository

    def approve(self, candidate_id: str, *, explicit_user_approval: bool = True) -> str:
        self.repository.set_candidate_status(candidate_id, "approved")
        return self.repository.promote_candidate_to_fact(
            candidate_id,
            explicit_user_approval=explicit_user_approval,
        )

    def reject(self, candidate_id: str) -> None:
        self.repository.set_candidate_status(candidate_id, "rejected")

    def quarantine(self, candidate_id: str) -> None:
        self.repository.set_candidate_status(candidate_id, "quarantined")

    def request_more_evidence(self, candidate_id: str) -> None:
        self.repository.set_candidate_status(candidate_id, "more_evidence_requested")
