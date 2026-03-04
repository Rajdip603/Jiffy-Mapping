"""
ingest.py — Reads Excel files, scores all SKUs, writes to PostgreSQL.
Called automatically by server.py on first boot when DB is empty.
Safe to re-run: uses ON CONFLICT DO UPDATE everywhere.
"""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from openpyxl import load_workbook
from datetime import datetime
import db, scoring
from config import JIFFY_FILE, JIOMART_FILE, FAMILY_TO_CAT, MAX_AI_CANDIDATES


def load_jiomart():
    print(f"[ingest] Loading JioMart...")
    wb = load_workbook(JIOMART_FILE, read_only=True, data_only=True)
    ws = wb["Mapping Workbook"]
    rows = list(ws.iter_rows(values_only=True))
    skus = []
    for i, row in enumerate(rows[2:]):
        if not row[2]:
            continue
        price_raw = row[5]
        skus.append({
            "jio_id":   i,
            "name":     str(row[2]).strip(),
            "brand":    str(row[3]).strip() if row[3] else "",
            "uom":      str(row[4]).strip() if row[4] else "",
            "category": str(row[1]).strip() if row[1] else "",
            "price":    float(price_raw) if price_raw and str(price_raw) not in ("nan","None","") else None,
            "url":      str(row[7]).strip() if len(row) > 7 and row[7] else "",
            "tokens":   " ".join(scoring.tokenize(str(row[2]))),
            "_tokens":  scoring.tokenize(str(row[2])),
        })
    wb.close()
    print(f"[ingest] {len(skus)} JioMart SKUs loaded")
    return skus


def load_jiffy():
    print(f"[ingest] Loading Jiffy...")
    wb = load_workbook(JIFFY_FILE, read_only=True, data_only=True)
    ws = wb.active
    rows = list(ws.iter_rows(values_only=True))
    skus = []
    for row in rows[1:]:
        if not row[0]:
            continue
        skus.append({
            "article_id": str(row[0]).strip(),
            "name":       str(row[1]).strip(),
            "grp":        str(row[2]).strip() if row[2] else "",
            "family":     str(row[3]).strip() if row[3] else "",
        })
    wb.close()
    print(f"[ingest] {len(skus)} Jiffy SKUs loaded")
    return skus


def run():
    print("\n[ingest] Starting full ingest...")
    db.init_schema()

    jiomart = load_jiomart()
    jiffy   = load_jiffy()

    # Write JioMart in one batch
    db.upsert_jiomart([{
        "jio_id": j["jio_id"], "name": j["name"], "brand": j["brand"],
        "uom": j["uom"], "category": j["category"], "price": j["price"],
        "url": j["url"], "tokens": j["tokens"],
    } for j in jiomart])

    # Score Jiffy SKUs in batches of 200
    now = datetime.now().isoformat(timespec="seconds")
    jiffy_batch, cand_batch = [], []

    for i, jsku in enumerate(jiffy):
        if i > 0 and i % 200 == 0:
            print(f"[ingest] {i}/{len(jiffy)}...")
            db.upsert_jiffy(jiffy_batch)
            db.upsert_candidates(cand_batch)
            jiffy_batch, cand_batch = [], []

        cats  = FAMILY_TO_CAT.get(jsku["family"])
        cands = scoring.score_jiffy_vs_jiomart(
            jsku["name"], jsku["family"], jiomart, cats, MAX_AI_CANDIDATES
        )
        top = cands[0] if cands else None

        jiffy_batch.append({
            "article_id":  jsku["article_id"],
            "name":        jsku["name"],
            "grp":         jsku["grp"],
            "family":      jsku["family"],
            "tokens":      " ".join(scoring.tokenize(jsku["name"])),
            "top_conf":    top["confidence"] if top else "LOW",
            "top_score":   top["score"]      if top else 0.0,
            "ingested_at": now,
        })
        for rank, cand in enumerate(cands):
            cand_batch.append({
                "jiffy_id":   jsku["article_id"],
                "rank":       rank,
                "jio_id":     cand["jio_id"],
                "score":      cand["score"],
                "confidence": cand["confidence"],
            })

    if jiffy_batch:
        db.upsert_jiffy(jiffy_batch)
        db.upsert_candidates(cand_batch)

    s = db.get_stats()
    print(f"\n[ingest] Complete — {s['total']} SKUs | HIGH={s['high']} MID={s['mid']} LOW={s['low']}")


if __name__ == "__main__":
    run()
