import hmac
import os
import secrets
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

from flask import Flask, abort, flash, redirect, render_template, request, send_file, session, url_for
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.security import check_password_hash


ROOT = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get("DATA_DIR", ROOT / "instance"))
UPLOAD_DIR = DATA_DIR / "receipts"
DB_PATH = DATA_DIR / "lottery.sqlite3"
DATA_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
UPLOAD_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
DATA_DIR.chmod(0o700)
UPLOAD_DIR.chmod(0o700)

app = Flask(__name__)
app.config.update(
    SECRET_KEY=os.environ.get("SECRET_KEY", ""),
    MAX_CONTENT_LENGTH=5 * 1024 * 1024,
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.environ.get("COOKIE_SECURE", "true").lower() == "true",
)
if not app.config["SECRET_KEY"]:
    raise RuntimeError("Set the SECRET_KEY environment variable before starting the app.")
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)


def setting(name, default=""):
    return os.environ.get(name, default)


@contextmanager
def database():
    connection = sqlite3.connect(DB_PATH, timeout=15)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    try:
        yield connection
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def init_db():
    with database() as db:
        db.executescript(
            """
            CREATE TABLE IF NOT EXISTS orders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                tracking TEXT NOT NULL UNIQUE,
                name TEXT NOT NULL,
                phone TEXT NOT NULL,
                city TEXT NOT NULL,
                count INTEGER NOT NULL CHECK (count > 0),
                total INTEGER NOT NULL,
                receipt_path TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending'
                    CHECK (status IN ('pending', 'approved', 'rejected')),
                codes TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS login_attempts (
                ip_hash TEXT PRIMARY KEY,
                failures INTEGER NOT NULL,
                blocked_until INTEGER NOT NULL
            );
            """
        )
    if DB_PATH.exists():
        DB_PATH.chmod(0o600)


def config():
    return {
        "price": max(1, int(setting("PRICE", "100000"))),
        "capacity": max(1, min(10000, int(setting("CAPACITY", "100")))),
        "prize": max(0, int(setting("PRIZE", "1000000"))),
        "schedule": setting("SCHEDULE", "هر شب ساعت ۹"),
        "card_number": setting("CARD_NUMBER"),
        "card_holder": setting("CARD_HOLDER"),
        "group_url": setting("GROUP_URL"),
        "support_url": setting("SUPPORT_URL"),
    }


def csrf_token():
    if "csrf" not in session:
        session["csrf"] = secrets.token_urlsafe(32)
    return session["csrf"]


@app.context_processor
def inject_csrf():
    return {"csrf_token": csrf_token}


def valid_csrf():
    submitted = request.form.get("csrf_token", "")
    expected = session.get("csrf", "")
    return bool(submitted and expected and hmac.compare_digest(submitted, expected))


def admin_required():
    if session.get("admin") is not True:
        return redirect(url_for("admin_login"))
    return None


def client_ip_hash():
    return hmac.new(
        app.config["SECRET_KEY"].encode(), request.remote_addr.encode(), "sha256"
    ).hexdigest()


def blocked_until(db, ip_hash):
    row = db.execute(
        "SELECT blocked_until FROM login_attempts WHERE ip_hash = ?", (ip_hash,)
    ).fetchone()
    return row["blocked_until"] if row else 0


def record_login_failure(db, ip_hash):
    row = db.execute(
        "SELECT failures FROM login_attempts WHERE ip_hash = ?", (ip_hash,)
    ).fetchone()
    failures = (row["failures"] if row else 0) + 1
    delay = 15 * 60 if failures >= 5 else 0
    db.execute(
        """
        INSERT INTO login_attempts(ip_hash, failures, blocked_until)
        VALUES (?, ?, ?)
        ON CONFLICT(ip_hash) DO UPDATE SET
            failures = excluded.failures,
            blocked_until = excluded.blocked_until
        """,
        (ip_hash, failures, int(time.time()) + delay),
    )


def available_codes(db, capacity):
    rows = db.execute(
        "SELECT codes FROM orders WHERE status = 'approved' AND codes != ''"
    ).fetchall()
    taken = set()
    for row in rows:
        taken.update(int(code) for code in row["codes"].split(",") if code)
    return [code for code in range(1, capacity + 1) if code not in taken]


def validate_image(upload):
    if not upload or not upload.filename:
        return None
    header = upload.stream.read(12)
    upload.stream.seek(0)
    if header.startswith(b"\xff\xd8\xff"):
        extension = ".jpg"
    elif header.startswith(b"\x89PNG\r\n\x1a\n"):
        extension = ".png"
    elif header[:4] == b"RIFF" and header[8:12] == b"WEBP":
        extension = ".webp"
    else:
        return None
    return extension


@app.after_request
def security_headers(response):
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/")
def customer():
    cfg = config()
    with database() as db:
        taken = db.execute(
            "SELECT codes, name FROM orders WHERE status = 'approved' AND codes != ''"
        ).fetchall()
        pending_count = db.execute(
            "SELECT COALESCE(SUM(count), 0) AS total FROM orders WHERE status = 'pending'"
        ).fetchone()["total"]
    public_codes = {}
    for row in taken:
        for code in row["codes"].split(","):
            if code:
                public_codes[int(code)] = row["name"]
    remaining = max(0, cfg["capacity"] - len(public_codes) - pending_count)
    return render_template(
        "customer.html", cfg=cfg, public_codes=public_codes, remaining=remaining
    )


@app.post("/orders")
def create_order():
    if not valid_csrf():
        abort(400, "درخواست معتبر نیست؛ صفحه را تازه‌سازی کنید.")
    name = request.form.get("name", "").strip()
    phone = request.form.get("phone", "").strip()
    city = request.form.get("city", "").strip()
    try:
        count = int(request.form.get("count", "1"))
    except ValueError:
        count = 0
    cfg = config()
    upload = request.files.get("receipt")
    extension = validate_image(upload)
    if not name or len(name) > 120 or not phone or len(phone) > 32:
        flash("نام و شمارهٔ تماس معتبر وارد کنید.", "error")
        return redirect(url_for("customer"))
    if len(city) > 100 or count < 1 or count > cfg["capacity"]:
        flash("تعداد کد یا شهر معتبر نیست.", "error")
        return redirect(url_for("customer"))
    if not request.form.get("consent"):
        flash("برای نمایش نام کنار کدهای تأییدشده باید رضایت دهید.", "error")
        return redirect(url_for("customer"))
    if not extension:
        flash("فیش باید به‌صورت تصویر JPG، PNG یا WebP ارسال شود.", "error")
        return redirect(url_for("customer"))

    tracking = secrets.token_urlsafe(9).replace("-", "").replace("_", "")[:12].upper()
    file_name = f"{secrets.token_hex(16)}{extension}"
    file_path = UPLOAD_DIR / file_name
    upload.save(file_path)
    file_path.chmod(0o600)
    try:
        with database() as db:
            db.execute("BEGIN IMMEDIATE")
            reserved = db.execute(
                "SELECT COALESCE(SUM(count), 0) AS total FROM orders WHERE status = 'pending'"
            ).fetchone()["total"]
            free = len(available_codes(db, cfg["capacity"]))
            if count > free - reserved:
                file_path.unlink(missing_ok=True)
                flash("ظرفیت کافی برای این تعداد کد باقی نمانده است.", "error")
                return redirect(url_for("customer"))
            db.execute(
                """
                INSERT INTO orders(tracking, name, phone, city, count, total, receipt_path)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (tracking, name, phone, city, count, count * cfg["price"], file_name),
            )
    except sqlite3.Error:
        file_path.unlink(missing_ok=True)
        app.logger.exception("Could not save an order")
        abort(500)
    flash(f"درخواست شما ثبت شد. کد رهگیری: {tracking}", "success")
    return redirect(url_for("customer"))


@app.route("/admin", methods=["GET", "POST"])
def admin_login():
    if session.get("admin") is True:
        return redirect(url_for("admin_dashboard"))
    if request.method == "POST":
        if not valid_csrf():
            abort(400, "درخواست معتبر نیست؛ صفحه را تازه‌سازی کنید.")
        password_hash = setting("ADMIN_PASSWORD_HASH")
        if not password_hash:
            abort(503, "رمز مدیر هنوز روی سرور تنظیم نشده است.")
        ip_hash = client_ip_hash()
        with database() as db:
            if blocked_until(db, ip_hash) > int(time.time()):
                flash("ورود موقتاً مسدود شده؛ بعداً دوباره تلاش کنید.", "error")
                return render_template("admin_login.html"), 429
            if check_password_hash(password_hash, request.form.get("password", "")):
                db.execute("DELETE FROM login_attempts WHERE ip_hash = ?", (ip_hash,))
                session.clear()
                session["admin"] = True
                csrf_token()
                return redirect(url_for("admin_dashboard"))
            record_login_failure(db, ip_hash)
        flash("رمز ورود نادرست است.", "error")
    return render_template("admin_login.html")


@app.get("/admin/dashboard")
def admin_dashboard():
    denied = admin_required()
    if denied:
        return denied
    with database() as db:
        orders = db.execute("SELECT * FROM orders ORDER BY id DESC").fetchall()
        used = sum(len(row["codes"].split(",")) for row in orders if row["codes"])
        paid = sum(row["total"] for row in orders if row["status"] == "approved")
    return render_template(
        "admin_dashboard.html",
        orders=orders,
        cfg=config(),
        pending=sum(row["status"] == "pending" for row in orders),
        used=used,
        paid=paid,
    )


@app.post("/admin/orders/<int:order_id>/<action>")
def update_order(order_id, action):
    denied = admin_required()
    if denied:
        return denied
    if not valid_csrf():
        abort(400, "درخواست معتبر نیست؛ صفحه را تازه‌سازی کنید.")
    if action not in {"approve", "reject"}:
        abort(404)
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        order = db.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
        if not order or order["status"] != "pending":
            flash("این درخواست دیگر در انتظار بررسی نیست.", "error")
            return redirect(url_for("admin_dashboard"))
        if action == "approve":
            codes = available_codes(db, config()["capacity"])
            if len(codes) < order["count"]:
                flash("ظرفیت کافی برای تأیید این درخواست وجود ندارد.", "error")
                return redirect(url_for("admin_dashboard"))
            assigned = codes[: order["count"]]
            db.execute(
                "UPDATE orders SET status = 'approved', codes = ? WHERE id = ?",
                (",".join(map(str, assigned)), order_id),
            )
            flash("درخواست تأیید و کدها تخصیص داده شد.", "success")
        else:
            db.execute(
                "UPDATE orders SET status = 'rejected' WHERE id = ?", (order_id,)
            )
            flash("درخواست رد شد.", "success")
    return redirect(url_for("admin_dashboard"))


@app.get("/admin/receipts/<int:order_id>")
def receipt(order_id):
    denied = admin_required()
    if denied:
        return denied
    with database() as db:
        order = db.execute(
            "SELECT receipt_path FROM orders WHERE id = ?", (order_id,)
        ).fetchone()
    if not order:
        abort(404)
    path = (UPLOAD_DIR / order["receipt_path"]).resolve()
    if path.parent != UPLOAD_DIR.resolve() or not path.is_file():
        abort(404)
    return send_file(path, as_attachment=True, download_name=f"receipt-{order_id}{path.suffix}")


@app.post("/admin/logout")
def admin_logout():
    denied = admin_required()
    if denied:
        return denied
    if not valid_csrf():
        abort(400, "درخواست معتبر نیست.")
    session.clear()
    return redirect(url_for("admin_login"))


@app.errorhandler(413)
def oversized_upload(_error):
    flash("حجم تصویر نباید بیشتر از ۵ مگابایت باشد.", "error")
    return redirect(url_for("customer")), 413


init_db()
