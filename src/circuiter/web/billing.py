"""Usage-based token billing, 6-build / 10-advisor free trial, Stripe Checkout, and Zelle top-ups."""

from __future__ import annotations

import hashlib
import hmac
import math
import os
import secrets
import time
from typing import Any, Literal, Optional

import httpx

FREE_TRIAL_BUILDS = 6
FREE_TRIAL_ADVISOR_PROMPTS = 10

# Transparent per-1M-token rates (USD) covering frontier LLM inference + KiCad 8 verification
INPUT_USD_PER_1M_TOKENS = 3.00
OUTPUT_USD_PER_1M_TOKENS = 15.00

MIN_BUILD_COST_CENTS = 5     # $0.05 floor per paid circuit build/edit
MIN_ADVISOR_COST_CENTS = 2   # $0.02 floor per paid advisor turn

MIN_TOPUP_CENTS = 500        # $5.00 minimum credit top-up
MAX_TOPUP_CENTS = 50000      # $500.00 maximum single top-up

CREDIT_PACKS: list[dict[str, Any]] = [
    {
        "id": "starter_5",
        "name": "Starter Pack",
        "amount_cents": 500,
        "price_usd": 5.00,
        "tagline": "Great for prototyping 15–40 boards or 150+ advisor prompts",
        "popular": False,
    },
    {
        "id": "builder_15",
        "name": "Builder Pack",
        "amount_cents": 1500,
        "price_usd": 15.00,
        "tagline": "Best for active hardware projects (~50–120 builds)",
        "popular": True,
    },
    {
        "id": "lab_50",
        "name": "Pro Lab Pack",
        "amount_cents": 5000,
        "price_usd": 50.00,
        "tagline": "Heavy multi-IC / 4-layer iteration & team prototyping",
        "popular": False,
    },
]

_COMPLEXITY_MULTIPLIER: dict[str, float] = {
    "simple": 1.00,
    "standard": 1.15,
    "complex": 1.30,
    "enterprise": 1.45,
}

_ZELLE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def estimate_text_tokens(text: str) -> int:
    """Deterministic ~4-chars-per-token estimator when a provider omits token counts."""
    cleaned = (text or "").strip()
    if not cleaned:
        return 0
    return max(1, (len(cleaned) + 3) // 4)


def classify_complexity(
    total_tokens: int,
    *,
    kind: str = "design",
    attempts: int = 1,
    component_count: int = 0,
    layers: int = 2,
) -> Literal["simple", "standard", "complex", "enterprise"]:
    """Classify task complexity from actual token usage plus board/iteration signals."""
    score = max(0, int(total_tokens))
    if layers >= 4:
        score += 12000
    if component_count >= 25:
        score += 10000
    elif component_count >= 12:
        score += 4000
    if attempts >= 3:
        score += 8000

    if kind == "advisor":
        if score >= 25000:
            return "complex"
        if score >= 8000:
            return "standard"
        return "simple"

    if score >= 80000:
        return "enterprise"
    if score >= 35000:
        return "complex"
    if score >= 12000:
        return "standard"
    return "simple"


def calculate_token_cost_cents(
    input_tokens: int,
    output_tokens: int,
    *,
    kind: str = "design",
    attempts: int = 1,
    component_count: int = 0,
    layers: int = 2,
) -> dict[str, Any]:
    """Rate token usage into a complexity tier and exact integer USD cents."""
    in_tok = max(0, int(input_tokens))
    out_tok = max(0, int(output_tokens))
    total_tok = in_tok + out_tok
    tier = classify_complexity(
        total_tok,
        kind=kind,
        attempts=attempts,
        component_count=component_count,
        layers=layers,
    )
    mult = _COMPLEXITY_MULTIPLIER[tier]
    raw_usd = (
        (in_tok / 1_000_000.0) * INPUT_USD_PER_1M_TOKENS
        + (out_tok / 1_000_000.0) * OUTPUT_USD_PER_1M_TOKENS
    ) * mult
    floor_cents = MIN_ADVISOR_COST_CENTS if kind == "advisor" else MIN_BUILD_COST_CENTS
    cost_cents = max(floor_cents, int(math.ceil(raw_usd * 100.0)))
    return {
        "input_tokens": in_tok,
        "output_tokens": out_tok,
        "total_tokens": total_tok,
        "complexity_tier": tier,
        "complexity_multiplier": mult,
        "cost_cents": cost_cents,
        "cost_usd": round(cost_cents / 100.0, 2),
    }


def evaluate_quota(
    billing_state: dict[str, Any],
    *,
    kind: Literal["design", "edit", "advisor"],
) -> dict[str, Any]:
    """Check whether a user can run `kind` using free trial or prepaid credit balance."""
    builds_used = int(billing_state.get("trial_builds_used") or 0)
    advisor_used = int(billing_state.get("trial_advisor_used") or 0)
    balance_cents = int(billing_state.get("credit_balance_cents") or 0)

    builds_rem = max(0, FREE_TRIAL_BUILDS - builds_used)
    advisor_rem = max(0, FREE_TRIAL_ADVISOR_PROMPTS - advisor_used)

    if kind == "advisor":
        if advisor_rem > 0:
            return {
                "allowed": True,
                "use_free_trial": True,
                "required_min_cents": 0,
                "trial_builds_remaining": builds_rem,
                "trial_advisor_remaining": advisor_rem,
                "credit_balance_cents": balance_cents,
                "reason": None,
            }
        min_needed = MIN_ADVISOR_COST_CENTS
        if balance_cents >= min_needed:
            return {
                "allowed": True,
                "use_free_trial": False,
                "required_min_cents": min_needed,
                "trial_builds_remaining": builds_rem,
                "trial_advisor_remaining": 0,
                "credit_balance_cents": balance_cents,
                "reason": None,
            }
        return {
            "allowed": False,
            "use_free_trial": False,
            "required_min_cents": min_needed,
            "trial_builds_remaining": builds_rem,
            "trial_advisor_remaining": 0,
            "credit_balance_cents": balance_cents,
            "reason": (
                f"You have used all {FREE_TRIAL_ADVISOR_PROMPTS} free Advisor prompts. "
                "Add pay-as-you-go credits on /pricing to keep designing."
            ),
        }

    # Circuit build (design or edit)
    if builds_rem > 0:
        return {
            "allowed": True,
            "use_free_trial": True,
            "required_min_cents": 0,
            "trial_builds_remaining": builds_rem,
            "trial_advisor_remaining": advisor_rem,
            "credit_balance_cents": balance_cents,
            "reason": None,
        }
    min_needed = MIN_BUILD_COST_CENTS
    if balance_cents >= min_needed:
        return {
            "allowed": True,
            "use_free_trial": False,
            "required_min_cents": min_needed,
            "trial_builds_remaining": 0,
            "trial_advisor_remaining": advisor_rem,
            "credit_balance_cents": balance_cents,
            "reason": None,
        }
    return {
        "allowed": False,
        "use_free_trial": False,
        "required_min_cents": min_needed,
        "trial_builds_remaining": 0,
        "trial_advisor_remaining": advisor_rem,
        "credit_balance_cents": balance_cents,
        "reason": (
            f"You have used all {FREE_TRIAL_BUILDS} free circuit builds. "
            "Add pay-as-you-go credits on /pricing to continue building."
        ),
    }


def generate_zelle_reference_code() -> str:
    """Generate a short, unambiguous memo code like `CIRC-7K9M2P` for Zelle verification."""
    suffix = "".join(secrets.choice(_ZELLE_ALPHABET) for _ in range(6))
    return f"CIRC-{suffix}"


def zelle_config() -> dict[str, Any]:
    """Return owner-configured Zelle payment instructions from environment variables."""
    recipient = os.environ.get("CIRCUITER_ZELLE_RECIPIENT", "").strip()
    recipient_name = os.environ.get("CIRCUITER_ZELLE_NAME", "Circuiter").strip() or "Circuiter"
    instructions = os.environ.get(
        "CIRCUITER_ZELLE_INSTRUCTIONS",
        "Send the exact USD amount via Zelle with your unique reference code in the memo, "
        "then submit your sender name below. Credits are added as soon as the transfer is verified.",
    ).strip()
    return {
        "enabled": True,
        "configured": bool(recipient),
        "recipient": recipient,
        "recipient_name": recipient_name,
        "instructions": instructions,
    }


def stripe_config() -> dict[str, Any]:
    """Return Stripe Checkout readiness without exposing secret keys."""
    secret_key = os.environ.get("STRIPE_SECRET_KEY", "").strip()
    webhook_secret = os.environ.get("STRIPE_WEBHOOK_SECRET", "").strip()
    return {
        "configured": bool(secret_key and webhook_secret),
        "webhook_configured": bool(webhook_secret),
    }


def create_stripe_checkout_session(
    *,
    user_id: str,
    user_email: str,
    amount_cents: int,
    success_url: str,
    cancel_url: str,
    pack_name: str = "Circuiter Pay-As-You-Go Credits",
) -> dict[str, Any]:
    """Create a one-time Stripe Checkout Session for prepaid Circuiter credits via httpx."""
    secret_key = os.environ.get("STRIPE_SECRET_KEY", "").strip()
    webhook_secret = os.environ.get("STRIPE_WEBHOOK_SECRET", "").strip()
    if not secret_key or not webhook_secret:
        raise ValueError(
            "Stripe is not fully configured on this server (set both STRIPE_SECRET_KEY and STRIPE_WEBHOOK_SECRET)."
        )
    if amount_cents < MIN_TOPUP_CENTS or amount_cents > MAX_TOPUP_CENTS:
        raise ValueError(
            f"Top-up amount must be between ${MIN_TOPUP_CENTS / 100:.2f} and ${MAX_TOPUP_CENTS / 100:.2f}."
        )

    form_data = {
        "mode": "payment",
        "success_url": success_url,
        "cancel_url": cancel_url,
        "customer_email": user_email,
        "client_reference_id": user_id,
        "metadata[user_id]": user_id,
        "metadata[amount_cents]": str(int(amount_cents)),
        "metadata[product]": "circuiter_credits",
        "line_items[0][quantity]": "1",
        "line_items[0][price_data][currency]": "usd",
        "line_items[0][price_data][unit_amount]": str(int(amount_cents)),
        "line_items[0][price_data][product_data][name]": pack_name,
        "line_items[0][price_data][product_data][description]": (
            "Prepaid token-usage credits for Circuiter PCB builds & Hardware Advisor prompts."
        ),
    }
    resp = httpx.post(
        "https://api.stripe.com/v1/checkout/sessions",
        data=form_data,
        auth=(secret_key, ""),
        timeout=20.0,
    )
    if resp.status_code >= 400:
        detail = resp.text[:300]
        raise RuntimeError(f"Stripe Checkout session failed ({resp.status_code}): {detail}")
    data = resp.json()
    return {
        "session_id": data["id"],
        "checkout_url": data["url"],
        "amount_cents": int(amount_cents),
    }


def verify_stripe_webhook_signature(
    payload: bytes,
    sig_header: str,
    webhook_secret: str,
    *,
    tolerance_s: int = 300,
) -> bool:
    """Verify Stripe's `Stripe-Signature` HMAC-SHA256 header with replay protection."""
    if not sig_header or not webhook_secret:
        return False
    parts: dict[str, list[str]] = {}
    for item in sig_header.split(","):
        if "=" not in item:
            continue
        k, v = item.split("=", 1)
        parts.setdefault(k.strip(), []).append(v.strip())
    timestamps = parts.get("t") or []
    signatures = parts.get("v1") or []
    if not timestamps or not signatures:
        return False
    try:
        ts = int(timestamps[0])
    except ValueError:
        return False
    if tolerance_s > 0 and abs(int(time.time()) - ts) > tolerance_s:
        return False
    signed_payload = f"{ts}.".encode("utf-8") + payload
    expected = hmac.new(webhook_secret.encode("utf-8"), signed_payload, hashlib.sha256).hexdigest()
    return any(hmac.compare_digest(expected, sig) for sig in signatures)


def public_pricing_info() -> dict[str, Any]:
    """Public pricing & rate-card metadata shown on `/pricing` and in Studio."""
    return {
        "free_trial": {
            "circuit_builds": FREE_TRIAL_BUILDS,
            "advisor_prompts": FREE_TRIAL_ADVISOR_PROMPTS,
        },
        "rates": {
            "input_usd_per_1m_tokens": INPUT_USD_PER_1M_TOKENS,
            "output_usd_per_1m_tokens": OUTPUT_USD_PER_1M_TOKENS,
            "min_build_usd": round(MIN_BUILD_COST_CENTS / 100.0, 2),
            "min_advisor_usd": round(MIN_ADVISOR_COST_CENTS / 100.0, 2),
            "complexity_multipliers": _COMPLEXITY_MULTIPLIER,
        },
        "packs": CREDIT_PACKS,
        "stripe": stripe_config(),
        "zelle": zelle_config(),
    }
