from flask import Flask, render_template, request
from ultralytics import YOLO
import os

app = Flask(__name__)

# Upload folder
UPLOAD_FOLDER = 'static/uploads'
app.config['UPLOAD_FOLDER'] = UPLOAD_FOLDER

# Load YOLO model
model = YOLO("best.pt")

@app.route('/', methods=['GET', 'POST'])
def index():

    result = ""
    image_path = ""

    if request.method == 'POST':

        file = request.files['image']

        if file:

            image_path = os.path.join(app.config['UPLOAD_FOLDER'], file.filename)

            file.save(image_path)

            # AI Detection
            results = model(image_path)

            names = results[0].names
            classes = results[0].boxes.cls.tolist()

            detected_objects = []

            for c in classes:
                detected_objects.append(names[int(c)])

            result = ", ".join(detected_objects)

    return render_template('index.html',
                           result=result,
                           image=image_path)

if __name__ == '__main__':
    app.run(debug=True)