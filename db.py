import os
import shutil
import sqlite3
from datetime import datetime
from PIL import Image, ImageDraw, ImageFont
from werkzeug.security import generate_password_hash

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
IS_VERCEL = bool(os.environ.get("VERCEL") or os.environ.get("VERCEL_ENV"))
BUNDLED_DATA_DIR = os.path.join(BASE_DIR, "data")
BUNDLED_DB_PATH = os.path.join(BUNDLED_DATA_DIR, "balaji.db")
BUNDLED_UPLOAD_DIR = os.path.join(BASE_DIR, "static", "uploads")

if IS_VERCEL:
    DATA_DIR = os.environ.get("BALAJI_DATA_DIR", "/tmp/balaji_data")
    DB_PATH = os.path.join(DATA_DIR, "balaji.db")
    UPLOAD_DIR = os.environ.get("BALAJI_UPLOAD_DIR", "/tmp/balaji_uploads")
else:
    DATA_DIR = BUNDLED_DATA_DIR
    DB_PATH = BUNDLED_DB_PATH
    UPLOAD_DIR = BUNDLED_UPLOAD_DIR


def get_database_url():
    """Return configured Postgres URL if present (e.g. Vercel Postgres / Neon)."""
    url = (os.environ.get("POSTGRES_URL") or os.environ.get("DATABASE_URL") or "").strip()
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://"):]
    return url


def is_postgres_mode(db_path=None):
    """Use Postgres only when no explicit SQLite db_path is passed and a DB URL is configured."""
    if db_path and db_path != DB_PATH:
        return False
    return bool(get_database_url())


class _PgRow(dict):
    """Row supporting both column-name lookup (row['col']) and positional index (row[0])."""

    def __getitem__(self, key):
        if isinstance(key, int):
            return list(self.values())[key]
        return super().__getitem__(key)


class _PgCursorWrapper:
    def __init__(self, cursor):
        self._cursor = cursor

    def fetchone(self):
        row = self._cursor.fetchone()
        return _PgRow(row) if row is not None else None

    def fetchall(self):
        return [_PgRow(r) for r in self._cursor.fetchall()]


class _PgConnection:
    """Thin sqlite3-compatible wrapper around psycopg2."""

    def __init__(self, dsn):
        import psycopg2
        import psycopg2.extras

        self._conn = psycopg2.connect(dsn)
        self._cursor_factory = psycopg2.extras.RealDictCursor

    def execute(self, sql, params=()):
        pg_sql = sql.replace("?", "%s").replace(" LIKE ", " ILIKE ")
        cur = self._conn.cursor(cursor_factory=self._cursor_factory)
        cur.execute(pg_sql, tuple(params) if params else ())
        return _PgCursorWrapper(cur)

    def commit(self):
        self._conn.commit()

    def close(self):
        self._conn.close()


def _ensure_vercel_db(path):
    """On Vercel's read-only FS, copy the bundled SQLite DB into writable /tmp on cold start."""
    if IS_VERCEL and path == DB_PATH and not os.path.exists(path):
        source_db = BUNDLED_DB_PATH if os.path.isfile(BUNDLED_DB_PATH) else os.path.join(BASE_DIR, "balaji.db")
        if os.path.isfile(source_db):
            os.makedirs(os.path.dirname(path), exist_ok=True)
            shutil.copy2(source_db, path)


def get_db(db_path=None):
    """Open a Postgres (if configured) or SQLite connection with row access by column name."""
    if is_postgres_mode(db_path):
        return _PgConnection(get_database_url())

    path = db_path or DB_PATH
    os.makedirs(os.path.dirname(path), exist_ok=True)
    _ensure_vercel_db(path)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def _create_sample_image(filename, bg_color, accent_color, label):
    """Generate a clean placeholder product image when seeding initial data."""
    for existing_dir in (BUNDLED_UPLOAD_DIR, BASE_DIR, UPLOAD_DIR):
        if os.path.exists(os.path.join(existing_dir, filename)):
            return filename

    filepath = os.path.join(UPLOAD_DIR, filename)
    try:
        os.makedirs(UPLOAD_DIR, exist_ok=True)
        img = Image.new("RGB", (640, 480), bg_color)
        draw = ImageDraw.Draw(img)

        draw.rectangle([28, 28, 612, 452], outline=accent_color, width=4)
        draw.rounded_rectangle([180, 110, 460, 330], radius=24, fill=accent_color)
        draw.rounded_rectangle([205, 135, 435, 305], radius=16, fill=bg_color)

        font_title = ImageFont.load_default()
        draw.text((220, 210), label, fill=accent_color, font=font_title)
        draw.text((205, 370), "BALAJI TRADING COMPANY", fill=accent_color, font=font_title)
        img.save(filepath, format="PNG")
    except OSError:
        return ""
    return filename


def save_image_to_db(conn, filename, content_type, raw_bytes):
    """Persist an uploaded product image in Postgres so all serverless instances can serve it."""
    import psycopg2

    now = datetime.utcnow().isoformat()
    conn.execute(
        """
        INSERT INTO uploaded_images (filename, content_type, data, created_at)
        VALUES (?, ?, ?, ?)
        ON CONFLICT (filename) DO UPDATE
        SET content_type = EXCLUDED.content_type, data = EXCLUDED.data
        """,
        (filename, content_type, psycopg2.Binary(raw_bytes), now),
    )


def load_image_from_db(conn, filename):
    """Load (content_type, bytes) from Postgres uploaded_images table, or None."""
    row = conn.execute(
        "SELECT content_type, data FROM uploaded_images WHERE filename = ?",
        (filename,),
    ).fetchone()
    if not row:
        return None
    return row["content_type"], bytes(row["data"])


def delete_image_from_db(conn, filename):
    """Delete an unused uploaded image from Postgres."""
    conn.execute("DELETE FROM uploaded_images WHERE filename = ?", (filename,))


def init_db(db_path=None, seed_samples=True):
    """Create tables and ensure default admin, settings, and sample catalog exist."""
    pg_mode = is_postgres_mode(db_path)
    conn = get_db(db_path)
    try:
        if pg_mode:
            statements = [
                """
                CREATE TABLE IF NOT EXISTS admins (
                    id SERIAL PRIMARY KEY,
                    username TEXT NOT NULL UNIQUE,
                    password_hash TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
                """,
                """
                CREATE TABLE IF NOT EXISTS settings (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    company_name TEXT NOT NULL,
                    tagline TEXT NOT NULL,
                    whatsapp_number TEXT NOT NULL,
                    display_phone TEXT NOT NULL,
                    email TEXT NOT NULL,
                    address TEXT NOT NULL,
                    business_hours TEXT NOT NULL,
                    show_prices_public INTEGER NOT NULL DEFAULT 0,
                    site_url TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL
                )
                """,
                """
                CREATE TABLE IF NOT EXISTS products (
                    id SERIAL PRIMARY KEY,
                    name TEXT NOT NULL,
                    sku TEXT NOT NULL DEFAULT '',
                    category TEXT NOT NULL DEFAULT 'General',
                    unit TEXT NOT NULL DEFAULT 'Per Unit',
                    mrp_price DOUBLE PRECISION NOT NULL DEFAULT 0,
                    discount_price DOUBLE PRECISION NOT NULL DEFAULT 0,
                    stock_status TEXT NOT NULL DEFAULT 'In Stock',
                    description TEXT NOT NULL DEFAULT '',
                    image_filename TEXT NOT NULL DEFAULT '',
                    is_active INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """,
                """
                CREATE TABLE IF NOT EXISTS uploaded_images (
                    filename TEXT PRIMARY KEY,
                    content_type TEXT NOT NULL,
                    data BYTEA NOT NULL,
                    created_at TEXT NOT NULL
                )
                """,
            ]
            for stmt in statements:
                conn.execute(stmt)
        else:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS admins (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    username TEXT NOT NULL UNIQUE,
                    password_hash TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS settings (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    company_name TEXT NOT NULL,
                    tagline TEXT NOT NULL,
                    whatsapp_number TEXT NOT NULL,
                    display_phone TEXT NOT NULL,
                    email TEXT NOT NULL,
                    address TEXT NOT NULL,
                    business_hours TEXT NOT NULL,
                    show_prices_public INTEGER NOT NULL DEFAULT 0,
                    site_url TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS products (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    sku TEXT NOT NULL DEFAULT '',
                    category TEXT NOT NULL DEFAULT 'General',
                    unit TEXT NOT NULL DEFAULT 'Per Unit',
                    mrp_price REAL NOT NULL DEFAULT 0,
                    discount_price REAL NOT NULL DEFAULT 0,
                    stock_status TEXT NOT NULL DEFAULT 'In Stock',
                    description TEXT NOT NULL DEFAULT '',
                    image_filename TEXT NOT NULL DEFAULT '',
                    is_active INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                """
            )

            cols = {
                row["name"]
                for row in conn.execute("PRAGMA table_info(settings)").fetchall()
            }
            if "site_url" not in cols:
                conn.execute("ALTER TABLE settings ADD COLUMN site_url TEXT NOT NULL DEFAULT ''")

        now = datetime.utcnow().isoformat()

        admin_count = conn.execute("SELECT COUNT(*) FROM admins").fetchone()[0]
        if admin_count == 0:
            default_user = os.environ.get("ADMIN_USERNAME", "admin")
            default_pass = os.environ.get("ADMIN_PASSWORD", "admin123")
            conn.execute(
                "INSERT INTO admins (username, password_hash, created_at) VALUES (?, ?, ?)",
                (default_user, generate_password_hash(default_pass), now),
            )

        settings_row = conn.execute("SELECT id FROM settings WHERE id = 1").fetchone()
        if not settings_row:
            default_wa = os.environ.get("WHATSAPP_NUMBER", "919663890090")
            conn.execute(
                """
                INSERT INTO settings (
                    id, company_name, tagline, whatsapp_number, display_phone,
                    email, address, business_hours, show_prices_public, updated_at
                ) VALUES (1, ?, ?, ?, ?, ?, ?, ?, 0, ?)
                """,
                (
                    "BALAJI TRADING COMPANY",
                    "Quality Wholesale & Retail Supplies — Ask Best Price Directly on WhatsApp",
                    default_wa,
                    "+91 96638 90090",
                    "balajitradingcompany1402@gmail.com",
                    "Old MC Road, 3rd Cross, Shakarpura (Mata), Mandya - 571401",
                    "Mon - Sat: 9:00 AM to 6:00 PM (Sunday Holiday)",
                    now,
                ),
            )

        if seed_samples:
            product_count = conn.execute("SELECT COUNT(*) FROM products").fetchone()[0]
            if product_count == 0:
                samples = [
                    (
                        "Premium Packaging Tape Roll (48mm x 65m)",
                        "BTC-TAPE-48",
                        "Packaging Supplies",
                        "Box of 6 Rolls",
                        450.00,
                        360.00,
                        "In Stock",
                        "High-adhesion BOPP brown and transparent packaging tape suitable for heavy carton sealing.",
                        _create_sample_image("sample_tape.png", "#F4EFE6", "#1F3A5F", "PACKAGING TAPE"),
                    ),
                    (
                        "Heavy Duty Corrugated Shipping Boxes",
                        "BTC-BOX-12",
                        "Packaging Supplies",
                        "Bundle of 25",
                        1250.00,
                        990.00,
                        "In Stock",
                        "5-ply double-wall corrugated cartons designed for safe transit and warehouse storage.",
                        _create_sample_image("sample_box.png", "#EEF2F7", "#1F3A5F", "SHIPPING BOXES"),
                    ),
                    (
                        "Stainless Steel Utility Storage Container Set",
                        "BTC-STEEL-04",
                        "Home & Kitchen",
                        "Set of 4",
                        1800.00,
                        1399.00,
                        "In Stock",
                        "Food-grade rust-resistant stainless steel containers with airtight lids for bulk & retail.",
                        _create_sample_image("sample_steel.png", "#F3F4F6", "#0F766E", "STEEL CONTAINERS"),
                    ),
                    (
                        "Commercial Stretch Wrap Film Roll",
                        "BTC-WRAP-500",
                        "Industrial Goods",
                        "Per Roll (2.5 Kg)",
                        820.00,
                        675.00,
                        "Limited Stock",
                        "Clear stretch film for pallet wrapping, moisture protection, and secure bulk dispatch.",
                        _create_sample_image("sample_wrap.png", "#FFF7ED", "#B45309", "STRETCH FILM"),
                    ),
                ]
                for item in samples:
                    conn.execute(
                        """
                        INSERT INTO products (
                            name, sku, category, unit, mrp_price, discount_price,
                            stock_status, description, image_filename, is_active, created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
                        """,
                        (*item, now, now),
                    )

        conn.commit()
    finally:
        conn.close()
