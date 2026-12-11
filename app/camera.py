from __future__ import annotations

import socket
import struct
import threading
import time
import sys

import httpx
from PIL import Image

from app.config import CameraConfig, PrinterConfig
from app.detector import MAX_UPLOAD, decode_image
from app.printer import tls_context

FRAME_STALL_SECONDS = 30
FRAME_FRESH_SECONDS = 10


def read_exact(connection, count: int, stop: threading.Event, *, deadline=None,on_first_byte=None):
    """Keep partial TLS bytes across short socket timeouts without losing framing."""
    deadline=time.monotonic()+FRAME_STALL_SECONDS if deadline is None else deadline
    result = bytearray()
    while len(result) < count and not stop.is_set():
        if time.monotonic()>=deadline:
            raise TimeoutError(f'Camera did not supply a complete frame for {FRAME_STALL_SECONDS} seconds. Reconnecting.')
        try:chunk = connection.recv(min(65536, count - len(result)))
        except TimeoutError:
            # P1 cameras may pause between JPEGs or partway through a packet.
            # A short recv timeout is a cancellation poll, not a dead stream.
            continue
        if not chunk:
            raise ConnectionError("Camera connection closed. Check the LAN access code and camera availability.")
        received=time.monotonic()
        if received>=deadline:
            raise TimeoutError(f'Camera did not supply a complete frame for {FRAME_STALL_SECONDS} seconds. Reconnecting.')
        if not result and on_first_byte:on_first_byte(received)
        result.extend(chunk)
    if stop.is_set():
        raise InterruptedError("Camera stopped.")
    return bytes(result)


class Camera:
    def __init__(self):
        self.lock = threading.Lock()
        self.stop_event = threading.Event()
        self.worker = None
        self.source = CameraConfig()
        self.printer = PrinterConfig()
        self.image = None
        self.sequence = 0
        self.at = 0.0
        self.error = None
        self.resource = None
        self.permission = None
        self.reconnect_count = 0
        self.on_reconnect = None

    def start(self, source: CameraConfig, printer: PrinterConfig):
        self.stop()
        if source.kind == "bambu" and (not printer.host or not printer.access_code):
            raise ValueError("Set your printer IP and LAN access code, or choose an external camera in Settings.")
        if source.kind in {"snapshot", "stream"} and not source.url:
            raise ValueError("Enter the external camera URL in Settings.")
        self.source, self.printer = source.model_copy(deep=True), printer.model_copy(deep=True)
        self.stop_event = threading.Event()
        self.image, self.at, self.error = None, 0, None
        self.permission = None
        self.reconnect_count = 0
        if source.kind != "browser":
            self.worker = threading.Thread(target=self._run, name="printwatch-camera", daemon=True)
            self.worker.start()

    def stop(self):
        self.stop_event.set()
        resource = self.resource
        if resource:
            try:
                resource.shutdown(socket.SHUT_RDWR) if isinstance(resource, socket.socket) else resource.release()
            except (OSError, AttributeError):
                pass
        if self.worker and self.worker.is_alive():
            self.worker.join(timeout=8)
            if self.worker.is_alive():
                raise RuntimeError("Camera is still closing. Wait a few seconds before restarting.")
        self.worker = None

    def push(self, image: Image.Image, *, captured=None):
        image.thumbnail((1920, 1920))
        with self.lock:
            self.image = image.copy()
            self.sequence += 1
            self.at = time.monotonic() if captured is None else captured
            self.error = None

    def latest(self):
        with self.lock:
            return self.image.copy() if self.image else None, self.sequence, self.at

    def snapshot(self):
        with self.lock:
            age = time.monotonic() - self.at if self.at else None
            fresh=age is not None and age<FRAME_FRESH_SECONDS
            active=bool(self.worker and self.worker.is_alive()) or (self.source.kind=='browser' and not self.stop_event.is_set())
            state=('standby' if not active else 'reconnecting' if self.error else 'live' if fresh else
                   'waiting' if self.resource is not None or self.source.kind=='browser' else 'connecting')
            return {"kind": self.source.kind, "frame_age_seconds": round(age, 1) if age is not None else None,
                    "fresh": fresh, "error": self.error if not fresh else None,"permission":self.permission,
                    "connection_state":state,"reconnect_count":self.reconnect_count,
                    "resolution": list(self.image.size) if self.image is not None else None}

    def _run(self):
        backoff = 1
        while not self.stop_event.is_set():
            sequence_before=self.sequence
            failed=False
            try:
                if self.source.kind == "bambu":
                    self._bambu()
                elif self.source.kind == "snapshot":
                    self._snapshot()
                else:
                    self._opencv()
                backoff = 1
            except Exception as error:
                if not self.stop_event.is_set():
                    # Do not echo stream URLs; they may include credentials.
                    with self.lock:
                        self.error = (str(error) if self.source.kind in {"bambu","usb"} and isinstance(error,(RuntimeError,ValueError,ConnectionError,TimeoutError)) else "External camera unavailable. Check its URL/device, permissions and network.")
                        self.reconnect_count+=1
                    # A connection which actually supplied frames gets a short
                    # retry, rather than inheriting failures from hours ago.
                    if self.sequence>sequence_before:backoff=1
                    failed=True
            finally:
                self.resource = None
            if failed:
                if self.on_reconnect:
                    try:self.on_reconnect({'kind':self.source.kind,'error':self.error,'reconnect_count':self.reconnect_count,'retry_seconds':backoff})
                    except Exception:pass
                self.stop_event.wait(backoff)
                backoff=min(backoff*2,20)

    def _bambu(self):
        with socket.create_connection((self.printer.host, 6000), timeout=5) as raw:
            with tls_context(self.printer.verify_tls).wrap_socket(raw, server_hostname=self.printer.host) as connection:
                self.resource = connection
                connection.settimeout(1)
                auth = struct.pack("<IIII32s32s", 0x40, 0x3000, 0, 0, b"bblp", self.printer.access_code.encode("ascii"))
                connection.sendall(auth)
                while not self.stop_event.is_set():
                    deadline=time.monotonic()+FRAME_STALL_SECONDS
                    received=[]
                    header = read_exact(connection, 16, self.stop_event,deadline=deadline,on_first_byte=received.append)
                    size = struct.unpack_from("<I", header)[0]
                    if not 100 <= size <= MAX_UPLOAD:
                        raise RuntimeError("Invalid camera frame. This source supports the P1S/P1P LAN JPEG camera on port 6000.")
                    self.push(decode_image(read_exact(connection, size, self.stop_event,deadline=deadline)),captured=received[0])

    def _snapshot(self):
        with httpx.Client(timeout=6, follow_redirects=False, trust_env=False) as client:
            while not self.stop_event.is_set():
                with client.stream("GET", self.source.url) as response:
                    response.raise_for_status()
                    data = bytearray()
                    for chunk in response.iter_bytes():
                        data.extend(chunk)
                        if len(data) > MAX_UPLOAD:
                            raise ValueError("Camera image exceeds 12 MB.")
                self.push(decode_image(bytes(data)))
                self.stop_event.wait(1)

    def _opencv(self):
        import cv2
        if self.source.kind == "usb":
            from app.mac_camera import camera_permission
            self.permission = camera_permission()
            capture = cv2.VideoCapture(self.source.usb_index,cv2.CAP_AVFOUNDATION if sys.platform=="darwin" else cv2.CAP_ANY)
        else:
            capture = cv2.VideoCapture(self.source.url, cv2.CAP_FFMPEG,
                                       [cv2.CAP_PROP_OPEN_TIMEOUT_MSEC, 5000, cv2.CAP_PROP_READ_TIMEOUT_MSEC, 5000])
        self.resource = capture
        try:
            if not capture.isOpened():
                if self.source.kind=="usb" and sys.platform=="darwin":
                    self.permission = camera_permission()
                    if self.permission in {"not_determined","denied","restricted"}:
                        raise RuntimeError("macOS camera permission is required. Allow the Camera request, or enable Codex/Terminal/Python under System Settings → Privacy & Security → Camera. The camera will retry automatically.")
                raise RuntimeError("Cannot open camera.")
            capture.set(cv2.CAP_PROP_BUFFERSIZE, 1)
            while not self.stop_event.is_set():
                ok, frame = capture.read()
                if not ok:
                    raise RuntimeError("Camera stopped providing frames.")
                self.push(Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)))
                if self.source.kind == "usb":
                    self.stop_event.wait(0.05)
        finally:
            capture.release()
