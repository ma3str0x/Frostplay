import os
import shutil
import tempfile
import threading
import time
from collections import OrderedDict
from typing import Any

from PyQt6.QtCore import QObject, Qt, QThread, pyqtSignal
from PyQt6.QtGui import QImage, QPainter, QPainterPath, QPixmap

PREVIEW_W = 176
PREVIEW_H = 99
PREVIEW_RADIUS = 6
MAX_PREVIEW_CACHE = 60


def _prepare_rounded_qimage(src: QImage) -> QImage:
    """Scale, center-crop, and round corners on a worker-safe QImage."""
    scaled = src.scaled(
        PREVIEW_W,
        PREVIEW_H,
        Qt.AspectRatioMode.KeepAspectRatioByExpanding,
        Qt.TransformationMode.SmoothTransformation,
    )
    crop_x = (scaled.width() - PREVIEW_W) // 2
    crop_y = (scaled.height() - PREVIEW_H) // 2
    cropped = scaled.copy(crop_x, crop_y, PREVIEW_W, PREVIEW_H)

    target = QImage(PREVIEW_W, PREVIEW_H, QImage.Format.Format_ARGB32_Premultiplied)
    target.fill(Qt.GlobalColor.transparent)
    painter = QPainter(target)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    path = QPainterPath()
    path.addRoundedRect(
        0.0, 0.0, float(PREVIEW_W), float(PREVIEW_H), PREVIEW_RADIUS, PREVIEW_RADIUS
    )
    painter.setClipPath(path)
    painter.drawImage(0, 0, cropped)
    painter.end()
    return target


class _PreviewThread(QThread):
    # Emit thread-safe QImage (never construct QPixmap off the Qt GUI thread)
    frame_ready = pyqtSignal(int, QImage)

    def __init__(self, video_path: str, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.video_path = video_path
        self.tmp_dir = tempfile.mkdtemp(prefix="fp_prev_")
        self._target_sec: int | None = None
        self._running = True
        self._mpv: Any = None
        self._lock = threading.Lock()
        self._wake_event = threading.Event()

    def run(self) -> None:
        try:
            import mpv

            # Lightweight video-only decoder: no audio/subs, minimal 4 MiB demux buffer
            self._mpv = mpv.MPV(
                vo="null",
                ao="null",
                aid="no",
                sid="no",
                hwdec="no",
                vd_lavc_threads="2",
                vd_lavc_skiploopfilter="all",
                vd_lavc_fast="yes",
                cache="no",
                demuxer_max_bytes="4MiB",
                demuxer_max_back_bytes="1MiB",
                hr_seek="no",
                pause=True,
                keep_open=True,
                terminal="no",
                msg_level="all=no",
            )
            self._mpv.play(self.video_path)

            # Wait briefly for demuxer readiness without long fixed stalls
            deadline = time.monotonic() + 0.4
            while self._running and time.monotonic() < deadline:
                if getattr(self._mpv, "duration", None) is not None:
                    break
                time.sleep(0.02)

            out_path = os.path.join(self.tmp_dir, "preview_frame.jpg")
            while self._running:
                self._wake_event.wait()
                self._wake_event.clear()
                if not self._running:
                    break

                with self._lock:
                    sec = self._target_sec
                    self._target_sec = None

                if sec is None:
                    continue

                try:
                    if os.path.exists(out_path):
                        os.remove(out_path)
                    self._mpv.seek(float(sec), "absolute+keyframes")
                    time.sleep(0.025)
                    self._mpv.command("screenshot-to-file", out_path, "video")
                except Exception:
                    continue

                if os.path.exists(out_path):
                    img = QImage(out_path)
                    try:
                        os.remove(out_path)
                    except OSError:
                        pass
                    if not img.isNull():
                        rounded_img = _prepare_rounded_qimage(img)
                        self.frame_ready.emit(sec, rounded_img)
        except Exception:
            pass
        finally:
            if self._mpv:
                try:
                    self._mpv.terminate()
                except Exception:
                    pass
            self._cleanup_tmp()

    def request(self, sec: int) -> None:
        with self._lock:
            self._target_sec = sec
        self._wake_event.set()

    def stop(self) -> None:
        self._running = False
        self._wake_event.set()
        self.wait(1000)

    def _cleanup_tmp(self) -> None:
        if os.path.exists(self.tmp_dir):
            try:
                shutil.rmtree(self.tmp_dir, ignore_errors=True)
            except Exception:
                pass


class PreviewGenerator(QObject):
    frame_available = pyqtSignal(int, QPixmap)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._worker: _PreviewThread | None = None
        self._cache: OrderedDict[int, QPixmap] = OrderedDict()
        self._current_path: str | None = None

    def load_video(self, video_path: str) -> None:
        self.close()
        self._current_path = video_path
        self._cache.clear()

    def _ensure_worker(self) -> None:
        if not self._worker and self._current_path and os.path.exists(self._current_path):
            self._worker = _PreviewThread(self._current_path, self)
            self._worker.frame_ready.connect(self._on_frame_ready)
            self._worker.start()

    def get_preview(self, seconds: float) -> QPixmap | None:
        sec = max(0, int(round(seconds)))
        cached = self._cache.get(sec)
        if cached is not None:
            self._cache.move_to_end(sec)
            return cached

        self._ensure_worker()

        # Return nearest frame if available within 3 seconds
        for offset in (1, -1, 2, -2, 3, -3):
            cand = sec + offset
            near = self._cache.get(cand)
            if near is not None:
                if self._worker:
                    self._worker.request(sec)
                return near

        if self._worker:
            self._worker.request(sec)
        return None

    def _on_frame_ready(self, sec: int, img: QImage) -> None:
        pix = QPixmap.fromImage(img)
        self._cache[sec] = pix
        self._cache.move_to_end(sec)
        while len(self._cache) > MAX_PREVIEW_CACHE:
            self._cache.popitem(last=False)
        self.frame_available.emit(sec, pix)

    def close(self) -> None:
        if self._worker:
            self._worker.stop()
            self._worker = None
        self._cache.clear()
        self._current_path = None
