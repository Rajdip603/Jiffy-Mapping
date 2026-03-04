"""
server.py — Production HTTP server. Railway runs this via Procfile.
Auto-ingests Excel data on first boot if database is empty.
"""
import sys, os, json, threading, time
from http.server import HTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import db
from config import HOST, PORT

_sse_clients = []
_sse_lock = threading.Lock()


def broadcast_stats():
    try:
        stats = db.get_stats()
        data = f"data: {json.dumps(stats, default=str)}\n\n"
        with _sse_lock:
            dead = []
            for q in _sse_clients:
                try:    q.put(data)
                except: dead.append(q)
            for q in dead:
                _sse_clients.remove(q)
    except Exception:
        pass


class Handler(BaseHTTPRequestHandler):

    def log_message(self, fmt, *args):
        if args and str(args[1]) not in ("200", "304", ""):
            print(f"[http] {fmt % args}", flush=True)

    def _qp(self, qs, k, d=None):
        v = qs.get(k); return v[0] if v else d

    def _read_json(self):
        n = int(self.headers.get("Content-Length", 0))
        return json.loads(self.rfile.read(n).decode()) if n else {}

    def _send(self, code, body, ct="application/json"):
        if isinstance(body, (dict, list)):
            data = json.dumps(body, default=str).encode()
        elif isinstance(body, str):
            data = body.encode()
        else:
            data = body
        self.send_response(code)
        self.send_header("Content-Type", ct)
        self.send_header("Content-Length", len(data))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Cache-Control", "no-cache, no-store")
        self.end_headers()
        self.wfile.write(data)

    def _send_file(self, path, ct):
        with open(path, "rb") as f: data = f.read()
        self.send_response(200)
        self.send_header("Content-Type", ct)
        self.send_header("Content-Length", len(data))
        self.end_headers()
        self.wfile.write(data)

    def _send_csv(self, rows, filename, columns):
        import io, csv
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(columns)
        for row in rows:
            w.writerow([row.get(c, "") for c in columns])
        data = buf.getvalue().encode("utf-8-sig")
        self.send_response(200)
        self.send_header("Content-Type", "text/csv; charset=utf-8")
        self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.send_header("Content-Length", len(data))
        self.end_headers()
        self.wfile.write(data)

    # ── GET ───────────────────────────────────────────────────────────────
    def do_GET(self):
        parsed = urlparse(self.path)
        path   = parsed.path.rstrip("/") or "/"
        qs     = parse_qs(parsed.query)
        qp     = lambda k, d=None: self._qp(qs, k, d)

        if path in ("/", "/index.html"):
            self._send_file(
                os.path.join(os.path.dirname(__file__), "static", "index.html"),
                "text/html; charset=utf-8"
            )
            return

        if path == "/api/events":
            import queue as qmod
            q = qmod.Queue()
            with _sse_lock: _sse_clients.append(q)
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("X-Accel-Buffering", "no")
            self.end_headers()
            try:
                stats = db.get_stats()
                self.wfile.write(f"data: {json.dumps(stats)}\n\n".encode())
                self.wfile.flush()
            except Exception: pass
            try:
                while True:
                    try:
                        msg = q.get(timeout=20)
                        self.wfile.write(msg.encode())
                        self.wfile.flush()
                    except Exception:
                        self.wfile.write(b": keepalive\n\n")
                        self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError): pass
            finally:
                with _sse_lock:
                    try: _sse_clients.remove(q)
                    except ValueError: pass
            return

        if path == "/api/stats":
            self._send(200, db.get_stats())
            return

        if path == "/api/checkpoint":
            user = qp("user", "Reviewer")
            cp   = db.load_checkpoint(user)
            if not cp:
                self._send(200, {"found": False}); return
            sku = db.get_sku_detail(cp["jiffy_id"])
            if not sku:
                self._send(200, {"found": False}); return
            self._send(200, {
                "found": True, "jiffy_id": cp["jiffy_id"],
                "name": sku["name"], "status": sku["status"],
                "saved_at": cp["saved_at"],
            })
            return

        if path == "/api/queue":
            cf = qp("confidence")
            self._send(200, db.get_queue(cf if cf != "all" else None))
            return

        if path.startswith("/api/sku/"):
            aid    = path[len("/api/sku/"):]
            detail = db.get_sku_detail(aid)
            if not detail:
                self._send(404, {"error": "SKU not found"}); return
            import scoring as sc
            if detail["candidates"]:
                top = detail["candidates"][0]
                top["explanation"] = sc.explain_match(
                    detail["name"], top["name"], top["score"], top["confidence"]
                )
            self._send(200, detail)
            return

        if path == "/api/next":
            after = qp("after")
            sku   = db.get_next_undecided(after)
            if sku:
                import scoring as sc
                if sku["candidates"]:
                    top = sku["candidates"][0]
                    top["explanation"] = sc.explain_match(
                        sku["name"], top["name"], top["score"], top["confidence"]
                    )
                self._send(200, sku)
            else:
                self._send(200, {"done": True})
            return

        if path == "/api/adjacent":
            aid = qp("id"); direction = qp("dir", "next")
            if not aid:
                self._send(400, {"error": "id required"}); return
            sku = db.get_adjacent(aid, direction)
            self._send(200, sku) if sku else self._send(404, {"error": f"No {direction}"})
            return

        if path == "/api/export/final":
            self._send_csv(db.export_decisions("final"), "final_mapping.csv",
                ["jiffy_id","jiffy_name","family","top_conf","status",
                 "jio_id","jio_name","jio_brand","jio_uom","jio_price",
                 "jio_url","score","confidence","remarks","decided_by","decided_at"])
            return

        if path == "/api/export/audit":
            self._send_csv(db.export_decisions("audit"), "full_audit.csv",
                ["article_id","jiffy_name","family","top_conf","top_score",
                 "status","jio_id","jio_name","jio_brand","jio_uom",
                 "jio_price","jio_url","score","confidence","remarks",
                 "decided_by","decided_at","change_count"])
            return

        if path == "/api/export/log":
            self._send_csv(db.export_audit_log(), "audit_log.csv",
                ["id","jiffy_id","jiffy_name","event_type","status",
                 "jio_id","jio_name","jio_uom","jio_price",
                 "prev_jio_id","change_reason","decided_by","ts"])
            return

        self._send(404, {"error": "Not found"})

    # ── POST ──────────────────────────────────────────────────────────────
    def do_POST(self):
        path = urlparse(self.path).path.rstrip("/")

        if path == "/api/decision":
            body     = self._read_json()
            jiffy_id = body.get("jiffy_id", "").strip()
            status   = body.get("status", "").strip()
            if not jiffy_id:
                self._send(400, {"error": "jiffy_id required"}); return
            if status not in ("Accepted", "Rejected", "NoMatch"):
                self._send(400, {"error": "status must be Accepted / Rejected / NoMatch"}); return
            if status == "Accepted" and not body.get("jio_id"):
                self._send(400, {"error": "jio_id required for Accepted"}); return
            if status == "Accepted":
                sku = db.get_sku_detail(jiffy_id)
                if sku:
                    cand = next((c for c in sku["candidates"] if c["jio_id"] == body.get("jio_id")), None)
                    if cand and not cand.get("accept_allowed", True):
                        self._send(403, {"error": "Accept not permitted for LOW confidence"}); return
            entry = db.record_decision(
                jiffy_id=jiffy_id, status=status,
                jio_id=body.get("jio_id"), jio_name=body.get("jio_name",""),
                jio_brand=body.get("jio_brand",""), jio_uom=body.get("jio_uom",""),
                jio_price=body.get("jio_price"), jio_url=body.get("jio_url",""),
                score=body.get("score"), confidence=body.get("confidence"),
                remarks=body.get("remarks",""), decided_by=body.get("decided_by","Reviewer"),
                change_reason=body.get("change_reason",""),
            )
            broadcast_stats()
            self._send(200, {"ok": True, "entry": entry})
            return

        if path == "/api/unlock":
            body = self._read_json()
            ok   = db.unlock_decision(
                body.get("jiffy_id","").strip(),
                body.get("reason","").strip(),
                body.get("by","Reviewer")
            )
            broadcast_stats()
            self._send(200, {"ok": ok})
            return

        if path == "/api/remarks":
            body = self._read_json()
            ok   = db.update_remarks(
                body.get("jiffy_id","").strip(),
                body.get("remarks",""),
                body.get("by","Reviewer")
            )
            self._send(200, {"ok": ok})
            return

        if path == "/api/checkpoint":
            body = self._read_json()
            user = body.get("user","Reviewer").strip()
            jid  = body.get("jiffy_id","").strip()
            if user and jid:
                db.save_checkpoint(user, jid)
            self._send(200, {"ok": True})
            return

        if path == "/api/search":
            body    = self._read_json()
            jid     = body.get("jiffy_id","").strip()
            tokens  = body.get("active_tokens",[])
            if not jid or not tokens:
                self._send(400, {"error": "jiffy_id and active_tokens required"}); return
            results = db.search_candidates(jid, tokens)
            self._send(200, {"results": results, "count": len(results)})
            return

        self._send(404, {"error": "Not found"})

    def do_OPTIONS(self):
        self.send_response(200)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()


# ── Boot ──────────────────────────────────────────────────────────────────
def main():
    from config import DATABASE_URL
    if not DATABASE_URL:
        print("ERROR: DATABASE_URL environment variable not set.")
        print("On Railway: add a PostgreSQL addon — it sets this automatically.")
        sys.exit(1)

    print("[boot] Initialising schema...")
    db.init_schema()

    # Auto-ingest on first deploy when DB is empty
    if db.get_jiffy_count() == 0:
        print("[boot] Database empty — running ingest (takes 2-3 min on first deploy)...")
        import ingest
        ingest.run()

    stats = db.get_stats()
    print(f"\n{'='*55}")
    print(f"  Jiffy × JioMart SKU Mapping — Live on port {PORT}")
    print(f"{'='*55}")
    print(f"  SKUs    : {stats['total']} total  |  {stats['pending']} pending")
    print(f"  Decided : {stats['decided']}  (Acc={stats['accepted']} Rej={stats['rejected']})")
    print(f"  Ready.\n")

    server = HTTPServer((HOST, PORT), Handler)
    server.daemon_threads = True
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[server] Stopped.")


if __name__ == "__main__":
    main()
