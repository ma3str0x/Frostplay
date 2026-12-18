import os

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QDragEnterEvent, QDropEvent, QMouseEvent, QWheelEvent
from PyQt6.QtWidgets import QVBoxLayout, QWidget
from qfluentwidgets import BodyLabel, FluentIcon, IconWidget, TitleLabel


class PlayerWidget(QWidget):
    clicked = pyqtSignal()
    doubleClicked = pyqtSignal()
    open_requested = pyqtSignal()
    file_dropped = pyqtSignal(str)
    video_aspect_ratio_changed = pyqtSignal(float)
    wheel_scrolled = pyqtSignal(int)


    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("PlayerWidget")
        self.setStyleSheet("#PlayerWidget { background-color: transparent; }")
        self.setAcceptDrops(True)
        self._is_empty = True

        self.v_layout = QVBoxLayout(self)
        self.v_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.v_layout.setSpacing(16)

        self.icon_widget = IconWidget(FluentIcon.VIDEO)
        self.icon_widget.setFixedSize(64, 64)

        self.label = TitleLabel("Frostplay")
        self.label.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.sub_label = BodyLabel("Open a video file to start playing")
        self.sub_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.sub_label.setStyleSheet("color: rgba(255, 255, 255, 0.5);")

        self.v_layout.addWidget(self.icon_widget, 0, Qt.AlignmentFlag.AlignHCenter)
        self.v_layout.addWidget(self.label, 0, Qt.AlignmentFlag.AlignHCenter)
        self.v_layout.addWidget(self.sub_label, 0, Qt.AlignmentFlag.AlignHCenter)

    def hide_placeholder(self) -> None:
        self._is_empty = False
        self.setStyleSheet("#PlayerWidget { background-color: black; }")
        self.icon_widget.hide()
        self.label.hide()
        self.sub_label.hide()

    def show_placeholder(self) -> None:
        self._is_empty = True
        self.setStyleSheet("#PlayerWidget { background-color: transparent; }")
        self.icon_widget.show()
        self.label.show()
        self.sub_label.show()


    def mousePressEvent(self, event: QMouseEvent | None) -> None:
        if event is not None and event.button() == Qt.MouseButton.LeftButton:
            if self._is_empty:
                self.open_requested.emit()
            else:
                self.clicked.emit()
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event: QMouseEvent | None) -> None:
        if event is not None and event.button() == Qt.MouseButton.LeftButton:
            self.doubleClicked.emit()
        super().mouseDoubleClickEvent(event)

    def wheelEvent(self, event: QWheelEvent | None) -> None:
        if event is not None:
            delta = event.angleDelta().y()
            if delta != 0:
                self.wheel_scrolled.emit(delta)
                event.accept()
                return
        super().wheelEvent(event)


    def dragEnterEvent(self, event: QDragEnterEvent | None) -> None:
        if event is not None:
            mime = event.mimeData()
            if mime is not None and mime.hasUrls():
                if any(u.isLocalFile() and os.path.isfile(u.toLocalFile()) for u in mime.urls()):
                    event.acceptProposedAction()

    def dropEvent(self, event: QDropEvent | None) -> None:
        if event is not None:
            mime = event.mimeData()
            if mime is not None and mime.hasUrls():
                for url in mime.urls():
                    if url.isLocalFile():
                        filepath = url.toLocalFile()
                        if filepath and os.path.isfile(filepath):
                            self.file_dropped.emit(filepath)
                            event.acceptProposedAction()
                            break
