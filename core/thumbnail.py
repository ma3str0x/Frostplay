import hashlib
import os
import shutil
import tempfile
import time

from PyQt6.QtCore import QCoreApplication, QObject, QRunnable, QSize, Qt, QThreadPool, pyqtSignal
from PyQt6.QtGui import QImage, QImageReader

from core.config import get_app_dir

THUMBNAILS_DIR = os.path.join(get_app_dir(), "thumbnails")
os.makedirs(THUMBNAILS_DIR, exist_ok=True)


def get_thumbnail_path(video_path: str) -> str:
    h = hashlib.md5(os.path.abspath(video_path).encode("utf-8")).hexdigest()
    return os.path.join(THUMBNAILS_DIR, f"{h}.jpg")


def has_thumbnail(video_path: str) -> bool:
    return os.path.exists(get_thumbnail_path(video_path))


def downscale_image_file(src_path: str, dst_path: str, target_width: int = 240) -> bool:
    """Decode and downscale an image file to a compact JPEG using DCT-assisted scaling."""
    if not os.path.exists(src_path):
        return False
    reader = QImageReader(src_path)
    orig_size = reader.size()
    if orig_size.isValid() and orig_size.width() > target_width and orig_size.height() > 0:
        target_height = max(1, int(round(orig_size.height() * (target_width / orig_size.width()))))
        reader.setScaledSize(QSize(target_width, target_height))
    img = reader.read()
    if img.isNull():
        return False
    if img.width() > target_width:
        img = img.scaledToWidth(target_width, Qt.TransformationMode.SmoothTransformation)

    tmp_dst = f"{dst_path}.tmp.jpg"
    if img.save(tmp_dst, "JPEG", 82):
        os.replace(tmp_dst, dst_path)
        return True
    if os.path.exists(tmp_dst):
        try:
            os.remove(tmp_dst)
        except OSError:
            pass
    return False


def generate_thumbnail_sync(video_path: str, target_width: int = 240) -> str | None:
    if not os.path.exists(video_path):
        return None
    thumb_path = get_thumbnail_path(video_path)
    if os.path.exists(thumb_path):
        return thumb_path

    tmp_dir = tempfile.mkdtemp(prefix="fp_thumb_")
    try:
        import mpv

        p = mpv.MPV(
            vo="image",
            vo_image_format="jpeg",
            vo_image_outdir=tmp_dir,
            frames=1,
            ao="null",
            aid="no",
            sid="no",
            cache="no",
            demuxer_max_bytes="4MiB",
            start="1",
            terminal="no",
            msg_level="all=no",
        )
        p.play(video_path)
        try:
            p.wait_until_playing()
            time.sleep(0.2)
        except Exception:
            pass
        p.terminate()

        out_file = os.path.join(tmp_dir, "00000001.jpg")
        if os.path.exists(out_file):
            if not downscale_image_file(out_file, thumb_path, target_width):
                img = QImage(out_file)
                if not img.isNull():
                    scaled = img.scaledToWidth(
                        target_width, Qt.TransformationMode.SmoothTransformation
                    )
                    scaled.save(thumb_path, "JPEG", 82)
                else:
                    shutil.copyfile(out_file, thumb_path)
            return thumb_path
    except Exception:
        pass
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

    return None


class ThumbnailSignals(QObject):
    ready = pyqtSignal(str, str)


class ThumbnailWorker(QRunnable):
    def __init__(self, video_path: str, signals: ThumbnailSignals) -> None:
        super().__init__()
        self.video_path = video_path
        self.signals = signals

    def run(self) -> None:
        thumb = generate_thumbnail_sync(self.video_path)
        if thumb and os.path.exists(thumb):
            self.signals.ready.emit(self.video_path, thumb)


class _DownscaleWorker(QRunnable):
    def __init__(
        self,
        video_path: str,
        raw_path: str,
        thumb_path: str,
        cleanup_raw: bool,
        signals: ThumbnailSignals,
    ) -> None:
        super().__init__()
        self.video_path = video_path
        self.raw_path = raw_path
        self.thumb_path = thumb_path
        self.cleanup_raw = cleanup_raw
        self.signals = signals

    def run(self) -> None:
        try:
            ok = downscale_image_file(self.raw_path, self.thumb_path, target_width=240)
            if ok and os.path.exists(self.thumb_path):
                self.signals.ready.emit(self.video_path, self.thumb_path)
        finally:
            if self.cleanup_raw and self.raw_path != self.thumb_path:
                try:
                    if os.path.exists(self.raw_path):
                        os.remove(self.raw_path)
                except OSError:
                    pass


class ThumbnailManager(QObject):
    thumbnail_ready = pyqtSignal(str, str)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(1)
        self._shutting_down = False
        self._pending: set[str] = set()
        self._signals = ThumbnailSignals()
        self._signals.ready.connect(self._on_ready)
        app = QCoreApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(self.shutdown)

    def shutdown(self) -> None:
        self._shutting_down = True
        self._pool.clear()
        self._pool.waitForDone(1000)

    def request_thumbnail(self, video_path: str) -> str | None:
        if self._shutting_down:
            return None
        thumb = get_thumbnail_path(video_path)
        if os.path.exists(thumb):
            return thumb
        if video_path not in self._pending and os.path.exists(video_path):
            self._pending.add(video_path)
            worker = ThumbnailWorker(video_path, self._signals)
            self._pool.start(worker)
        return None

    def finalize_raw_screenshot(self, video_path: str, raw_path: str) -> None:
        """Downscale a raw screenshot into the thumbnail cache on a worker thread."""
        if self._shutting_down:
            return
        thumb_path = get_thumbnail_path(video_path)
        worker = _DownscaleWorker(
            video_path=video_path,
            raw_path=raw_path,
            thumb_path=thumb_path,
            cleanup_raw=True,
            signals=self._signals,
        )
        self._pool.start(worker)

    def _on_ready(self, video_path: str, thumb_path: str) -> None:
        self._pending.discard(video_path)
        if not self._shutting_down:
            self.thumbnail_ready.emit(video_path, thumb_path)


_GLOBAL_THUMB_MANAGER: ThumbnailManager | None = None


def get_thumbnail_manager() -> ThumbnailManager:
    global _GLOBAL_THUMB_MANAGER
    if _GLOBAL_THUMB_MANAGER is None:
        _GLOBAL_THUMB_MANAGER = ThumbnailManager()
    return _GLOBAL_THUMB_MANAGER
