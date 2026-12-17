"""Deterministic claim matching against AST CodeFact profiles (Section 3)."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from enum import Enum

from app.services.analyzer.fact_extractor import CodeFact, FactKind, FunctionFactProfile

_STOPWORDS = frozenset(
    {
        "the",
        "a",
        "an",
        "is",
        "are",
        "if",
        "when",
        "that",
        "this",
        "it",
        "its",
        "to",
        "of",
        "for",
        "from",
        "in",
        "on",
        "with",
        "and",
        "or",
        "before",
        "after",
        "check",
        "checks",
        "test",
        "tests",
        "function",
        "method",
        "block",
        "value",
        "values",
        "discounting",
        "returns",
        "return",
        "early",
        "raises",
        "raise",
        "throws",
        "throw",
        "error",
        "errors",
        "exception",
        "exceptions",
        "catches",
        "catch",
        "handles",
        "handle",
        "calls",
        "call",
    }
)

_GENERIC_ERROR_TARGETS = frozenset({"", "error", "errors", "exception", "exceptions", "try", "except"})


class ClaimVerdict(str, Enum):
    SUPPORTED = "supported"
    CONTRADICTED = "contradicted"
    UNVERIFIABLE = "unverifiable"


@dataclass(frozen=True, slots=True)
class ExtractedClaim:
    """Structured factual claim extracted from a student transcript."""

    quote: str
    predicate: str
    target: str = ""
    polarity: str = "positive"  # "positive" | "negative"


@dataclass(frozen=True, slots=True)
class EvaluatedClaim:
    """Claim with deterministic verdict and grounded source lines."""

    claim_id: str
    quote: str
    predicate: str
    target: str
    polarity: str
    verdict: ClaimVerdict
    fact_ids: list[str] = field(default_factory=list)
    lines: list[int] = field(default_factory=list)
    explanation: str = ""


def _tokens(text: str) -> set[str]:
    raw = re.findall(r"[a-z0-9_]+", text.lower())
    out: set[str] = set()
    for tok in raw:
        out.add(tok)
        if "_" in tok:
            out.update(part for part in tok.split("_") if part)
    return {t for t in out if t not in _STOPWORDS}


def _fact_lines(fact: CodeFact) -> list[int]:
    if fact.end_line <= fact.start_line:
        return [fact.start_line]
    return list(range(fact.start_line, fact.end_line + 1))


def _function_lines(profile: FunctionFactProfile) -> list[int]:
    return [profile.start_line, profile.end_line]


def _normalize_symbol(name: str) -> str:
    return re.sub(r"[^a-z0-9_]+", "", name.lower().replace(" ", "_"))


def _match_condition_facts(
    target: str,
    quote: str,
    candidates: Sequence[CodeFact],
) -> list[CodeFact]:
    q_tokens = _tokens(target) | _tokens(quote)
    # Expand common negation phrasing: "empty" <-> "not"
    has_empty_word = "empty" in q_tokens or "missing" in q_tokens or "none" in q_tokens
    if not q_tokens:
        return []

    matched: list[CodeFact] = []
    for fact in candidates:
        cond = str(fact.value.get("condition", ""))
        cond_tokens = _tokens(cond)
        if has_empty_word and ("not " in cond.lower() or "is none" in cond.lower() or "len(" in cond.lower()):
            if cond_tokens & q_tokens:
                matched.append(fact)
                continue
        overlap = cond_tokens & q_tokens
        if overlap and (len(overlap) >= min(2, len(cond_tokens)) or overlap == cond_tokens):
            matched.append(fact)
    return matched


def match_claim_against_facts(
    claim: ExtractedClaim,
    profile: FunctionFactProfile | None,
    *,
    claim_id: str = "c_1",
) -> EvaluatedClaim:
    """Deterministically compare one claim against Python AST facts."""
    predicate_str = claim.predicate.strip().lower()
    polarity = "negative" if claim.polarity.strip().lower() == "negative" else "positive"
    target = claim.target.strip()

    if profile is None:
        return EvaluatedClaim(
            claim_id=claim_id,
            quote=claim.quote,
            predicate=predicate_str,
            target=target,
            polarity=polarity,
            verdict=ClaimVerdict.UNVERIFIABLE,
            explanation="Unverifiable: code parser facts are unavailable for this function.",
        )

    try:
        kind = FactKind(predicate_str)
    except ValueError:
        return EvaluatedClaim(
            claim_id=claim_id,
            quote=claim.quote,
            predicate=predicate_str or "other",
            target=target,
            polarity=polarity,
            verdict=ClaimVerdict.UNVERIFIABLE,
            explanation="Unverifiable: outside parsed AST fact kinds.",
        )

    facts_of_kind = [f for f in profile.facts if f.kind == kind]
    fn_span = _function_lines(profile)

    if kind == FactKind.ASYNC:
        if not facts_of_kind:
            return EvaluatedClaim(
                claim_id=claim_id,
                quote=claim.quote,
                predicate=kind.value,
                target=target,
                polarity=polarity,
                verdict=ClaimVerdict.UNVERIFIABLE,
                explanation="Unverifiable: async metadata missing.",
            )
        fact = facts_of_kind[0]
        is_async = bool(fact.value.get("is_async", False))
        claims_async = "sync" not in target.lower() or "async" in target.lower()
        expected = claims_async if polarity == "positive" else not claims_async
        if is_async == expected:
            return EvaluatedClaim(
                claim_id=claim_id,
                quote=claim.quote,
                predicate=kind.value,
                target=target,
                polarity=polarity,
                verdict=ClaimVerdict.SUPPORTED,
                fact_ids=[fact.fact_id],
                lines=[fact.start_line],
                explanation=fact.sentence,
            )
        return EvaluatedClaim(
            claim_id=claim_id,
            quote=claim.quote,
            predicate=kind.value,
            target=target,
            polarity=polarity,
            verdict=ClaimVerdict.CONTRADICTED,
            fact_ids=[fact.fact_id],
            lines=[fact.start_line],
            explanation=f"Contradicted: {fact.sentence}",
        )

    if kind == FactKind.CALL:
        norm_target = _normalize_symbol(target)
        if not norm_target:
            return EvaluatedClaim(
                claim_id=claim_id,
                quote=claim.quote,
                predicate=kind.value,
                target=target,
                polarity=polarity,
                verdict=ClaimVerdict.UNVERIFIABLE,
                explanation="Unverifiable: target call name could not be resolved with certainty.",
            )
        matching = [
            f
            for f in facts_of_kind
            if _normalize_symbol(str(f.value.get("name", ""))) == norm_target
            or _normalize_symbol(str(f.value.get("name", "")).split(".")[-1]) == norm_target
        ]
        if polarity == "positive":
            if matching:
                lines = sorted({ln for f in matching for ln in _fact_lines(f)})
                return EvaluatedClaim(
                    claim_id=claim_id,
                    quote=claim.quote,
                    predicate=kind.value,
                    target=target,
                    polarity=polarity,
                    verdict=ClaimVerdict.SUPPORTED,
                    fact_ids=[f.fact_id for f in matching],
                    lines=lines,
                    explanation=matching[0].sentence,
                )
            return EvaluatedClaim(
                claim_id=claim_id,
                quote=claim.quote,
                predicate=kind.value,
                target=target,
                polarity=polarity,
                verdict=ClaimVerdict.CONTRADICTED,
                lines=fn_span,
                explanation=f"Contradicted: no call to `{target}` in this function.",
            )
        # Negative polarity ("does not call X")
        if matching:
            lines = sorted({ln for f in matching for ln in _fact_lines(f)})
            return EvaluatedClaim(
                claim_id=claim_id,
                quote=claim.quote,
                predicate=kind.value,
                target=target,
                polarity=polarity,
                verdict=ClaimVerdict.CONTRADICTED,
                fact_ids=[f.fact_id for f in matching],
                lines=lines,
                explanation=f"Contradicted: function {matching[0].sentence.lower()}",
            )
        return EvaluatedClaim(
            claim_id=claim_id,
            quote=claim.quote,
            predicate=kind.value,
            target=target,
            polarity=polarity,
            verdict=ClaimVerdict.SUPPORTED,
            lines=fn_span,
            explanation=f"Supported: `{target}` is not called in this function.",
        )

    if kind == FactKind.EXCEPT:
        norm_target = target.lower().strip()
        is_generic = norm_target in _GENERIC_ERROR_TARGETS or norm_target not in {
            str(t).lower() for f in facts_of_kind for t in f.value.get("types", [])
        }
        if not facts_of_kind:
            if polarity == "positive":
                return EvaluatedClaim(
                    claim_id=claim_id,
                    quote=claim.quote,
                    predicate=kind.value,
                    target=target,
                    polarity=polarity,
                    verdict=ClaimVerdict.CONTRADICTED,
                    lines=fn_span,
                    explanation="Contradicted: no except in this function.",
                )
            return EvaluatedClaim(
                claim_id=claim_id,
                quote=claim.quote,
                predicate=kind.value,
                target=target,
                polarity=polarity,
                verdict=ClaimVerdict.SUPPORTED,
                lines=fn_span,
                explanation="Supported: no except in this function.",
            )

        if norm_target in _GENERIC_ERROR_TARGETS or not is_generic:
            matching = [
                f
                for f in facts_of_kind
                if norm_target in _GENERIC_ERROR_TARGETS
                or any(norm_target in str(t).lower() for t in f.value.get("types", []))
            ]
        else:
            # Target mentioned a specific function/error not in except list
            matching = facts_of_kind if "from " in claim.quote.lower() else []

        if polarity == "positive":
            if matching:
                lines = sorted({ln for f in matching for ln in _fact_lines(f)})
                return EvaluatedClaim(
                    claim_id=claim_id,
                    quote=claim.quote,
                    predicate=kind.value,
                    target=target,
                    polarity=polarity,
                    verdict=ClaimVerdict.SUPPORTED,
                    fact_ids=[f.fact_id for f in matching],
                    lines=lines,
                    explanation=matching[0].sentence,
                )
            return EvaluatedClaim(
                claim_id=claim_id,
                quote=claim.quote,
                predicate=kind.value,
                target=target,
                polarity=polarity,
                verdict=ClaimVerdict.CONTRADICTED,
                lines=fn_span,
                explanation=f"Contradicted: does not catch `{target}` in this function.",
            )
        if matching:
            lines = sorted({ln for f in matching for ln in _fact_lines(f)})
            return EvaluatedClaim(
                claim_id=claim_id,
                quote=claim.quote,
                predicate=kind.value,
                target=target,
                polarity=polarity,
                verdict=ClaimVerdict.CONTRADICTED,
                fact_ids=[f.fact_id for f in matching],
                lines=lines,
                explanation=f"Contradicted: {matching[0].sentence}",
            )
        return EvaluatedClaim(
            claim_id=claim_id,
            quote=claim.quote,
            predicate=kind.value,
            target=target,
            polarity=polarity,
            verdict=ClaimVerdict.SUPPORTED,
            lines=fn_span,
            explanation=f"Supported: `{target}` is not caught in this function.",
        )

    if kind == FactKind.RAISE:
        norm_target = target.lower().strip()
        if not facts_of_kind:
            if polarity == "positive":
                return EvaluatedClaim(
                    claim_id=claim_id,
                    quote=claim.quote,
                    predicate=kind.value,
                    target=target,
                    polarity=polarity,
                    verdict=ClaimVerdict.CONTRADICTED,
                    lines=fn_span,
                    explanation="Contradicted: no raise in this function.",
                )
            return EvaluatedClaim(
                claim_id=claim_id,
                quote=claim.quote,
                predicate=kind.value,
                target=target,
                polarity=polarity,
                verdict=ClaimVerdict.SUPPORTED,
                lines=fn_span,
                explanation="Supported: no raise in this function.",
            )

        if norm_target in _GENERIC_ERROR_TARGETS:
            cond_matches = _match_condition_facts(target, claim.quote, facts_of_kind)
            matching = cond_matches or facts_of_kind
        else:
            matching = [
                f
                for f in facts_of_kind
                if norm_target in str(f.value.get("type", "")).lower()
                or bool(_tokens(norm_target) & _tokens(str(f.value.get("condition", "") or "")))
            ]

        if polarity == "positive":
            if matching:
                lines = sorted({ln for f in matching for ln in _fact_lines(f)})
                return EvaluatedClaim(
                    claim_id=claim_id,
                    quote=claim.quote,
                    predicate=kind.value,
                    target=target,
                    polarity=polarity,
                    verdict=ClaimVerdict.SUPPORTED,
                    fact_ids=[f.fact_id for f in matching],
                    lines=lines,
                    explanation=matching[0].sentence,
                )
            return EvaluatedClaim(
                claim_id=claim_id,
                quote=claim.quote,
                predicate=kind.value,
                target=target,
                polarity=polarity,
                verdict=ClaimVerdict.CONTRADICTED,
                lines=fn_span,
                explanation=f"Contradicted: does not raise `{target}` in this function.",
            )
        if matching:
            lines = sorted({ln for f in matching for ln in _fact_lines(f)})
            return EvaluatedClaim(
                claim_id=claim_id,
                quote=claim.quote,
                predicate=kind.value,
                target=target,
                polarity=polarity,
                verdict=ClaimVerdict.CONTRADICTED,
                fact_ids=[f.fact_id for f in matching],
                lines=lines,
                explanation=f"Contradicted: {matching[0].sentence}",
            )
        return EvaluatedClaim(
            claim_id=claim_id,
            quote=claim.quote,
            predicate=kind.value,
            target=target,
            polarity=polarity,
            verdict=ClaimVerdict.SUPPORTED,
            lines=fn_span,
            explanation=f"Supported: does not raise `{target}`.",
        )

    if kind in {FactKind.CHECK, FactKind.EARLY_RETURN}:
        matching = _match_condition_facts(target, claim.quote, facts_of_kind)
        if not (_tokens(target) | _tokens(claim.quote)):
            return EvaluatedClaim(
                claim_id=claim_id,
                quote=claim.quote,
                predicate=kind.value,
                target=target,
                polarity=polarity,
                verdict=ClaimVerdict.UNVERIFIABLE,
                explanation="Unverifiable: condition target was too vague to resolve.",
            )
        if polarity == "positive":
            if matching:
                lines = sorted({ln for f in matching for ln in _fact_lines(f)})
                return EvaluatedClaim(
                    claim_id=claim_id,
                    quote=claim.quote,
                    predicate=kind.value,
                    target=target,
                    polarity=polarity,
                    verdict=ClaimVerdict.SUPPORTED,
                    fact_ids=[f.fact_id for f in matching],
                    lines=lines,
                    explanation=matching[0].sentence,
                )
            return EvaluatedClaim(
                claim_id=claim_id,
                quote=claim.quote,
                predicate=kind.value,
                target=target,
                polarity=polarity,
                verdict=ClaimVerdict.CONTRADICTED,
                lines=fn_span,
                explanation=f"Contradicted: no matching {kind.value} found in this function.",
            )
        if matching:
            lines = sorted({ln for f in matching for ln in _fact_lines(f)})
            return EvaluatedClaim(
                claim_id=claim_id,
                quote=claim.quote,
                predicate=kind.value,
                target=target,
                polarity=polarity,
                verdict=ClaimVerdict.CONTRADICTED,
                fact_ids=[f.fact_id for f in matching],
                lines=lines,
                explanation=f"Contradicted: {matching[0].sentence}",
            )
        return EvaluatedClaim(
            claim_id=claim_id,
            quote=claim.quote,
            predicate=kind.value,
            target=target,
            polarity=polarity,
            verdict=ClaimVerdict.SUPPORTED,
            lines=fn_span,
            explanation=f"Supported: no matching {kind.value} in this function.",
        )

    # FactKind.SIGNATURE
    norm_target = _normalize_symbol(target)
    if not norm_target:
        return EvaluatedClaim(
            claim_id=claim_id,
            quote=claim.quote,
            predicate=kind.value,
            target=target,
            polarity=polarity,
            verdict=ClaimVerdict.UNVERIFIABLE,
            explanation="Unverifiable: parameter or decorator name not specified.",
        )
    sig_fact = facts_of_kind[0] if facts_of_kind else None
    if sig_fact is None:
        return EvaluatedClaim(
            claim_id=claim_id,
            quote=claim.quote,
            predicate=kind.value,
            target=target,
            polarity=polarity,
            verdict=ClaimVerdict.UNVERIFIABLE,
            explanation="Unverifiable: signature fact missing.",
        )
    param_names = {_normalize_symbol(str(p["name"])) for p in sig_fact.value.get("params", [])}
    dec_names = {_normalize_symbol(str(d)) for d in sig_fact.value.get("decorators", [])}
    has_sig_item = norm_target in param_names or norm_target in dec_names
    if (polarity == "positive" and has_sig_item) or (polarity == "negative" and not has_sig_item):
        return EvaluatedClaim(
            claim_id=claim_id,
            quote=claim.quote,
            predicate=kind.value,
            target=target,
            polarity=polarity,
            verdict=ClaimVerdict.SUPPORTED,
            fact_ids=[sig_fact.fact_id],
            lines=[sig_fact.start_line],
            explanation=sig_fact.sentence,
        )
    return EvaluatedClaim(
        claim_id=claim_id,
        quote=claim.quote,
        predicate=kind.value,
        target=target,
        polarity=polarity,
        verdict=ClaimVerdict.CONTRADICTED,
        fact_ids=[sig_fact.fact_id],
        lines=[sig_fact.start_line],
        explanation=f"Contradicted: {sig_fact.sentence}",
    )


def match_claims(
    claims: Sequence[ExtractedClaim],
    profile: FunctionFactProfile | None,
) -> list[EvaluatedClaim]:
    """Evaluate a list of extracted claims against a function's AST fact profile."""
    return [
        match_claim_against_facts(claim, profile, claim_id=f"c_{idx}")
        for idx, claim in enumerate(claims, start=1)
    ]


def extract_claims_deterministic(
    transcript: str,
    profile: FunctionFactProfile | None,
) -> list[ExtractedClaim]:
    """Deterministic fallback claim splitter when no LLM is configured.

    Splits student text into sentences/clauses and maps explicit factual statements
    about raises, excepts, calls, checks, early returns, async, and parameters
    without inventing facts or claiming truth.
    """
    if not transcript or not transcript.strip():
        return []
    clauses = [
        chunk.strip()
        for chunk in re.split(r"[.!?\n]+|;\s*", transcript)
        if chunk.strip()
    ]
    if not clauses:
        return []

    known_calls = (
        [str(f.value.get("name", "")) for f in profile.facts if f.kind == FactKind.CALL]
        if profile is not None
        else []
    )
    known_params = (
        [str(p.get("name", "")) for f in profile.facts if f.kind == FactKind.SIGNATURE for p in f.value.get("params", [])]
        if profile is not None
        else []
    )

    claims: list[ExtractedClaim] = []
    for clause in clauses:
        lower = clause.lower()
        polarity = "negative" if re.search(r"\b(no|not|never|doesn't|does not|without)\b", lower) else "positive"

        if re.search(r"\b(catches|catch|except|try block|try-except)\b", lower):
            claims.append(
                ExtractedClaim(quote=clause, predicate="except", target="", polarity=polarity)
            )
        elif re.search(r"\b(raises|raise|throws|throw)\b", lower):
            exc_match = re.search(r"\b([A-Z][A-Za-z0-9]*(?:Error|Exception))\b", clause)
            target = exc_match.group(1) if exc_match else ""
            claims.append(
                ExtractedClaim(quote=clause, predicate="raise", target=target, polarity=polarity)
            )
        elif re.search(r"\b(calls|call|invokes|invoke)\b", lower):
            found_target = ""
            for sym in known_calls:
                if sym.lower() in lower or sym.lower().replace("_", " ") in lower:
                    found_target = sym
                    break
            if not found_target:
                m = re.search(r"\b(?:calls?|invokes?)\s+([A-Za-z_][A-Za-z0-9_.]*)", clause, re.IGNORECASE)
                if m:
                    found_target = m.group(1)
            claims.append(
                ExtractedClaim(quote=clause, predicate="call", target=found_target, polarity=polarity)
            )
        elif re.search(r"\b(checks|check|validates|validate|verifies|verify|tests|test|if )\b", lower):
            claims.append(
                ExtractedClaim(quote=clause, predicate="check", target=clause, polarity=polarity)
            )
        elif re.search(r"\b(early return|returns early|returns when|returns none|returns false)\b", lower):
            claims.append(
                ExtractedClaim(quote=clause, predicate="early_return", target=clause, polarity=polarity)
            )
        elif re.search(r"\b(async|asynchronous|synchronous)\b", lower):
            claims.append(
                ExtractedClaim(
                    quote=clause,
                    predicate="async",
                    target="sync" if "synchronous" in lower and "asynchronous" not in lower else "async",
                    polarity=polarity,
                )
            )
        elif re.search(r"\b(parameter|argument|default|defaults|decorator)\b", lower):
            found_param = next((p for p in known_params if p.lower() in lower), "")
            claims.append(
                ExtractedClaim(quote=clause, predicate="signature", target=found_param, polarity=polarity)
            )
        else:
            claims.append(
                ExtractedClaim(quote=clause, predicate="other", target="", polarity="positive")
            )
    return claims
