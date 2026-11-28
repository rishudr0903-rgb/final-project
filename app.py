import io
import json
import os
import re
import secrets
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timedelta
from functools import wraps
from urllib.parse import parse_qsl, quote, urlencode

from flask import (
    Flask,
    Response,
    abort,
    flash,
    g,
    redirect,
    render_template,
    request,
    send_from_directory,
    session,
    url_for,
)
from PIL import Image, UnidentifiedImageError
from werkzeug.exceptions import HTTPException
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.utils import secure_filename

from db import (
    BASE_DIR,
    BUNDLED_DATA_DIR,
    BUNDLED_UPLOAD_DIR,
    DATA_DIR,
    DB_PATH,
    IS_VERCEL,
    UPLOAD_DIR,
    delete_image_from_db,
    get_db,
    init_db,
    is_postgres_mode,
    load_image_from_db,
    save_image_to_db,
)

ALLOWED_EXTENSIONS = {"png", "jpg", "jpeg", "webp", "gif"}
STOCK_STATUSES = ["In Stock", "Limited Stock", "Available on Order", "Out of Stock"]


def sanitize_whatsapp_number(raw_number):
    """Keep digits only for wa.me links."""
    digits = re.sub(r"\D", "", raw_number or "")
    return digits


def build_whatsapp_url(whatsapp_number, message):
    """Build a valid https://wa.me/<digits>?text=<encoded> link."""
    digits = sanitize_whatsapp_number(whatsapp_number)
    encoded = quote(message)
    if digits:
        return f"https://wa.me/{digits}?text={encoded}"
    return f"https://wa.me/?text={encoded}"


def _load_or_create_secret_key(db_path):
    """Persist a stable SECRET_KEY so admin sessions survive server restarts."""
    env_key = os.environ.get("SECRET_KEY")
    if env_key:
        return env_key

    bundled_key_file = os.path.join(BUNDLED_DATA_DIR, ".secret_key")
    if os.path.isfile(bundled_key_file):
        with open(bundled_key_file, "r", encoding="utf-8") as fh:
            existing = fh.read().strip()
            if existing:
                return existing

    key_dir = os.path.dirname(db_path) or DATA_DIR
    key_file = os.path.join(key_dir, ".secret_key")
    if os.path.isfile(key_file):
        with open(key_file, "r", encoding="utf-8") as fh:
            existing = fh.read().strip()
            if existing:
                return existing

    new_key = secrets.token_hex(32)
    try:
        os.makedirs(key_dir, exist_ok=True)
        with open(key_file, "w", encoding="utf-8") as fh:
            fh.write(new_key)
    except OSError:
        pass
    return new_key


def _is_safe_admin_next(next_url):
    return bool(next_url and next_url.startswith("/admin") and not next_url.startswith("//"))


def calc_discount_percent(mrp_price, discount_price):
    """Return integer percentage savings when discount is lower than MRP."""
    try:
        mrp = float(mrp_price or 0)
        disc = float(discount_price or 0)
    except (TypeError, ValueError):
        return 0
    if mrp <= 0 or disc >= mrp:
        return 0
    return round(((mrp - disc) / mrp) * 100)


def allowed_file(filename):
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS


MIME_BY_EXT = {
    "png": "image/png",
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "webp": "image/webp",
    "gif": "image/gif",
}


def save_uploaded_image(file_storage, upload_dir, db_conn=None, use_db_storage=False):
    """Validate and store an uploaded product image safely; return filename."""
    if not file_storage or not file_storage.filename:
        return None, None

    original_name = secure_filename(file_storage.filename)
    if not allowed_file(original_name):
        return None, "Unsupported image format. Please upload PNG, JPG, JPEG, WEBP, or GIF."

    ext = original_name.rsplit(".", 1)[1].lower()
    unique_name = f"prod_{uuid.uuid4().hex[:12]}.{ext}"

    raw_bytes = file_storage.read()
    try:
        with Image.open(io.BytesIO(raw_bytes)) as img:
            img.verify()
    except (UnidentifiedImageError, OSError):
        return None, "The uploaded file is not a valid image."

    if use_db_storage and db_conn is not None:
        content_type = file_storage.mimetype or MIME_BY_EXT.get(ext, "application/octet-stream")
        save_image_to_db(db_conn, unique_name, content_type, raw_bytes)
        return unique_name, None

    os.makedirs(upload_dir, exist_ok=True)
    dest_path = os.path.join(upload_dir, unique_name)
    with open(dest_path, "wb") as fh:
        fh.write(raw_bytes)

    return unique_name, None


def remove_image_if_unused(conn, filename, upload_dir, use_db_storage=False):
    """Delete an image file on disk or DB if no product rows reference it."""
    if not filename:
        return
    count = conn.execute(
        "SELECT COUNT(*) FROM products WHERE image_filename = ?", (filename,)
    ).fetchone()[0]
    if count == 0:
        if use_db_storage:
            delete_image_from_db(conn, os.path.basename(filename))
            return
        path = os.path.join(upload_dir, os.path.basename(filename))
        if os.path.isfile(path):
            try:
                os.remove(path)
            except OSError:
                pass


class VercelPathMiddleware:
    """Restore original PATH_INFO when Vercel rewrites requests to /api/index(.py)."""

    def __init__(self, wsgi_app):
        self.wsgi_app = wsgi_app

    def __call__(self, environ, start_response):
        raw_qs = environ.get("QUERY_STRING", "")
        if "__vpath=" in raw_qs:
            pairs = parse_qsl(raw_qs, keep_blank_values=True)
            vpath = None
            kept = []
            for key, val in pairs:
                if key == "__vpath" and vpath is None:
                    vpath = val
                else:
                    kept.append((key, val))
            environ["QUERY_STRING"] = urlencode(kept)
            if vpath:
                environ["PATH_INFO"] = vpath if vpath.startswith("/") else f"/{vpath}"

        path_info = environ.get("PATH_INFO", "")
        if path_info in ("", "/api/index", "/api/index.py"):
            environ["PATH_INFO"] = "/"
        return self.wsgi_app(environ, start_response)


def create_app(test_config=None):
    templates_dir = os.path.join(BASE_DIR, "templates")
    use_flat_templates = not os.path.isdir(templates_dir)
    app = Flask(
        __name__,
        template_folder=BASE_DIR if use_flat_templates else templates_dir,
        static_folder=None,
    )
    app.wsgi_app = VercelPathMiddleware(ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1))
    db_path = (test_config or {}).get("DB_PATH", DB_PATH)
    app.config.update(
        SECRET_KEY=_load_or_create_secret_key(db_path),
        DB_PATH=DB_PATH,
        UPLOAD_DIR=UPLOAD_DIR,
        MAX_CONTENT_LENGTH=5 * 1024 * 1024,  # 5 MB max upload
        SEED_SAMPLES=True,
        PERMANENT_SESSION_LIFETIME=timedelta(days=365),
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=IS_VERCEL,
    )
    if test_config:
        app.config.update(test_config)

    os.makedirs(app.config["UPLOAD_DIR"], exist_ok=True)
    use_pg = is_postgres_mode(app.config["DB_PATH"])
    init_db(app.config["DB_PATH"], seed_samples=app.config["SEED_SAMPLES"])

    @app.before_request
    def load_request_context():
        g.db = get_db(app.config["DB_PATH"])
        g.settings = g.db.execute("SELECT * FROM settings WHERE id = 1").fetchone()
        if "csrf_token" not in session:
            session["csrf_token"] = secrets.token_hex(24)

    @app.after_request
    def prevent_stale_html_cache(response):
        if response.content_type and "text/html" in response.content_type:
            response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
            response.headers["Pragma"] = "no-cache"
        return response

    @app.teardown_request
    def close_db_connection(_exc=None):
        db = g.pop("db", None)
        if db is not None:
            db.close()

    def get_site_base_url():
        configured = ((g.get("settings") or {}).get("site_url") if isinstance(g.get("settings"), dict) else (g.settings["site_url"] if g.get("settings") else "")) or ""
        configured = configured.strip().rstrip("/")
        if configured:
            return configured
        return request.url_root.rstrip("/")

    def build_product_whatsapp_url(product):
        settings = g.get("settings")
        company = settings["company_name"] if settings else "BALAJI TRADING COMPANY"
        wa_num = settings["whatsapp_number"] if settings else ""
        sku_part = f" (SKU: {product['sku']})" if product["sku"] else ""
        admin_link = f"{get_site_base_url()}{url_for('admin_product_edit', product_id=product['id'])}"
        msg = (
            f"Hello {company}, please share the price and details for:\n"
            f"*{product['name']}*{sku_part} [{product['unit']}] [Ref:#{product['id']}]\n"
            f"Admin Product Link: {admin_link}"
        )
        return build_whatsapp_url(wa_num, msg)

    def format_product_quote(product, settings):
        """Build a complete price & product details reply for WhatsApp."""
        company = settings["company_name"] if settings else "BALAJI TRADING COMPANY"
        pct = calc_discount_percent(product["mrp_price"], product["discount_price"])
        savings = f" ({pct}% OFF)" if pct > 0 else ""
        sku_line = f"SKU: {product['sku']}\n" if product["sku"] else ""
        desc_line = f"\nDetails: {product['description']}" if product["description"] else ""
        hours_line = f"\nHours: {settings['business_hours']}" if settings and settings["business_hours"] else ""
        return (
            f"*{product['name']}*\n"
            f"{sku_line}"
            f"Unit / Pack: {product['unit']}\n"
            f"MRP: ₹{product['mrp_price']:.2f}\n"
            f"Offer / Discount Price: *₹{product['discount_price']:.2f}*{savings}\n"
            f"Availability: {product['stock_status']}"
            f"{desc_line}\n\n"
            f"— {company}{hours_line}"
        )

    def _find_product_from_message(text):
        """Match a product from an incoming WhatsApp message by Ref ID, admin link, SKU, or name."""
        if not text:
            return None
        id_match = re.search(r"(?:\[Ref:#(\d+)\]|/admin/products/(\d+)/edit|/product/(\d+))", text)
        if id_match:
            prod_id = int(next(g_val for g_val in id_match.groups() if g_val))
            row = g.db.execute("SELECT * FROM products WHERE id = ?", (prod_id,)).fetchone()
            if row:
                return row

        sku_match = re.search(r"SKU:\s*([A-Za-z0-9._-]+)", text)
        if sku_match:
            row = g.db.execute(
                "SELECT * FROM products WHERE UPPER(sku) = UPPER(?) LIMIT 1",
                (sku_match.group(1),),
            ).fetchone()
            if row:
                return row

        bold_match = re.search(r"\*([^*]+)\*", text)
        if bold_match:
            row = g.db.execute(
                "SELECT * FROM products WHERE name LIKE ? ORDER BY id DESC LIMIT 1",
                (f"%{bold_match.group(1).strip()}%",),
            ).fetchone()
            if row:
                return row
        return None

    def _send_whatsapp_cloud_reply(to_number, reply_text):
        """Send an automated reply via Meta WhatsApp Cloud API when configured."""
        token = os.environ.get("WHATSAPP_CLOUD_TOKEN", "").strip()
        phone_id = os.environ.get("WHATSAPP_PHONE_NUMBER_ID", "").strip()
        if not token or not phone_id:
            return False

        endpoint = f"https://graph.facebook.com/v20.0/{phone_id}/messages"
        payload = json.dumps(
            {
                "messaging_product": "whatsapp",
                "to": to_number,
                "type": "text",
                "text": {"body": reply_text},
            }
        ).encode("utf-8")
        req = urllib.request.Request(
            endpoint,
            data=payload,
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=8) as resp:
                return 200 <= resp.status < 300
        except urllib.error.URLError:
            app.logger.exception("Failed to send WhatsApp Cloud API reply")
            return False

    @app.context_processor
    def inject_globals():
        return {
            "settings": g.get("settings"),
            "csrf_token": session.get("csrf_token", ""),
            "is_admin": bool(session.get("admin_id")),
            "admin_username": session.get("admin_username", ""),
            "site_base_url": get_site_base_url() if g.get("settings") is not None else "",
            "build_whatsapp_url": build_whatsapp_url,
            "build_product_whatsapp_url": build_product_whatsapp_url,
            "format_product_quote": format_product_quote,
            "calc_discount_percent": calc_discount_percent,
            "stock_statuses": STOCK_STATUSES,
        }

    def validate_csrf():
        token = request.form.get("csrf_token", "")
        if not token or not secrets.compare_digest(token, session.get("csrf_token", "")):
            abort(400, description="Invalid or missing security token.")

    def admin_required(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            if not session.get("admin_id"):
                flash("Please sign in as Admin to manage products and settings.", "warning")
                return redirect(url_for("admin_login", next=request.path))
            return view(*args, **kwargs)

        return wrapped

    @app.errorhandler(413)
    def file_too_large(_err):
        flash("Image file is too large. Maximum allowed size is 5 MB.", "danger")
        return redirect(request.referrer or url_for("admin_dashboard"))

    @app.errorhandler(Exception)
    def handle_unexpected_error(err):
        if isinstance(err, HTTPException):
            return err
        app.logger.exception("Unhandled error on %s", request.path)
        return f"Internal Server Error ({type(err).__name__}): {err}", 500

    # -------------------- WHATSAPP CLOUD API AUTO-REPLY WEBHOOK --------------------

    @app.route("/api/whatsapp-webhook", methods=["GET", "POST"])
    def whatsapp_webhook():
        if request.method == "GET":
            verify_token = os.environ.get("WHATSAPP_VERIFY_TOKEN", "balaji_verify_token")
            mode = request.args.get("hub.mode")
            token = request.args.get("hub.verify_token")
            challenge = request.args.get("hub.challenge", "")
            if mode == "subscribe" and token == verify_token:
                return Response(challenge, status=200, mimetype="text/plain")
            return Response("Forbidden", status=403, mimetype="text/plain")

        data = request.get_json(silent=True) or {}
        replies_sent = []
        for entry in data.get("entry", []):
            for change in entry.get("changes", []):
                value = change.get("value", {})
                for msg in value.get("messages", []):
                    sender = msg.get("from")
                    body = (msg.get("text") or {}).get("body", "")
                    if not sender or not body:
                        continue
                    product = _find_product_from_message(body)
                    if product:
                        reply_text = format_product_quote(product, g.settings)
                        _send_whatsapp_cloud_reply(sender, reply_text)
                        replies_sent.append({"to": sender, "product_id": product["id"]})
        return {"status": "ok", "replies": replies_sent}, 200

    # -------------------- PUBLIC CATALOG ROUTES (NO LOGIN REQUIRED) --------------------

    def render_tpl(template_name, **context):
        """Render template from templates/ or flat root fallback."""
        if use_flat_templates:
            template_name = os.path.basename(template_name)
        return render_template(template_name, **context)

    @app.route("/static/<path:filename>", endpoint="static")
    def static_fallback(filename):
        static_dir = os.path.join(BASE_DIR, "static")
        if os.path.isfile(os.path.join(static_dir, filename)):
            return send_from_directory(static_dir, filename)
        flat_name = os.path.basename(filename)
        if os.path.isfile(os.path.join(BASE_DIR, flat_name)):
            return send_from_directory(BASE_DIR, flat_name)
        abort(404)

    @app.route("/uploads/<path:filename>")
    def uploaded_file(filename):
        safe_name = os.path.basename(filename)
        if use_pg:
            stored = load_image_from_db(g.db, safe_name)
            if stored:
                content_type, data = stored
                resp = Response(data, mimetype=content_type)
                resp.headers["Cache-Control"] = "public, max-age=86400"
                return resp
        for directory in (app.config["UPLOAD_DIR"], BUNDLED_UPLOAD_DIR, BASE_DIR):
            candidate = os.path.join(directory, safe_name)
            if os.path.isfile(candidate):
                return send_from_directory(directory, safe_name)
        abort(404)

    @app.route("/")
    def index():
        query = (request.args.get("q") or "").strip()
        category = (request.args.get("category") or "").strip()

        sql = "SELECT * FROM products WHERE is_active = 1"
        params = []
        if category:
            sql += " AND category = ?"
            params.append(category)
        if query:
            sql += " AND (name LIKE ? OR sku LIKE ? OR description LIKE ? OR category LIKE ?)"
            like = f"%{query}%"
            params.extend([like, like, like, like])
        sql += " ORDER BY id DESC"

        products = g.db.execute(sql, params).fetchall()
        categories = [
            row["category"]
            for row in g.db.execute(
                "SELECT DISTINCT category FROM products WHERE is_active = 1 AND category != '' ORDER BY category"
            ).fetchall()
        ]
        return render_tpl(
            "index.html",
            products=products,
            categories=categories,
            active_category=category,
            search_query=query,
        )

    @app.route("/product/<int:product_id>")
    def product_detail(product_id):
        product = g.db.execute(
            "SELECT * FROM products WHERE id = ? AND is_active = 1", (product_id,)
        ).fetchone()
        if not product:
            abort(404)

        related = g.db.execute(
            """
            SELECT * FROM products
            WHERE is_active = 1 AND category = ? AND id != ?
            ORDER BY id DESC LIMIT 4
            """,
            (product["category"], product_id),
        ).fetchall()
        return render_tpl("product_detail.html", product=product, related=related)

    # -------------------- ADMIN AUTH ROUTES --------------------

    @app.route("/admin/login", methods=["GET", "POST"])
    def admin_login():
        next_url = request.args.get("next") or request.form.get("next") or ""
        if session.get("admin_id"):
            if _is_safe_admin_next(next_url):
                return redirect(next_url)
            return redirect(url_for("admin_dashboard"))

        if request.method == "POST":
            validate_csrf()
            username = (request.form.get("username") or "").strip()
            password = request.form.get("password") or ""
            admin = g.db.execute(
                "SELECT * FROM admins WHERE username = ?", (username,)
            ).fetchone()

            if admin and check_password_hash(admin["password_hash"], password):
                session.permanent = True
                session["admin_id"] = admin["id"]
                session["admin_username"] = admin["username"]
                flash("You are now logged in on this device until you log out.", "success")
                if _is_safe_admin_next(next_url):
                    return redirect(next_url)
                return redirect(url_for("admin_dashboard"))

            flash("Invalid username or password.", "danger")

        return render_tpl("admin/login.html", next_url=next_url)

    @app.route("/admin/logout", methods=["POST"])
    @admin_required
    def admin_logout():
        validate_csrf()
        session.pop("admin_id", None)
        session.pop("admin_username", None)
        session.permanent = False
        flash("You have been logged out.", "info")
        return redirect(url_for("index"))

    # -------------------- ADMIN PRODUCT MANAGEMENT --------------------

    @app.route("/admin")
    @admin_required
    def admin_dashboard():
        search = (request.args.get("q") or "").strip()
        sql = "SELECT * FROM products"
        params = []
        if search:
            sql += " WHERE name LIKE ? OR sku LIKE ? OR category LIKE ?"
            like = f"%{search}%"
            params.extend([like, like, like])
        sql += " ORDER BY id DESC"

        products = g.db.execute(sql, params).fetchall()
        stats = g.db.execute(
            """
            SELECT
                COUNT(*) AS total,
                SUM(CASE WHEN is_active = 1 THEN 1 ELSE 0 END) AS active,
                COUNT(DISTINCT category) AS categories
            FROM products
            """
        ).fetchone()
        return render_tpl(
            "admin/dashboard.html",
            products=products,
            stats=stats,
            search_query=search,
        )

    def _parse_product_form():
        name = (request.form.get("name") or "").strip()
        sku = (request.form.get("sku") or "").strip()
        custom_category = (request.form.get("custom_category") or "").strip()
        selected_category = (request.form.get("category") or "").strip()
        category = custom_category if custom_category else (selected_category or "General")
        unit = (request.form.get("unit") or "").strip() or "Per Unit"
        stock_status = (request.form.get("stock_status") or "").strip()
        if stock_status not in STOCK_STATUSES:
            stock_status = "In Stock"
        description = (request.form.get("description") or "").strip()
        is_active = 1 if request.form.get("is_active") == "on" else 0

        errors = []
        if not name:
            errors.append("Product name is required.")

        try:
            mrp_price = round(float(request.form.get("mrp_price") or 0), 2)
            if mrp_price < 0:
                errors.append("MRP price cannot be negative.")
        except ValueError:
            mrp_price = 0.0
            errors.append("Please enter a valid numeric MRP price.")

        try:
            discount_price = round(float(request.form.get("discount_price") or 0), 2)
            if discount_price < 0:
                errors.append("Discount price cannot be negative.")
        except ValueError:
            discount_price = 0.0
            errors.append("Please enter a valid numeric Discount price.")

        if not errors and mrp_price > 0 and discount_price > mrp_price:
            errors.append("Discount price cannot be greater than MRP price.")

        return {
            "name": name,
            "sku": sku,
            "category": category,
            "unit": unit,
            "mrp_price": mrp_price,
            "discount_price": discount_price,
            "stock_status": stock_status,
            "description": description,
            "is_active": is_active,
        }, errors

    def _get_all_categories():
        rows = g.db.execute(
            "SELECT DISTINCT category FROM products WHERE category != '' ORDER BY category"
        ).fetchall()
        defaults = ["Packaging Supplies", "Home & Kitchen", "Industrial Goods", "Hardware", "General"]
        existing = [r["category"] for r in rows]
        merged = sorted(set(existing + defaults))
        return merged

    @app.route("/admin/products/new", methods=["GET", "POST"])
    @admin_required
    def admin_product_new():
        categories = _get_all_categories()
        if request.method == "POST":
            validate_csrf()
            data, errors = _parse_product_form()

            image_filename = ""
            file = request.files.get("image")
            if file and file.filename:
                saved_name, img_err = save_uploaded_image(
                    file,
                    app.config["UPLOAD_DIR"],
                    db_conn=g.db,
                    use_db_storage=use_pg,
                )
                if img_err:
                    errors.append(img_err)
                else:
                    image_filename = saved_name

            if errors:
                for err in errors:
                    flash(err, "danger")
                return render_tpl(
                    "admin/product_form.html",
                    mode="new",
                    product=data,
                    categories=categories,
                )

            now = datetime.utcnow().isoformat()
            g.db.execute(
                """
                INSERT INTO products (
                    name, sku, category, unit, mrp_price, discount_price,
                    stock_status, description, image_filename, is_active, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    data["name"],
                    data["sku"],
                    data["category"],
                    data["unit"],
                    data["mrp_price"],
                    data["discount_price"],
                    data["stock_status"],
                    data["description"],
                    image_filename,
                    data["is_active"],
                    now,
                    now,
                ),
            )
            g.db.commit()
            flash(f"Product '{data['name']}' added successfully.", "success")
            return redirect(url_for("admin_dashboard"))

        return render_tpl(
            "admin/product_form.html",
            mode="new",
            product={"is_active": 1, "stock_status": "In Stock"},
            categories=categories,
        )

    @app.route("/admin/products/<int:product_id>/edit", methods=["GET", "POST"])
    @admin_required
    def admin_product_edit(product_id):
        product = g.db.execute(
            "SELECT * FROM products WHERE id = ?", (product_id,)
        ).fetchone()
        if not product:
            abort(404)

        categories = _get_all_categories()
        if request.method == "POST":
            validate_csrf()
            data, errors = _parse_product_form()

            old_image = product["image_filename"]
            new_image = old_image
            remove_current = request.form.get("remove_image") == "on"

            file = request.files.get("image")
            if file and file.filename:
                saved_name, img_err = save_uploaded_image(
                    file,
                    app.config["UPLOAD_DIR"],
                    db_conn=g.db,
                    use_db_storage=use_pg,
                )
                if img_err:
                    errors.append(img_err)
                else:
                    new_image = saved_name
            elif remove_current:
                new_image = ""

            if errors:
                for err in errors:
                    flash(err, "danger")
                data["id"] = product_id
                data["image_filename"] = old_image
                return render_tpl(
                    "admin/product_form.html",
                    mode="edit",
                    product=data,
                    categories=categories,
                )

            now = datetime.utcnow().isoformat()
            g.db.execute(
                """
                UPDATE products
                SET name = ?, sku = ?, category = ?, unit = ?,
                    mrp_price = ?, discount_price = ?, stock_status = ?,
                    description = ?, image_filename = ?, is_active = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    data["name"],
                    data["sku"],
                    data["category"],
                    data["unit"],
                    data["mrp_price"],
                    data["discount_price"],
                    data["stock_status"],
                    data["description"],
                    new_image,
                    data["is_active"],
                    now,
                    product_id,
                ),
            )
            g.db.commit()

            if old_image and old_image != new_image:
                remove_image_if_unused(g.db, old_image, app.config["UPLOAD_DIR"], use_db_storage=use_pg)

            flash(f"Product '{data['name']}' updated successfully.", "success")
            return redirect(url_for("admin_dashboard"))

        return render_tpl(
            "admin/product_form.html",
            mode="edit",
            product=product,
            categories=categories,
        )

    @app.route("/admin/products/<int:product_id>/delete", methods=["POST"])
    @admin_required
    def admin_product_delete(product_id):
        validate_csrf()
        product = g.db.execute(
            "SELECT * FROM products WHERE id = ?", (product_id,)
        ).fetchone()
        if not product:
            abort(404)

        image_filename = product["image_filename"]
        g.db.execute("DELETE FROM products WHERE id = ?", (product_id,))
        g.db.commit()
        remove_image_if_unused(g.db, image_filename, app.config["UPLOAD_DIR"], use_db_storage=use_pg)

        flash(f"Product '{product['name']}' deleted.", "info")
        return redirect(url_for("admin_dashboard"))

    @app.route("/admin/products/<int:product_id>/toggle", methods=["POST"])
    @admin_required
    def admin_product_toggle(product_id):
        validate_csrf()
        product = g.db.execute(
            "SELECT id, is_active, name FROM products WHERE id = ?", (product_id,)
        ).fetchone()
        if not product:
            abort(404)

        new_state = 0 if product["is_active"] else 1
        g.db.execute(
            "UPDATE products SET is_active = ?, updated_at = ? WHERE id = ?",
            (new_state, datetime.utcnow().isoformat(), product_id),
        )
        g.db.commit()
        status_label = "visible on catalog" if new_state else "hidden from catalog"
        flash(f"'{product['name']}' is now {status_label}.", "info")
        return redirect(url_for("admin_dashboard"))

    # -------------------- ADMIN SETTINGS & PASSWORD --------------------

    @app.route("/admin/settings", methods=["GET", "POST"])
    @admin_required
    def admin_settings():
        if request.method == "POST":
            validate_csrf()
            action = request.form.get("action") or "store_settings"

            if action == "change_password":
                current_pw = request.form.get("current_password") or ""
                new_pw = request.form.get("new_password") or ""
                confirm_pw = request.form.get("confirm_password") or ""
                new_username = (request.form.get("new_username") or "").strip()

                admin = g.db.execute(
                    "SELECT * FROM admins WHERE id = ?", (session["admin_id"],)
                ).fetchone()
                if not admin or not check_password_hash(admin["password_hash"], current_pw):
                    flash("Current password is incorrect.", "danger")
                    return redirect(url_for("admin_settings"))
                if len(new_pw) < 6:
                    flash("New password must be at least 6 characters long.", "danger")
                    return redirect(url_for("admin_settings"))
                if new_pw != confirm_pw:
                    flash("New password and confirmation do not match.", "danger")
                    return redirect(url_for("admin_settings"))

                target_username = new_username or admin["username"]
                g.db.execute(
                    "UPDATE admins SET username = ?, password_hash = ? WHERE id = ?",
                    (target_username, generate_password_hash(new_pw), admin["id"]),
                )
                g.db.commit()
                session["admin_username"] = target_username
                flash("Admin credentials updated successfully.", "success")
                return redirect(url_for("admin_settings"))

            # Store & WhatsApp settings
            company_name = (request.form.get("company_name") or "").strip() or "BALAJI TRADING COMPANY"
            tagline = (request.form.get("tagline") or "").strip()
            raw_wa = (request.form.get("whatsapp_number") or "").strip()
            wa_digits = sanitize_whatsapp_number(raw_wa)
            display_phone = (request.form.get("display_phone") or "").strip() or raw_wa
            email = (request.form.get("email") or "").strip()
            address = (request.form.get("address") or "").strip()
            business_hours = (request.form.get("business_hours") or "").strip()
            site_url = (request.form.get("site_url") or "").strip().rstrip("/")
            show_prices_public = 1 if request.form.get("show_prices_public") == "on" else 0

            if len(wa_digits) < 8:
                flash("Please enter a valid WhatsApp number including country code (e.g. 919876543210).", "danger")
                return redirect(url_for("admin_settings"))

            g.db.execute(
                """
                UPDATE settings
                SET company_name = ?, tagline = ?, whatsapp_number = ?, display_phone = ?,
                    email = ?, address = ?, business_hours = ?, show_prices_public = ?, site_url = ?, updated_at = ?
                WHERE id = 1
                """,
                (
                    company_name,
                    tagline,
                    wa_digits,
                    display_phone,
                    email,
                    address,
                    business_hours,
                    show_prices_public,
                    site_url,
                    datetime.utcnow().isoformat(),
                ),
            )
            g.db.commit()
            flash("Website & WhatsApp settings saved.", "success")
            return redirect(url_for("admin_settings"))

        return render_tpl("admin/settings.html")

    return app


app = create_app()

if __name__ == "__main__":
    app.run(host=os.environ.get("HOST", "0.0.0.0"), port=int(os.environ.get("PORT", 5000)), debug=True)
