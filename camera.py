"""
Camera feed from the phone (IP Webcam app) or any other OpenCV-readable source.

A background thread reads frames as fast as they arrive and keeps only the
newest one, so the picture never lags behind because of buffered frames.
If the stream drops (phone sleeps, Wi-Fi blips) it keeps trying to reconnect.
"""
import logging
import threading
import time
from urllib.parse import urlparse

import cv2

log = logging.getLogger("camera")

ROTATIONS = {0: None, 90: cv2.ROTATE_90_CLOCKWISE, 180: cv2.ROTATE_180, 270: cv2.ROTATE_90_COUNTERCLOCKWISE}


def resolve_source(source):
    """'192.168.1.50:8080' or 'http://192.168.1.50:8080' -> '.../video' (IP Webcam's MJPEG stream).
    A bare number like '0' means a local webcam, handy for testing without the phone."""
    if source.isdigit():
        return int(source)
    if "://" not in source:
        source = "http://" + source
    if urlparse(source).path in ("", "/"):
        source = source.rstrip("/") + "/video"
    return source


class Camera(threading.Thread):
    def __init__(self, source, rotate=0):
        super().__init__(daemon=True)
        self.source = resolve_source(source)
        self.rotate = ROTATIONS[rotate]
        self._lock = threading.Lock()
        self._frame = None          # newest frame, RGB numpy array
        self._frame_time = 0.0
        self._running = True
        self.fps = 0.0
        self.status = "connecting"

    def latest(self):
        """(frame, age_in_seconds) or (None, None). Frame is an RGB numpy array."""
        with self._lock:
            if self._frame is None:
                return None, None
            return self._frame, time.time() - self._frame_time

    def stop(self):
        self._running = False

    def run(self):
        while self._running:
            log.info("Opening camera %s", self.source)
            self.status = "connecting"
            cap = cv2.VideoCapture(self.source)
            cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
            if not cap.isOpened():
                self.status = "can't connect"
                log.warning("Can't open camera %s, retrying", self.source)
                time.sleep(2)
                continue
            self.status = "ok"
            count, t0 = 0, time.time()
            while self._running:
                ok, frame = cap.read()
                if not ok:
                    self.status = "stream lost"
                    log.warning("Camera stream lost, reconnecting")
                    break
                if self.rotate is not None:
                    frame = cv2.rotate(frame, self.rotate)
                frame = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                with self._lock:
                    self._frame = frame
                    self._frame_time = time.time()
                count += 1
                if time.time() - t0 >= 1.0:
                    self.fps = count / (time.time() - t0)
                    count, t0 = 0, time.time()
            cap.release()
            if self._running:
                time.sleep(1)
