import os
from contextlib import contextmanager
from datetime import datetime
from uuid import uuid4

import mysql.connector
from flask import Flask, jsonify, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash

app = Flask(__name__)
app.secret_key = os.environ.get("FLASK_SECRET_KEY", "scwe-maintenance-demo-key")
app.config["MAX_CONTENT_LENGTH"] = 7 * 1024 * 1024

VALID_STATUSES = {"Menunggu", "Diproses", "Selesai", "Ditolak"}
VALID_BUILDINGS = {"Gedung 1", "Gedung 2"}
VALID_FLOORS = {f"Lantai {number}" for number in range(1, 11)}


@contextmanager
def database_connection():
    connection = mysql.connector.connect(
        host=os.environ.get("MYSQL_HOST", "127.0.0.1"),
        port=int(os.environ.get("MYSQL_PORT", "3306")),
        user=os.environ.get("MYSQL_USER", "root"),
        password=os.environ.get("MYSQL_PASSWORD", ""),
        database=os.environ.get("MYSQL_DATABASE", "scwe_maintenance"),
        charset="utf8mb4",
        collation="utf8mb4_unicode_ci",
    )
    try:
        yield connection
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def current_role():
    return session.get("role")


def api_error(message, status=400):
    return jsonify({"error": message}), status


def format_datetime(value):
    return value.strftime("%d %b %Y") if value else ""


def fetch_report(cursor, ticket_code):
    cursor.execute(
        """
        SELECT r.ticket_code AS id, c.name AS category, d.name AS damage,
               r.building, r.floor, r.room, r.reporter,
               r.reported_at AS created_at, r.status,
               r.rejection_reason AS reason, r.image
        FROM reports AS r
        JOIN categories AS c ON c.id = r.category_id
        JOIN damage_types AS d ON d.id = r.damage_type_id
        WHERE r.ticket_code = %s
        """,
        (ticket_code,),
    )
    report = cursor.fetchone()
    if not report:
        return None

    created_at = report.pop("created_at")
    report["date"] = format_datetime(created_at)
    report["sort_date"] = created_at.isoformat(sep=" ") if created_at else ""
    cursor.execute(
        """
        SELECT title, note, created_at
        FROM report_updates
        WHERE report_id = (SELECT id FROM reports WHERE ticket_code = %s)
        ORDER BY created_at, id
        """,
        (ticket_code,),
    )
    report["updates"] = [
        {
            "title": update["title"],
            "note": update["note"],
            "date": update["created_at"].strftime("%d %b %Y · %H:%M"),
        }
        for update in cursor.fetchall()
    ]
    return report


def fetch_reports(cursor, reporter_id=None):
    query = """
        SELECT r.ticket_code AS id, c.name AS category, d.name AS damage,
               r.building, r.floor, r.room, r.reporter,
               r.reported_at AS created_at, r.status,
               r.rejection_reason AS reason, r.image
        FROM reports AS r
        JOIN categories AS c ON c.id = r.category_id
        JOIN damage_types AS d ON d.id = r.damage_type_id
    """
    parameters = ()
    if reporter_id is not None:
        query += " WHERE r.reporter_user_id = %s"
        parameters = (reporter_id,)
    query += " ORDER BY r.reported_at DESC, r.id DESC"
    cursor.execute(query, parameters)
    reports = cursor.fetchall()
    if not reports:
        return []

    report_ids = [report["id"] for report in reports]
    placeholders = ", ".join(["%s"] * len(report_ids))
    cursor.execute(
        f"""
        SELECT u.title, u.note, u.created_at, r.ticket_code
        FROM report_updates AS u
        JOIN reports AS r ON r.id = u.report_id
        WHERE r.ticket_code IN ({placeholders})
        ORDER BY u.created_at, u.id
        """,
        tuple(report_ids),
    )
    updates_by_report = {report_id: [] for report_id in report_ids}
    for update in cursor.fetchall():
        updates_by_report[update["ticket_code"]].append(
            {
                "title": update["title"],
                "note": update["note"],
                "date": update["created_at"].strftime("%d %b %Y · %H:%M"),
            }
        )

    for report in reports:
        created_at = report.pop("created_at")
        report["date"] = format_datetime(created_at)
        report["sort_date"] = created_at.isoformat(sep=" ") if created_at else ""
        report["updates"] = updates_by_report[report["id"]]
    return reports


def fetch_categories(cursor):
    cursor.execute("SELECT id, name, icon FROM categories ORDER BY name")
    categories = cursor.fetchall()
    if not categories:
        return []
    category_ids = [category["id"] for category in categories]
    placeholders = ", ".join(["%s"] * len(category_ids))
    cursor.execute(
        f"""
        SELECT id, category_id, name
        FROM damage_types
        WHERE category_id IN ({placeholders})
        ORDER BY name
        """,
        tuple(category_ids),
    )
    damages_by_category = {category_id: [] for category_id in category_ids}
    damage_records_by_category = {category_id: [] for category_id in category_ids}
    for damage in cursor.fetchall():
        damages_by_category[damage["category_id"]].append(damage["name"])
        damage_records_by_category[damage["category_id"]].append(
            {"id": damage["id"], "name": damage["name"]}
        )
    return [
        {
            "id": category["id"],
            "name": category["name"],
            "icon": category["icon"],
            "damages": damages_by_category[category["id"]],
            "damage_records": damage_records_by_category[category["id"]],
        }
        for category in categories
    ]


def add_report_update(cursor, ticket_code, title, note):
    cursor.execute(
        """
        INSERT INTO report_updates (report_id, title, note)
        SELECT id, %s, %s FROM reports WHERE ticket_code = %s
        """,
        (title, note, ticket_code),
    )


@app.errorhandler(mysql.connector.Error)
def handle_database_error(error):
    app.logger.exception("MySQL database operation failed: %s", error)
    if request.path.startswith("/api/"):
        return api_error("Database tidak dapat diakses. Periksa konfigurasi MySQL.", 503)
    return "Database tidak dapat diakses. Periksa konfigurasi MySQL.", 503


@app.get("/")
def home():
    if not current_role():
        return redirect(url_for("login"))
    return render_template("index.html", role=current_role(), name=session.get("name", ""))


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        selected_role = request.form.get("role")
        if not username or not password or selected_role not in ("user", "admin"):
            return render_template("login.html", error="Masukkan username, password, dan role yang valid.")
        with database_connection() as connection:
            cursor = connection.cursor(dictionary=True)
            try:
                cursor.execute(
                    """
                    SELECT id, username, display_name, password_hash, role
                    FROM users
                    WHERE username = %s AND is_active = TRUE
                    """,
                    (username,),
                )
                account = cursor.fetchone()
            finally:
                cursor.close()
        if (
            not account
            or account["role"] != selected_role
            or not check_password_hash(account["password_hash"], password)
        ):
            return render_template("login.html", error="Username, password, atau jenis akun tidak sesuai.")
        session.clear()
        session["user_id"] = account["id"]
        session["username"] = account["username"]
        session["role"] = account["role"]
        session["name"] = account["display_name"]
        return redirect(url_for("home"))
    return render_template("login.html")


@app.post("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))


@app.get("/api/reports")
def get_reports():
    if not current_role():
        return api_error("Silakan masuk terlebih dahulu.", 401)
    reporter_id = session["user_id"] if current_role() == "user" else None
    with database_connection() as connection:
        cursor = connection.cursor(dictionary=True)
        try:
            return jsonify(fetch_reports(cursor, reporter_id))
        finally:
            cursor.close()


@app.post("/api/reports")
def create_report():
    if not current_role():
        return api_error("Silakan masuk terlebih dahulu.", 401)
    payload = request.get_json(silent=True) or {}
    required = ("category", "damage", "building", "floor", "room")
    values = {field: str(payload.get(field, "")).strip() for field in required}
    if any(not value for value in values.values()):
        return api_error("Lengkapi kategori, jenis kerusakan, dan lokasi.")
    if values["building"] not in VALID_BUILDINGS or values["floor"] not in VALID_FLOORS:
        return api_error("Pilih gedung 1 atau 2 dan lantai 1 sampai 10.")

    with database_connection() as connection:
        cursor = connection.cursor(dictionary=True)
        try:
            cursor.execute(
                """
                SELECT c.id AS category_id, d.id AS damage_type_id
                FROM categories AS c
                JOIN damage_types AS d ON d.category_id = c.id
                WHERE c.name = %s AND d.name = %s
                """,
                (values["category"], values["damage"]),
            )
            selection = cursor.fetchone()
            if not selection:
                return api_error("Jenis kerusakan tidak sesuai dengan kategori.")

            ticket_code = f"MNT-{datetime.now():%Y}-{uuid4().hex[:6].upper()}"
            image = payload.get("image", "")
            if not isinstance(image, str) or len(image) > 6_000_000:
                return api_error("Ukuran foto melebihi batas yang diizinkan.")
            cursor.execute(
                """
                INSERT INTO reports
                    (ticket_code, category_id, damage_type_id, building, floor,
                     room, reporter_user_id, reporter, status, image)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'Menunggu', %s)
                """,
                (
                    ticket_code,
                    selection["category_id"],
                    selection["damage_type_id"],
                    values["building"],
                    values["floor"],
                    values["room"],
                    session["user_id"],
                    session["name"],
                    image,
                ),
            )
            add_report_update(
                cursor,
                ticket_code,
                "Laporan dikirim",
                "Laporan berhasil diterima sistem",
            )
            report = fetch_report(cursor, ticket_code)
            return jsonify(report), 201
        finally:
            cursor.close()


@app.patch("/api/reports/<report_id>")
def update_report(report_id):
    if current_role() != "admin":
        return api_error("Hanya admin yang dapat mengubah laporan.", 403)
    payload = request.get_json(silent=True) or {}
    with database_connection() as connection:
        cursor = connection.cursor(dictionary=True)
        try:
            report = fetch_report(cursor, report_id)
            if not report:
                return api_error("Laporan tidak ditemukan.", 404)

            values = {
                field: str(payload.get(field, report[field])).strip()
                for field in ("category", "damage", "building", "floor", "room")
            }
            if any(not values[field] for field in values):
                return api_error("Kategori, jenis kerusakan, dan lokasi wajib diisi.")
            if (
                "building" in payload and values["building"] not in VALID_BUILDINGS
            ) or ("floor" in payload and values["floor"] not in VALID_FLOORS):
                return api_error("Pilih gedung 1 atau 2 dan lantai 1 sampai 10.")

            cursor.execute(
                """
                SELECT c.id AS category_id, d.id AS damage_type_id
                FROM categories AS c
                JOIN damage_types AS d ON d.category_id = c.id
                WHERE c.name = %s AND d.name = %s
                """,
                (values["category"], values["damage"]),
            )
            selection = cursor.fetchone()
            if not selection:
                return api_error("Jenis kerusakan tidak sesuai dengan kategori.")

            status = payload.get("status", report["status"])
            reason = str(payload.get("reason", report.get("reason") or "")).strip()
            if not isinstance(status, str) or status not in VALID_STATUSES:
                return api_error("Status laporan tidak valid.")
            if status == "Ditolak" and not reason:
                return api_error("Alasan penolakan wajib diisi.")
            status_changed = status != report["status"] or (
                status == "Ditolak" and reason != (report.get("reason") or "")
            )
            cursor.execute(
                """
                UPDATE reports
                SET category_id = %s, damage_type_id = %s, building = %s,
                    floor = %s, room = %s, status = %s, rejection_reason = %s
                WHERE ticket_code = %s
                """,
                (
                    selection["category_id"],
                    selection["damage_type_id"],
                    values["building"],
                    values["floor"],
                    values["room"],
                    status,
                    reason if status == "Ditolak" else None,
                    report_id,
                ),
            )
            if status_changed:
                note = reason if status == "Ditolak" else {
                    "Menunggu": "Laporan menunggu pemeriksaan petugas",
                    "Diproses": "Petugas sedang memeriksa atau mengerjakan laporan",
                    "Selesai": "Perbaikan telah diselesaikan oleh tim maintenance",
                }[status]
                title = {
                    "Menunggu": "Status diperbarui",
                    "Diproses": "Sedang diproses",
                    "Selesai": "Selesai diperbaiki",
                    "Ditolak": "Laporan ditolak",
                }[status]
                add_report_update(cursor, report_id, title, note)
            return jsonify(fetch_report(cursor, report_id))
        finally:
            cursor.close()


@app.delete("/api/reports/<report_id>")
def delete_report(report_id):
    if current_role() != "admin":
        return api_error("Hanya admin yang dapat menghapus laporan.", 403)
    with database_connection() as connection:
        cursor = connection.cursor()
        try:
            cursor.execute("DELETE FROM reports WHERE ticket_code = %s", (report_id,))
            if cursor.rowcount == 0:
                return api_error("Laporan tidak ditemukan.", 404)
            return jsonify({"message": "Laporan berhasil dihapus."})
        finally:
            cursor.close()


@app.get("/api/categories")
def get_categories():
    if not current_role():
        return api_error("Silakan masuk terlebih dahulu.", 401)
    with database_connection() as connection:
        cursor = connection.cursor(dictionary=True)
        try:
            return jsonify(fetch_categories(cursor))
        finally:
            cursor.close()


@app.get("/api/users")
def get_users():
    if current_role() != "admin":
        return api_error("Hanya admin yang dapat melihat daftar pengguna.", 403)
    with database_connection() as connection:
        cursor = connection.cursor(dictionary=True)
        try:
            cursor.execute(
                """
                SELECT u.id, u.username, u.display_name, u.role, u.is_active,
                       COUNT(r.id) AS report_count
                FROM users AS u
                LEFT JOIN reports AS r ON r.reporter_user_id = u.id
                GROUP BY u.id, u.username, u.display_name, u.role, u.is_active
                ORDER BY u.role, u.username
                """
            )
            return jsonify(cursor.fetchall())
        finally:
            cursor.close()


@app.post("/api/categories")
def create_category():
    if current_role() != "admin":
        return api_error("Hanya admin yang dapat mengelola kategori.", 403)
    payload = request.get_json(silent=True) or {}
    name = str(payload.get("name", "")).strip()
    icon = str(payload.get("icon", "🔧")).strip() or "🔧"
    if not name:
        return api_error("Nama kategori wajib diisi.")
    with database_connection() as connection:
        cursor = connection.cursor()
        try:
            cursor.execute(
                "INSERT INTO categories (name, icon) VALUES (%s, %s)",
                (name, icon),
            )
            return jsonify({"id": cursor.lastrowid, "name": name, "icon": icon, "damages": []}), 201
        except mysql.connector.IntegrityError:
            return api_error("Kategori tersebut sudah tersedia.")
        finally:
            cursor.close()


@app.patch("/api/categories/<int:category_id>")
def update_category(category_id):
    if current_role() != "admin":
        return api_error("Hanya admin yang dapat mengelola kategori.", 403)
    payload = request.get_json(silent=True) or {}
    name = str(payload.get("name", "")).strip()
    icon = str(payload.get("icon", "🔧")).strip() or "🔧"
    if not name:
        return api_error("Nama kategori wajib diisi.")
    with database_connection() as connection:
        cursor = connection.cursor()
        try:
            cursor.execute(
                "UPDATE categories SET name = %s, icon = %s WHERE id = %s",
                (name, icon, category_id),
            )
            if cursor.rowcount == 0:
                cursor.execute("SELECT id FROM categories WHERE id = %s", (category_id,))
                if not cursor.fetchone():
                    return api_error("Kategori tidak ditemukan.", 404)
            return jsonify({"id": category_id, "name": name, "icon": icon})
        except mysql.connector.IntegrityError:
            return api_error("Kategori tersebut sudah tersedia.")
        finally:
            cursor.close()


@app.delete("/api/categories/<int:category_id>")
def delete_category(category_id):
    if current_role() != "admin":
        return api_error("Hanya admin yang dapat mengelola kategori.", 403)
    with database_connection() as connection:
        cursor = connection.cursor()
        try:
            cursor.execute("DELETE FROM categories WHERE id = %s", (category_id,))
            if cursor.rowcount == 0:
                return api_error("Kategori tidak ditemukan.", 404)
            return jsonify({"message": "Kategori berhasil dihapus."})
        except mysql.connector.IntegrityError:
            return api_error("Kategori yang sudah dipakai laporan tidak dapat dihapus.", 409)
        finally:
            cursor.close()


@app.post("/api/damages")
def create_damage():
    if current_role() != "admin":
        return api_error("Hanya admin yang dapat mengelola jenis kerusakan.", 403)
    payload = request.get_json(silent=True) or {}
    category_id = payload.get("category_id")
    name = str(payload.get("name", "")).strip()
    if not name:
        return api_error("Nama kerusakan wajib diisi.")
    with database_connection() as connection:
        cursor = connection.cursor(dictionary=True)
        try:
            cursor.execute("SELECT id, name FROM categories WHERE id = %s", (category_id,))
            category = cursor.fetchone()
            if not category:
                return api_error("Kategori tidak ditemukan.", 404)
            cursor.execute(
                "INSERT INTO damage_types (category_id, name) VALUES (%s, %s)",
                (category_id, name),
            )
            return jsonify(
                {"id": cursor.lastrowid, "category_id": category_id, "category": category["name"], "name": name}
            ), 201
        except mysql.connector.IntegrityError:
            return api_error("Jenis kerusakan tersebut sudah tersedia.")
        finally:
            cursor.close()


@app.patch("/api/damages/<int:damage_id>")
def update_damage(damage_id):
    if current_role() != "admin":
        return api_error("Hanya admin yang dapat mengelola jenis kerusakan.", 403)
    payload = request.get_json(silent=True) or {}
    category_id = payload.get("category_id")
    name = str(payload.get("name", "")).strip()
    if not name:
        return api_error("Nama kerusakan wajib diisi.")
    with database_connection() as connection:
        cursor = connection.cursor(dictionary=True)
        try:
            cursor.execute(
                """
                SELECT c.name AS category
                FROM categories AS c
                WHERE c.id = %s
                """,
                (category_id,),
            )
            category = cursor.fetchone()
            if not category:
                return api_error("Kategori tidak ditemukan.", 404)
            cursor.execute(
                """
                UPDATE damage_types
                SET category_id = %s, name = %s
                WHERE id = %s
                """,
                (category_id, name, damage_id),
            )
            if cursor.rowcount == 0:
                cursor.execute("SELECT id FROM damage_types WHERE id = %s", (damage_id,))
                if not cursor.fetchone():
                    return api_error("Jenis kerusakan tidak ditemukan.", 404)
            return jsonify({"id": damage_id, "category_id": category_id, "category": category["category"], "name": name})
        except mysql.connector.IntegrityError:
            return api_error("Jenis kerusakan tersebut sudah tersedia.")
        finally:
            cursor.close()


@app.delete("/api/damages/<int:damage_id>")
def delete_damage(damage_id):
    if current_role() != "admin":
        return api_error("Hanya admin yang dapat mengelola jenis kerusakan.", 403)
    with database_connection() as connection:
        cursor = connection.cursor()
        try:
            cursor.execute("DELETE FROM damage_types WHERE id = %s", (damage_id,))
            if cursor.rowcount == 0:
                return api_error("Jenis kerusakan tidak ditemukan.", 404)
            return jsonify({"message": "Jenis kerusakan berhasil dihapus."})
        except mysql.connector.IntegrityError:
            return api_error(
                "Jenis kerusakan yang sudah digunakan laporan tidak dapat dihapus.",
                409,
            )
        finally:
            cursor.close()


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=int(os.environ.get("FLASK_PORT", "5001")), debug=True)
