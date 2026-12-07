import math
import os
import secrets
import sqlite3
from datetime import datetime, timedelta, timezone
from functools import wraps
from pathlib import Path
from urllib.parse import urlencode

from flask import Flask, jsonify, redirect, render_template, request, session
from PIL import Image
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.utils import secure_filename

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
UPLOADS = ROOT / "uploads"
DATA.mkdir(exist_ok=True)
UPLOADS.mkdir(exist_ok=True)
DB = DATA / "waste.db"
ALLOWED = {"jpg", "jpeg", "png", "webp"}

app = Flask(__name__)
app.secret_key = os.environ.get(
    "SESSION_SECRET",
    "local-dev-" + secrets.token_hex(24),
)
app.config["MAX_CONTENT_LENGTH"] = 8 * 1024 * 1024
waste_classifier = None


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def db():
    connection = sqlite3.connect(DB)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys=ON")
    return connection


def init_db():
    with db() as connection:
        connection.executescript("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            email TEXT UNIQUE NOT NULL,
            password_hash TEXT NOT NULL,
            role TEXT NOT NULL CHECK(
                role IN ('citizen', 'worker', 'municipality', 'sensor')
            ),
            latitude REAL,
            longitude REAL,
            available INTEGER NOT NULL DEFAULT 1
        );

        CREATE TABLE IF NOT EXISTS reports (
            id INTEGER PRIMARY KEY,
            citizen_id INTEGER NOT NULL REFERENCES users(id),
            description TEXT,
            location TEXT,
            latitude REAL NOT NULL,
            longitude REAL NOT NULL,
            photo TEXT NOT NULL DEFAULT '',
            ai_label TEXT,
            ai_confidence REAL,
            status TEXT NOT NULL DEFAULT 'pending_review',
            priority INTEGER NOT NULL DEFAULT 2,
            due_at TEXT,
            possible_duplicate_of INTEGER,
            source_type TEXT NOT NULL DEFAULT 'citizen',
            bin_id TEXT,
            worker_id INTEGER REFERENCES users(id),
            proof_photo TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS status_history (
            id INTEGER PRIMARY KEY,
            report_id INTEGER REFERENCES reports(id),
            actor_id INTEGER REFERENCES users(id),
            status TEXT NOT NULL,
            note TEXT,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS bins (
            id TEXT PRIMARY KEY,
            latitude REAL NOT NULL,
            longitude REAL NOT NULL,
            fill_level REAL NOT NULL,
            last_seen TEXT NOT NULL
        );
        """)

        columns = {
            row["name"]
            for row in connection.execute(
                "PRAGMA table_info(reports)"
            ).fetchall()
        }

        if "priority" not in columns:
            connection.execute(
                "ALTER TABLE reports ADD COLUMN priority INTEGER NOT NULL DEFAULT 2"
            )

        if "due_at" not in columns:
            connection.execute("ALTER TABLE reports ADD COLUMN due_at TEXT")

        if "possible_duplicate_of" not in columns:
            connection.execute(
                "ALTER TABLE reports ADD COLUMN possible_duplicate_of INTEGER"
            )

        if "source_type" not in columns:
            connection.execute(
                "ALTER TABLE reports "
                "ADD COLUMN source_type TEXT NOT NULL DEFAULT 'citizen'"
            )

        if "bin_id" not in columns:
            connection.execute("ALTER TABLE reports ADD COLUMN bin_id TEXT")


def current_user():
    user_id = session.get("uid")
    if not user_id:
        return None

    with db() as connection:
        return connection.execute(
            "SELECT * FROM users WHERE id = ?",
            (user_id,),
        ).fetchone()


def require(*roles):
    def decorator(function):
        @wraps(function)
        def wrapped(*args, **kwargs):
            user = current_user()

            if not user:
                return jsonify(error="Sign in required"), 401

            if roles and user["role"] not in roles:
                return jsonify(error="Not allowed for this role"), 403

            return function(*args, **kwargs)

        return wrapped

    return decorator


def save_image(upload, prefix):
    if not upload or not upload.filename:
        raise ValueError("An image is required.")

    extension = (
        upload.filename.rsplit(".", 1)[-1].lower()
        if "." in upload.filename
        else ""
    )

    if extension not in ALLOWED:
        raise ValueError("Use JPG, PNG, or WEBP images.")

    filename = prefix + "_" + secrets.token_hex(8) + "." + extension
    upload.save(UPLOADS / secure_filename(filename))
    return "/uploads/" + filename


def load_waste_classifier():
    global waste_classifier

    configured_model = os.environ.get("YOLO_MODEL", str(ROOT / "best.pt"))
    model_path = Path(configured_model)
    if not model_path.is_absolute():
        model_path = ROOT / model_path

    if not model_path.exists():
        return None

    if waste_classifier is None:
        from ultralytics import YOLO
        waste_classifier = YOLO(str(model_path))

    return waste_classifier


def predict_waste(image):
    try:
        model = load_waste_classifier()
        if model is None:
            return "model_missing", None

        result = model.predict(
            source=image,
            imgsz=224,
            device="cpu",
            verbose=False,
        )[0]
        if result.probs is None:
            return "classification_model_required", None

        class_index = int(result.probs.top1)
        confidence = float(result.probs.top1conf)
        label = str(result.names[class_index]).lower().replace("_", " ")

        if confidence < 0.60:
            label = "mixed / unclear"
        elif label == "wet":
            label = "wet waste"
        elif label == "dry":
            label = "dry waste"
        elif label == "mixed":
            label = "mixed / unclear"

        return label, round(confidence, 4)
    except Exception as error:
        app.logger.warning("Waste detection unavailable: %s", error)
        return "detection_unavailable", None


def classify(image_url):
    image_path = ROOT / image_url.lstrip("/")
    try:
        with Image.open(image_path) as image:
            return predict_waste(image.convert("RGB"))
    except Exception as error:
        app.logger.warning("Could not read report image: %s", error)
        return "detection_unavailable", None


def distance_km(lat1, lon1, lat2, lon2):
    radians = math.pi / 180
    lat_delta = (lat2 - lat1) * radians
    lon_delta = (lon2 - lon1) * radians

    value = (
        math.sin(lat_delta / 2) ** 2
        + math.cos(lat1 * radians)
        * math.cos(lat2 * radians)
        * math.sin(lon_delta / 2) ** 2
    )

    return 6371 * 2 * math.asin(math.sqrt(value))


@app.get("/")
def home():
    return render_template("index.html")


@app.get("/login")
def login_page():
    if current_user():
        return redirect("/")
    return render_template("login.html")


@app.get("/uploads/<path:name>")
def uploaded_file(name):
    from flask import send_from_directory

    return send_from_directory(UPLOADS, name)


@app.post("/api/live-detect")
@require("citizen")
def live_detect():
    frame = request.files.get("frame")
    if not frame:
        return jsonify(error="No camera frame received."), 400

    try:
        with Image.open(frame.stream) as image:
            label, confidence = predict_waste(image.convert("RGB"))
    except Exception:
        return jsonify(error="Could not read the camera frame."), 400

    if label in (
        "model_missing",
        "classification_model_required",
        "detection_unavailable",
    ):
        return jsonify(error=label), 503

    return jsonify(label=label, confidence=confidence)


@app.post("/api/login")
def login():
    data = request.get_json(silent=True) or {}
    email = data.get("email", "").lower().strip()

    with db() as connection:
        user = connection.execute(
            "SELECT * FROM users WHERE email = ?",
            (email,),
        ).fetchone()

    if not user or not check_password_hash(
        user["password_hash"],
        data.get("password", ""),
    ):
        return jsonify(error="Invalid email or password."), 401

    
    requested_role = data.get("role")
    if requested_role and requested_role != user["role"]:
        return jsonify(error="That account does not belong to the selected role."), 403

    session.clear()
    session["uid"] = user["id"]

    return jsonify(
        id=user["id"],
        name=user["name"],
        role=user["role"],
    )


@app.post("/api/logout")
def logout():
    session.clear()
    return jsonify(ok=True)


@app.get("/api/me")
@require()
def me():
    user = current_user()

    return jsonify(
        id=user["id"],
        name=user["name"],
        role=user["role"],
    )


@app.post("/api/reports")
@require("citizen")
def create_report():
    try:
        latitude = float(request.form["latitude"])
        longitude = float(request.form["longitude"])
        priority = int(request.form.get("priority", "2"))

        if not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
            raise ValueError("GPS coordinates are out of range.")

        if priority not in (1, 2, 3):
            raise ValueError("Priority must be low, medium, or high.")

        photo_url = save_image(request.files.get("photo"), "report")

    except (ValueError, KeyError) as error:
        return jsonify(error=str(error)), 400

    user = current_user()
    ai_label, ai_confidence = classify(photo_url)
    timestamp = now()

    deadline_hours = {1: 48, 2: 24, 3: 4}[priority]
    due_at = (
        datetime.now(timezone.utc) + timedelta(hours=deadline_hours)
    ).isoformat(timespec="seconds")

    cutoff = (
        datetime.now(timezone.utc) - timedelta(hours=24)
    ).isoformat(timespec="seconds")

    duplicate_id = None

    with db() as connection:
        recent_reports = connection.execute(
            """
            SELECT id, latitude, longitude
            FROM reports
            WHERE status != 'completed' AND created_at >= ?
            """,
            (cutoff,),
        ).fetchall()

        for old_report in recent_reports:
            if distance_km(
                latitude,
                longitude,
                old_report["latitude"],
                old_report["longitude"],
            ) <= 0.2:
                duplicate_id = old_report["id"]
                break

        result = connection.execute(
            """
            INSERT INTO reports (
                citizen_id, description, location, latitude, longitude,
                photo, ai_label, ai_confidence, status, priority, due_at,
                possible_duplicate_of, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                user["id"],
                request.form.get("description", ""),
                request.form.get("location", ""),
                latitude,
                longitude,
                photo_url,
                ai_label,
                ai_confidence,
                "pending_review",
                priority,
                due_at,
                duplicate_id,
                timestamp,
                timestamp,
            ),
        )

        report_id = result.lastrowid
        note = (
            "Possible duplicate of report #" + str(duplicate_id)
            if duplicate_id
            else "Citizen submitted report"
        )

        connection.execute(
            """
            INSERT INTO status_history (
                report_id, actor_id, status, note, created_at
            )
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                report_id,
                user["id"],
                "pending_review",
                note,
                timestamp,
            ),
        )

    return jsonify(
        id=report_id,
        status="pending_review",
        ai_label=ai_label,
        ai_confidence=ai_confidence,
        possible_duplicate_of=duplicate_id,
        due_at=due_at,
    ), 201


@app.get("/api/workers")
@require("municipality")
def list_workers():
    with db() as connection:
        rows = connection.execute(
            """
            SELECT id, name, latitude, longitude
            FROM users
            WHERE role = 'worker' AND available = 1
            ORDER BY name
            """
        ).fetchall()

    workers = [
        {
            "id": worker["id"],
            "name": worker["name"],
            "latitude": worker["latitude"],
            "longitude": worker["longitude"],
        }
        for worker in rows
    ]

    return jsonify(workers=workers)


@app.post("/api/workers/location")
@require("worker")
def update_worker_location():
    data = request.get_json() or {}

    try:
        latitude = float(data.get("latitude"))
        longitude = float(data.get("longitude"))
    except (TypeError, ValueError):
        return jsonify(error="Valid coordinates are required."), 400

    if not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
        return jsonify(error="Invalid coordinates."), 400

    user = current_user()

    with db() as connection:
        connection.execute(
            "UPDATE users SET latitude = ?, longitude = ? WHERE id = ?",
            (latitude, longitude, user["id"]),
        )

    return jsonify(ok=True)


@app.get("/api/workers/route")
@require("worker")
def worker_route():
    user = current_user()

    if user["latitude"] is None or user["longitude"] is None:
        return jsonify(error="Share your location before planning a route."), 400

    with db() as connection:
        rows = connection.execute(
            """
            SELECT id, description, location, latitude, longitude, source_type, bin_id
            FROM reports
            WHERE worker_id = ? AND status IN ('assigned', 'in_progress')
            """,
            (user["id"],),
        ).fetchall()

    remaining = [dict(row) for row in rows]
    ordered = []
    latitude = user["latitude"]
    longitude = user["longitude"]

    while remaining:
        next_stop = min(
            remaining,
            key=lambda item: distance_km(
                latitude,
                longitude,
                item["latitude"],
                item["longitude"],
            ),
        )
        remaining.remove(next_stop)

        next_stop["distance_from_previous_km"] = round(
            distance_km(
                latitude,
                longitude,
                next_stop["latitude"],
                next_stop["longitude"],
            ),
            2,
        )

        ordered.append(next_stop)
        latitude = next_stop["latitude"]
        longitude = next_stop["longitude"]

    if ordered:
        params = {
            "api": "1",
            "origin": f"{user['latitude']},{user['longitude']}",
            "destination": (
                f"{ordered[-1]['latitude']},{ordered[-1]['longitude']}"
            ),
            "travelmode": "driving",
        }

        if len(ordered) > 1:
            params["waypoints"] = "|".join(
                f"{stop['latitude']},{stop['longitude']}"
                for stop in ordered[:-1]
            )

        maps_url = "https://www.google.com/maps/dir/?" + urlencode(params)
    else:
        maps_url = None

    return jsonify(
        stops=ordered,
        maps_url=maps_url,
        method="nearest-neighbor straight-line estimate",
    )


@app.post("/api/reports/<int:report_id>/assign")
@require("municipality")
def assign_report(report_id):
    data = request.get_json(silent=True) or {}
    chosen_worker_id = data.get("worker_id")

    with db() as connection:
        report = connection.execute(
            "SELECT * FROM reports WHERE id = ?",
            (report_id,),
        ).fetchone()

        if not report:
            return jsonify(error="Report not found."), 404

        if chosen_worker_id:
            worker = connection.execute(
                """
                SELECT * FROM users
                WHERE id = ? AND role = 'worker' AND available = 1
                """,
                (chosen_worker_id,),
            ).fetchone()
        else:
            available_workers = connection.execute(
                """
                SELECT * FROM users
                WHERE role = 'worker' AND available = 1
                AND latitude IS NOT NULL AND longitude IS NOT NULL
                """
            ).fetchall()

            worker = min(
                available_workers,
                key=lambda item: distance_km(
                    report["latitude"],
                    report["longitude"],
                    item["latitude"],
                    item["longitude"],
                ),
            ) if available_workers else None

        if not worker:
            return jsonify(
                error="No available worker with a location. Ask a worker to update GPS."
            ), 400

        timestamp = now()

        connection.execute(
            """
            UPDATE reports
            SET worker_id = ?, status = 'assigned', updated_at = ?
            WHERE id = ?
            """,
            (worker["id"], timestamp, report_id),
        )

        connection.execute(
            """
            INSERT INTO status_history (
                report_id, actor_id, status, note, created_at
            )
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                report_id,
                current_user()["id"],
                "assigned",
                "Assigned to " + worker["name"],
                timestamp,
            ),
        )

    return jsonify(ok=True, worker=worker["name"])


@app.post("/api/reports/<int:report_id>/status")
@require("worker")
def update_report_status(report_id):
    data = request.get_json(silent=True) or {}
    user = current_user()

    if data.get("status") != "in_progress":
        return jsonify(error="Unsupported status."), 400

    with db() as connection:
        report = connection.execute(
            "SELECT * FROM reports WHERE id = ? AND worker_id = ?",
            (report_id, user["id"]),
        ).fetchone()

        if not report:
            return jsonify(error="This job is not assigned to you."), 403

        if report["status"] != "assigned":
            return jsonify(error="Job must be assigned first."), 409

        timestamp = now()

        connection.execute(
            "UPDATE reports SET status = ?, updated_at = ? WHERE id = ?",
            ("in_progress", timestamp, report_id),
        )

        connection.execute(
            """
            INSERT INTO status_history (
                report_id, actor_id, status, note, created_at
            )
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                report_id,
                user["id"],
                "in_progress",
                "Worker started collection",
                timestamp,
            ),
        )

    return jsonify(ok=True)


@app.post("/api/reports/<int:report_id>/complete")
@require("worker")
def complete_report(report_id):
    user = current_user()

    try:
        proof_url = save_image(request.files.get("photo"), "proof")
    except ValueError as error:
        return jsonify(error=str(error)), 400

    with db() as connection:
        report = connection.execute(
            "SELECT * FROM reports WHERE id = ? AND worker_id = ?",
            (report_id, user["id"]),
        ).fetchone()

        if not report:
            return jsonify(error="This job is not assigned to you."), 403

        if report["status"] != "in_progress":
            return jsonify(error="Start the job before completing it."), 409

        timestamp = now()

        connection.execute(
            """
            UPDATE reports
            SET status = 'completed', proof_photo = ?, updated_at = ?
            WHERE id = ?
            """,
            (proof_url, timestamp, report_id),
        )

        connection.execute(
            """
            INSERT INTO status_history (
                report_id, actor_id, status, note, created_at
            )
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                report_id,
                user["id"],
                "completed",
                "Worker uploaded completion proof",
                timestamp,
            ),
        )

    return jsonify(ok=True)


@app.get("/api/reports")
@require()
def list_reports():
    user = current_user()

    query = """
        SELECT reports.*, workers.name AS worker_name
        FROM reports
        LEFT JOIN users AS workers ON workers.id = reports.worker_id
    """
    parameters = ()

    if user["role"] == "citizen":
        query += " WHERE reports.citizen_id = ?"
        parameters = (user["id"],)
    elif user["role"] == "worker":
        query += " WHERE reports.worker_id = ?"
        parameters = (user["id"],)

    query += " ORDER BY reports.created_at DESC"

    with db() as connection:
        rows = connection.execute(query, parameters).fetchall()

    reports = [dict(row) for row in rows]

    for report in reports:
        report["priority_label"] = {
            1: "low",
            2: "medium",
            3: "high",
        }.get(report.get("priority"), "medium")

    return jsonify(reports=reports)


@app.get("/api/analytics")
@require("municipality")
def analytics():
    timestamp = now()

    with db() as connection:
        row = connection.execute(
            """
            SELECT
                COUNT(*) AS total,
                SUM(CASE WHEN status != 'completed' THEN 1 ELSE 0 END) AS open_count,
                SUM(
                    CASE
                        WHEN status != 'completed'
                        AND due_at IS NOT NULL
                        AND due_at < ?
                        THEN 1 ELSE 0
                    END
                ) AS overdue,
                SUM(
                    CASE WHEN possible_duplicate_of IS NOT NULL
                    THEN 1 ELSE 0 END
                ) AS duplicates,
                AVG(
                    CASE WHEN status = 'completed'
                    THEN (julianday(updated_at) - julianday(created_at)) * 24
                    END
                ) AS average_hours
            FROM reports
            """,
            (timestamp,),
        ).fetchone()

    average = row["average_hours"]

    return jsonify(
        total=row["total"] or 0,
        open=row["open_count"] or 0,
        overdue=row["overdue"] or 0,
        duplicates=row["duplicates"] or 0,
        average_completion_hours=round(average, 1) if average is not None else None,
    )


@app.post("/api/sensors/<bin_id>/reading")
def sensor_reading(bin_id):
    sensor_key = os.environ.get("SENSOR_API_KEY")

    if (
        not sensor_key
        or request.headers.get("X-Sensor-Key") != sensor_key
    ):
        return jsonify(error="Invalid sensor key."), 401

    data = request.get_json(silent=True) or {}

    try:
        latitude = float(data["latitude"])
        longitude = float(data["longitude"])
        fill_level = float(data["fill_level"])
    except (KeyError, ValueError, TypeError):
        return jsonify(
            error="latitude, longitude and fill_level are required."
        ), 400

    if not (
        -90 <= latitude <= 90
        and -180 <= longitude <= 180
        and 0 <= fill_level <= 100
    ):
        return jsonify(error="Coordinates or fill level are out of range."), 400

    timestamp = now()
    task_created = False

    with db() as connection:
        connection.execute(
            """
            INSERT INTO bins (id, latitude, longitude, fill_level, last_seen)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                latitude = excluded.latitude,
                longitude = excluded.longitude,
                fill_level = excluded.fill_level,
                last_seen = excluded.last_seen
            """,
            (bin_id, latitude, longitude, fill_level, timestamp),
        )

        if fill_level >= 80:
            existing_task = connection.execute(
                """
                SELECT id FROM reports
                WHERE source_type = 'sensor'
                AND bin_id = ?
                AND status != 'completed'
                """,
                (bin_id,),
            ).fetchone()

            municipality = connection.execute(
                """
                SELECT id FROM users
                WHERE role = 'municipality'
                ORDER BY id
                LIMIT 1
                """
            ).fetchone()

            if not existing_task and municipality:
                priority = 3 if fill_level >= 90 else 2
                deadline_hours = 4 if priority == 3 else 24
                due_at = (
                    datetime.now(timezone.utc)
                    + timedelta(hours=deadline_hours)
                ).isoformat(timespec="seconds")

                result = connection.execute(
                    """
                    INSERT INTO reports (
                        citizen_id, description, location, latitude, longitude,
                        photo, ai_label, status, priority, due_at,
                        source_type, bin_id, created_at, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        municipality["id"],
                        f"Smart bin {bin_id} is {fill_level:.0f}% full",
                        f"Smart bin {bin_id}",
                        latitude,
                        longitude,
                        "",
                        "sensor reading",
                        "pending_review",
                        priority,
                        due_at,
                        "sensor",
                        bin_id,
                        timestamp,
                        timestamp,
                    ),
                )

                connection.execute(
                    """
                    INSERT INTO status_history (
                        report_id, actor_id, status, note, created_at
                    )
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        result.lastrowid,
                        municipality["id"],
                        "pending_review",
                        f"Automatically created from {fill_level:.0f}% sensor reading",
                        timestamp,
                    ),
                )

                task_created = True

    return jsonify(
        ok=True,
        collection_task_created=task_created,
        threshold_percent=80,
    )


def seed_demo():
    init_db()

    demo_users = [
        ("Demo Citizen", "citizen@example.com", "citizen"),
        ("Demo Worker", "worker@example.com", "worker"),
        ("Demo Municipality", "municipality@example.com", "municipality"),
    ]

    with db() as connection:
        for name, email, role in demo_users:
            connection.execute(
                """
                INSERT OR IGNORE INTO users (
                    name, email, password_hash, role
                )
                VALUES (?, ?, ?, ?)
                """,
                (
                    name,
                    email,
                    generate_password_hash("demo1234"),
                    role,
                ),
            )

    print("Demo accounts ready; password for all is demo1234:")
    for _, email, role in demo_users:
        print(f"  {role}: {email}")


# Initialize the database when running locally or under Gunicorn.
init_db()

if os.environ.get("SEED_DEMO") == "1":
    seed_demo()


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000, debug=False)


