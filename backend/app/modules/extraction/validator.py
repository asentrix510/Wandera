from __future__ import annotations

import re
import unicodedata
from dataclasses import asdict, dataclass
from typing import Literal

from app.modules.extraction.schemas import (
    PlaceMentionCandidate,
    normalize_place_name,
)

ValidationStatus = Literal["valid", "needs_review", "rejected"]
EvidenceMatchKind = Literal["exact", "normalized", "missing"]

_GENERIC_PLACE_NAMES = {
    "place",
    "places",
    "location",
    "locations",
    "destination",
    "destinations",
    "attraction",
    "attractions",
    "landmark",
    "restaurant",
    "restaurants",
    "cafe",
    "cafes",
    "coffee shop",
    "hotel",
    "hotels",
    "hostel",
    "beach",
    "market",
    "temple",
    "museum",
    "park",
    "city",
    "town",
    "village",
    "area",
    "spot",
    "street",
}

_ACTIVITY_STOPWORDS = {
    "the",
    "and",
    "for",
    "with",
    "from",
    "into",
    "at",
    "in",
    "on",
    "to",
    "of",
    "a",
    "an",
    "visit",
    "visiting",
    "explore",
    "exploring",
    "see",
    "seeing",
    "go",
    "going",
}


@dataclass(frozen=True)
class ValidationIssue:
    code: str
    severity: Literal["warning", "error"]
    field: str
    message: str


@dataclass(frozen=True)
class MentionValidationReport:
    index: int
    raw_name: str
    normalized_name: str
    status: ValidationStatus
    evidence_match: EvidenceMatchKind
    duplicate_of_index: int | None
    issues: list[ValidationIssue]


@dataclass(frozen=True)
class ExtractionValidationReport:
    overall_status: ValidationStatus
    valid_count: int
    needs_review_count: int
    rejected_count: int
    duplicate_count: int
    reports: list[MentionValidationReport]

    def to_dict(self) -> dict[str, object]:
        return asdict(self)

    def to_error_messages(self) -> list[str]:
        messages: list[str] = []
        for report in self.reports:
            for issue in report.issues:
                messages.append(
                    f"mentions.{report.index}.{issue.field} [{issue.code}]: {issue.message}"
                )
        return messages


def _normalize_for_match(text: str) -> str:
    """Apply Unicode NFC, quote/dash folding, and whitespace collapse."""
    normalized = unicodedata.normalize("NFC", text)
    normalized = (
        normalized.replace("\u2018", "'")
        .replace("\u2019", "'")
        .replace("\u201c", '"')
        .replace("\u201d", '"')
        .replace("\u2013", "-")
        .replace("\u2014", "-")
    )
    return re.sub(r"\s+", " ", normalized).strip().lower()


def _is_meaningless_name(raw_name: str, normalized_name: str) -> bool:
    if len(normalized_name) < 2:
        return True
    if not any(ch.isalnum() for ch in normalized_name):
        return True
    if normalized_name in _GENERIC_PLACE_NAMES:
        return True
    return False


def _context_clue_supported(clue: str, normalized_source: str) -> bool:
    norm_clue = _normalize_for_match(clue)
    if not norm_clue:
        return True
    return norm_clue in normalized_source


def _activity_supported(activity: str, normalized_source: str) -> bool:
    tokens = [
        tok
        for tok in re.findall(r"[a-z0-9]+", _normalize_for_match(activity))
        if len(tok) >= 3 and tok not in _ACTIVITY_STOPWORDS
    ]
    if not tokens:
        return True
    # Match exact token or simple 4-char stem prefix (e.g., "photography" vs "photographs").
    for tok in tokens:
        if tok in normalized_source:
            return True
        if len(tok) >= 5 and tok[:5] in normalized_source:
            return True
    return False


def validate_extraction_mentions(
    mentions: list[PlaceMentionCandidate],
    source_text: str,
) -> ExtractionValidationReport:
    """Run deterministic quality, consistency, and duplicate checks on mentions.

    Never mutates original mention fields or rewrites evidence strings.
    Model confidence is never treated as proof of correctness.
    """
    norm_source = _normalize_for_match(source_text)
    reports: list[MentionValidationReport] = []
    seen_identities: dict[tuple[str, str, str, str], int] = {}
    seen_exact_evidence: dict[tuple[str, str], int] = {}

    valid_count = 0
    needs_review_count = 0
    rejected_count = 0
    duplicate_count = 0

    for idx, mention in enumerate(mentions):
        issues: list[ValidationIssue] = []
        norm_name = normalize_place_name(mention.name)
        norm_evidence = _normalize_for_match(mention.evidence)

        # 1. Place name sanity
        if _is_meaningless_name(mention.name, norm_name):
            issues.append(
                ValidationIssue(
                    code="invalid_place_name",
                    severity="error",
                    field="name",
                    message="Place name is missing, too short, or overly generic",
                )
            )

        # 2. Evidence verification (never rewrites original evidence)
        evidence_match: EvidenceMatchKind
        if not mention.evidence or not mention.evidence.strip():
            evidence_match = "missing"
            issues.append(
                ValidationIssue(
                    code="missing_evidence",
                    severity="error",
                    field="evidence",
                    message="Evidence snippet is empty",
                )
            )
        elif mention.evidence in source_text:
            evidence_match = "exact"
        elif norm_evidence and norm_evidence in norm_source:
            evidence_match = "normalized"
            issues.append(
                ValidationIssue(
                    code="evidence_whitespace_normalized",
                    severity="warning",
                    field="evidence",
                    message="Evidence matches source only after whitespace/Unicode normalization",
                )
            )
        else:
            evidence_match = "missing"
            issues.append(
                ValidationIssue(
                    code="unsupported_evidence",
                    severity="error",
                    field="evidence",
                    message="Evidence snippet does not appear in source text",
                )
            )

        # 3. Name presence in evidence / source
        if norm_name and evidence_match != "missing":
            if norm_name not in norm_evidence and norm_name not in norm_source:
                issues.append(
                    ValidationIssue(
                        code="name_not_in_source",
                        severity="warning",
                        field="name",
                        message="Place name does not appear in evidence or source text",
                    )
                )

        # 4. Context consistency checks (purely source-grounded, no external geo DB)
        if mention.city and not _context_clue_supported(mention.city, norm_source):
            issues.append(
                ValidationIssue(
                    code="unsupported_city",
                    severity="warning",
                    field="city",
                    message=f"City '{mention.city}' is not supported by the source text",
                )
            )
        if mention.region and not _context_clue_supported(mention.region, norm_source):
            issues.append(
                ValidationIssue(
                    code="unsupported_region",
                    severity="warning",
                    field="region",
                    message=f"Region '{mention.region}' is not supported by the source text",
                )
            )
        if mention.country and not _context_clue_supported(mention.country, norm_source):
            issues.append(
                ValidationIssue(
                    code="unsupported_country",
                    severity="warning",
                    field="country",
                    message=f"Country '{mention.country}' is not supported by the source text",
                )
            )
        if mention.activity and not _activity_supported(mention.activity, norm_source):
            issues.append(
                ValidationIssue(
                    code="unsupported_activity",
                    severity="warning",
                    field="activity",
                    message=f"Activity '{mention.activity}' is not supported by the source text",
                )
            )

        # 5. Duplicate detection preserving same-name distinct places
        geo_key = (
            norm_name,
            _normalize_for_match(mention.city or ""),
            _normalize_for_match(mention.region or ""),
            _normalize_for_match(mention.country or ""),
        )
        has_geo_context = any(geo_key[1:])
        duplicate_of_index: int | None = None

        if has_geo_context:
            if geo_key in seen_identities:
                duplicate_of_index = seen_identities[geo_key]
            else:
                seen_identities[geo_key] = idx
        else:
            ev_key = (norm_name, norm_evidence)
            if ev_key in seen_exact_evidence:
                duplicate_of_index = seen_exact_evidence[ev_key]
            else:
                seen_exact_evidence[ev_key] = idx

        if duplicate_of_index is not None:
            duplicate_count += 1
            issues.append(
                ValidationIssue(
                    code="duplicate_mention",
                    severity="warning",
                    field="name",
                    message=f"Possible duplicate of mention index {duplicate_of_index}",
                )
            )

        # Roll up mention validation status (confidence NEVER overrides issues)
        if any(i.severity == "error" for i in issues):
            status: ValidationStatus = "rejected"
            rejected_count += 1
        elif any(i.severity == "warning" for i in issues):
            status = "needs_review"
            needs_review_count += 1
        else:
            status = "valid"
            valid_count += 1

        reports.append(
            MentionValidationReport(
                index=idx,
                raw_name=mention.name,
                normalized_name=norm_name,
                status=status,
                evidence_match=evidence_match,
                duplicate_of_index=duplicate_of_index,
                issues=issues,
            )
        )

    # Overall extraction validation rollup
    if not mentions:
        overall_status: ValidationStatus = "valid"
    elif rejected_count == len(mentions):
        overall_status = "rejected"
    elif needs_review_count > 0 or rejected_count > 0:
        overall_status = "needs_review"
    else:
        overall_status = "valid"

    return ExtractionValidationReport(
        overall_status=overall_status,
        valid_count=valid_count,
        needs_review_count=needs_review_count,
        rejected_count=rejected_count,
        duplicate_count=duplicate_count,
        reports=reports,
    )
