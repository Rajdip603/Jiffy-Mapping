"""
scoring.py — Matching engine. Jaccard similarity + 10% brand boost.
"""
import re
from typing import List, Dict, Optional


def tokenize(s: str) -> set:
    s = re.sub(r"[^a-z0-9\s]", " ", str(s).lower())
    return {t for t in s.split() if len(t) >= 2}


def jaccard(a: set, b: set) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def confidence(score: float) -> str:
    from config import SCORE_HIGH, SCORE_MID
    if score >= SCORE_HIGH:
        return "HIGH"
    if score >= SCORE_MID:
        return "MID"
    return "LOW"


def score_jiffy_vs_jiomart(
    jiffy_name: str,
    jiffy_family: str,
    jiomart_rows: List[Dict],
    cats: Optional[List[str]],
    max_results: int = 10
) -> List[Dict]:
    """
    Score one Jiffy SKU against all JioMart SKUs in relevant categories.
    Returns top-N candidates sorted by score desc.
    """
    j_toks = tokenize(jiffy_name)
    first_word = jiffy_name.split()[0].lower() if jiffy_name else ""

    results = []
    for jsku in jiomart_rows:
        if cats and jsku["category"] not in cats:
            continue
        base  = jaccard(j_toks, jsku["_tokens"])
        boost = 0.10 if first_word and first_word in jsku["brand"].lower() else 0.0
        score = round(min(base + boost, 1.0), 4)
        if score == 0.0:
            continue
        conf = confidence(score)
        results.append({
            "jio_id":     jsku["jio_id"],
            "name":       jsku["name"],
            "brand":      jsku["brand"],
            "uom":        jsku["uom"],
            "category":   jsku["category"],
            "price":      jsku["price"],
            "url":        jsku["url"],
            "score":      score,
            "confidence": conf,
        })

    results.sort(key=lambda x: x["score"], reverse=True)
    return results[:max_results]


def explain_match(jiffy_name: str, jiomart_name: str, score: float, conf: str) -> str:
    """Human-readable explanation for why this match was suggested."""
    j_toks = tokenize(jiffy_name)
    jm_toks = tokenize(jiomart_name)
    shared = j_toks & jm_toks
    only_jiffy = j_toks - jm_toks
    only_jio = jm_toks - j_toks

    parts = []
    if shared:
        parts.append(f"Shared words: {', '.join(sorted(shared))}")
    if only_jiffy:
        parts.append(f"Only in Jiffy: {', '.join(sorted(only_jiffy))}")
    if only_jio:
        parts.append(f"Only in JioMart: {', '.join(sorted(only_jio))}")

    conf_note = {
        "HIGH": "Strong match — names are very similar.",
        "MID":  "Partial match — review carefully before accepting.",
        "LOW":  "Weak match — manual search recommended.",
    }.get(conf, "")

    return conf_note + (" | " + "; ".join(parts) if parts else "")
