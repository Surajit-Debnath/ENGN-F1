import argparse, hashlib, io, json, re, sqlite3, time, zipfile
from functools import lru_cache
from pathlib import Path
from urllib.parse import unquote, urlsplit
from urllib.request import urlopen

import sqlite_vec
from fastembed import TextEmbedding

ROOT = Path(__file__).resolve().parent / "data"
ROOT.mkdir(exist_ok=True)
BASE = "https://data.gdeltproject.org/gdeltv2/"
MODEL = "sentence-transformers/all-MiniLM-L6-v2"

db = sqlite3.connect(ROOT / "gkg_minilm.db", timeout=30)
db.enable_load_extension(True)
sqlite_vec.load(db)
db.enable_load_extension(False)
#WAL helps to read and wright concurrently
db.executescript("""
PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS batches(stamp TEXT PRIMARY KEY, added INTEGER);
CREATE TABLE IF NOT EXISTS articles(
    url TEXT PRIMARY KEY, record_id TEXT, stamp TEXT,
    publisher TEXT, description TEXT, embedding BLOB
);
""")

@lru_cache(maxsize=1)
def model(offline=False):
    return TextEmbedding(model_name=MODEL, threads=2, local_files_only=offline)

def describe(r):
    def items(key):
        return [v.strip() for v in r[key].split(";") if v.strip()]
    slug = unquote(urlsplit(r["url"]).path)
    slug = re.sub(r"[-_/]+", " ", slug)[:200]
    places = [p.split("#")[1] for p in items("locations") if "#" in p]
    topics = [re.sub(r"^(WB_\d+_|TAX_FNCACT_)", "", t).replace("_", " ").lower()
              for t in items("themes")[:14]]
    return (f"{slug}. Topics: {', '.join(topics)}. Places: {', '.join(places[:8])}. "
            f"People: {', '.join(items('persons')[:6])}. "
            f"Organizations: {', '.join(items('organizations')[:6])}.")

def done(stamp):
    return db.execute("SELECT 1 FROM batches WHERE stamp=?", (stamp,)).fetchone()

def store(stamp, rows):
    pending = {}
    for r in rows:
        url = r["url"].strip().split("#", 1)[0]
        if not url.startswith(("http://", "https://")) or url in pending:
            continue
        if not db.execute("SELECT 1 FROM articles WHERE url=?", (url,)).fetchone():
            pending[url] = (url, r["id"], r["timestamp"], r["publisher"], describe(r))

    records = list(pending.values())
    if records:
        vectors = model().embed([r[-1] for r in records], batch_size=32)
        records = [(*r, v.astype("float32").tobytes())
                   for r, v in zip(records, vectors, strict=True)]

    with db:
        before = db.total_changes
        db.executemany("INSERT OR IGNORE INTO articles VALUES(?,?,?,?,?,?)", records)
        added = db.total_changes - before
        db.execute("INSERT OR IGNORE INTO batches VALUES(?,?)", (stamp, added))
    print(stamp, "new URLs:", added, flush=True)

def parse(stream):
    for line in stream:
        c = line.decode("utf-8", "replace").rstrip("\r\n").split("\t")
        if len(c) >= 15 and c[2] == "1":
            yield dict(id=c[0], timestamp=c[1], publisher=c[3], url=c[4],
                       themes=c[7], locations=c[9], persons=c[11], organizations=c[13])

def sync():
    with urlopen(BASE + "lastupdate.txt", timeout=60) as f:
        lines = f.read().decode().splitlines()
    for line in lines:
        parts = line.split()
        if len(parts) != 3:
            continue
        size, checksum, link = parts
        name = link.split("/")[-1]
        if not re.fullmatch(r"\d{14}\.gkg\.csv\.zip", name):
            continue
        stamp = name[:14]
        if done(stamp):
            print("Already indexed", stamp, flush=True)
            return
        with urlopen(BASE + name, timeout=120) as f:
            blob = f.read(int(size) + 1)
        if len(blob) != int(size) or hashlib.md5(blob).hexdigest() != checksum.lower():
            raise ValueError("GKG size/checksum mismatch")
        with zipfile.ZipFile(io.BytesIO(blob)) as z:
            member, = [m for m in z.namelist() if m.lower().endswith(".gkg.csv")]
            with z.open(member) as stream:
                store(stamp, parse(stream))
        return
    raise ValueError("No GKG entry in manifest")

def search(query, limit):
    if not db.execute("SELECT 1 FROM articles LIMIT 1").fetchone():
        raise SystemExit("Run sync or import first.")
    vector = next(iter(model(True).embed([query]))).astype("float32").tobytes()
    rows = db.execute("""
        SELECT publisher, stamp, url, description,
               1 - vec_distance_cosine(embedding, ?) AS similarity
        FROM articles ORDER BY similarity DESC, stamp DESC LIMIT ?
    """, (vector, limit))
    for publisher, stamp, url, text, score in rows:
        print(f"\n{score:.3f} | {publisher} | {stamp}\n{url}\n{text[:220]}")

if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("command", choices=["import", "sync", "watch", "search", "stats"])
    p.add_argument("query", nargs="?")
    p.add_argument("--limit", type=int, default=5)
    args = p.parse_args()
    if args.command == "import":
        for path in sorted((ROOT / "gkg").glob("*.jsonl")):
            if re.fullmatch(r"\d{14}", path.stem) and not done(path.stem):
                with path.open(encoding="utf-8") as f:
                    store(path.stem, (json.loads(line) for line in f if line.strip()))
    elif args.command == "sync":
        sync()
    elif args.command == "watch":
        try:
            while True:
                start = time.monotonic()
                try:
                    sync()
                except Exception as exc:
                    print("Sync failed:", exc, flush=True)
                time.sleep(max(1, 900 - (time.monotonic() - start)))
        except KeyboardInterrupt:
            print("Stopped")
    elif args.command == "search":
        if not args.query or args.limit < 1:
            p.error("Provide a query and positive limit.")
        search(args.query, args.limit)
    else:
        print("Batches, latest:", db.execute("SELECT count(*), max(stamp) FROM batches").fetchone())
        print("Unique URLs:", db.execute("SELECT count(*) FROM articles").fetchone()[0])
