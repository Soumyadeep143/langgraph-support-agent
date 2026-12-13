"""Ticket triage: entity extraction plus a two-tier intent classifier.

Tier 1 is the LLM (any provider from ``config.llm_settings``). Tier 2 is the
deterministic rule scorer below, which is also the only tier used in stub mode.
Both return the same ``Triage`` object, so the graph does not care which ran;
``triage_source`` records it for the trace and the eval report.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from .llm import LLMClient
from .state import INTENTS

# --------------------------------------------------------------------- entities
ORDER_RE = re.compile(r"\bORD[\s\-_#]?(\d{3,5})\b", re.I)
CUSTOMER_RE = re.compile(r"\bCUST[\s\-_]?(\d{3})\b", re.I)
EMAIL_RE = re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b")

# Tie-break order: the most specific intent wins when scores are equal.
PRIORITY = (
    "cancel_order",
    "refund_request",
    "billing_dispute",
    "account_access",
    "complaint",
    "technical_issue",
    "order_status",
    "product_question",
)

# (weight, pattern). Weight 3 = decisive phrase, 2 = strong signal, 1 = weak signal.
PATTERNS: dict[str, tuple[tuple[float, str], ...]] = {
    "cancel_order": (
        (3, r"\bcancel (?:my |the |this |that )?(?:order|purchase|subscription)\b"),
        (3, r"\bcancel (?:it|that|them)\b"),
        (3, r"\b(?:stop|hold) (?:the |my )?(?:order|shipment)\b"),
        (2, r"\bdon'?t (?:ship|send) (?:it|them|my order)\b"),
        (1, r"\bcancel\b"),
    ),
    "refund_request": (
        (3, r"\brefund\b"),
        (3, r"\bmoney back\b"),
        (3, r"\b(?:want|need|like|request(?:ing)?) (?:a |my )?(?:refund|return)\b"),
        (2, r"\breturn (?:it|this|them|the (?:item|order|lamp|watch|earbuds|machine))\b"),
        (2, r"\bsend (?:it|them) back\b"),
        (2, r"\breimburse"),
        (1, r"\breturn\b"),
    ),
    "billing_dispute": (
        (3, r"\bcharged (?:me )?(?:twice|two times|double)\b"),
        (3, r"\b(?:double|duplicate|extra) charge"),
        (3, r"\bovercharg"),
        (3, r"\bunauthori[sz]ed (?:charge|payment|transaction)\b"),
        (2, r"\bwrong amount\b"),
        (2, r"\b(?:invoice|billing|receipt)\b"),
        (1, r"\bcharged\b"),
        (1, r"\bpayment\b"),
    ),
    "account_access": (
        (3, r"\b(?:can'?t|cannot|unable to|can not) (?:log ?in|sign ?in|access my account)\b"),
        (3, r"\blocked out\b"),
        (3, r"\breset (?:my )?(?:password|account)\b"),
        (3, r"\bforgot (?:my )?password\b"),
        (3, r"\breset link\b"),
        (2, r"\bpassword\b"),
        (2, r"\bverification code\b"),
        (2, r"\b(?:2fa|two[-\s]?factor|otp)\b"),
        (1, r"\baccount (?:access|locked)\b"),
    ),
    "complaint": (
        (
            3,
            r"\b(?:speak|talk|connect) (?:to|with) (?:a |an |the )?(?:human|person|agent|manager|supervisor|someone|real person)\b",
        ),
        (3, r"\bescalat"),
        (2, r"\bmanager\b"),
        (2, r"\bsupervisor\b"),
        (2, r"\bcomplaint\b"),
        (2, r"\b(?:third|fourth|fifth) time\b"),
        (2, r"\b(?:unacceptable|ridiculous|outrageous|furious|fed up|sick of)\b"),
        (1, r"\b(?:terrible|awful|worst|angry|annoyed)\b"),
    ),
    "technical_issue": (
        (3, r"\bwon'?t (?:turn on|pair|connect|charge|start|boot|power)\b"),
        (3, r"\b(?:isn'?t|not|no longer) (?:working|pairing|connecting|charging|responding)\b"),
        (3, r"\bkeeps? (?:disconnecting|dropping|crashing|freezing|restarting|failing)\b"),
        (2, r"\b(?:disconnect|disconnecting|reconnect)\w*\b"),
        (2, r"\b(?:crash|crashes|crashing|frozen|freezes|glitch\w*)\b"),
        (2, r"\berror (?:message|code|says)\b"),
        (2, r"\bnot pairing\b"),
        (2, r"\bdead on arrival\b"),
        (2, r"\b(flicker\w*|buzz\w*|whin\w*|overheat\w*|leak\w*|smells? of burning)\b"),
        (1, r"\bbroken\b"),
        (1, r"\bapp (?:keeps|won'?t|crashes)\b"),
    ),
    "order_status": (
        (3, r"\bwhere(?:'?s| is| are) my (?:order|parcel|package|delivery|shipment)\b"),
        (3, r"\b(?:hasn'?t|has not|still not|never) (?:arrived|shipped|been delivered|received)\b"),
        (3, r"\btracking (?:number|link|update|info)\b"),
        (2, r"\btracking\b"),
        (2, r"\b(?:any|status) update\b"),
        (
            2,
            r"\bwhen (?:will|does|should) (?:it|my order|the order|the package|the parcel) (?:arrive|ship|get here|be delivered)\b",
        ),
        (2, r"\bdelivery (?:status|date|estimate|window)\b"),
        (1, r"\bshipped\b"),
        (1, r"\bdispatch(?:ed)?\b"),
    ),
    "product_question": (
        (3, r"\bhow (?:do|does|can|should) (?:i|you|it|we)\b"),
        (3, r"\bhow (?:often|long|much|many)\b"),
        (3, r"\bcompatib\w*\b"),
        (2, r"\bwork(?:s)? with\b"),
        (2, r"\bwarranty\b"),
        (2, r"\bdescal\w*\b"),
        (2, r"\b(?:spec|specs|specification)s?\b"),
        (2, r"\bwhat(?:'?s| is) the difference\b"),
        (1, r"\bhow to\b"),
        (1, r"\bcan (?:i|it) use\b"),
    ),
}

DEFECT_RE = re.compile(
    r"\b(damaged|broken|defective|faulty|cracked|dead on arrival|doa|arrived broken|"
    r"not working|stopped working|stopped charging|leak\w*|overheat\w*|"
    r"smells? of burning|died)\b",
    re.I,
)
OPENED_RE = re.compile(
    r"\b(opened|unboxed|used it|used them|wore it|tried it|out of the box)\b", re.I
)
SEALED_RE = re.compile(r"\b(unopened|sealed|never opened|brand new in box)\b", re.I)
URGENT_RE = re.compile(
    r"\b(urgent|asap|immediately|right now|emergency|today|still waiting|"
    r"been waiting|days now|weeks now)\b",
    re.I,
)
NEGATIVE_RE = re.compile(
    r"\b(terrible|awful|worst|angry|furious|ridiculous|unacceptable|annoyed|frustrat\w*|"
    r"disappoint\w*|fed up|sick of)\b",
    re.I,
)
HANDOFF_RE = re.compile(
    r"\b(?:speak|talk|connect|put me through) (?:to|with) (?:a |an |the )?"
    r"(?:human|person|agent|manager|supervisor|someone|real person)\b"
    r"|\bescalate (?:this|it|my)\b"
    r"|\bget me a (?:human|person|manager)\b"
    r"|\braise a complaint\b",
    re.I,
)
PRIOR_ORDER_RE = re.compile(
    r"\b(that order|same order|this order|my order|the order|it|them|those|that one|"
    r"the same one)\b",
    re.I,
)

STOPWORDS = {
    "a",
    "about",
    "after",
    "all",
    "also",
    "am",
    "an",
    "and",
    "any",
    "are",
    "as",
    "at",
    "be",
    "been",
    "before",
    "but",
    "by",
    "can",
    "could",
    "did",
    "do",
    "does",
    "for",
    "from",
    "get",
    "got",
    "had",
    "has",
    "have",
    "he",
    "her",
    "here",
    "him",
    "his",
    "how",
    "i",
    "if",
    "in",
    "into",
    "is",
    "it",
    "its",
    "just",
    "me",
    "more",
    "my",
    "no",
    "not",
    "now",
    "of",
    "on",
    "or",
    "our",
    "out",
    "please",
    "she",
    "should",
    "so",
    "some",
    "still",
    "that",
    "the",
    "their",
    "them",
    "then",
    "there",
    "these",
    "they",
    "this",
    "to",
    "too",
    "up",
    "us",
    "was",
    "we",
    "were",
    "what",
    "when",
    "where",
    "which",
    "who",
    "why",
    "will",
    "with",
    "would",
    "you",
    "your",
}


@dataclass
class Triage:
    intent: str
    confidence: float
    urgency: str
    sentiment: str
    rationale: str
    source: str
    scores: dict[str, float] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "intent": self.intent,
            "confidence": self.confidence,
            "urgency": self.urgency,
            "sentiment": self.sentiment,
            "rationale": self.rationale,
            "source": self.source,
            "scores": self.scores,
        }


# ---------------------------------------------------------------- entity helpers
def extract_entities(text: str) -> dict[str, Any]:
    order = ORDER_RE.search(text or "")
    customer = CUSTOMER_RE.search(text or "")
    email = EMAIL_RE.search(text or "")
    return {
        "order_id": f"ORD-{order.group(1)}" if order else None,
        "customer_id": f"CUST-{customer.group(1)}" if customer else None,
        "email": email.group(0).lower() if email else None,
    }


def infer_condition(text: str) -> dict[str, Any]:
    """What the customer says about the item's state, used by the refund tool."""
    lowered = text or ""
    return {
        "defective": bool(DEFECT_RE.search(lowered)),
        "opened": bool(OPENED_RE.search(lowered)),
        "sealed": bool(SEALED_RE.search(lowered)),
    }


def mentions_prior_order(text: str) -> bool:
    """True when the message refers back to an order discussed earlier in the thread."""
    lowered = text or ""
    if ORDER_RE.search(lowered):
        return False
    return bool(PRIOR_ORDER_RE.search(lowered))


def keywords(text: str) -> list[str]:
    words = re.findall(r"[a-z0-9']+", (text or "").lower())
    return [w for w in words if len(w) > 1 and w not in STOPWORDS]


# --------------------------------------------------------------------- rules
def classify_rules(text: str) -> Triage:
    lowered = text or ""
    scores: dict[str, float] = {}
    hits: dict[str, list[str]] = {}
    for intent, patterns in PATTERNS.items():
        score = 0.0
        matched: list[str] = []
        for weight, pattern in patterns:
            if re.search(pattern, lowered, re.I):
                score += weight
                matched.append(pattern)
        if score:
            scores[intent] = round(score, 2)
            hits[intent] = matched

    if not scores:
        return Triage(
            intent="unknown",
            confidence=0.0,
            urgency="high" if URGENT_RE.search(lowered) else "normal",
            sentiment="negative" if NEGATIVE_RE.search(lowered) else "neutral",
            rationale="No rule matched; no intent signal in the ticket.",
            source="rules",
            scores={},
        )

    best = max(scores.values())
    tied = [intent for intent, score in scores.items() if score == best]
    tied.sort(key=lambda name: PRIORITY.index(name) if name in PRIORITY else 99)
    intent = tied[0]
    runner_up = max([s for name, s in scores.items() if name != intent], default=0.0)
    confidence = round(min(0.96, 0.40 + 0.06 * best + 0.06 * (best - runner_up)), 2)

    # An explicit request for a human always wins: the customer has told us the
    # automation is not what they want, whatever else the message is about.
    handoff = bool(HANDOFF_RE.search(lowered))
    if handoff:
        intent = "complaint"
        confidence = max(confidence, 0.82)

    urgency = "high" if (URGENT_RE.search(lowered) or intent == "complaint") else "normal"
    sentiment = "negative" if (NEGATIVE_RE.search(lowered) or intent == "complaint") else "neutral"
    rationale = (
        f"Rule scorer picked {intent} (score {best:g}, next best {runner_up:g}) "
        f"from {len(hits.get(intent, []))} matching phrase(s)."
    )
    return Triage(
        intent=intent,
        confidence=confidence,
        urgency=urgency,
        sentiment=sentiment,
        rationale=rationale,
        source="rules",
        scores=scores,
    )


# ----------------------------------------------------------------------- LLM
SYSTEM_PROMPT = (
    "You are the triage stage of a customer-support agent for an online hardware store. "
    "Classify the customer's latest message into exactly one intent.\n"
    "Intents: cancel_order, refund_request, billing_dispute, account_access, complaint, "
    "technical_issue, order_status, product_question, unknown.\n"
    "Rules: a request to cancel an unshipped order is cancel_order; a request for money "
    "back is refund_request; a duplicate or wrong charge is billing_dispute; login or "
    "password trouble is account_access; a demand for a human, or abuse about repeated "
    "failures, is complaint; a broken device or failing app is technical_issue; a question "
    "about shipping progress is order_status; a question about how a product works, its "
    "compatibility or warranty is product_question.\n"
    'Reply with JSON only: {"intent": str, "confidence": float 0-1, '
    '"urgency": "high"|"normal", "sentiment": "negative"|"neutral"|"positive", '
    '"rationale": str (max 25 words)}.'
)


def classify_llm(text: str, client: LLMClient) -> Triage | None:
    payload = client.complete_json(
        SYSTEM_PROMPT,
        f"Customer message:\n{(text or '').strip()[:2000]}",
        max_tokens=300,
    )
    if not payload:
        return None
    intent = str(payload.get("intent", "")).strip().lower()
    if intent not in INTENTS:
        return None
    try:
        confidence = float(payload.get("confidence", 0.0))
    except (TypeError, ValueError):
        confidence = 0.0
    urgency = str(payload.get("urgency", "normal")).strip().lower()
    sentiment = str(payload.get("sentiment", "neutral")).strip().lower()
    return Triage(
        intent=intent,
        confidence=max(0.0, min(1.0, round(confidence, 2))),
        urgency=urgency if urgency in {"high", "normal", "low"} else "normal",
        sentiment=sentiment if sentiment in {"negative", "neutral", "positive"} else "neutral",
        rationale=str(payload.get("rationale", ""))[:200],
        source="llm",
    )


def triage(text: str, client: LLMClient | None = None) -> Triage:
    """LLM triage when a provider is configured and healthy, else the rule scorer."""
    if client is not None and client.available:
        result = classify_llm(text, client)
        if result is not None:
            return result
    return classify_rules(text)
