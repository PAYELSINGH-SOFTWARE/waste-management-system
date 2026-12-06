import math
import os
import secrets
import sqlite3
from datetime import datetime, timedelta, timezone
from functools import wraps
from pathlib import Path

from flask import Flask, jsonify, request, session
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
app.secret_key = os.environ.get("SESSION_SECRET", "local-dev-" + secrets.token_hex(24))
app.config["MAX_CONTENT_LENGTH"] = 8 * 1024 * 1024

PAGE = r'''<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Clean City</title>
<style>
*{box-sizing:border-box}
body{margin:0;background:#f3f6f3;color:#17231b;font:16px system-ui,Arial}
header{background:#143d2a;color:white;padding:18px max(20px,calc((100% - 1050px)/2));display:flex;justify-content:space-between;align-items:center}
main{max-width:1050px;margin:26px auto;padding:0 18px}
.card{background:white;border:1px solid #dce5dd;border-radius:14px;padding:20px;margin:16px 0;box-shadow:0 3px 12px #163d2a0a}
h1{font-size:24px;margin:0}
h2{font-size:19px;margin:0 0 12px}
label{display:block;margin:10px 0 5px;font-weight:600}
input,textarea,select{font:inherit;width:100%;padding:10px;border:1px solid #b9c9bd;border-radius:8px}
textarea{min-height:70px}
button{background:#167344;color:white;border:0;border-radius:8px;padding:10px 15px;font:inherit;cursor:pointer;margin:8px 5px 0 0}
button.secondary{background:#e5eee8;color:#17432b}
.row{display:grid;grid-template-columns:repeat(auto-fit,minmax(210px,1fr));gap:12px}
.muted{color:#5a6d60}
.hidden{display:none}
.report{border-top:1px solid #e1e9e3;padding:14px 0}
.pill{display:inline-block;border-radius:20px;background:#e9f3ec;padding:4px 9px;font-size:13px}
.error{color:#a12626}
.success{color:#126038}
#who{font-size:14px}
small{color:#607064}
</style>
</head>
<body>
<header><h1>♻ Clean City</h1><div id="who"></div></header>
<main>
<section id="login" class="card">
  <h2>Sign in</h2>
  <p class="muted">Demo accounts: citizen@example.com, worker@example.com, municipality@example.com. Password: demo1234.</p>
  <div class="row">
    <div><label>Email</label><input id="email" type="email" value="citizen@example.com"></div>
    <div><label>Password</label><input id="password" type="password" value="demo1234"></div>
  </div>
  <button onclick="login()">Sign in</button><span id="loginMsg"></span>
</section>

<section id="app" class="hidden">
  <section id="citizen" class="card hidden">
    <h2>Report overflowing waste</h2>
    <label>Photo</label>
    <input id="photo" type="file" accept="image/*" capture="environment">
    <div class="row">
      <div>
        <label>Description</label>
        <textarea id="description" placeholder="What needs collection?"></textarea>
        <label>Urgency</label>
        <select id="priority">
          <option value="1">Low</option>
          <option value="2" selected>Medium</option>
          <option value="3">High / urgent</option>
        </select>
      </div>
      <div>
        <label>Location</label>
        <input id="location" placeholder="Street / landmark">
        <label>Latitude and longitude</label>
        <div class="row">
          <input id="lat" type="number" step="any" placeholder="Latitude">
          <input id="lon" type="number" step="any" placeholder="Longitude">
        </div>
        <button class="secondary" onclick="getLocation()">Use my GPS</button>
      </div>
    </div>
    <button onclick="submitReport()">Submit report</button><span id="reportMsg"></span>
  </section>

  <section id="municipality" class="card hidden">
    <h2>Municipality dashboard</h2>
    <p class="muted">Assign reports to nearby workers. Workers must share their location first.</p>
    <div id="metrics" class="row"></div>
  </section>

  <section id="worker" class="card hidden">
    <h2>Worker jobs</h2>
    <button class="secondary" onclick="shareWorkerLocation()">Update my location</button>
  </section>

  <section class="card">
    <h2>Reports</h2>
    <div id="reports">Loading…</div>
  </section>

  <button class="secondary" onclick="logout()">Sign out</button>
</section>
</main>

<script>
let me = null;
const $ = id => document.getElementById(id);

async function api(url, opts = {}) {
  const response = await fetch(url, {
    ...opts,
    headers: { ...(opts.headers || {}) }
  });
  const data = await response.json();
  if (!response.ok) throw Error(data.error || "Request failed");
  return data;
}

function msg(id, text, className = "") {
  $(id).textContent = text;
  $(id).className = className;
}

async function login() {
  try {
    me = await api("/api/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        email: $("email").value,
        password: $("password").value
      })
    });
    show();
    await load();
  } catch (error) {
    msg("loginMsg", error.message, "error");
  }
}

async function logout() {
  await fetch("/api/logout", { method: "POST" });
  location.reload();
}

function show() {
  $("login").classList.add("hidden");
  $("app").classList.remove("hidden");
  $("who").textContent = me.name + " · " + me.role;

  for (const role of ["citizen", "municipality", "worker"]) {
    $(role).classList.toggle("hidden", me.role !== role);
  }
}

async function boot() {
  try {
    me = await api("/api/me");
    show();
    await load();
  } catch {
    // Not signed in.
  }
}

function getLocation() {
  if (!navigator.geolocation) {
    alert("GPS is unavailable in this browser.");
    return;
  }

  navigator.geolocation.getCurrentPosition(
    position => {
      $("lat").value = position.coords.latitude;
      $("lon").value = position.coords.longitude;
    },
    error => alert(error.message),
    { enableHighAccuracy: true, timeout: 10000 }
  );
}

async function submitReport() {
  const photo = $("photo").files[0];

  if (!photo) {
    msg("reportMsg", "Choose a photo first.", "error");
    return;
  }

  const form = new FormData();
  form.append("photo", photo);
  form.append("description", $("description").value);
  form.append("location", $("location").value);
  form.append("latitude", $("lat").value);
  form.append("longitude", $("lon").value);
  form.append("priority", $("priority").value);

  try {
    const result = await api("/api/reports", {
      method: "POST",
      body: form
    });

    if (result.possible_duplicate_of) {
      msg(
        "reportMsg",
        "Report #" + result.id + " submitted. Similar open report: #" +
          result.possible_duplicate_of,
        "error"
      );
    } else {
      msg("reportMsg", "Report #" + result.id + " submitted.", "success");
    }

    $("description").value = "";
    $("photo").value = "";
    await load();
  } catch (error) {
    msg("reportMsg", error.message, "error");
  }
}

function shareWorkerLocation() {
  if (!navigator.geolocation) {
    alert("GPS is unavailable in this browser.");
    return;
  }

  navigator.geolocation.getCurrentPosition(async position => {
    try {
      await api("/api/workers/location", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          latitude: position.coords.latitude,
          longitude: position.coords.longitude
        })
      });
      alert("Worker location updated.");
      await load();
    } catch (error) {
      alert(error.message);
    }
  }, error => alert(error.message));
}

async function assign(reportId, workerId) {
  try {
    await api("/api/reports/" + reportId + "/assign", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ worker_id: Number(workerId) || null })
    });
    await load();
  } catch (error) {
    alert(error.message);
  }
}

async function updateStatus(reportId, status) {
  try {
    await api("/api/reports/" + reportId + "/status", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ status })
    });
    await load();
  } catch (error) {
    alert(error.message);
  }
}

async function uploadProof(reportId, input) {
  const photo = input.files[0];
  if (!photo) return;

  const form = new FormData();
  form.append("photo", photo);

  try {
    await api("/api/reports/" + reportId + "/complete", {
      method: "POST",
      body: form
    });
    await load();
  } catch (error) {
    alert(error.message);
  }
}

function escapeHtml(value) {
  return String(value ?? "").replace(/[&<>"']/g, char => ({
    "&": "&amp;",
    "<": "&lt;",
    ">": "&gt;",
    '"': "&quot;",
    "'": "&#39;"
  })[char]);
}

async function load() {
  try {
    const data = await api("/api/reports");
    const workers = me.role === "municipality"
      ? await api("/api/workers")
      : { workers: [] };

    if (me.role === "municipality") {
      const stats = await api("/api/analytics");
      $("metrics").innerHTML =
        `<p>Open: <strong>${stats.open}</strong></p>` +
        `<p>Overdue: <strong>${stats.overdue}</strong></p>` +
        `<p>Possible duplicates: <strong>${stats.duplicates}</strong></p>` +
        `<p>Average completion: <strong>${stats.average_completion_hours ?? "—"} h</strong></p>`;
    }

    const box = $("reports");
    box.innerHTML = "";

    if (data.reports.length === 0) {
      box.textContent = "No reports yet.";
      return;
    }

    for (const report of data.reports) {
      const item = document.createElement("article");
      item.className = "report";
      let actions = "";

      if (me.role === "municipality" && report.status === "pending_review") {
        const options = workers.workers.map(worker =>
          `<option value="${worker.id}">${escapeHtml(worker.name)}</option>`
        ).join("");

        actions =
          `<div>
            <select id="worker-${report.id}">
              <option value="">Choose worker</option>${options}
            </select>
            <button onclick="assign(${report.id}, document.getElementById('worker-${report.id}').value)">Assign</button>
            <button class="secondary" onclick="assign(${report.id}, '')">Auto-assign nearest</button>
          </div>`;
      }

      if (me.role === "worker" &&
          report.assigned_worker_id === me.id &&
          report.status === "assigned") {
        actions = `<button onclick="updateStatus(${report.id}, 'in_progress')">Start collection</button>`;
      }

      if (me.role === "worker" &&
          report.assigned_worker_id === me.id &&
          report.status === "in_progress") {
        actions = `<label>After-collection photo</label>
                   <input type="file" accept="image/*"
                          onchange="uploadProof(${report.id}, this)">`;
      }

      const beforePhoto = report.photo
        ? `<a href="${report.photo}" target="_blank">Before photo</a>` : "";
      const proofPhoto = report.proof_photo
        ? `<a href="${report.proof_photo}" target="_blank">Completion proof</a>` : "";

      item.innerHTML =
        `<strong>#${report.id} · ${escapeHtml(report.description || "Waste report")}</strong>
         <span class="pill">${escapeHtml(report.status)}</span>
         <p>${escapeHtml(report.location || "Location not provided")} ·
            ${report.latitude}, ${report.longitude}</p>
         <p>${beforePhoto} ${proofPhoto}</p>
         <small>
           Priority: ${escapeHtml(report.priority_label)} ·
           Due: ${escapeHtml(report.due_at || "not set")}
           ${report.possible_duplicate_of
             ? " · Possible duplicate of #" + report.possible_duplicate_of
             : ""}
           <br>
           AI: ${escapeHtml(report.ai_label || "pending/manual review")}
           · Worker: ${escapeHtml(report.worker_name || "unassigned")}
         </small>
         ${actions}`;

      box.appendChild(item);
    }
  } catch (error) {
    $("reports").textContent = error.message;
  }
}

boot();
</script>
</body>
</html>'''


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
            role TEXT NOT NULL CHECK(role IN ('citizen','worker','municipality','sensor')),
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
            photo TEXT NOT NULL,
            ai_label TEXT,
            ai_confidence REAL,
            status TEXT NOT NULL DEFAULT 'pending_review',
            priority INTEGER NOT NULL DEFAULT 2,
            due_at TEXT,
            possible_duplicate_of INTEGER,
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

        # Add columns to an existing database if it was created by the older app.
        columns = {
            row["name"]
            for row in connection.execute("PRAGMA table_info(reports)").fetchall()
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


def current_user():
    user_id = session.get("uid")
    if not user_id:
        return None

    with db() as connection:
        return connection.execute(
            "SELECT * FROM users WHERE id = ?", (user_id,)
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

    extension = upload.filename.rsplit(".", 1)[-1].lower() if "." in upload.filename else ""
    if extension not in ALLOWED:
        raise ValueError("Use JPG, PNG, or WEBP images.")

    filename = secure_filename(prefix + "_" + secrets.token_hex(8) + "." + extension)
    upload.save(UPLOADS / filename)
    return "/uploads/" + filename


def classify(image_url):
    """Optional Ultralytics hook. YOLO_MODEL can point to a waste-trained model."""
    model_path = os.environ.get("YOLO_MODEL", str(ROOT / "yolov8n.pt"))

    if not Path(model_path).exists():
        return None, None

    try:
        from ultralytics import YOLO

        image_path = ROOT / image_url.lstrip("/")
        result = YOLO(model_path)(str(image_path), verbose=False)[0]

        if not len(result.boxes):
            return "no_detection", 0.0

        best_index = int(result.boxes.conf.argmax())
        class_index = int(result.boxes.cls[best_index])
        return str(result.names[class_index]), round(float(result.boxes.conf[best_index]), 4)

    except Exception as error:
        app.logger.warning("AI detection unavailable: %s", error)
        return None, None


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
    return PAGE


@app.get("/uploads/<path:name>")
def uploaded_file(name):
    from flask import send_from_directory
    return send_from_directory(UPLOADS, name)


@app.post("/api/login")
def login():
    data = request.get_json(silent=True) or {}
    email = data.get("email", "").lower().strip()

    with db() as connection:
        user = connection.execute(
            "SELECT * FROM users WHERE email = ?", (email,)
        ).fetchone()

    if not user or not check_password_hash(user["password_hash"], data.get("password", "")):
        return jsonify(error="Invalid email or password."), 401

    session.clear()
    session["uid"] = user["id"]
    return jsonify(id=user["id"], name=user["name"], role=user["role"])


@app.post("/api/logout")
def logout():
    session.clear()
    return jsonify(ok=True)


@app.get("/api/me")
@require()
def me():
    user = current_user()
    return jsonify(id=user["id"], name=user["name"], role=user["role"])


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
            distance = distance_km(
                latitude,
                longitude,
                old_report["latitude"],
                old_report["longitude"],
            )
            if distance <= 0.2:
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
            INSERT INTO status_history (report_id, actor_id, status, note, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (report_id, user["id"], "pending_review", note, timestamp),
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


@app.post("/api/reports/<int:report_id>/assign")
@require("municipality")
def assign_report(report_id):
    data = request.get_json(silent=True) or {}
    chosen_worker_id = data.get("worker_id")

    with db() as connection:
        report = connection.execute(
            "SELECT * FROM reports WHERE id = ?", (report_id,)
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
            return jsonify(error="No available worker with a location. Ask a worker to update GPS."), 400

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
            INSERT INTO status_history (report_id, actor_id, status, note, created_at)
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
            INSERT INTO status_history (report_id, actor_id, status, note, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (report_id, user["id"], "in_progress", "Worker started collection", timestamp),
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
            INSERT INTO status_history (report_id, actor_id, status, note, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (report_id, user["id"], "completed", "Worker uploaded completion proof", timestamp),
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

    if not sensor_key or request.headers.get("X-Sensor-Key") != sensor_key:
        return jsonify(error="Invalid sensor key."), 401

    data = request.get_json(silent=True) or {}

    try:
        latitude = float(data["latitude"])
        longitude = float(data["longitude"])
        fill_level = float(data["fill_level"])
    except (KeyError, ValueError, TypeError):
        return jsonify(error="latitude, longitude and fill_level are required."), 400

    if not (-90 <= latitude <= 90 and -180 <= longitude <= 180 and 0 <= fill_level <= 100):
        return jsonify(error="Coordinates or fill level are out of range."), 400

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
            (bin_id, latitude, longitude, fill_level, now()),
        )

    return jsonify(ok=True)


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
                INSERT OR IGNORE INTO users (name, email, password_hash, role)
                VALUES (?, ?, ?, ?)
                """,
                (name, email, generate_password_hash("demo1234"), role),
            )

    print("Demo accounts ready; password for all is demo1234:")
    for _, email, role in demo_users:
        print(f"  {role}: {email}")


init_db()

if os.environ.get("SEED_DEMO") == "1":
    seed_demo()

if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000, debug=True)