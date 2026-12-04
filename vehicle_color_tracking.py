import os
import cv2
import numpy as np
from ultralytics import YOLO

# Force RTSP over TCP
os.environ["OPENCV_FFMPEG_CAPTURE_OPTIONS"] = "rtsp_transport;tcp"

# Load YOLO model
model = YOLO("yolo11n.pt")

# RTSP stream
RTSP_URL = "rtsp://localhost:8554/traffic"

cap = cv2.VideoCapture(RTSP_URL, cv2.CAP_FFMPEG)

if not cap.isOpened():
    print("RTSP connection failed!")
    exit()

print("RTSP connected!")
print("Vehicle detection, tracking and color classification started!")

vehicle_classes = [2, 3, 5, 7]


def classify_color(crop):
    if crop.size == 0:
        return "Unknown"

    # Convert image to HSV
    hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)

    # Ignore very dark and very bright pixels
    h, s, v = cv2.split(hsv)

    # Remove extreme shadows and highlights
    mask = (v > 35) & (v < 245)

    if np.count_nonzero(mask) < 50:
        return "Unknown"

    hue = h[mask]
    saturation = s[mask]
    value = v[mask]

    # Check neutral colors first
    low_saturation = np.mean(saturation) < 45

    if low_saturation:
        brightness = np.mean(value)

        if brightness > 190:
            return "White"
        elif brightness < 75:
            return "Black"
        else:
            return "Grey / Silver"

    # Dominant hue classification
    dominant_hue = np.median(hue)

    if dominant_hue < 10 or dominant_hue > 170:
        return "Red"
    elif dominant_hue < 25:
        return "Orange / Brown"
    elif dominant_hue < 35:
        return "Yellow"
    elif dominant_hue < 85:
        return "Green"
    elif dominant_hue < 130:
        return "Blue"
    else:
        return "Purple"


while True:
    ret, frame = cap.read()

    if not ret:
        print("Frame not received!")
        break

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

    result = results[0]

    if result.boxes is not None and len(result.boxes) > 0:

        boxes = result.boxes.xyxy.cpu().numpy()
        classes = result.boxes.cls.cpu().numpy()

        if result.boxes.id is not None:
            track_ids = result.boxes.id.cpu().numpy().astype(int)
        else:
            track_ids = [-1] * len(boxes)

        for box, cls_id, track_id in zip(boxes, classes, track_ids):

            x1, y1, x2, y2 = map(int, box)

            # Keep coordinates within frame
            x1 = max(0, x1)
            y1 = max(0, y1)
            x2 = min(frame.shape[1], x2)
            y2 = min(frame.shape[0], y2)

            crop = frame[y1:y2, x1:x2]

            color = classify_color(crop)

            vehicle_name = model.names[int(cls_id)]

            label = f"{vehicle_name} | ID:{track_id} | {color}"

            cv2.rectangle(
                frame,
                (x1, y1),
                (x2, y2),
                (0, 255, 0),
                2
            )

            cv2.putText(
                frame,
                label,
                (x1, max(y1 - 10, 20)),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.5,
                (0, 255, 0),
                2
            )

    cv2.imshow("Vehicle Color Classification", frame)

    if cv2.waitKey(1) & 0xFF == ord("q"):
        break

cap.release()
cv2.destroyAllWindows()

print("Vehicle color classification stopped!")