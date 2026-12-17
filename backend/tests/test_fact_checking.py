"""Acceptance tests for Phase 1: AST fact extraction & deterministic claim verdicts (Section 3.3)."""

from __future__ import annotations

import sys
from pathlib import Path

_BACKEND_DIR = str(Path(__file__).resolve().parents[1])
if _BACKEND_DIR not in sys.path:
    sys.path.insert(0, _BACKEND_DIR)

from app.services.analyzer.fact_extractor import FactKind, extract_facts_from_python_source
from app.services.exam.claim_matcher import (
    ClaimVerdict,
    ExtractedClaim,
    extract_claims_deterministic,
    match_claims,
)

CHECKOUT_SOURCE = (
    "\n" * 11
    + """def checkout(cart, coupon=None):
    if not cart:
        raise ValueError("Cart is empty")
    total = sum(i.price * i.qty for i in cart)
    if coupon and coupon.is_valid():
        total = apply_discount(total, coupon)
    return round(total, 2)
"""
)


def test_section_3_3_acceptance_cases_on_checkout_lines_12_to_18() -> None:
    profiles = extract_facts_from_python_source(
        CHECKOUT_SOURCE,
        file_path="shop/cart.py",
        module="cart",
    )
    assert len(profiles) == 1
    checkout = profiles[0]
    assert checkout.function_name == "checkout"
    assert checkout.start_line == 12
    assert checkout.end_line == 18

    claims = [
        ExtractedClaim(
            quote="It raises an error if the cart is empty",
            predicate="raise",
            target="cart is empty",
            polarity="positive",
        ),
        ExtractedClaim(
            quote="It checks the coupon is valid before discounting",
            predicate="check",
            target="coupon is valid",
            polarity="positive",
        ),
        ExtractedClaim(
            quote="It calls apply_discount",
            predicate="call",
            target="apply_discount",
            polarity="positive",
        ),
        ExtractedClaim(
            quote="It catches errors from apply_discount",
            predicate="except",
            target="apply_discount",
            polarity="positive",
        ),
        ExtractedClaim(
            quote="Discounting first is better for customers",
            predicate="other",
            target="",
            polarity="positive",
        ),
    ]

    evaluated = match_claims(claims, checkout)

    # 1. "It raises an error if the cart is empty" -> Supported, lines 13-14
    assert evaluated[0].verdict == ClaimVerdict.SUPPORTED
    assert evaluated[0].lines == [13, 14]

    # 2. "It checks the coupon is valid before discounting" -> Supported, line 16
    assert evaluated[1].verdict == ClaimVerdict.SUPPORTED
    assert evaluated[1].lines == [16]

    # 3. "It calls apply_discount" -> Supported, line 17
    assert evaluated[2].verdict == ClaimVerdict.SUPPORTED
    assert evaluated[2].lines == [17]

    # 4. "It catches errors from apply_discount" -> Contradicted, no except in this function
    assert evaluated[3].verdict == ClaimVerdict.CONTRADICTED
    assert "no except" in evaluated[3].explanation.lower()
    assert evaluated[3].lines == [12, 18]

    # 5. "Discounting first is better for customers" -> Unverifiable
    assert evaluated[4].verdict == ClaimVerdict.UNVERIFIABLE


def test_deterministic_claim_splitter_handles_section_3_3_and_edge_cases() -> None:
    profiles = extract_facts_from_python_source(
        CHECKOUT_SOURCE,
        file_path="shop/cart.py",
        module="cart",
    )
    checkout = profiles[0]
    transcript = (
        "It raises an error if the cart is empty. "
        "It checks the coupon is valid before discounting. "
        "It calls apply_discount. "
        "It catches errors from apply_discount. "
        "Discounting first is better for customers."
    )
    claims = extract_claims_deterministic(transcript, checkout)
    evaluated = match_claims(claims, checkout)
    assert [c.verdict for c in evaluated] == [
        ClaimVerdict.SUPPORTED,
        ClaimVerdict.SUPPORTED,
        ClaimVerdict.SUPPORTED,
        ClaimVerdict.CONTRADICTED,
        ClaimVerdict.UNVERIFIABLE,
    ]


def test_async_except_early_return_and_signature_facts() -> None:
    src = """@retry(3)
async def fetch_user(user_id, timeout=5):
    if user_id is None:
        return None
    try:
        return await client.get(user_id, timeout=timeout)
    except TimeoutError:
        raise RuntimeError("timed out")
"""
    profiles = extract_facts_from_python_source(src, file_path="app/users.py", module="users")
    assert len(profiles) == 1
    p = profiles[0]
    kinds = {f.kind for f in p.facts}
    assert {
        FactKind.SIGNATURE,
        FactKind.ASYNC,
        FactKind.CHECK,
        FactKind.EARLY_RETURN,
        FactKind.EXCEPT,
        FactKind.RAISE,
        FactKind.CALL,
    }.issubset(kinds)

    evaluated = match_claims(
        [
            ExtractedClaim(quote="The function is async", predicate="async", target="async"),
            ExtractedClaim(quote="It catches TimeoutError", predicate="except", target="TimeoutError"),
            ExtractedClaim(quote="It returns early when user_id is None", predicate="early_return", target="user_id is None"),
            ExtractedClaim(quote="Parameter timeout defaults to 5", predicate="signature", target="timeout"),
            ExtractedClaim(quote="It calls nonexistent_helper", predicate="call", target="nonexistent_helper"),
            ExtractedClaim(quote="It calls something", predicate="call", target=""),
        ],
        p,
    )
    assert evaluated[0].verdict == ClaimVerdict.SUPPORTED
    assert evaluated[1].verdict == ClaimVerdict.SUPPORTED
    assert evaluated[2].verdict == ClaimVerdict.SUPPORTED
    assert evaluated[3].verdict == ClaimVerdict.SUPPORTED
    assert evaluated[4].verdict == ClaimVerdict.CONTRADICTED
    assert evaluated[5].verdict == ClaimVerdict.UNVERIFIABLE
