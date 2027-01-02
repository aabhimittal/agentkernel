"""Append-only event log and content-addressed blobs."""
import hashlib, json, pathlib, re, sqlite3, time

def canon(o): return json.dumps(o, sort_keys=True, separators=(",", ":"))
def sha(b): return hashlib.sha256(b).hexdigest()

SECRET_NAME = r"(?i:secret|token|passw(?:or)?d|api[_-]?key)"
SECRETS = [
    r"AKIA[0-9A-Z]{16}", r"gh[pousr]_[A-Za-z0-9]{36,}", r"sk-[A-Za-z0-9_-]{20,}",
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?(?:-----END [A-Z ]*PRIVATE KEY-----|$)",
    SECRET_NAME + r"[\"']?\s*[:=]\s*[\"']?[^\s\"',]+",
]
def redact(o):
    """Applied before append, because the log cannot be edited afterwards."""
    if isinstance(o, str):
        for p in SECRETS: o = re.sub(p, "[REDACTED]", o)
        return o
    if isinstance(o, dict):
        return {k: "[REDACTED]" if isinstance(v, str) and re.search(SECRET_NAME, k) else redact(v) for k, v in o.items()}
    return [redact(v) for v in o] if isinstance(o, (list, tuple)) else o

class CAS:
    def __init__(s, root): s.root = pathlib.Path(root); s.root.mkdir(parents=True, exist_ok=True)
    def put(s, data):
        h = sha(data); p = s.root / h
        if not p.exists():
            t = p.with_suffix(".tmp"); t.write_bytes(data); t.replace(p)
        return h
    def get(s, h):
        d = (s.root / h).read_bytes()
        if sha(d) != h: raise IOError("CAS corruption " + h)
        return d

class EventStore:
    def __init__(s, path):
        s.path = path; s.open()
    def open(s):
        s.db = sqlite3.connect(s.path, isolation_level=None)
        s.db.executescript("""
        PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS events(
          seq INTEGER PRIMARY KEY AUTOINCREMENT, run TEXT NOT NULL, pid TEXT NOT NULL,
          type TEXT NOT NULL, body TEXT NOT NULL, ts REAL NOT NULL);
        CREATE TRIGGER IF NOT EXISTS no_upd BEFORE UPDATE ON events
          BEGIN SELECT RAISE(ABORT,'append-only'); END;
        CREATE TRIGGER IF NOT EXISTS no_del BEFORE DELETE ON events
          BEGIN SELECT RAISE(ABORT,'append-only'); END;""")
    def append(s, run, pid, type, body):
        return s.db.execute("INSERT INTO events(run,pid,type,body,ts) VALUES(?,?,?,?,?)",
                            (run, pid, type, canon(redact(body)), time.time())).lastrowid
    def read(s, run):
        return [(q, p, t, json.loads(b)) for q, p, t, b in s.db.execute(
            "SELECT seq,pid,type,body FROM events WHERE run=? ORDER BY seq", (run,))]
