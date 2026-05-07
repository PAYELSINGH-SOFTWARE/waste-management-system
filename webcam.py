import cv2
from ultralytics import YOLO

# Load model
model = YOLO("yolov8n.pt")

# Start webcam
cap = cv2.VideoCapture(0)

while True:

    success, frame = cap.read()

    if not success:
        break

    # AI detection
    results = model(frame)

    # Draw results
    annotated_frame = results[0].plot()

    # Show window
    cv2.imshow("AI Waste Detector", annotated_frame)

    # Press ESC to exit
    if cv2.waitKey(1) == 27:
        break

cap.release()
cv2.destroyAllWindows()