from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QMouseEvent
from PyQt6.QtWidgets import QHBoxLayout, QWidget
from qfluentwidgets import BodyLabel, FluentIcon, Slider, ToolButton


class ClickableSlider(Slider):  # type: ignore[misc]
    hover_moved = pyqtSignal(float, int)
    hover_left = pyqtSignal()

    def __init__(
        self, orientation: Qt.Orientation, parent: QWidget | None = None
    ) -> None:
        super().__init__(orientation, parent)
        self.setMouseTracking(True)

    def mousePressEvent(self, e: QMouseEvent | None) -> None:
        if not self.isEnabled():
            return
        super().mousePressEvent(e)
        if e is not None and e.button() == Qt.MouseButton.LeftButton and self.width() > 0:
            x_pos = max(0.0, min(float(e.position().x()), float(self.width())))
            val = self.minimum() + ((self.maximum() - self.minimum()) * x_pos) / self.width()
            self.setValue(int(val))
            self.sliderMoved.emit(self.value())

    def mouseMoveEvent(self, e: QMouseEvent | None) -> None:
        if e is not None and (e.buttons() & Qt.MouseButton.LeftButton):
            super().mouseMoveEvent(e)
        elif e is not None:
            e.accept()

        if e is not None and self.width() > 0 and self.maximum() > self.minimum():
            x_pos = max(0.0, min(float(e.position().x()), float(self.width())))
            fraction = x_pos / float(self.width())
            seconds = self.minimum() + (self.maximum() - self.minimum()) * fraction
            self.hover_moved.emit(float(seconds), int(x_pos))

    def leaveEvent(self, e: object) -> None:
        super().leaveEvent(e)
        self.hover_left.emit()


class PlayerControls(QWidget):
    play_pause_clicked = pyqtSignal()
    seek_requested = pyqtSignal(float)
    open_requested = pyqtSignal()
    close_requested = pyqtSignal()
    slider_hover_moved = pyqtSignal(float, int)
    slider_hover_left = pyqtSignal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedHeight(50)

        self.btn_play = ToolButton(FluentIcon.PLAY)
        self.btn_play.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_play.setEnabled(False)
        self.btn_play.clicked.connect(self.play_pause_clicked)

        self.slider = ClickableSlider(Qt.Orientation.Horizontal)
        self.slider.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.slider.setEnabled(False)
        self.slider.sliderMoved.connect(self._on_slider_moved)
        self.slider.hover_moved.connect(self.slider_hover_moved.emit)
        self.slider.hover_left.connect(self.slider_hover_left.emit)

        self.time_label = BodyLabel("00:00 / 00:00")

        self.btn_open = ToolButton(FluentIcon.FOLDER)
        self.btn_open.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_open.clicked.connect(self.open_requested)

        self.btn_tracks = ToolButton(FluentIcon.MUSIC)
        self.btn_tracks.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_tracks.setEnabled(False)

        self.btn_more = ToolButton(FluentIcon.MORE)
        self.btn_more.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_more.setEnabled(False)
        self.btn_more.setToolTip("More options")

        self.btn_close = ToolButton(FluentIcon.CLOSE)
        self.btn_close.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_close.setEnabled(False)
        self.btn_close.clicked.connect(self.close_requested)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(14, 10, 14, 14)
        layout.addWidget(self.btn_play)
        layout.addWidget(self.slider)
        layout.addWidget(self.time_label)
        layout.addWidget(self.btn_tracks)
        layout.addWidget(self.btn_more)
        layout.addWidget(self.btn_open)
        layout.addWidget(self.btn_close)

        self._duration = 0.0
        self._last_dur_int = -1
        self._last_pos_int = -1
        self._is_loaded = False
        self._last_playing: bool | None = None

    def set_duration(self, duration: float) -> None:
        self._duration = duration
        dur_int = max(0, int(duration))
        is_loaded = duration > 0

        if dur_int != self._last_dur_int:
            self._last_dur_int = dur_int
            self.slider.setRange(0, dur_int)

        if is_loaded != self._is_loaded:
            self._is_loaded = is_loaded
            self.slider.setEnabled(is_loaded)
            self.btn_play.setEnabled(is_loaded)
            self.btn_tracks.setEnabled(is_loaded)
            self.btn_more.setEnabled(is_loaded)
            self.btn_close.setEnabled(is_loaded)

    def update_position(self, position: float) -> None:
        pos_int = max(0, int(position))
        dur_int = max(0, int(self._duration))
        if not self.slider.isSliderDown() and self.slider.value() != pos_int:
            self.slider.setValue(pos_int)
        if pos_int != self._last_pos_int or dur_int != self._last_dur_int:
            self._last_pos_int = pos_int
            fmt_pos = self._format_time(position)
            fmt_dur = self._format_time(self._duration)
            self.time_label.setText(f"{fmt_pos} / {fmt_dur}")

    def set_playing_state(self, is_playing: bool) -> None:
        if is_playing == self._last_playing:
            return
        self._last_playing = is_playing
        icon = FluentIcon.PAUSE if is_playing else FluentIcon.PLAY
        self.btn_play.setIcon(icon)

    def _on_slider_moved(self, value: int) -> None:
        self.seek_requested.emit(float(value))

    def _format_time(self, seconds: float) -> str:
        total = max(0, int(seconds))
        hours = total // 3600
        mins = (total % 3600) // 60
        secs = total % 60
        if hours > 0:
            return f"{hours:02d}:{mins:02d}:{secs:02d}"
        return f"{mins:02d}:{secs:02d}"
