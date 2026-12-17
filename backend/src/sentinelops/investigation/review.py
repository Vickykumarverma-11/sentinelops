"""Deterministic checks of a model review (S9.2).

A ``ReviewOutput`` that parses can still be unusable. ``review_problems``
lists why, in plain words the model can act on in its one bounded retry:

- the candidate ID is not one of the candidates shown;
- an ID in ``relevant_evidence_ids`` or ``contradicting_evidence_ids`` is
  not a record of this incident, or was never shown to the investigator
  (neither in a bundle nor in a later tool result).

Claims are not checked here: they go to the S9.1 claim constructor, whose
refusals are terminal (no retry), then to the validator. A tool request is
checked by the same allowlist and argument validation as S9's actions.

``review_record`` turns the output into the trace's ``CandidateReview``,
keeping only IDs that exist (the problems say what was dropped and why).
"""

from collections.abc import Iterable

from sentinelops.domain.investigation import CandidateBundle, CandidateReview
from sentinelops.investigation.schemas import ReviewOutput


def review_problems(
    output: ReviewOutput,
    *,
    candidates: Iterable[CandidateBundle],
    observed: frozenset[str],
    known: frozenset[str],
) -> list[str]:
    ids = [c.candidate_id for c in candidates]
    problems = []
    if output.candidate_id not in ids:
        problems.append(f"unknown candidate {output.candidate_id!r}; candidates are {ids}")
    for field in ("relevant_evidence_ids", "contradicting_evidence_ids"):
        for evidence_id in getattr(output, field):
            if evidence_id not in known:
                problems.append(f"{field}: {evidence_id!r} is not a record of this incident")
            elif evidence_id not in observed:
                problems.append(f"{field}: {evidence_id} was never shown to you")
    return problems[:10]


def review_record(output: ReviewOutput, problems: list[str], known: frozenset[str]):
    def kept(values: Iterable[str]) -> tuple[str, ...]:
        return tuple(sorted({v for v in values if v in known}))

    return CandidateReview(
        candidate_id=output.candidate_id,
        verdict=output.verdict,
        next_step=output.next_step,
        recommendation=output.recommendation,
        relevant_evidence_ids=kept(output.relevant_evidence_ids),
        contradicting_evidence_ids=kept(output.contradicting_evidence_ids),
        missing_signal_groups=tuple(dict.fromkeys(output.missing_signal_groups)),
        requested_tool=None if output.evidence_request is None else output.evidence_request.tool,
        claim_count=len(output.claims),
        reasoning=output.reasoning[:500],
        problems=tuple(p[:500] for p in problems),
    )
