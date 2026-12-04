import os
import cv2
from ultralytics import YOLO
os.environ["OPENCV_FFMPEG_CAPTURE_OPTIONS"] = "rtsp_transport;tcp"

# Load YOLO model
model = YOLO("yolo11n.pt")

# Connect to RTSP stream
RTSP_URL = "rtsp://localhost:8554/traffic"
cap = cv2.VideoCapture(RTSP_URL, cv2.CAP_FFMPEG)

if not cap.isOpened():
    print("RTSP connection failed!")
    exit()

print("RTSP connected!")
print("Starting vehicle detection...")

# COCO vehicle class IDs
vehicle_classes = [2, 3, 5, 7]

while True:
    ret, frame = cap.read()

    if not ret:
        print("Frame not received!")
        break

    # YOLO inference on CPU
    results = model.predict(
        frame,
        imgsz=416,
        conf=0.35,
        classes=vehicle_classes,
        device="cpu",
        verbose=False
    )

    # Draw bounding boxes
    annotated_frame = results[0].plot()

    cv2.imshow("Real-Time Vehicle Detection", annotated_frame)

    if cv2.waitKey(1) & 0xFF == ord("q"):
        break

cap.release()
cv2.destroyAllWindows()