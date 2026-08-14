import json
import os
import random
import sqlite3
from datetime import datetime, timedelta
from functools import wraps

from flask import (
    Flask,
    flash,
    g,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.security import check_password_hash, generate_password_hash

APP_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(APP_DIR, "data")
WORDS_JSON = os.path.join(DATA_DIR, "words.json")
DB_PATH = os.environ.get("DATABASE_PATH", os.path.join(DATA_DIR, "kelimekart.db"))

LEVELS = ("A1", "A2", "B1", "B2")
PACK_SIZE = 100
QUIZ_SIZE = 20
POS_TR = {
    "n": "isim",
    "v": "fiil",
    "adj": "sıfat",
    "adv": "zarf",
    "prep": "edat",
    "conj": "bağlaç",
    "pron": "zamir",
    "det": "belirteç",
    "exclam": "ünlem",
    "number": "sayı",
    "modal v": "modal fiil",
    "auxiliary v": "yardımcı fiil",
    "indefinite article": "belgisiz artikel",
    "definite article": "belirli artikel",
}

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "kelimekart-yerel-gelistirme-anahtari")
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)
app.config.update(
    PERMANENT_SESSION_LIFETIME=timedelta(days=30),
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=bool(os.environ.get("RENDER")),
)

_db_ready = False


def get_db():
    if "db" not in g:
        os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
        g.db = sqlite3.connect(DB_PATH)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON")
    return g.db


@app.teardown_appcontext
def close_db(_error):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_db():
    global _db_ready
    if _db_ready:
        return
    db = get_db()
    db.executescript(
        """
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT UNIQUE NOT NULL,
            password_hash TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS words (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            english TEXT NOT NULL,
            turkish TEXT NOT NULL,
            level TEXT NOT NULL,
            pos TEXT,
            sense TEXT,
            pack INTEGER NOT NULL DEFAULT 0,
            UNIQUE(english, sense, pos)
        );
        CREATE TABLE IF NOT EXISTS progress (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            word_id INTEGER NOT NULL,
            status TEXT NOT NULL CHECK(status IN ('known', 'unknown')),
            updated_at TEXT NOT NULL,
            UNIQUE(user_id, word_id),
            FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE,
            FOREIGN KEY(word_id) REFERENCES words(id) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_words_level ON words(level);
        CREATE INDEX IF NOT EXISTS idx_progress_user ON progress(user_id, status);
        """
    )
    columns = {row[1] for row in db.execute("PRAGMA table_info(words)").fetchall()}
    if "pack" not in columns:
        db.execute("ALTER TABLE words ADD COLUMN pack INTEGER NOT NULL DEFAULT 0")
        db.commit()
    db.execute("CREATE INDEX IF NOT EXISTS idx_words_pack ON words(level, pack)")
    count = db.execute("SELECT COUNT(*) FROM words").fetchone()[0]
    if count == 0:
        with open(WORDS_JSON, encoding="utf-8") as handle:
            rows = json.load(handle)
        db.executemany(
            """
            INSERT OR IGNORE INTO words (english, turkish, level, pos, sense)
            VALUES (:english, :turkish, :level, :pos, :sense)
            """,
            rows,
        )
        db.commit()
    ungrouped = db.execute(
        "SELECT COUNT(*) FROM words WHERE pack IS NULL OR pack = 0"
    ).fetchone()[0]
    if ungrouped:
        assign_packs(db)
    _db_ready = True


def assign_packs(db):
    for level in LEVELS:
        rows = db.execute(
            """
            SELECT id FROM words
            WHERE level = ?
            ORDER BY english COLLATE NOCASE, id
            """,
            (level,),
        ).fetchall()
        for index, row in enumerate(rows):
            pack = index // PACK_SIZE + 1
            db.execute("UPDATE words SET pack = ? WHERE id = ?", (pack, row["id"]))
    db.commit()


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if "user_id" not in session:
            if request.path.startswith("/api/"):
                return jsonify({"error": "Giriş gerekli"}), 401
            return redirect(url_for("giris", next=request.path))
        return view(*args, **kwargs)

    return wrapped


def current_user():
    if "user_id" not in session:
        return None
    user = get_db().execute(
        "SELECT id, username FROM users WHERE id = ?",
        (session["user_id"],),
    ).fetchone()
    if user is None:
        session.clear()
    return user


def pack_row_stats(row):
    total = row["total"] or 0
    known = row["known"] or 0
    unknown = row["unknown"] or 0
    unseen = max(total - known - unknown, 0)
    return {
        "total": total,
        "known": known,
        "unknown": unknown,
        "unseen": unseen,
        "remaining": max(total - known, 0),
        "percent": round((known / total) * 100) if total else 0,
    }


def level_stats(user_id):
    db = get_db()
    stats = []
    for level in LEVELS:
        row = db.execute(
            """
            SELECT
                COUNT(*) AS total,
                SUM(CASE WHEN p.status = 'known' THEN 1 ELSE 0 END) AS known,
                SUM(CASE WHEN p.status = 'unknown' THEN 1 ELSE 0 END) AS unknown
            FROM words w
            LEFT JOIN progress p
                ON p.word_id = w.id AND p.user_id = ?
            WHERE w.level = ?
            """,
            (user_id, level),
        ).fetchone()
        item = pack_row_stats(row)
        item["level"] = level
        packs = db.execute(
            """
            SELECT
                w.pack AS pack,
                COUNT(*) AS total,
                SUM(CASE WHEN p.status = 'known' THEN 1 ELSE 0 END) AS known,
                SUM(CASE WHEN p.status = 'unknown' THEN 1 ELSE 0 END) AS unknown
            FROM words w
            LEFT JOIN progress p
                ON p.word_id = w.id AND p.user_id = ?
            WHERE w.level = ?
            GROUP BY w.pack
            ORDER BY w.pack
            """,
            (user_id, level),
        ).fetchall()
        item["packs"] = []
        for pack in packs:
            pack_item = pack_row_stats(pack)
            pack_item["pack"] = pack["pack"]
            pack_item["name"] = str(pack["pack"])
            item["packs"].append(pack_item)
        stats.append(item)
    return stats


def serialize_word(row):
    pos = row["pos"] or ""
    return {
        "id": row["id"],
        "english": row["english"],
        "turkish": row["turkish"],
        "level": row["level"],
        "pos": pos,
        "pos_tr": POS_TR.get(pos, pos),
        "sense": row["sense"] or "",
        "pack": row["pack"] if "pack" in row.keys() else None,
    }


@app.before_request
def ensure_db():
    if request.endpoint == "static":
        return
    init_db()


@app.context_processor
def inject_user():
    return {"user": current_user()}


@app.route("/")
def index():
    if "user_id" in session:
        return redirect(url_for("panel"))
    return render_template("index.html")


@app.route("/kayit", methods=["GET", "POST"])
def kayit():
    if "user_id" in session:
        return redirect(url_for("panel"))
    if request.method == "POST":
        username = (request.form.get("username") or "").strip().lower()
        password = request.form.get("password") or ""
        if len(username) < 3 or len(username) > 32:
            flash("Kullanıcı adı 3-32 karakter olmalı.")
        elif not username.replace("_", "").isalnum():
            flash("Kullanıcı adı yalnızca harf, rakam ve alt çizgi içerebilir.")
        elif len(password) < 4:
            flash("Şifre en az 4 karakter olmalı.")
        else:
            db = get_db()
            try:
                cursor = db.execute(
                    """
                    INSERT INTO users (username, password_hash, created_at)
                    VALUES (?, ?, ?)
                    """,
                    (username, generate_password_hash(password), datetime.utcnow().isoformat()),
                )
                db.commit()
            except sqlite3.IntegrityError:
                flash("Bu kullanıcı adı alınmış.")
            except sqlite3.Error:
                flash("Kayıt şu anda yapılamıyor. Lütfen tekrar dene.")
            else:
                session.clear()
                session.permanent = True
                session["user_id"] = cursor.lastrowid
                session["username"] = username
                return redirect(url_for("panel"))
    return render_template("auth.html", mode="kayit")


@app.route("/giris", methods=["GET", "POST"])
def giris():
    if "user_id" in session:
        return redirect(url_for("panel"))
    if request.method == "POST":
        username = (request.form.get("username") or "").strip().lower()
        password = request.form.get("password") or ""
        user = get_db().execute(
            "SELECT id, username, password_hash FROM users WHERE username = ?",
            (username,),
        ).fetchone()
        if user is None or not check_password_hash(user["password_hash"], password):
            flash("Kullanıcı adı veya şifre hatalı.")
        else:
            session.clear()
            session.permanent = True
            session["user_id"] = user["id"]
            session["username"] = user["username"]
            nxt = request.args.get("next") or url_for("panel")
            if not nxt.startswith("/"):
                nxt = url_for("panel")
            return redirect(nxt)
    return render_template("auth.html", mode="giris")


@app.route("/cikis", methods=["POST"])
def cikis():
    session.clear()
    return redirect(url_for("index"))


@app.route("/panel")
@login_required
def panel():
    stats = level_stats(session["user_id"])
    totals = {
        "total": sum(item["total"] for item in stats),
        "known": sum(item["known"] for item in stats),
        "unknown": sum(item["unknown"] for item in stats),
    }
    totals["percent"] = round((totals["known"] / totals["total"]) * 100) if totals["total"] else 0
    return render_template("dashboard.html", stats=stats, totals=totals, levels=LEVELS)


@app.route("/calis/<level>")
@login_required
def calis(level):
    level = level.upper()
    if level == "TEKRAR":
        return render_template(
            "study.html",
            level=level,
            pack=0,
            mode="study",
            title="Bilmediklerimi tekrarla",
        )
    if level not in LEVELS:
        return redirect(url_for("panel"))
    return redirect(url_for("panel") + f"#{level.lower()}")


@app.route("/calis/<level>/<int:pack>")
@login_required
def calis_pack(level, pack):
    level = level.upper()
    if level not in LEVELS or pack < 1:
        return redirect(url_for("panel"))
    exists = get_db().execute(
        "SELECT 1 FROM words WHERE level = ? AND pack = ? LIMIT 1",
        (level, pack),
    ).fetchone()
    if exists is None:
        return redirect(url_for("panel"))
    return render_template(
        "study.html",
        level=level,
        pack=pack,
        mode="study",
        title=f"{level} · Grup {pack}",
    )


@app.route("/calis/<level>/rastgele")
@login_required
def calis_level_quiz(level):
    level = level.upper()
    if level not in LEVELS:
        return redirect(url_for("panel"))
    return render_template(
        "study.html",
        level=level,
        pack=0,
        mode="quiz",
        title=f"{level} rastgele test",
    )


@app.route("/calis/<level>/<int:pack>/rastgele")
@login_required
def calis_pack_quiz(level, pack):
    level = level.upper()
    if level not in LEVELS or pack < 1:
        return redirect(url_for("panel"))
    exists = get_db().execute(
        "SELECT 1 FROM words WHERE level = ? AND pack = ? LIMIT 1",
        (level, pack),
    ).fetchone()
    if exists is None:
        return redirect(url_for("panel"))
    return render_template(
        "study.html",
        level=level,
        pack=pack,
        mode="quiz",
        title=f"{level} · Grup {pack} rastgele",
    )


@app.route("/calis/<level>/<int:pack>/bilmediklerim")
@login_required
def calis_pack_unknown(level, pack):
    level = level.upper()
    if level not in LEVELS or pack < 1:
        return redirect(url_for("panel"))
    exists = get_db().execute(
        "SELECT 1 FROM words WHERE level = ? AND pack = ? LIMIT 1",
        (level, pack),
    ).fetchone()
    if exists is None:
        return redirect(url_for("panel"))
    return render_template(
        "study.html",
        level=level,
        pack=pack,
        mode="unknown",
        title=f"{level} · Grup {pack} bilmediklerim",
    )


@app.route("/liste/<status>")
@login_required
def liste(status):
    if status not in ("known", "unknown"):
        return redirect(url_for("panel"))
    db = get_db()
    rows = db.execute(
        """
        SELECT w.id, w.english, w.turkish, w.level, w.pos, w.sense, w.pack
        FROM progress p
        JOIN words w ON w.id = p.word_id
        WHERE p.user_id = ? AND p.status = ?
        ORDER BY
            CASE w.level
                WHEN 'A1' THEN 1
                WHEN 'A2' THEN 2
                WHEN 'B1' THEN 3
                WHEN 'B2' THEN 4
                ELSE 5
            END,
            w.pack,
            w.english COLLATE NOCASE
        """,
        (session["user_id"], status),
    ).fetchall()
    grouped = []
    current = None
    for row in rows:
        word = serialize_word(row)
        key = (word["level"], word["pack"])
        if current is None or current["key"] != key:
            current = {
                "key": key,
                "level": word["level"],
                "pack": word["pack"],
                "title": f"{word['level']} Grup {word['pack']}",
                "words": [],
            }
            grouped.append(current)
        current["words"].append(word)
    return render_template(
        "list.html",
        status=status,
        groups=grouped,
        total=len(rows),
        title="Bildiğim kelimeler" if status == "known" else "Bilmediğim kelimeler",
    )


@app.route("/api/destesi")
@login_required
def api_destesi():
    level = (request.args.get("level") or "A1").upper()
    pack_raw = request.args.get("pack")
    mode = (request.args.get("mode") or "study").lower()
    db = get_db()
    if level == "TEKRAR":
        rows = db.execute(
            """
            SELECT w.id, w.english, w.turkish, w.level, w.pos, w.sense, w.pack
            FROM words w
            JOIN progress p ON p.word_id = w.id
            WHERE p.user_id = ? AND p.status = 'unknown'
            """,
            (session["user_id"],),
        ).fetchall()
    elif level not in LEVELS:
        return jsonify({"error": "Geçersiz seviye"}), 400
    elif mode == "quiz":
        try:
            pack = int(pack_raw) if pack_raw not in (None, "", "0") else 0
        except (TypeError, ValueError):
            return jsonify({"error": "Geçersiz grup"}), 400
        if pack:
            rows = db.execute(
                """
                SELECT id, english, turkish, level, pos, sense, pack
                FROM words
                WHERE level = ? AND pack = ?
                """,
                (level, pack),
            ).fetchall()
        else:
            rows = db.execute(
                """
                SELECT id, english, turkish, level, pos, sense, pack
                FROM words
                WHERE level = ?
                """,
                (level,),
            ).fetchall()
    elif mode == "unknown":
        try:
            pack = int(pack_raw)
        except (TypeError, ValueError):
            return jsonify({"error": "Geçersiz grup"}), 400
        rows = db.execute(
            """
            SELECT w.id, w.english, w.turkish, w.level, w.pos, w.sense, w.pack
            FROM words w
            JOIN progress p ON p.word_id = w.id
            WHERE p.user_id = ?
              AND p.status = 'unknown'
              AND w.level = ?
              AND w.pack = ?
            """,
            (session["user_id"], level, pack),
        ).fetchall()
    else:
        try:
            pack = int(pack_raw)
        except (TypeError, ValueError):
            return jsonify({"error": "Geçersiz grup"}), 400
        rows = db.execute(
            """
            SELECT w.id, w.english, w.turkish, w.level, w.pos, w.sense, w.pack
            FROM words w
            LEFT JOIN progress p
                ON p.word_id = w.id AND p.user_id = ?
            WHERE w.level = ?
              AND w.pack = ?
              AND (p.status IS NULL OR p.status = 'unknown')
            """,
            (session["user_id"], level, pack),
        ).fetchall()
    words = [serialize_word(row) for row in rows]
    random.shuffle(words)
    if mode == "quiz":
        words = words[:QUIZ_SIZE]
    return jsonify({"level": level, "mode": mode, "count": len(words), "words": words})


@app.route("/api/cevap", methods=["POST"])
@login_required
def api_cevap():
    payload = request.get_json(silent=True) or {}
    try:
        word_id = int(payload.get("word_id"))
    except (TypeError, ValueError):
        return jsonify({"error": "Geçersiz kelime"}), 400
    status = payload.get("status")
    if status not in ("known", "unknown"):
        return jsonify({"error": "Geçersiz durum"}), 400
    db = get_db()
    word = db.execute("SELECT id FROM words WHERE id = ?", (word_id,)).fetchone()
    if word is None:
        return jsonify({"error": "Kelime bulunamadı"}), 404
    db.execute(
        """
        INSERT INTO progress (user_id, word_id, status, updated_at)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(user_id, word_id) DO UPDATE SET
            status = excluded.status,
            updated_at = excluded.updated_at
        """,
        (session["user_id"], word_id, status, datetime.utcnow().isoformat()),
    )
    db.commit()
    return jsonify({"ok": True, "status": status})


@app.route("/api/sifirla", methods=["POST"])
@login_required
def api_sifirla():
    payload = request.get_json(silent=True) or {}
    try:
        word_id = int(payload.get("word_id"))
    except (TypeError, ValueError):
        return jsonify({"error": "Geçersiz kelime"}), 400
    db = get_db()
    db.execute(
        "DELETE FROM progress WHERE user_id = ? AND word_id = ?",
        (session["user_id"], word_id),
    )
    db.commit()
    return jsonify({"ok": True})


@app.route("/api/grup-sifirla", methods=["POST"])
@login_required
def api_grup_sifirla():
    payload = request.get_json(silent=True) or {}
    level = (payload.get("level") or "").upper()
    try:
        pack = int(payload.get("pack"))
    except (TypeError, ValueError):
        return jsonify({"error": "Geçersiz grup"}), 400
    if level not in LEVELS or pack < 1:
        return jsonify({"error": "Geçersiz grup"}), 400
    db = get_db()
    db.execute(
        """
        DELETE FROM progress
        WHERE user_id = ?
          AND word_id IN (
            SELECT id FROM words WHERE level = ? AND pack = ?
          )
        """,
        (session["user_id"], level, pack),
    )
    db.commit()
    return jsonify({"ok": True})


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port, debug=True)
