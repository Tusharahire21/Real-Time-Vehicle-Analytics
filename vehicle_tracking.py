import os
import cv2
from ultralytics import YOLO

# Force RTSP TCP transport
os.environ["OPENCV_FFMPEG_CAPTURE_OPTIONS"] = "rtsp_transport;tcp"

# Load YOLO model
model = YOLO("yolo11n.pt")

# RTSP connection
RTSP_URL = "rtsp://localhost:8554/traffic"
cap = cv2.VideoCapture(RTSP_URL, cv2.CAP_FFMPEG)

if not cap.isOpened():
    print("RTSP connection failed!")
    exit()

print("RTSP connected!")
print("ByteTrack vehicle tracking started...")

# COCO vehicle classes
vehicle_classes = [2, 3, 5, 7]

while True:
    ret, frame = cap.read()

    if not ret:
        print("Frame not received!")
        break

    # YOLO + ByteTrack
    results = model.track(
        frame,
        persist=True,
        tracker="bytetrack.yaml",
        imgsz=416,
        conf=0.35,
        classes=vehicle_classes,
        device="cpu",
        verbose=False
    )

    # Draw boxes and tracking IDs
    annotated_frame = results[0].plot()

    cv2.imshow("Vehicle Tracking - ByteTrack", annotated_frame)

    if cv2.waitKey(1) & 0xFF == ord("q"):
        break

cap.release()
cv2.destroyAllWindows()

print("Vehicle tracking stopped.")