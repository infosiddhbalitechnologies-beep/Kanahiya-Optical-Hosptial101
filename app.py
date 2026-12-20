"""
Optical shop catalog website (Flask + SQLite)

Public : /  /catalog  /about  /contact  (+ /product/<id>, robots.txt, sitemap.xml)
Owner  : /owner  (reach dashboard)  /owner/enquiries  /owner/products  /owner/settings  /owner/password
"""
import sys

if sys.version_info < (3, 9):
    sys.exit("Python 3.9 or newer is needed. Please install the latest Python from python.org")

import hmac
import json
import os
import re
import secrets
import sqlite3
import time
import uuid
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone
from functools import wraps
from urllib.parse import quote, urlparse

from flask import (Flask, Response, abort, flash, g, jsonify, redirect,
                   render_template, request, session, url_for)
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.utils import secure_filename

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.environ.get("DB_PATH", os.path.join(BASE_DIR, "shop.db"))
UPLOAD_DIR = os.environ.get("UPLOAD_DIR", os.path.join(BASE_DIR, "static", "uploads"))
os.makedirs(UPLOAD_DIR, exist_ok=True)


def load_secret():
    """SECRET_KEY from the environment, else a random key created once and kept in .secret_key"""
    env = os.environ.get("SECRET_KEY")
    if env:
        return env
    path = os.path.join(BASE_DIR, ".secret_key")
    try:
        with open(path, encoding="utf-8") as fh:
            return fh.read().strip()
    except OSError:
        key = secrets.token_hex(32)
        try:
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(key)
        except OSError:
            pass
        return key


app = Flask(__name__)
app.secret_key = load_secret()
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.environ.get("SECURE_COOKIES") == "1",
    MAX_CONTENT_LENGTH=6 * 1024 * 1024,
    PERMANENT_SESSION_LIFETIME=timedelta(days=14),
)

TZ_OFFSET_MIN = int(os.environ.get("TZ_OFFSET_MINUTES", "330"))  # IST
PUBLIC_ENDPOINTS = {"home", "catalog", "product", "about", "contact"}
EVENT_TYPES = {"whatsapp", "call", "email", "directions", "social"}
BOT_WORDS = ("bot", "crawl", "spider", "slurp", "curl", "wget", "python-requests", "headless")

# Departments and categories. The categories live in the database (table "categories") so the owner can rename,
# hide, add and organise them in Owner > Categories. The lists below only seed a new or upgraded database.
DEPARTMENTS = [("lenses", "Lenses"), ("frames", "Frames"), ("other", "Other products")]
DEPT_LABEL = dict(DEPARTMENTS)
DEFAULT_CATEGORIES = [  # key, label, department, order
    ("zeiss", "ZEISS Lenses", "lenses", 1), ("prime", "Prime Lenses", "lenses", 2),
    ("crizal", "Crizal Lenses", "lenses", 3), ("contact", "Contact Lenses", "lenses", 4),
    ("bluecut", "Blue-Cut Lenses", "lenses", 5),
    ("singlevision", "Single Vision Lenses", "lenses", 6), ("progressive", "Progressive & Bifocal Lenses", "lenses", 7),
    ("photochromic", "Photochromic Lenses", "lenses", 8),
    ("digital", "Digital / Freeform Lenses", "lenses", 9), ("antiglare", "Anti-Reflective Lenses", "lenses", 10),
    ("polarized", "Polarized Lenses", "lenses", 11), ("highindex", "High-Index Lenses", "lenses", 12),
    ("aspheric", "Aspheric Lenses", "lenses", 13), ("officelens", "Computer / Office Lenses", "lenses", 14),
    ("reading", "Reading Lenses", "lenses", 15), ("kidslens", "Kids' Lenses", "lenses", 16),
    ("uvprotect", "UV-Protection Lenses", "lenses", 17),
    ("rayban", "Ray-Ban Frames", "frames", 1), ("davidparker", "David Parker Frames", "frames", 2),
    ("redgrapes", "Red Grapes Frames", "frames", 3), ("baby", "Baby Frames", "frames", 4),
    ("unbranded", "Unbranded Frames", "frames", 5), ("sunglasses", "Sunglasses", "frames", 6),
]
# Categories of the earlier version of this site. Products keep these values; they show under "Other products"
# until the owner moves them to one of the categories above.
LEGACY_LABELS = {"mens": "Men's Eyeglasses", "womens": "Women's Eyeglasses", "kids": "Kids Eyewear",
                 "sunglasses": "Sunglasses", "premium": "Premium Frames", "computer": "Computer Glasses",
                 "accessories": "Optical Accessories"}
# Old catalog links such as /catalog?cat=mens-eyeglasses keep working.
OLD_SLUGS = {"mens-eyeglasses": "mens", "womens-eyeglasses": "womens", "kids-eyewear": "kids",
             "premium-frames": "premium", "computer-glasses": "computer", "contact-lenses": "contact"}
# One-time upgrade: a product still in an earlier category whose Brand exactly matches one of these moves there.
BRAND_TO_CATEGORY = {"david parker": "davidparker", "ray-ban": "rayban", "ray ban": "rayban", "rayban": "rayban",
                     "zeiss": "zeiss", "carl zeiss": "zeiss", "crizal": "crizal", "prime": "prime"}


class LabelMap(dict):
    def __missing__(self, key):
        return key


DEFAULT_SETTINGS = {
    "shop_name": "Kanhaiya Eye Care & Optical",
    "tagline": "Eye check-up, frames, sunglasses and lenses in Sector-44, Noida",
    "phone": "76783 04049",
    "phone2": "92892 96158",
    "whatsapp": "917678304049",
    "email": "",
    "address1": "Shop No. 1, Chhalera, Gali No. 3, Sector-44, Noida (U.P.)",
    "address2": "",
    "hours": "",
    "offer": "",
    "about": ("Kanhaiya Eye Care & Optical is an optical shop in Chhalera, Sector-44, Noida.\n\n"
              "We have an eye-testing machine in the shop, a wide choice of eyeglass frames and sunglasses on display, "
              "and lenses from Zeiss and Essilor.\n\n"
              "Come in, try the frames, and ask us about lenses. You can also call or message us on WhatsApp."),
    "facebook": "",
    "instagram": "",
    "youtube": "",
    "twitter": "",
}


# ---------------------------------------------------------------- database
def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(DB_PATH)
        g.db.row_factory = sqlite3.Row
    return g.db


@app.teardown_appcontext
def close_db(_e=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def utcnow():
    return datetime.now(timezone.utc)


def stamp():
    return utcnow().strftime("%Y-%m-%d %H:%M:%S")


def local_day(dt=None):
    return ((dt or utcnow()) + timedelta(minutes=TZ_OFFSET_MIN)).strftime("%Y-%m-%d")


def backup_before_categories():
    """Copy an existing database once before the categories upgrade changes it."""
    if not (os.path.exists(DB_PATH) and os.path.getsize(DB_PATH) > 0):
        return
    src = sqlite3.connect(DB_PATH)
    try:
        names = {r[0] for r in src.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "products" in names and "categories" not in names:
            dst = sqlite3.connect(DB_PATH + ".backup-before-categories-" + time.strftime("%Y%m%d-%H%M%S"))
            src.backup(dst)
            dst.close()
    finally:
        src.close()


def init_db():
    backup_before_categories()
    db = sqlite3.connect(DB_PATH)
    db.executescript("""
        CREATE TABLE IF NOT EXISTS owner (id INTEGER PRIMARY KEY, username TEXT UNIQUE NOT NULL, password_hash TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS products (
            id INTEGER PRIMARY KEY, name TEXT NOT NULL, category TEXT NOT NULL, brand TEXT DEFAULT '',
            price REAL, sale_price REAL, description TEXT DEFAULT '', image_url TEXT DEFAULT '',
            visible INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS enquiries (
            id INTEGER PRIMARY KEY, kind TEXT NOT NULL, name TEXT NOT NULL, phone TEXT NOT NULL,
            email TEXT DEFAULT '', message TEXT DEFAULT '', address TEXT DEFAULT '', preferred_date TEXT DEFAULT '',
            product_id INTEGER, status TEXT NOT NULL DEFAULT 'new', created_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS visits (
            id INTEGER PRIMARY KEY, visitor_id TEXT NOT NULL, path TEXT NOT NULL, source TEXT NOT NULL,
            device TEXT NOT NULL, day TEXT NOT NULL, ts TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS events (
            id INTEGER PRIMARY KEY, visitor_id TEXT NOT NULL, type TEXT NOT NULL, path TEXT NOT NULL,
            day TEXT NOT NULL, ts TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS categories (
            key TEXT PRIMARY KEY, label TEXT NOT NULL, dept TEXT NOT NULL DEFAULT 'frames',
            sort INTEGER NOT NULL DEFAULT 0, active INTEGER NOT NULL DEFAULT 1);
        CREATE INDEX IF NOT EXISTS idx_visits_day ON visits(day);
        CREATE INDEX IF NOT EXISTS idx_events_day ON events(day);
    """)
    if "sale_price" not in [r[1] for r in db.execute("PRAGMA table_info(products)")]:
        db.execute("ALTER TABLE products ADD COLUMN sale_price REAL")
    if db.execute("SELECT COUNT(*) FROM owner").fetchone()[0] == 0:
        db.execute("INSERT INTO owner (username, password_hash) VALUES (?,?)",
                   (os.environ.get("OWNER_USER", "owner"),
                    generate_password_hash(os.environ.get("OWNER_PASS", "owner123"))))
    for k, v in DEFAULT_SETTINGS.items():
        db.execute("INSERT OR IGNORE INTO settings (key, value) VALUES (?,?)", (k, v))
    if db.execute("SELECT COUNT(*) FROM products").fetchone()[0] == 0:
        seed = os.path.join(BASE_DIR, "seed_products.json")
        if os.path.exists(seed):
            for p in json.load(open(seed, encoding="utf-8")):
                db.execute(
                    "INSERT INTO products (name, category, brand, price, sale_price, description, image_url, created_at) "
                    "VALUES (?,?,?,?,?,?,?,?)",
                    (p["name"], p["category"], p.get("brand", ""), p.get("price"), p.get("sale_price"),
                     p.get("description", ""), p["image_url"], stamp()))
    for key, label, dept, order in DEFAULT_CATEGORIES:
        db.execute("INSERT OR IGNORE INTO categories (key, label, dept, sort, active) VALUES (?,?,?,?,1)",
                   (key, label, dept, order))
    if not db.execute("SELECT 1 FROM settings WHERE key = 'categories_v2'").fetchone():
        for pid, brand, cat in db.execute("SELECT id, brand, category FROM products").fetchall():
            target = BRAND_TO_CATEGORY.get((brand or "").strip().lower())
            if target and (cat in LEGACY_LABELS):
                db.execute("UPDATE products SET category = ? WHERE id = ?", (target, pid))
        db.execute("INSERT INTO settings (key, value) VALUES ('categories_v2', '1')")
    if not db.execute("SELECT 1 FROM settings WHERE key = 'lens_catalog_v1'").fetchone():
        # One-time: Sunglasses belongs with Frames, and every lens category gets its starter products.
        db.execute("UPDATE categories SET dept = 'frames', sort = 6 WHERE key = 'sunglasses' AND dept = 'other'")
        lens_seed = os.path.join(BASE_DIR, "seed_lens_products.json")
        if os.path.exists(lens_seed):
            have = {r[0].lower() for r in db.execute("SELECT name FROM products")}
            for p in json.load(open(lens_seed, encoding="utf-8")):
                if p["name"].lower() not in have and not p.get("since"):
                    db.execute(
                        "INSERT INTO products (name, category, brand, price, sale_price, description, image_url, created_at) "
                        "VALUES (?,?,?,?,?,?,?,?)",
                        (p["name"], p["category"], p.get("brand", ""), p.get("price"), p.get("sale_price"),
                         p.get("description", ""), p["image_url"], stamp()))
        db.execute("INSERT INTO settings (key, value) VALUES ('lens_catalog_v1', '1')")
    if not db.execute("SELECT 1 FROM settings WHERE key = 'lens_catalog_v2'").fetchone():
        # One-time: wording corrected to match manufacturer pages (only where the owner has not edited the product),
        # High-Index moved to its own category, and the new lens categories get their starter products.
        fixes = os.path.join(BASE_DIR, "seed_lens_fixes.json")
        if os.path.exists(fixes):
            for f in json.load(open(fixes, encoding="utf-8")):
                db.execute("UPDATE products SET name = ?, description = ? WHERE name = ? AND description = ?",
                           (f["name"], f["description"], f["old_name"], f["old_description"]))
        db.execute("UPDATE products SET category = 'highindex' WHERE name = 'High-Index Thin Lenses' AND category = 'singlevision'")
        lens_seed = os.path.join(BASE_DIR, "seed_lens_products.json")
        if os.path.exists(lens_seed):
            have = {r[0].lower() for r in db.execute("SELECT name FROM products")}
            for p in json.load(open(lens_seed, encoding="utf-8")):
                if p.get("since") == 2 and p["name"].lower() not in have:
                    db.execute(
                        "INSERT INTO products (name, category, brand, price, sale_price, description, image_url, created_at) "
                        "VALUES (?,?,?,?,?,?,?,?)",
                        (p["name"], p["category"], p.get("brand", ""), p.get("price"), p.get("sale_price"),
                         p.get("description", ""), p["image_url"], stamp()))
        db.execute("INSERT INTO settings (key, value) VALUES ('lens_catalog_v2', '1')")
    for (val,) in db.execute("SELECT DISTINCT category FROM products WHERE category NOT IN (SELECT key FROM categories)").fetchall():
        db.execute("INSERT OR IGNORE INTO categories (key, label, dept, sort, active) VALUES (?,?,?,?,1)",
                   (val, LEGACY_LABELS.get(val, val.replace("-", " ").replace("_", " ").title()), "other", 100))
    db.commit()
    db.close()


def get_settings():
    if "settings" not in g:
        rows = get_db().execute("SELECT key, value FROM settings").fetchall()
        g.settings = {**DEFAULT_SETTINGS, **{r["key"]: r["value"] for r in rows}}
    return g.settings


# ---------------------------------------------------------------- helpers
def phone_digits(p):
    d = re.sub(r"\D", "", p or "")
    if len(d) == 10:
        d = "91" + d
    elif len(d) == 11 and d.startswith("0"):
        d = "91" + d[1:]
    return d


def tel_href(p):
    return "tel:+" + phone_digits(p)


def wa_link(text=""):
    num = phone_digits(get_settings()["whatsapp"])
    return f"https://wa.me/{num}" + (f"?text={quote(text)}" if text else "")


def price_text(v):
    return "" if v is None else "₹{:,.0f}".format(v) if float(v).is_integer() else "₹{:,.2f}".format(v)


def is_bot(ua):
    ua = (ua or "").lower()
    return (not ua) or any(w in ua for w in BOT_WORDS)


def detect_device(ua):
    ua = ua.lower()
    if "ipad" in ua or "tablet" in ua:
        return "Tablet"
    if "mobi" in ua or "android" in ua or "iphone" in ua:
        return "Mobile"
    return "Desktop"


def detect_source(ref):
    if not ref:
        return "Direct"
    host = urlparse(ref).netloc.lower().removeprefix("www.")
    if not host or host == request.host.lower().removeprefix("www."):
        return "Direct"
    return host


_hits = defaultdict(deque)


def rate_limited(key, limit, window):
    """True when `key` has already done `limit` things in the last `window` seconds."""
    now = time.time()
    q = _hits[key]
    while q and q[0] < now - window:
        q.popleft()
    if len(q) >= limit:
        return True
    q.append(now)
    return False


def client_ip():
    return request.headers.get("X-Forwarded-For", request.remote_addr or "?").split(",")[0].strip()


def safe_next(default):
    nxt = request.form.get("next") or request.args.get("next") or ""
    return nxt if re.fullmatch(r"/[A-Za-z0-9_\-/]*", nxt) else default


def get_categories():
    if "cats" not in g:
        g.cats = [dict(r) for r in get_db().execute(
            "SELECT * FROM categories ORDER BY CASE dept WHEN 'lenses' THEN 0 WHEN 'frames' THEN 1 ELSE 2 END, sort, label")]
    return g.cats


def category_counts():
    """Number of visible products per category key."""
    if "cat_counts" not in g:
        g.cat_counts = {r["category"]: r["n"] for r in get_db().execute(
            "SELECT category, COUNT(*) n FROM products WHERE visible = 1 GROUP BY category")}
    return g.cat_counts


def category_groups():
    """Departments with their categories, for the customer menus. Empty 'Other products' is left out."""
    counts, groups = category_counts(), []
    for dkey, dlabel in DEPARTMENTS:
        cats = [{**c, "n": counts.get(c["key"], 0)} for c in get_categories()
                if c["dept"] == dkey and c["active"] and (dkey != "other" or counts.get(c["key"], 0))]
        if cats:
            groups.append({"key": dkey, "label": dlabel, "cats": cats, "n": sum(c["n"] for c in cats)})
    return groups


def admin_category_groups(current=""):
    """Choices for the owner's product form and filter: active categories plus the product's current one."""
    groups = []
    for dkey, dlabel in DEPARTMENTS:
        cats = [c for c in get_categories() if c["dept"] == dkey and (c["active"] or c["key"] == current)]
        if cats:
            groups.append({"key": dkey, "label": dlabel, "cats": cats})
    return groups


@app.context_processor
def inject():
    S = get_settings()
    cats = get_categories()
    return {"S": S, "CAT_LABEL": LabelMap({c["key"]: c["label"] for c in cats}),
            "CAT_DEPT": {c["key"]: c["dept"] for c in cats}, "DEPT_LABEL": DEPT_LABEL,
            "category_groups": category_groups, "admin_category_groups": admin_category_groups,
            "wa_link": wa_link, "tel_href": tel_href, "price_text": price_text,
            "csrf_token": csrf_token, "phone_digits": phone_digits,
            "new_enquiry_count": new_enquiry_count}


def new_enquiry_count():
    if not session.get("owner_id"):
        return 0
    return get_db().execute("SELECT COUNT(*) FROM enquiries WHERE status = 'new'").fetchone()[0]


@app.template_filter("localtime")
def localtime(ts):
    try:
        dt = datetime.strptime(ts, "%Y-%m-%d %H:%M:%S") + timedelta(minutes=TZ_OFFSET_MIN)
        return dt.strftime("%d %b %Y, %I:%M %p")
    except (TypeError, ValueError):
        return ts or ""


# ---------------------------------------------------------------- CSRF + visitor id + security headers
def csrf_token():
    if "csrf" not in session:
        session["csrf"] = secrets.token_urlsafe(24)
    return session["csrf"]


@app.before_request
def before():
    g.visitor_id = request.cookies.get("vid")
    g.new_visitor = g.visitor_id is None
    if g.new_visitor:
        g.visitor_id = uuid.uuid4().hex
    if request.method == "POST" and request.endpoint != "api_event":
        sent = request.form.get("_csrf", "")
        if not sent or not hmac.compare_digest(sent, session.get("csrf", "")):
            abort(400)


@app.after_request
def after(resp):
    ua = request.headers.get("User-Agent", "")
    if (request.endpoint in PUBLIC_ENDPOINTS and request.method == "GET" and resp.status_code == 200
            and not is_bot(ua) and not session.get("owner_id")):
        db = get_db()
        db.execute("INSERT INTO visits (visitor_id, path, source, device, day, ts) VALUES (?,?,?,?,?,?)",
                   (g.visitor_id, request.path, detect_source(request.referrer), detect_device(ua),
                    local_day(), stamp()))
        db.commit()
    if g.get("new_visitor"):
        resp.set_cookie("vid", g.visitor_id, max_age=60 * 60 * 24 * 365, httponly=True,
                        samesite="Lax", secure=app.config["SESSION_COOKIE_SECURE"])
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    resp.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    if request.path.startswith("/owner"):
        resp.headers["Cache-Control"] = "no-store"
    return resp


@app.errorhandler(400)
def bad_request(_e):
    return render_template("error.html", code=400, title="This page expired",
                           msg="Please go back, refresh the page and try again."), 400


@app.errorhandler(404)
def not_found(_e):
    return render_template("error.html", code=404, title="Page not found",
                           msg="We could not find that page. Try the menu above."), 404


@app.errorhandler(413)
def too_big(_e):
    flash("That photo is too large. Please use one under 6 MB.")
    return redirect(request.referrer or url_for("owner_products"))


# ---------------------------------------------------------------- public pages
@app.route("/")
def home():
    featured = get_db().execute("SELECT * FROM products WHERE visible = 1 ORDER BY id DESC LIMIT 4").fetchall()
    return render_template("home.html", featured=featured)


@app.route("/catalog")
def catalog():
    cats = {c["key"]: c for c in get_categories()}
    cat, dept = request.args.get("cat", ""), request.args.get("dept", "")
    if cat not in cats:
        if OLD_SLUGS.get(cat) in cats:
            return redirect(url_for("catalog", cat=OLD_SLUGS[cat]), 301)
        cat = ""
    if cat:
        dept = cats[cat]["dept"]
    elif dept not in DEPT_LABEL:
        dept = ""
    q = request.args.get("q", "").strip()[:60]
    sql, args = "SELECT * FROM products WHERE visible = 1", []
    if cat:
        sql += " AND category = ?"
        args.append(cat)
    elif dept:
        sql += " AND category IN (SELECT key FROM categories WHERE dept = ?)"
        args.append(dept)
    if q:
        sql += " AND (name LIKE ? OR brand LIKE ? OR description LIKE ?)"
        args += [f"%{q}%"] * 3
    rows = get_db().execute(sql + " ORDER BY id DESC", args).fetchall()
    label = cats[cat]["label"] if cat else (DEPT_LABEL[dept] if dept else "All eyewear")
    return render_template("catalog.html", cat=cat, dept=dept, label=label, q=q, products=rows)


def old_pages():
    return redirect(url_for("catalog"), 301)


for _old in ("eyewear", "wrist-watches", "wall-clock", "home-service"):  # pages of the earlier site
    app.add_url_rule("/" + _old, endpoint="old_" + _old.replace("-", "_"), view_func=old_pages)


@app.route("/product/<int:pid>")
def product(pid):
    row = get_db().execute("SELECT * FROM products WHERE id = ? AND visible = 1", (pid,)).fetchone()
    if row is None:
        abort(404)
    related = get_db().execute(
        "SELECT * FROM products WHERE category = ? AND visible = 1 AND id != ? ORDER BY RANDOM() LIMIT 4",
        (row["category"], pid)).fetchall()
    return render_template("product.html", p=row, related=related)


@app.route("/about")
def about():
    return render_template("about.html")


@app.route("/contact")
def contact():
    return render_template("contact.html")


@app.route("/enquiry", methods=["POST"])
def enquiry():
    back = safe_next(url_for("contact"))
    if request.form.get("website"):               # honeypot: real people leave this empty
        return redirect(back)
    if rate_limited("enq:" + client_ip(), 5, 3600):
        flash("You have sent a few messages already. Please call us instead.")
        return redirect(back)
    kind = request.form.get("kind", "contact")
    kind = kind if kind in {"contact", "home_visit", "product"} else "contact"
    name = request.form.get("name", "").strip()[:80]
    phone = request.form.get("phone", "").strip()[:20]
    digits = re.sub(r"\D", "", phone)
    if len(name) < 2 or not (10 <= len(digits) <= 13):
        flash("Please enter your name and a 10-digit mobile number.")
        return redirect(back)
    pid = request.form.get("product_id", type=int)
    db = get_db()
    db.execute(
        """INSERT INTO enquiries (kind, name, phone, email, message, address, preferred_date, product_id, created_at)
           VALUES (?,?,?,?,?,?,?,?,?)""",
        (kind, name, phone, request.form.get("email", "").strip()[:120],
         request.form.get("message", "").strip()[:1000], request.form.get("address", "").strip()[:300],
         request.form.get("preferred_date", "").strip()[:30], pid, stamp()))
    db.commit()
    flash("Thank you! We have your details and will call you soon.")
    return redirect(back)


@app.route("/robots.txt")
def robots():
    return Response(f"User-agent: *\nDisallow: /owner\nDisallow: /api\nSitemap: {request.url_root}sitemap.xml\n",
                    mimetype="text/plain")


@app.route("/sitemap.xml")
def sitemap():
    base = request.url_root.rstrip("/")
    paths = ["/", "/catalog", "/about", "/contact"]
    paths += [f"/product/{r['id']}" for r in get_db().execute("SELECT id FROM products WHERE visible = 1")]
    xml = ('<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
           + "".join(f"<url><loc>{base}{p}</loc></url>" for p in paths) + "</urlset>")
    return Response(xml, mimetype="application/xml")


@app.route("/api/event", methods=["POST"])
def api_event():
    data = request.get_json(silent=True) or {}
    etype = data.get("type")
    if (etype not in EVENT_TYPES or session.get("owner_id") or is_bot(request.headers.get("User-Agent"))
            or rate_limited("ev:" + g.visitor_id, 30, 60)):
        return "", 204
    path = str(data.get("path", "/"))[:200]
    path = path if path.startswith("/") else "/"
    db = get_db()
    db.execute("INSERT INTO events (visitor_id, type, path, day, ts) VALUES (?,?,?,?,?)",
               (g.visitor_id, etype, path, local_day(), stamp()))
    db.commit()
    return "", 204


# ---------------------------------------------------------------- owner: auth
def owner_required(view):
    @wraps(view)
    def wrapped(*a, **kw):
        if not session.get("owner_id"):
            return redirect(url_for("login", next=request.path))
        return view(*a, **kw)
    return wrapped


@app.route("/owner/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        if rate_limited("login:" + client_ip(), 8, 600):
            flash("Too many tries. Wait 10 minutes and try again.")
            return render_template("o_login.html"), 429
        row = get_db().execute("SELECT * FROM owner WHERE username = ?",
                               (request.form.get("username", "").strip(),)).fetchone()
        if row and check_password_hash(row["password_hash"], request.form.get("password", "")):
            session.clear()
            session.permanent = True
            session["owner_id"] = row["id"]
            return redirect(safe_next(url_for("dashboard")) if request.args.get("next", "/owner").startswith("/owner")
                            else url_for("dashboard"))
        flash("Wrong username or password. Check both and try again.")
    return render_template("o_login.html")


@app.route("/owner/logout", methods=["POST"])
def logout():
    session.clear()
    return redirect(url_for("login"))


@app.route("/owner/password", methods=["GET", "POST"])
@owner_required
def change_password():
    if request.method == "POST":
        db = get_db()
        row = db.execute("SELECT * FROM owner WHERE id = ?", (session["owner_id"],)).fetchone()
        new = request.form.get("new", "")
        if not check_password_hash(row["password_hash"], request.form.get("current", "")):
            flash("Your current password is not correct.")
        elif len(new) < 8:
            flash("Choose a new password with at least 8 characters.")
        elif new != request.form.get("again", ""):
            flash("The two new passwords do not match.")
        else:
            db.execute("UPDATE owner SET password_hash = ? WHERE id = ?", (generate_password_hash(new), row["id"]))
            db.commit()
            flash("Password changed.")
            return redirect(url_for("dashboard"))
    return render_template("o_password.html")


# ---------------------------------------------------------------- owner: reach dashboard
PAGE_NAMES = {"/": "Home", "/catalog": "Catalog", "/about": "About", "/contact": "Contact"}


def build_stats(days):
    db = get_db()
    today = (utcnow() + timedelta(minutes=TZ_OFFSET_MIN)).date()
    start = today - timedelta(days=days - 1)
    s0, t0 = start.isoformat(), today.isoformat()

    def one(sql, *a):
        return db.execute(sql, a).fetchone()[0]

    totals = {
        "views_today": one("SELECT COUNT(*) FROM visits WHERE day = ?", t0),
        "visitors_today": one("SELECT COUNT(DISTINCT visitor_id) FROM visits WHERE day = ?", t0),
        "views_range": one("SELECT COUNT(*) FROM visits WHERE day >= ?", s0),
        "visitors_range": one("SELECT COUNT(DISTINCT visitor_id) FROM visits WHERE day >= ?", s0),
        "visitors_all": one("SELECT COUNT(DISTINCT visitor_id) FROM visits"),
        "views_all": one("SELECT COUNT(*) FROM visits"),
        "returning_range": one("""SELECT COUNT(*) FROM (SELECT visitor_id FROM visits WHERE day >= ?
                                  GROUP BY visitor_id HAVING COUNT(DISTINCT day) > 1)""", s0),
        "enquiries_new": one("SELECT COUNT(*) FROM enquiries WHERE status = 'new'"),
        "enquiries_range": one("SELECT COUNT(*) FROM enquiries WHERE substr(created_at,1,10) >= ?", s0),
    }
    actions = {r["type"]: r["n"] for r in db.execute(
        "SELECT type, COUNT(*) n FROM events WHERE day >= ? GROUP BY type", (s0,))}

    per_day = {r["day"]: (r["v"], r["u"]) for r in db.execute(
        "SELECT day, COUNT(*) v, COUNT(DISTINCT visitor_id) u FROM visits WHERE day >= ? GROUP BY day", (s0,))}
    series = []
    for i in range(days):
        d = (start + timedelta(days=i)).isoformat()
        v, u = per_day.get(d, (0, 0))
        series.append({"day": d, "views": v, "visitors": u})
    peak = max([x["views"] for x in series] + [1])
    for x in series:
        x["pct"] = round(x["views"] * 100 / peak)

    def top(col, limit=6):
        rows = db.execute(f"SELECT {col} label, COUNT(*) views FROM visits WHERE day >= ? "
                          f"GROUP BY {col} ORDER BY views DESC LIMIT {limit}", (s0,)).fetchall()
        big = max([r["views"] for r in rows] + [1])
        return [{"label": r["label"], "views": r["views"], "pct": round(r["views"] * 100 / big)} for r in rows]

    names = {f"/product/{r['id']}": r["name"] for r in db.execute("SELECT id, name FROM products")}
    pages = top("path", 8)
    for p in pages:
        p["name"] = PAGE_NAMES.get(p["label"]) or names.get(p["label"], p["label"])
    return {"days": days, "totals": totals, "actions": actions, "series": series,
            "pages": pages, "sources": top("source"), "devices": top("device", 3)}


@app.route("/owner")
@owner_required
def dashboard():
    days = 30 if request.args.get("days") == "30" else 7
    db = get_db()
    latest = db.execute("SELECT * FROM enquiries ORDER BY id DESC LIMIT 5").fetchall()
    owner = db.execute("SELECT * FROM owner WHERE id = ?", (session["owner_id"],)).fetchone()
    default_pw = check_password_hash(owner["password_hash"], "owner123")
    return render_template("o_dashboard.html", s=build_stats(days), latest=latest, default_pw=default_pw)


@app.route("/api/stats")
@owner_required
def api_stats():
    return jsonify(build_stats(min(max(request.args.get("days", 7, type=int), 1), 365)))


# ---------------------------------------------------------------- owner: enquiries
@app.route("/owner/enquiries")
@owner_required
def owner_enquiries():
    status = request.args.get("status", "new")
    sql = ("SELECT e.*, p.name AS product_name FROM enquiries e LEFT JOIN products p ON p.id = e.product_id")
    args = []
    if status in {"new", "done"}:
        sql += " WHERE e.status = ?"
        args.append(status)
    rows = get_db().execute(sql + " ORDER BY e.id DESC LIMIT 300", args).fetchall()
    return render_template("o_enquiries.html", rows=rows, status=status)


@app.route("/owner/enquiries/<int:eid>/status", methods=["POST"])
@owner_required
def enquiry_status(eid):
    new = "done" if request.form.get("to") == "done" else "new"
    db = get_db()
    db.execute("UPDATE enquiries SET status = ? WHERE id = ?", (new, eid))
    db.commit()
    return redirect(request.form.get("back") if (request.form.get("back") or "").startswith("/owner") else url_for("owner_enquiries"))


@app.route("/owner/enquiries/<int:eid>/delete", methods=["POST"])
@owner_required
def enquiry_delete(eid):
    db = get_db()
    db.execute("DELETE FROM enquiries WHERE id = ?", (eid,))
    db.commit()
    flash("Enquiry deleted.")
    return redirect(url_for("owner_enquiries", status=request.form.get("status", "new")))


# ---------------------------------------------------------------- owner: products
MAGIC = ((b"\xff\xd8\xff", "jpg"), (b"\x89PNG\r\n\x1a\n", "png"), (b"GIF8", "gif"))


def save_image(f):
    """Save an uploaded photo after checking its real file type. Returns its URL or None."""
    if not f or not f.filename:
        return None
    head = f.read(16)
    f.seek(0)
    ext = next((e for sig, e in MAGIC if head.startswith(sig)), None)
    if ext is None and head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        ext = "webp"
    if ext is None:
        raise ValueError("Upload a JPG, PNG, WEBP or GIF photo.")
    name = f"{uuid.uuid4().hex}.{ext}"
    f.save(os.path.join(UPLOAD_DIR, secure_filename(name)))
    return f"/static/uploads/{name}"


def remove_local_image(url):
    if url and url.startswith("/static/uploads/"):
        try:
            os.remove(os.path.join(UPLOAD_DIR, os.path.basename(url)))
        except OSError:
            pass


@app.route("/owner/products")
@owner_required
def owner_products():
    known = {c["key"]: c for c in get_categories()}
    cat = request.args.get("cat", "")
    if cat not in known:
        cat = ""
    sql, args = "SELECT * FROM products", []
    if cat:
        sql, args = sql + " WHERE category = ?", [cat]
    rows = get_db().execute(sql + " ORDER BY category, id DESC", args).fetchall()
    return render_template("o_products.html", rows=rows, cat=cat)


def read_product_form(existing=None):
    f = request.form
    name = f.get("name", "").strip()[:120]
    cat = f.get("category", "")
    known = {c["key"]: c for c in get_categories()}
    if not name or cat not in known or not (known[cat]["active"] or (existing and existing["category"] == cat)):
        raise ValueError("Enter a product name and choose a category from the list.")
    price = None
    if f.get("price", "").strip():
        try:
            price = float(f["price"])
            if price < 0:
                raise ValueError
        except ValueError:
            raise ValueError("Price must be a number, or leave it empty to show 'Ask for price'.")
    sale = None
    if f.get("sale_price", "").strip():
        try:
            sale = float(f["sale_price"])
            if sale < 0 or price is None or sale >= price:
                raise ValueError
        except ValueError:
            raise ValueError("Discounted price must be a number lower than the price. Leave it empty if there is no discount.")
    image = existing["image_url"] if existing else ""
    uploaded = save_image(request.files.get("photo"))
    if uploaded:
        remove_local_image(image)
        image = uploaded
    elif f.get("image_url", "").strip():
        link = f["image_url"].strip()[:500]
        if not re.match(r"https?://", link):
            raise ValueError("The photo link must start with http:// or https://")
        if link != image:
            remove_local_image(image)
        image = link
    return (name, cat, f.get("brand", "").strip()[:60], price, sale, f.get("description", "").strip()[:1500],
            image, 1 if f.get("visible") else 0)


@app.route("/owner/products/new", methods=["GET", "POST"])
@owner_required
def product_new():
    if request.method == "POST":
        try:
            vals = read_product_form()
        except ValueError as e:
            flash(str(e))
            return render_template("o_product_form.html", p=request.form, editing=False)
        db = get_db()
        db.execute("INSERT INTO products (name, category, brand, price, sale_price, description, image_url, visible, created_at) "
                   "VALUES (?,?,?,?,?,?,?,?,?)", (*vals, stamp()))
        db.commit()
        flash(f"Added {vals[0]}.")
        return redirect(url_for("owner_products"))
    return render_template("o_product_form.html", p={"visible": "1", "category": request.args.get("category", "")}, editing=False)


@app.route("/owner/products/<int:pid>/edit", methods=["GET", "POST"])
@owner_required
def product_edit(pid):
    db = get_db()
    row = db.execute("SELECT * FROM products WHERE id = ?", (pid,)).fetchone()
    if row is None:
        abort(404)
    if request.method == "POST":
        try:
            vals = read_product_form(row)
        except ValueError as e:
            flash(str(e))
            return render_template("o_product_form.html", p={**dict(row), **request.form}, editing=True, pid=pid)
        db.execute("UPDATE products SET name=?, category=?, brand=?, price=?, sale_price=?, description=?, image_url=?, visible=? WHERE id=?",
                   (*vals, pid))
        db.commit()
        flash("Saved.")
        return redirect(url_for("owner_products"))
    return render_template("o_product_form.html", p={**dict(row), "visible": "1" if row["visible"] else ""},
                           editing=True, pid=pid)


@app.route("/owner/products/<int:pid>/delete", methods=["POST"])
@owner_required
def product_delete(pid):
    db = get_db()
    row = db.execute("SELECT * FROM products WHERE id = ?", (pid,)).fetchone()
    if row:
        remove_local_image(row["image_url"])
        db.execute("DELETE FROM products WHERE id = ?", (pid,))
        db.commit()
        flash(f"Removed {row['name']}.")
    return redirect(url_for("owner_products"))


# ---------------------------------------------------------------- owner: categories
def category_error(label, dept, skip_key=None):
    if not label:
        return "Enter a category name."
    if dept not in DEPT_LABEL:
        return "Choose a department."
    for c in get_categories():
        if c["key"] != skip_key and c["label"].lower() == label.lower():
            return f"There is already a category called {c['label']}."
    return ""


@app.route("/owner/categories")
@owner_required
def owner_categories():
    totals = {r["category"]: r["n"] for r in get_db().execute(
        "SELECT category, COUNT(*) n FROM products GROUP BY category")}
    return render_template("o_categories.html", groups=[
        {"key": k, "label": l, "cats": [c for c in get_categories() if c["dept"] == k]} for k, l in DEPARTMENTS],
        totals=totals)


@app.route("/owner/categories/new", methods=["POST"])
@owner_required
def category_new():
    label, dept = request.form.get("label", "").strip()[:60], request.form.get("dept", "")
    err = category_error(label, dept)
    if err:
        flash(err)
        return redirect(url_for("owner_categories"))
    taken = {c["key"] for c in get_categories()}
    base = re.sub(r"[^a-z0-9]+", "", label.lower())[:30] or "category"
    key, n = base, 2
    while key in taken:
        key, n = f"{base}{n}", n + 1
    db = get_db()
    order = db.execute("SELECT COALESCE(MAX(sort), 0) + 1 FROM categories WHERE dept = ?", (dept,)).fetchone()[0]
    db.execute("INSERT INTO categories (key, label, dept, sort, active) VALUES (?,?,?,?,1)", (key, label, dept, order))
    db.commit()
    flash(f"Added the category {label}.")
    return redirect(url_for("owner_categories"))


@app.route("/owner/categories/<key>/save", methods=["POST"])
@owner_required
def category_save(key):
    db = get_db()
    if not db.execute("SELECT 1 FROM categories WHERE key = ?", (key,)).fetchone():
        abort(404)
    label, dept = request.form.get("label", "").strip()[:60], request.form.get("dept", "")
    err = category_error(label, dept, skip_key=key)
    if err:
        flash(err)
        return redirect(url_for("owner_categories"))
    db.execute("UPDATE categories SET label = ?, dept = ?, active = ? WHERE key = ?",
               (label, dept, 1 if request.form.get("active") else 0, key))
    db.commit()
    flash(f"Saved {label}.")
    return redirect(url_for("owner_categories"))


@app.route("/owner/categories/<key>/delete", methods=["POST"])
@owner_required
def category_delete(key):
    db = get_db()
    row = db.execute("SELECT * FROM categories WHERE key = ?", (key,)).fetchone()
    if row is None:
        abort(404)
    if db.execute("SELECT COUNT(*) FROM products WHERE category = ?", (key,)).fetchone()[0]:
        flash(f"{row['label']} still has products. Move them to another category first, or hide the category instead.")
    else:
        db.execute("DELETE FROM categories WHERE key = ?", (key,))
        db.commit()
        flash(f"Removed the category {row['label']}.")
    return redirect(url_for("owner_categories"))


# ---------------------------------------------------------------- owner: shop details
SETTING_FIELDS = [("shop_name", "Shop name"), ("tagline", "Short description"), ("phone", "Phone number"),
                  ("phone2", "Second phone number"), ("whatsapp", "WhatsApp number (with country code, e.g. 919313456449)"),
                  ("email", "Email"), ("address1", "Shop address"), ("address2", "Second shop address"),
                  ("hours", "Opening hours (shown on the Contact page)"),
                  ("offer", "Offer line on the homepage (leave empty for none)"), ("facebook", "Facebook link"),
                  ("instagram", "Instagram link"), ("youtube", "YouTube link"), ("twitter", "Twitter link")]


@app.route("/owner/settings", methods=["GET", "POST"])
@owner_required
def owner_settings():
    db = get_db()
    if request.method == "POST":
        for key, _label in SETTING_FIELDS + [("about", "")]:
            val = request.form.get(key, "").strip()[:2000]
            if key == "whatsapp":
                val = re.sub(r"\D", "", val)
            db.execute("INSERT INTO settings (key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                       (key, val))
        db.commit()
        flash("Shop details saved. Note: the homepage footer text is part of the homepage file.")
        return redirect(url_for("owner_settings"))
    return render_template("o_settings.html", fields=SETTING_FIELDS)


init_db()

if __name__ == "__main__":
    host = os.environ.get("HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", "5000"))
    url = f"http://127.0.0.1:{port}"
    print("\n  Optical shop website is running")
    print(f"  Website : {url}")
    print(f"  Owner   : {url}/owner/login   (first login: owner / owner123)")
    print("  Stop    : press Ctrl+C in this window\n")
    if not os.environ.get("NO_BROWSER"):
        import threading
        import webbrowser
        threading.Timer(1.5, lambda: webbrowser.open(url)).start()
    app.run(host=host, port=port, debug=os.environ.get("FLASK_DEBUG") == "1", use_reloader=False)
