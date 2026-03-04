"""
db.py — PostgreSQL data layer.
Uses DATABASE_URL from environment (Railway injects this automatically).
Identical function signatures as the SQLite version — nothing else changes.
"""
import os
import threading
from datetime import datetime
from typing import Optional, List, Dict
from contextlib import contextmanager

import psycopg2
import psycopg2.extras

from config import DATABASE_URL

_lock = threading.Lock()


@contextmanager
def _conn():
    url = DATABASE_URL
    # Railway sometimes gives postgres:// but psycopg2 needs postgresql://
    if url.startswith("postgres://"):
        url = url.replace("postgres://", "postgresql://", 1)
    conn = psycopg2.connect(url, cursor_factory=psycopg2.extras.RealDictCursor)
    conn.autocommit = False
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


# ── Schema ────────────────────────────────────────────────────────────────

def init_schema():
    with _conn() as c:
        cur = c.cursor()
        cur.execute("""
        CREATE TABLE IF NOT EXISTS jiffy_skus (
            id          SERIAL PRIMARY KEY,
            article_id  TEXT   NOT NULL UNIQUE,
            name        TEXT   NOT NULL,
            grp         TEXT,
            family      TEXT,
            tokens      TEXT,
            top_conf    TEXT,
            top_score   REAL,
            ingested_at TEXT
        );

        CREATE TABLE IF NOT EXISTS jiomart_skus (
            id          SERIAL PRIMARY KEY,
            jio_id      INTEGER NOT NULL UNIQUE,
            name        TEXT    NOT NULL,
            brand       TEXT,
            uom         TEXT,
            category    TEXT,
            price       REAL,
            url         TEXT,
            tokens      TEXT
        );

        CREATE TABLE IF NOT EXISTS candidates (
            id          SERIAL PRIMARY KEY,
            jiffy_id    TEXT    NOT NULL REFERENCES jiffy_skus(article_id),
            rank        INTEGER NOT NULL,
            jio_id      INTEGER NOT NULL,
            score       REAL,
            confidence  TEXT,
            UNIQUE(jiffy_id, rank)
        );

        CREATE TABLE IF NOT EXISTS decisions (
            id            SERIAL PRIMARY KEY,
            jiffy_id      TEXT    NOT NULL UNIQUE,
            jiffy_name    TEXT,
            status        TEXT    NOT NULL,
            jio_id        INTEGER,
            jio_name      TEXT,
            jio_brand     TEXT,
            jio_uom       TEXT,
            jio_price     REAL,
            jio_url       TEXT,
            score         REAL,
            confidence    TEXT,
            remarks       TEXT,
            decided_by    TEXT,
            decided_at    TEXT,
            change_count  INTEGER DEFAULT 0
        );

        CREATE TABLE IF NOT EXISTS audit_log (
            id            SERIAL PRIMARY KEY,
            jiffy_id      TEXT    NOT NULL,
            jiffy_name    TEXT,
            event_type    TEXT    NOT NULL,
            status        TEXT,
            jio_id        INTEGER,
            jio_name      TEXT,
            jio_uom       TEXT,
            jio_price     REAL,
            prev_jio_id   INTEGER,
            change_reason TEXT,
            decided_by    TEXT,
            ts            TEXT    NOT NULL
        );

        CREATE TABLE IF NOT EXISTS checkpoints (
            user_name   TEXT PRIMARY KEY,
            jiffy_id    TEXT NOT NULL,
            saved_at    TEXT NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_decisions_jiffy   ON decisions(jiffy_id);
        CREATE INDEX IF NOT EXISTS idx_decisions_status  ON decisions(status);
        CREATE INDEX IF NOT EXISTS idx_candidates_jiffy  ON candidates(jiffy_id);
        CREATE INDEX IF NOT EXISTS idx_jiomart_cat       ON jiomart_skus(category);
        CREATE INDEX IF NOT EXISTS idx_jiffy_conf        ON jiffy_skus(top_conf);
        """)
    print("[db] Schema ready")


# ── Bulk upserts ──────────────────────────────────────────────────────────

def upsert_jiffy(rows: List[Dict]):
    if not rows:
        return
    with _lock:
        with _conn() as c:
            cur = c.cursor()
            psycopg2.extras.execute_values(cur, """
                INSERT INTO jiffy_skus
                    (article_id, name, grp, family, tokens, top_conf, top_score, ingested_at)
                VALUES %s
                ON CONFLICT(article_id) DO UPDATE SET
                    name=EXCLUDED.name, grp=EXCLUDED.grp, family=EXCLUDED.family,
                    tokens=EXCLUDED.tokens, top_conf=EXCLUDED.top_conf,
                    top_score=EXCLUDED.top_score, ingested_at=EXCLUDED.ingested_at
            """, [(r["article_id"], r["name"], r["grp"], r["family"],
                   r["tokens"], r["top_conf"], r["top_score"], r["ingested_at"])
                  for r in rows])
    print(f"[db] Upserted {len(rows)} jiffy SKUs")


def upsert_jiomart(rows: List[Dict]):
    if not rows:
        return
    with _lock:
        with _conn() as c:
            cur = c.cursor()
            psycopg2.extras.execute_values(cur, """
                INSERT INTO jiomart_skus
                    (jio_id, name, brand, uom, category, price, url, tokens)
                VALUES %s
                ON CONFLICT(jio_id) DO UPDATE SET
                    name=EXCLUDED.name, brand=EXCLUDED.brand, uom=EXCLUDED.uom,
                    category=EXCLUDED.category, price=EXCLUDED.price,
                    url=EXCLUDED.url, tokens=EXCLUDED.tokens
            """, [(r["jio_id"], r["name"], r["brand"], r["uom"],
                   r["category"], r["price"], r["url"], r["tokens"])
                  for r in rows])
    print(f"[db] Upserted {len(rows)} JioMart SKUs")


def upsert_candidates(rows: List[Dict]):
    if not rows:
        return
    with _lock:
        with _conn() as c:
            cur = c.cursor()
            psycopg2.extras.execute_values(cur, """
                INSERT INTO candidates (jiffy_id, rank, jio_id, score, confidence)
                VALUES %s
                ON CONFLICT(jiffy_id, rank) DO UPDATE SET
                    jio_id=EXCLUDED.jio_id, score=EXCLUDED.score,
                    confidence=EXCLUDED.confidence
            """, [(r["jiffy_id"], r["rank"], r["jio_id"],
                   r["score"], r["confidence"]) for r in rows])


def get_jiffy_count() -> int:
    with _conn() as c:
        cur = c.cursor()
        cur.execute("SELECT COUNT(*) AS n FROM jiffy_skus")
        return cur.fetchone()["n"]


def get_jiomart_count() -> int:
    with _conn() as c:
        cur = c.cursor()
        cur.execute("SELECT COUNT(*) AS n FROM jiomart_skus")
        return cur.fetchone()["n"]


# ── Queue ─────────────────────────────────────────────────────────────────

def get_queue(confidence_filter: Optional[str] = None) -> List[Dict]:
    conf_order = "CASE j.top_conf WHEN 'HIGH' THEN 0 WHEN 'MID' THEN 1 ELSE 2 END"
    status_order = "CASE WHEN d.status IS NULL THEN 0 ELSE 1 END"
    where = ""
    params = []
    if confidence_filter:
        where = "WHERE j.top_conf = %s"
        params = [confidence_filter]
    with _conn() as c:
        cur = c.cursor()
        cur.execute(f"""
            SELECT j.article_id, j.name, j.family, j.top_conf, j.top_score,
                   COALESCE(d.status, 'Pending') AS status,
                   d.jio_name, d.decided_by, d.decided_at
            FROM   jiffy_skus j
            LEFT JOIN decisions d ON d.jiffy_id = j.article_id
            {where}
            ORDER BY {conf_order}, {status_order}, j.name
        """, params)
        return [dict(r) for r in cur.fetchall()]


def get_sku_detail(article_id: str) -> Optional[Dict]:
    with _conn() as c:
        cur = c.cursor()
        cur.execute("""
            SELECT j.*, COALESCE(d.status,'Pending') AS status
            FROM jiffy_skus j
            LEFT JOIN decisions d ON d.jiffy_id = j.article_id
            WHERE j.article_id = %s
        """, [article_id])
        j = cur.fetchone()
        if not j:
            return None
        j = dict(j)

        cur.execute("""
            SELECT ca.rank, ca.score, ca.confidence,
                   jm.jio_id, jm.name, jm.brand, jm.uom,
                   jm.category, jm.price, jm.url
            FROM candidates ca
            JOIN jiomart_skus jm ON jm.jio_id = ca.jio_id
            WHERE ca.jiffy_id = %s
            ORDER BY ca.rank
        """, [article_id])
        cands = [dict(r) for r in cur.fetchall()]

        from config import CONFIDENCE_RULES
        for cand in cands:
            rules = CONFIDENCE_RULES.get(cand["confidence"], {})
            cand["accept_allowed"]   = rules.get("accept_allowed", False)
            cand["confirm_required"] = rules.get("confirm_required", False)
        j["candidates"] = cands

        cur.execute("SELECT * FROM decisions WHERE jiffy_id = %s", [article_id])
        dec = cur.fetchone()
        j["decision"] = dict(dec) if dec else None
        return j


def get_next_undecided(after_id: Optional[str] = None) -> Optional[Dict]:
    conf_order = "CASE j.top_conf WHEN 'HIGH' THEN 0 WHEN 'MID' THEN 1 ELSE 2 END"
    with _conn() as c:
        cur = c.cursor()
        cur.execute(f"""
            SELECT j.article_id
            FROM   jiffy_skus j
            LEFT JOIN decisions d ON d.jiffy_id = j.article_id
            WHERE  d.jiffy_id IS NULL
            ORDER BY {conf_order}, j.name
        """)
        rows = [r["article_id"] for r in cur.fetchall()]

    if not rows:
        return None
    if not after_id or after_id not in rows:
        return get_sku_detail(rows[0])
    idx = rows.index(after_id)
    nxt = rows[idx + 1] if idx + 1 < len(rows) else rows[0]
    return get_sku_detail(nxt)


def get_adjacent(article_id: str, direction: str) -> Optional[Dict]:
    conf_order = "CASE top_conf WHEN 'HIGH' THEN 0 WHEN 'MID' THEN 1 ELSE 2 END"
    with _conn() as c:
        cur = c.cursor()
        cur.execute(f"SELECT article_id FROM jiffy_skus ORDER BY {conf_order}, name")
        ids = [r["article_id"] for r in cur.fetchall()]
    if article_id not in ids:
        return None
    idx = ids.index(article_id)
    if direction == "prev":
        target = ids[idx - 1] if idx > 0 else None
    else:
        target = ids[idx + 1] if idx + 1 < len(ids) else None
    return get_sku_detail(target) if target else None


# ── Stats ─────────────────────────────────────────────────────────────────

def get_stats() -> Dict:
    with _conn() as c:
        cur = c.cursor()
        cur.execute("SELECT COUNT(*) AS n FROM jiffy_skus");        total    = cur.fetchone()["n"]
        cur.execute("SELECT COUNT(*) AS n FROM decisions WHERE status='Accepted'"); accepted = cur.fetchone()["n"]
        cur.execute("SELECT COUNT(*) AS n FROM decisions WHERE status IN ('Rejected','NoMatch')"); rejected = cur.fetchone()["n"]
        cur.execute("SELECT COUNT(*) AS n FROM decisions");          decided  = cur.fetchone()["n"]
        cur.execute("SELECT COUNT(*) AS n FROM jiffy_skus WHERE top_conf='HIGH'"); high = cur.fetchone()["n"]
        cur.execute("SELECT COUNT(*) AS n FROM jiffy_skus WHERE top_conf='MID'");  mid  = cur.fetchone()["n"]
        cur.execute("SELECT COUNT(*) AS n FROM jiffy_skus WHERE top_conf='LOW'");  low  = cur.fetchone()["n"]
    return {
        "total": total, "accepted": accepted, "rejected": rejected,
        "decided": decided, "pending": total - decided,
        "pct": round(decided / total * 100, 1) if total else 0,
        "high": high, "mid": mid, "low": low,
    }


# ── Decisions ─────────────────────────────────────────────────────────────

def record_decision(jiffy_id, status, jio_id, jio_name, jio_brand,
                    jio_uom, jio_price, jio_url, score, confidence,
                    remarks, decided_by, change_reason="") -> Dict:
    now = datetime.now().isoformat(timespec="seconds")
    with _lock:
        with _conn() as c:
            cur = c.cursor()
            cur.execute("SELECT jio_id, change_count, jiffy_name FROM decisions WHERE jiffy_id=%s", [jiffy_id])
            prev = cur.fetchone()
            prev_jio_id  = prev["jio_id"]    if prev else None
            change_count = (prev["change_count"] + 1) if prev else 0

            cur.execute("SELECT name FROM jiffy_skus WHERE article_id=%s", [jiffy_id])
            row = cur.fetchone()
            jiffy_name = row["name"] if row else ""

            cur.execute("""
                INSERT INTO decisions
                    (jiffy_id, jiffy_name, status, jio_id, jio_name, jio_brand,
                     jio_uom, jio_price, jio_url, score, confidence, remarks,
                     decided_by, decided_at, change_count)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                ON CONFLICT(jiffy_id) DO UPDATE SET
                    status=EXCLUDED.status, jio_id=EXCLUDED.jio_id,
                    jio_name=EXCLUDED.jio_name, jio_brand=EXCLUDED.jio_brand,
                    jio_uom=EXCLUDED.jio_uom, jio_price=EXCLUDED.jio_price,
                    jio_url=EXCLUDED.jio_url, score=EXCLUDED.score,
                    confidence=EXCLUDED.confidence, remarks=EXCLUDED.remarks,
                    decided_by=EXCLUDED.decided_by, decided_at=EXCLUDED.decided_at,
                    change_count=EXCLUDED.change_count
            """, [jiffy_id, jiffy_name, status, jio_id, jio_name, jio_brand,
                  jio_uom, jio_price, jio_url, score, confidence, remarks,
                  decided_by, now, change_count])

            event = "CHANGE" if prev else "DECISION"
            cur.execute("""
                INSERT INTO audit_log
                    (jiffy_id, jiffy_name, event_type, status, jio_id, jio_name,
                     jio_uom, jio_price, prev_jio_id, change_reason, decided_by, ts)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
            """, [jiffy_id, jiffy_name, event, status, jio_id, jio_name,
                  jio_uom, jio_price, prev_jio_id, change_reason, decided_by, now])

    return {"jiffy_id": jiffy_id, "jiffy_name": jiffy_name,
            "status": status, "jio_name": jio_name,
            "decided_at": now, "change_count": change_count}


def unlock_decision(jiffy_id: str, reason: str, unlocked_by: str) -> bool:
    now = datetime.now().isoformat(timespec="seconds")
    with _lock:
        with _conn() as c:
            cur = c.cursor()
            cur.execute("SELECT * FROM decisions WHERE jiffy_id=%s", [jiffy_id])
            prev = cur.fetchone()
            if not prev:
                return False
            cur.execute("DELETE FROM decisions WHERE jiffy_id=%s", [jiffy_id])
            cur.execute("""
                INSERT INTO audit_log
                    (jiffy_id, jiffy_name, event_type, status, jio_id, jio_name,
                     jio_uom, jio_price, prev_jio_id, change_reason, decided_by, ts)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
            """, [jiffy_id, prev["jiffy_name"], "UNLOCK", prev["status"],
                  None, None, None, None, prev["jio_id"], reason, unlocked_by, now])
    return True


def update_remarks(jiffy_id: str, remarks: str, updated_by: str) -> bool:
    now = datetime.now().isoformat(timespec="seconds")
    with _lock:
        with _conn() as c:
            cur = c.cursor()
            cur.execute(
                "UPDATE decisions SET remarks=%s, decided_by=%s, decided_at=%s WHERE jiffy_id=%s",
                [remarks, updated_by, now, jiffy_id]
            )
            return cur.rowcount > 0


# ── Search ────────────────────────────────────────────────────────────────

def search_candidates(jiffy_id: str, active_tokens: List[str],
                      max_results: int = 50) -> List[Dict]:
    from config import FAMILY_TO_CAT, CONFIDENCE_RULES
    with _conn() as c:
        cur = c.cursor()
        cur.execute("SELECT family FROM jiffy_skus WHERE article_id=%s", [jiffy_id])
        sku = cur.fetchone()
        if not sku:
            return []
        family = sku["family"]
        cats = FAMILY_TO_CAT.get(family)
        toks = [t.lower().strip() for t in active_tokens if len(t.strip()) >= 2]
        if not toks:
            return []

        if cats:
            cur.execute(
                "SELECT jio_id,name,brand,uom,category,price,url FROM jiomart_skus WHERE category = ANY(%s)",
                [cats]
            )
        else:
            cur.execute("SELECT jio_id,name,brand,uom,category,price,url FROM jiomart_skus")
        rows = cur.fetchall()

    results = []
    for row in rows:
        name_lc = row["name"].lower()
        matched = sum(1 for t in toks if t in name_lc)
        if matched == 0:
            continue
        results.append({
            "jio_id": row["jio_id"], "name": row["name"],
            "brand": row["brand"], "uom": row["uom"],
            "category": row["category"], "price": row["price"],
            "url": row["url"],
            "score": round(matched / len(toks), 3),
            "matched": matched, "total_toks": len(toks),
            "accept_allowed": True, "confirm_required": False,
        })

    results.sort(key=lambda x: (-x["score"], x["name"]))
    return results[:max_results]


# ── Checkpoints ───────────────────────────────────────────────────────────

def save_checkpoint(user_name: str, jiffy_id: str):
    now = datetime.now().isoformat(timespec="seconds")
    with _lock:
        with _conn() as c:
            cur = c.cursor()
            cur.execute("""
                INSERT INTO checkpoints (user_name, jiffy_id, saved_at)
                VALUES (%s, %s, %s)
                ON CONFLICT(user_name) DO UPDATE SET
                    jiffy_id=EXCLUDED.jiffy_id, saved_at=EXCLUDED.saved_at
            """, [user_name, jiffy_id, now])


def load_checkpoint(user_name: str) -> Optional[Dict]:
    with _conn() as c:
        cur = c.cursor()
        cur.execute(
            "SELECT jiffy_id, saved_at FROM checkpoints WHERE user_name=%s",
            [user_name]
        )
        row = cur.fetchone()
    return dict(row) if row else None


# ── Exports ───────────────────────────────────────────────────────────────

def export_decisions(mode: str = "final") -> List[Dict]:
    with _conn() as c:
        cur = c.cursor()
        if mode == "final":
            cur.execute("""
                SELECT d.*, j.family, j.top_conf, j.top_score
                FROM decisions d
                JOIN jiffy_skus j ON j.article_id = d.jiffy_id
                WHERE d.status = 'Accepted'
                ORDER BY d.decided_at
            """)
        else:
            cur.execute("""
                SELECT j.article_id, j.name AS jiffy_name, j.family,
                       j.top_conf, j.top_score,
                       COALESCE(d.status,'Pending') AS status,
                       d.jio_id, d.jio_name, d.jio_brand, d.jio_uom,
                       d.jio_price, d.jio_url, d.score, d.confidence,
                       d.remarks, d.decided_by, d.decided_at, d.change_count
                FROM jiffy_skus j
                LEFT JOIN decisions d ON d.jiffy_id = j.article_id
                ORDER BY j.top_conf, j.name
            """)
        return [dict(r) for r in cur.fetchall()]


def export_audit_log() -> List[Dict]:
    with _conn() as c:
        cur = c.cursor()
        cur.execute("SELECT * FROM audit_log ORDER BY ts")
        return [dict(r) for r in cur.fetchall()]
