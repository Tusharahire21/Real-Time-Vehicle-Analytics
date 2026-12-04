import cv2

RTSP_URL = "rtsp://localhost:8554/traffic"

cap = cv2.VideoCapture(RTSP_URL, cv2.CAP_FFMPEG)

if not cap.isOpened():
    print("❌ RTSP stream connection failed!")
    exit()

print("✅ RTSP stream connected successfully!")

while True:
    ret, frame = cap.read()

    if not ret:
        print("⚠️ Frame not received")
        break

    cv2.imshow("Vehicle Analytics - Live Stream", frame)

    if cv2.waitKey(1) & 0xFF == ord("q"):
        break

cap.release()
cv2.destroyAllWindows()