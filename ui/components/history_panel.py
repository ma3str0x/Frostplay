import os
from collections import OrderedDict

from PyQt6.QtCore import QPoint, QSize, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QImage, QImageReader, QPainter, QPainterPath, QPixmap
from PyQt6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidgetItem,
    QVBoxLayout,
    QWidget,
)
from qfluentwidgets import (
    Action,
    BodyLabel,
    CaptionLabel,
    FluentIcon,
    ListWidget,
    PushButton,
    RoundMenu,
    SearchLineEdit,
    SimpleCardWidget,
    TitleLabel,
)

from core.config import DB_PATH, load_config
from core.thumbnail import get_thumbnail_manager, get_thumbnail_path
from db.history import clear_history, get_history, remove_from_history

_ROUNDED_THUMB_CACHE: OrderedDict[str, QPixmap] = OrderedDict()
_MAX_THUMB_CACHE = 64
_PLACEHOLDER_PIXMAP: QPixmap | None = None


def make_rounded_pixmap(
    pixmap: QPixmap, width: int = 100, height: int = 56, radius: int = 6
) -> QPixmap:
    target = QPixmap(width, height)
    target.fill(Qt.GlobalColor.transparent)
    painter = QPainter(target)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    path = QPainterPath()
    path.addRoundedRect(0, 0, width, height, radius, radius)
    painter.setClipPath(path)
    scaled = pixmap.scaled(
        width,
        height,
        Qt.AspectRatioMode.KeepAspectRatioByExpanding,
        Qt.TransformationMode.SmoothTransformation,
    )
    x = (width - scaled.width()) // 2
    y = (height - scaled.height()) // 2
    painter.drawPixmap(x, y, scaled)
    painter.end()
    return target


def _load_fast_rounded_thumbnail(
    video_path: str, thumb_path: str, width: int = 100, height: int = 56, radius: int = 6
) -> QPixmap | None:
    cached = _ROUNDED_THUMB_CACHE.get(thumb_path)
    if cached is not None:
        _ROUNDED_THUMB_CACHE.move_to_end(thumb_path)
        return cached

    try:
        file_size = os.path.getsize(thumb_path)
    except OSError:
        return None

    reader = QImageReader(thumb_path)
    orig = reader.size()
    if orig.isValid() and orig.width() > 240 and orig.height() > 0:
        # Use libjpeg DCT downscaling when decoding oversized legacy thumbnails
        scaled_w = 240
        scaled_h = max(1, int(round(orig.height() * (scaled_w / orig.width()))))
        reader.setScaledSize(QSize(scaled_w, scaled_h))
    img: QImage = reader.read()
    del reader
    if img.isNull():
        return None

    # One-time in-place compaction of legacy full-resolution screenshots (>60 KB -> ~8 KB)
    if file_size > 60_000:
        tmp_dst = f"{thumb_path}.tmp.jpg"
        try:
            if img.save(tmp_dst, "JPEG", 82):
                os.replace(tmp_dst, thumb_path)
            elif os.path.exists(tmp_dst):
                os.remove(tmp_dst)
        except OSError:
            pass

    rounded = make_rounded_pixmap(QPixmap.fromImage(img), width, height, radius)
    _ROUNDED_THUMB_CACHE[thumb_path] = rounded
    if len(_ROUNDED_THUMB_CACHE) > _MAX_THUMB_CACHE:
        _ROUNDED_THUMB_CACHE.popitem(last=False)
    return rounded


def create_placeholder_pixmap(width: int = 100, height: int = 56, radius: int = 6) -> QPixmap:
    global _PLACEHOLDER_PIXMAP
    if (
        _PLACEHOLDER_PIXMAP is not None
        and _PLACEHOLDER_PIXMAP.width() == width
        and _PLACEHOLDER_PIXMAP.height() == height
    ):
        return _PLACEHOLDER_PIXMAP

    target = QPixmap(width, height)
    target.fill(Qt.GlobalColor.transparent)
    painter = QPainter(target)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)

    path = QPainterPath()
    path.addRoundedRect(0, 0, width, height, radius, radius)
    painter.fillPath(path, QColor(35, 35, 35))
    painter.setPen(QColor(255, 255, 255, 20))
    painter.drawPath(path)

    icon_pix = FluentIcon.VIDEO.qicon().pixmap(24, 24)
    ix = (width - 24) // 2
    iy = (height - 24) // 2
    painter.setOpacity(0.4)
    painter.drawPixmap(ix, iy, icon_pix)
    painter.end()

    _PLACEHOLDER_PIXMAP = target
    return target


class HistoryItemWidget(QWidget):
    def __init__(
        self, filepath: str, show_thumbnail: bool = True, parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self.filepath = filepath
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(8, 6, 8, 6)
        layout.setSpacing(14)

        self.thumb_label: QLabel | None = None
        if show_thumbnail:
            self.thumb_label = QLabel(self)
            self.thumb_label.setFixedSize(100, 56)
            self._load_or_request_thumbnail()
            layout.addWidget(self.thumb_label)

        text_layout = QVBoxLayout()
        text_layout.setContentsMargins(0, 2, 0, 2)
        text_layout.setSpacing(2)

        exists = os.path.exists(filepath)
        filename = os.path.basename(filepath)
        display_name = filename if exists else f"{filename} (Missing)"
        self.name_label = BodyLabel(display_name, self)
        name_color = "#ffffff" if exists else "rgba(255, 255, 255, 0.45)"
        self.name_label.setStyleSheet(f"font-size: 13px; font-weight: 500; color: {name_color};")

        self.path_label = CaptionLabel(filepath, self)
        self.path_label.setStyleSheet("font-size: 11px; color: rgba(255, 255, 255, 0.45);")

        text_layout.addWidget(self.name_label)
        text_layout.addWidget(self.path_label)
        layout.addLayout(text_layout, 1)

    def _load_or_request_thumbnail(self) -> None:
        if not self.thumb_label:
            return

        thumb_path = get_thumbnail_path(self.filepath)
        if os.path.exists(thumb_path):
            rounded = _load_fast_rounded_thumbnail(self.filepath, thumb_path)
            if rounded is not None:
                self.thumb_label.setPixmap(rounded)
                return

        self.thumb_label.setPixmap(create_placeholder_pixmap())

    def update_thumbnail(self, thumb_path: str) -> None:
        if self.thumb_label and os.path.exists(thumb_path):
            _ROUNDED_THUMB_CACHE.pop(thumb_path, None)
            rounded = _load_fast_rounded_thumbnail(self.filepath, thumb_path)
            if rounded is not None:
                self.thumb_label.setPixmap(rounded)


class HistoryPanel(SimpleCardWidget):  # type: ignore[misc]
    file_selected = pyqtSignal(str)

    def __init__(
        self,
        parent: QFrame | None = None,
        db_path: str = DB_PATH,
        lazy: bool = False,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("History")
        self._db_path = db_path
        self._all_paths: list[str] = []
        self._rendered_signature: tuple[tuple[str, ...], bool] | None = None

        self.list_widget = ListWidget()
        self.list_widget.itemDoubleClicked.connect(self._on_item_double_clicked)
        self.list_widget.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.list_widget.customContextMenuRequested.connect(self._show_context_menu)

        title = TitleLabel("Recent Files")
        title.setAlignment(Qt.AlignmentFlag.AlignLeft)

        subtitle = BodyLabel("Double click a file to play it again, or right-click to manage")
        subtitle.setStyleSheet("color: rgba(255, 255, 255, 0.5);")

        toolbar_layout = QHBoxLayout()
        toolbar_layout.setContentsMargins(0, 4, 0, 4)
        toolbar_layout.setSpacing(10)

        self.search_edit = SearchLineEdit(self)
        self.search_edit.setPlaceholderText("Search history...")
        self.search_edit.textChanged.connect(self._apply_filter)

        self.btn_clear = PushButton(FluentIcon.DELETE, "Clear History", self)
        self.btn_clear.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_clear.setEnabled(False)
        self.btn_clear.clicked.connect(self._on_clear_history)

        toolbar_layout.addWidget(self.search_edit, 1)
        toolbar_layout.addWidget(self.btn_clear)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(8)
        layout.addWidget(title)
        layout.addWidget(subtitle)
        layout.addLayout(toolbar_layout)
        layout.addWidget(self.list_widget)

        self._item_widgets: dict[str, HistoryItemWidget] = {}

        get_thumbnail_manager().thumbnail_ready.connect(self._on_thumbnail_ready)

        if not lazy:
            self.reload_history()

    def invalidate(self) -> None:
        """Mark history dirty so the next tab switch refreshes from SQLite."""
        self._rendered_signature = None

    def visible_count(self) -> int:
        count = 0
        for i in range(self.list_widget.count()):
            item = self.list_widget.item(i)
            if item is not None and not item.isHidden():
                count += 1
        return count

    def reload_history(self) -> None:
        self._all_paths = get_history(db_path=self._db_path)
        self.btn_clear.setEnabled(bool(self._all_paths))

        config = load_config()
        show_thumb = config.show_history_thumbnails
        sig = (tuple(self._all_paths), show_thumb)

        if sig != self._rendered_signature:
            self._rendered_signature = sig
            self.list_widget.setUpdatesEnabled(False)
            try:
                self.list_widget.clear()
                self._item_widgets.clear()
                item_h = 68 if show_thumb else 46
                for path in self._all_paths:
                    item = QListWidgetItem(self.list_widget)
                    item.setData(Qt.ItemDataRole.UserRole, path)
                    item.setSizeHint(QSize(0, item_h))

                    w = HistoryItemWidget(path, show_thumbnail=show_thumb)
                    self._item_widgets[os.path.normpath(path)] = w
                    self.list_widget.setItemWidget(item, w)
            finally:
                self.list_widget.setUpdatesEnabled(True)

        self._apply_filter(self.search_edit.text())

    def _apply_filter(self, query: str) -> None:
        needle = query.strip().lower()
        for i in range(self.list_widget.count()):
            item = self.list_widget.item(i)
            if item is None:
                continue
            path = str(item.data(Qt.ItemDataRole.UserRole) or "")
            item.setHidden(bool(needle and needle not in path.lower()))

    def _show_context_menu(self, pos: QPoint) -> None:
        item = self.list_widget.itemAt(pos)
        if item is None:
            return
        path = item.data(Qt.ItemDataRole.UserRole)
        if not path:
            return

        menu = RoundMenu(parent=self)
        play_action = Action(FluentIcon.PLAY, "Play", self)
        play_action.triggered.connect(lambda: self.file_selected.emit(path))
        menu.addAction(play_action)

        remove_action = Action(FluentIcon.DELETE, "Remove from history", self)
        remove_action.triggered.connect(lambda: self._remove_item(path))
        menu.addAction(remove_action)

        viewport = self.list_widget.viewport()
        global_pos = (
            viewport.mapToGlobal(pos)
            if viewport is not None
            else self.list_widget.mapToGlobal(pos)
        )
        menu.exec(global_pos)

    def _remove_item(self, path: str) -> None:
        remove_from_history(path, db_path=self._db_path)
        self._rendered_signature = None
        self.reload_history()

    def _on_clear_history(self) -> None:
        clear_history(db_path=self._db_path)
        self._rendered_signature = None
        self.reload_history()

    def _on_thumbnail_ready(self, video_path: str, thumb_path: str) -> None:
        norm = os.path.normpath(video_path)
        if norm in self._item_widgets:
            self._item_widgets[norm].update_thumbnail(thumb_path)

    def _on_item_double_clicked(self, item: QListWidgetItem) -> None:
        path = item.data(Qt.ItemDataRole.UserRole)
        if path:
            self.file_selected.emit(path)
