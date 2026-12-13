"""Knowledge-base search over ``data/kb.json``.

A small TF-IDF style scorer: query tokens that appear in an article's title or
tags weigh three times as much as tokens in the body, each weighted by inverse
document frequency so common words ("order", "refund") do not dominate. No
external service, no embeddings, no key, deterministic output.
"""

from __future__ import annotations

import math
import re
from typing import Any

from langchain_core.tools import tool

from ..triage import STOPWORDS
from .store import get_store

TITLE_WEIGHT = 3.0
BODY_WEIGHT = 1.0
MIN_SCORE = 0.12


def _tokens(text: str) -> list[str]:
    words = re.findall(r"[a-z0-9']+", (text or "").lower())
    return [w for w in words if len(w) > 1 and w not in STOPWORDS]


def score_articles(
    query: str, articles: list[dict[str, Any]], top_k: int = 3
) -> list[dict[str, Any]]:
    query_tokens = _tokens(query)
    if not query_tokens:
        return []

    documents: list[dict[str, Any]] = []
    for article in articles:
        title_tags = " ".join([article.get("title", "")] + list(article.get("tags", [])))
        documents.append(
            {
                "article": article,
                "title_tokens": set(_tokens(title_tags)),
                "body_tokens": set(_tokens(article.get("body", ""))),
            }
        )

    total = len(documents) or 1
    idf: dict[str, float] = {}
    for token in set(query_tokens):
        df = sum(
            1 for doc in documents if token in doc["title_tokens"] or token in doc["body_tokens"]
        )
        idf[token] = math.log((1 + total) / (1 + df)) + 1.0

    denominator = sum(idf[t] * TITLE_WEIGHT for t in query_tokens) or 1.0
    scored: list[dict[str, Any]] = []
    for doc in documents:
        raw = 0.0
        for token in query_tokens:
            if token in doc["title_tokens"]:
                raw += idf[token] * TITLE_WEIGHT
            elif token in doc["body_tokens"]:
                raw += idf[token] * BODY_WEIGHT
        if raw <= 0:
            continue
        article = doc["article"]
        scored.append(
            {
                "id": article["id"],
                "title": article["title"],
                "score": round(min(1.0, raw / denominator), 3),
                "snippet": article["body"][:240].rsplit(" ", 1)[0] + "...",
            }
        )
    scored.sort(key=lambda hit: hit["score"], reverse=True)
    return scored[: max(1, top_k)]


@tool
def kb_search(query: str, top_k: int = 3) -> dict[str, Any]:
    """Search the internal help-centre knowledge base.

    Use for product how-tos, compatibility and warranty questions, troubleshooting
    steps, account and password help, and for quoting shipping, return or billing
    policy. Returns the best matching articles with an id, title, relevance score
    and snippet. An empty ``hits`` list means nothing matched and the ticket needs
    a human.

    Args:
        query: What the customer is asking about, in their own words.
        top_k: How many articles to return (1-5).
    """
    store = get_store()
    hits = score_articles(query, store.articles, top_k=max(1, min(5, int(top_k or 3))))
    hits = [hit for hit in hits if hit["score"] >= MIN_SCORE]
    return {
        "query": query,
        "hits": hits,
        "top_score": hits[0]["score"] if hits else 0.0,
        "found": bool(hits),
    }
