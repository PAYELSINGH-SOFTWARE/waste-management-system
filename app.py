import logging
import os
import uuid
from pathlib import Path

from flask import Flask, render_template, request, url_for
from werkzeug.utils import secure_filename

ROOT = Path(__file__).resolve().parent
UPLOAD_FOLDER = ROOT / "static" / "uploads"
MODEL_PATH = Path(os.environ.get("YOLO_MODEL", ROOT / "yolov8n.pt"))
ALLOWED_EXTENSIONS = {"jpg", "jpeg", "png", "webp"}
MAX_IMAGE_SIZE = 8 * 1024 * 1024  # 8 MB

UPLOAD_FOLDER.mkdir(parents=True, exist_ok=True)

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = MAX_IMAGE_SIZE

logging.basicConfig(level=logging.INFO)
model = None


def allowed_image(filename):
    return (
        "." in filename
        and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS
    )


def get_model():
    """Load YOLO only when the first image is submitted."""
    global model

    if model is None:
        if not MODEL_PATH.exists():
            raise FileNotFoundError(
                f"YOLO model file not found: {MODEL_PATH.name}"
            )

        from ultralytics import YOLO
        model = YOLO(str(MODEL_PATH))

    return model


def detect_waste(image_path):
    """Return the detected object names and confidence scores."""
    detector = get_model()
    predictions = detector.predict(
        source=str(image_path),
        conf=0.25,
        verbose=False,
    )

    if not predictions or predictions[0].boxes is None:
        return "No objects detected. Try another photo."

    boxes = predictions[0].boxes

    if len(boxes) == 0:
        return "No objects detected. Try another photo."

    names = predictions[0].names
    detections = []

    for index in range(len(boxes)):
        class_id = int(boxes.cls[index].item())
        confidence = float(boxes.conf[index].item())
        label = names.get(class_id, f"class {class_id}")
        detections.append((label, confidence))

    detections.sort(key=lambda item: item[1], reverse=True)

    return "; ".join(
        f"{label} ({confidence:.0%} confidence)"
        for label, confidence in detections
    )


@app.route("/", methods=["GET", "POST"])
def index():
    image_url = None
    result = "Upload a photo to see the detection result."

    if request.method == "POST":
        upload = request.files.get("image")

        if not upload or not upload.filename:
            result = "Choose an image before submitting."
            return render_template(
                "index.html",
                image=image_url,
                result=result,
            )

        if not allowed_image(upload.filename):
            result = "Use a JPG, JPEG, PNG, or WEBP image."
            return render_template(
                "index.html",
                image=image_url,
                result=result,
            )

        safe_name = secure_filename(upload.filename)
        filename = f"{uuid.uuid4().hex}_{safe_name}"
        image_path = UPLOAD_FOLDER / filename
        upload.save(image_path)

        image_url = url_for("static", filename=f"uploads/{filename}")

        try:
            result = detect_waste(image_path)
        except ImportError:
            app.logger.exception("Ultralytics is not installed")
            result = "AI detection is unavailable. Install the ultralytics package."
        except FileNotFoundError:
            app.logger.exception("YOLO model file is missing")
            result = "AI model file not found. Keep yolov8n.pt beside app.py."
        except Exception:
            app.logger.exception("Image detection failed")
            result = "Detection failed. Check the server logs and try another image."

    return render_template(
        "index.html",
        image=image_url,
        result=result,
    )


@app.errorhandler(413)
def image_too_large(_error):
    return "Image is too large. Please upload an image under 8 MB.", 413


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000, debug=False)