import os
import sys
import tempfile
import time

from PyQt6.QtCore import QEvent, QObject, QPoint, QSize, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import (
    QCloseEvent,
    QCursor,
    QDragEnterEvent,
    QDropEvent,
    QIcon,
    QKeyEvent,
    QKeySequence,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPixmap,
    QResizeEvent,
    QShortcut,
)
from PyQt6.QtWidgets import (
    QApplication,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QVBoxLayout,
    QWidget,
)
from qfluentwidgets import (
    Action,
    FluentWindow,
    InfoBar,
    InfoBarPosition,
    MenuAnimationType,
    NavigationItemPosition,
    RoundMenu,
    SimpleCardWidget,
)
from qfluentwidgets import (
    FluentIcon as FIF,
)

from core.config import Config, load_config, save_config
from core.media_properties import get_media_properties
from core.mixer import build_lavfi_complex
from core.perf import log_perf
from core.player_interface import PlayerInterface
from core.preview_generator import PreviewGenerator
from core.types import MixSelection
from db.history import add_to_history
from ui.components.history_panel import HistoryPanel
from ui.components.player_controls import PlayerControls
from ui.components.properties_dialog import PropertiesDialog
from ui.components.timeline_preview import TimelinePreview
from ui.components.tracks_panel import TracksPanel
from ui.components.volume_indicator import VolumeIndicator
from ui.player_widget import PlayerWidget

_ICON_CACHE: dict[str, QIcon] = {}


def get_round_icon(image_path: str) -> QIcon:
    if not os.path.isabs(image_path):
        if getattr(sys, "frozen", False):
            base_dir = getattr(sys, "_MEIPASS", os.path.dirname(sys.executable))
        else:
            base_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
        image_path = os.path.join(base_dir, image_path)

    cached = _ICON_CACHE.get(image_path)
    if cached is not None:
        return cached

    img = QPixmap(image_path)
    if img.isNull():
        empty_icon = QIcon()
        _ICON_CACHE[image_path] = empty_icon
        return empty_icon

    size = min(img.width(), img.height())
    img = img.copy((img.width() - size) // 2, (img.height() - size) // 2, size, size)
    target_size = min(size, 256)
    if size > target_size:
        img = img.scaled(
            target_size,
            target_size,
            Qt.AspectRatioMode.IgnoreAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )

    out_pix = QPixmap(target_size, target_size)
    out_pix.fill(Qt.GlobalColor.transparent)

    painter = QPainter(out_pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    path = QPainterPath()
    path.addEllipse(0, 0, target_size, target_size)
    painter.setClipPath(path)
    painter.drawPixmap(0, 0, img)
    painter.end()

    icon = QIcon(out_pix)
    _ICON_CACHE[image_path] = icon
    return icon

class VideoTitleLabel(QLabel):
    """Centered, elided label for displaying current video filename in the title bar."""
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._full_text = ""
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setStyleSheet(
            "QLabel { color: rgba(255, 255, 255, 0.85); "
            "font-size: 13px; font-weight: 500; background: transparent; }"
        )

    def setText(self, text: str | None) -> None:
        self._full_text = text or ""
        self.updateGeometry()
        self._update_text()

    def full_text(self) -> str:
        return self._full_text

    def sizeHint(self) -> QSize:
        if not self._full_text:
            return QSize(0, 48)
        fm = self.fontMetrics()
        w = min(650, fm.horizontalAdvance(self._full_text) + 20)
        return QSize(w, 48)

    def resizeEvent(self, event: QResizeEvent | None) -> None:
        super().resizeEvent(event)
        self._update_text()

    def _update_text(self) -> None:
        if not self._full_text:
            super().setText("")
            return
        fm = self.fontMetrics()
        w = max(50, self.width() - 10)
        super().setText(fm.elidedText(self._full_text, Qt.TextElideMode.ElideMiddle, w))

class WindowEdgeResizer(QObject):
    """Provides native edge and corner window resizing via Qt's startSystemResize."""
    BORDER_SIZE = 10

    def __init__(
        self,
        window: QWidget,
        on_key_press: object = None,
        on_window_deactivate: object = None,
    ) -> None:
        super().__init__(window)
        self.window = window
        self._cursor_active = False
        self._on_key_press = on_key_press
        self._on_window_deactivate = on_window_deactivate

    def get_edges(self, global_pos: QPoint) -> tuple[Qt.Edge | None, Qt.CursorShape | None]:
        if not self.window.isVisible() or self.window.isFullScreen() or self.window.isMaximized():
            return None, None

        geo = self.window.geometry()
        x = global_pos.x() - geo.x()
        y = global_pos.y() - geo.y()
        w = geo.width()
        h = geo.height()
        b = self.BORDER_SIZE

        if x < 0 or x > w or y < 0 or y > h:
            return None, None

        left = (x <= b)
        right = (x >= w - b)
        top = (y <= 4)
        bottom = (y >= h - b)

        # Do not block close/min/max buttons in top-right
        if top and x >= w - 140:
            top = False

        if left and top:
            return (Qt.Edge.LeftEdge | Qt.Edge.TopEdge), Qt.CursorShape.SizeFDiagCursor
        if right and bottom:
            return (Qt.Edge.RightEdge | Qt.Edge.BottomEdge), Qt.CursorShape.SizeFDiagCursor
        if right and top:
            return (Qt.Edge.RightEdge | Qt.Edge.TopEdge), Qt.CursorShape.SizeBDiagCursor
        if left and bottom:
            return (Qt.Edge.LeftEdge | Qt.Edge.BottomEdge), Qt.CursorShape.SizeBDiagCursor
        if left:
            return Qt.Edge.LeftEdge, Qt.CursorShape.SizeHorCursor
        if right:
            return Qt.Edge.RightEdge, Qt.CursorShape.SizeHorCursor
        if top:
            return Qt.Edge.TopEdge, Qt.CursorShape.SizeVerCursor
        if bottom:
            return Qt.Edge.BottomEdge, Qt.CursorShape.SizeVerCursor

        return None, None

    def eventFilter(self, watched: QObject | None, event: QEvent | None) -> bool:
        if event is None:
            return False

        t = event.type()
        if t == QEvent.Type.KeyPress:
            if callable(self._on_key_press) and isinstance(event, QKeyEvent):
                return bool(self._on_key_press(watched, event))
            return False

        if t not in (
            QEvent.Type.MouseMove,
            QEvent.Type.MouseButtonPress,
            QEvent.Type.Leave,
            QEvent.Type.WindowDeactivate,
        ):
            return False

        if t in (QEvent.Type.Leave, QEvent.Type.WindowDeactivate):
            if self._cursor_active:
                QApplication.restoreOverrideCursor()
                self._cursor_active = False
            if (
                t == QEvent.Type.WindowDeactivate
                and watched is self.window
                and callable(self._on_window_deactivate)
            ):
                self._on_window_deactivate()
            return False

        if t == QEvent.Type.MouseMove:
            if (
                self.window.isFullScreen()
                or self.window.isMaximized()
                or not self.window.isVisible()
            ):
                if self._cursor_active:
                    QApplication.restoreOverrideCursor()
                    self._cursor_active = False
                return False
            pos = QCursor.pos()
            edges, cursor = self.get_edges(pos)
            if cursor:
                if not self._cursor_active:
                    QApplication.setOverrideCursor(cursor)
                    self._cursor_active = True
                else:
                    QApplication.changeOverrideCursor(cursor)
            elif self._cursor_active:
                QApplication.restoreOverrideCursor()
                self._cursor_active = False

        elif t == QEvent.Type.MouseButtonPress:
            if (
                not self.window.isFullScreen()
                and not self.window.isMaximized()
                and isinstance(event, QMouseEvent)
                and event.button() == Qt.MouseButton.LeftButton
            ):
                pos = QCursor.pos()
                edges, _ = self.get_edges(pos)
                if edges:
                    if self._cursor_active:
                        QApplication.restoreOverrideCursor()
                        self._cursor_active = False
                    handle = self.window.windowHandle()
                    if handle:
                        handle.startSystemResize(edges)
                        return True

        return False


class PlayerBridge(QObject):
    """Thread-safe Qt signal bridge from libmpv's background thread to the main GUI thread."""
    aspect_changed = pyqtSignal(float)
    tracks_changed = pyqtSignal(list)
    screenshot_captured = pyqtSignal(str, str, bool)


class MainWindow(FluentWindow):  # type: ignore
    def __init__(self, initial_file: str | None = None) -> None:
        super().__init__()
        self.setAcceptDrops(True)
        self._initial_file = initial_file
        self.config: Config = load_config()
        self._config_dirty = False
        self._last_mix_apply_ts = 0.0
        self._pending_lavfi: str | None = None
        self._was_maximized_before_fs = False
        self._player_bridge = PlayerBridge(self)
        self._player_bridge.aspect_changed.connect(lambda _: self._update_blanket_fill())
        self._player_bridge.tracks_changed.connect(self.tracks_panel_set_tracks_slot)
        self._player_bridge.screenshot_captured.connect(self._on_raw_screenshot_captured)
        self.setWindowTitle("Frostplay")
        app_icon = get_round_icon("img/Frostplay_logo.png")
        self.setWindowIcon(app_icon)


        # Configure the title bar icon (round logo placed at top-left)
        self.titleBar.hBoxLayout.insertSpacing(0, 12)
        self.titleBar.iconLabel.setFixedSize(22, 22)
        self.titleBar.iconLabel.setPixmap(app_icon.pixmap(22, 22))
        self.titleBar.iconLabel.show()

        # Disconnect auto-sync of window title to titleLabel so 'Frostplay' stays next to the logo
        try:
            self.windowTitleChanged.disconnect(self.titleBar.setTitle)
        except Exception:
            pass

        # Compensate spacing so title label is mathematically centered
        self.titleBar.hBoxLayout.insertSpacing(3, 37)

        # Centered video title in the TitleBar
        self.video_title_label = VideoTitleLabel(self.titleBar)
        self.titleBar.hBoxLayout.insertWidget(
            5, self.video_title_label, 0, Qt.AlignmentFlag.AlignCenter
        )
        self.titleBar.hBoxLayout.insertStretch(6, 1)

        self._current_filepath: str | None = None
        self.prop_shortcut = QShortcut(QKeySequence("Ctrl+I"), self)
        self.prop_shortcut.activated.connect(self._show_properties_dialog)


        # Set border width for frameless hit test
        self.BORDER_WIDTH = 10

        # Install native system edge and corner resizer for 100% reliable mouse resizing
        self._resizer = WindowEdgeResizer(
            self,
            on_key_press=self._handle_global_key_press,
            on_window_deactivate=self._on_window_deactivated,
        )
        app_inst = QApplication.instance()
        if app_inst:
            app_inst.installEventFilter(self._resizer)

        self.resize(1000, 700)

        # Center the window
        desktop = QApplication.primaryScreen()
        if desktop:
            geom = desktop.availableGeometry()
            w, h = geom.width(), geom.height()
            self.move(w // 2 - self.width() // 2, h // 2 - self.height() // 2)

        self.player: PlayerInterface | None = None
        self._mpv_initialized = False

        # Native window (mpv) cannot be animated/faded properly by Qt,
        # so we disable the interface transition animation.
        self.stackedWidget.setAnimationEnabled(False)
        self.stackedWidget.setStyleSheet(
            "QStackedWidget { border: none; border-radius: 0px; background-color: transparent; }"
        )

        self._blanket_fill_timer = QTimer(self)
        self._blanket_fill_timer.setSingleShot(True)
        self._blanket_fill_timer.setInterval(120)
        self._blanket_fill_timer.timeout.connect(self._update_blanket_fill)

        self._nav_repaint_timer = QTimer(self)
        self._nav_repaint_timer.setSingleShot(True)
        self._nav_repaint_timer.setInterval(50)
        self._nav_repaint_timer.timeout.connect(self._repaint_chrome)

        self._config_save_timer = QTimer(self)
        self._config_save_timer.setSingleShot(True)
        self._config_save_timer.setInterval(400)
        self._config_save_timer.timeout.connect(self._flush_config_save)

        self._mix_apply_timer = QTimer(self)
        self._mix_apply_timer.setSingleShot(True)
        self._mix_apply_timer.setInterval(35)
        self._mix_apply_timer.timeout.connect(self._apply_pending_mix)

        self.preview_generator = PreviewGenerator(self)
        self.preview_generator.frame_available.connect(self._on_preview_frame_available)
        self.timeline_preview = TimelinePreview(self)

        self._init_navigation()
        self._init_shortcuts()

        # Playback state timer runs only while a media file is open
        self.timer = QTimer(self)
        self.timer.setInterval(500)
        self.timer.timeout.connect(self._update_player_state)

    def _init_shortcuts(self) -> None:
        self.shortcut_esc = QShortcut(QKeySequence(Qt.Key.Key_Escape), self)
        self.shortcut_esc.activated.connect(self._exit_fullscreen)

    def _can_handle_player_hotkey(self) -> bool:
        if QApplication.activeModalWidget() is not None:
            return False
        focused = QApplication.focusWidget()
        if isinstance(focused, QLineEdit):
            return False
        return self.isFullScreen() or self.stackedWidget.currentWidget() is self.player_frame

    def _handle_global_key_press(self, watched: QObject | None, event: QKeyEvent) -> bool:
        # Only process bare keys (no Ctrl/Alt/Meta modifiers) once per key event
        if event.modifiers() != Qt.KeyboardModifier.NoModifier:
            return False
        if watched is not None and not isinstance(watched, QWidget):
            return False
        if isinstance(watched, QWidget) and watched.window() is not self:
            return False
        if not self._can_handle_player_hotkey():
            return False

        key = event.key()
        if key in (Qt.Key.Key_Space, Qt.Key.Key_F, Qt.Key.Key_C):
            if event.isAutoRepeat():
                return True
        if key == Qt.Key.Key_Space:
            self._on_play_pause()
            return True
        if key == Qt.Key.Key_Left:
            self._on_seek_left()
            return True
        if key == Qt.Key.Key_Right:
            self._on_seek_right()
            return True
        if key == Qt.Key.Key_F:
            self._toggle_fullscreen()
            return True
        if key == Qt.Key.Key_C:
            self._toggle_crop()
            return True
        return False

    def _on_window_deactivated(self) -> None:
        if hasattr(self, "timeline_preview"):
            self.timeline_preview.hide()

    def tracks_panel_set_tracks_slot(self, tracks: list[ object ]) -> None:
        if hasattr(self, "tracks_panel"):
            from core.types import Track
            typed_tracks = [t for t in tracks if isinstance(t, Track)]
            self.tracks_panel.set_tracks(typed_tracks)

    def _init_navigation(self) -> None:
        # --- Player page ---
        self.player_frame = QFrame()
        self.player_frame.setObjectName("Player")

        main_layout = QHBoxLayout(self.player_frame)
        main_layout.setContentsMargins(10, 10, 10, 10)
        main_layout.setSpacing(0)

        self.player_container = SimpleCardWidget(self.player_frame)
        self.player_container.setObjectName("PlayerContainer")

        container_layout = QVBoxLayout(self.player_container)
        container_layout.setContentsMargins(10, 10, 10, 10)
        container_layout.setSpacing(5)

        self.player_widget = PlayerWidget(self.player_container)
        self.player_widget.clicked.connect(self._on_play_pause)
        self.player_widget.doubleClicked.connect(self._toggle_fullscreen)
        self.player_widget.open_requested.connect(self._on_open_video)
        self.player_widget.file_dropped.connect(self._open_file)
        self.player_widget.wheel_scrolled.connect(self._on_player_wheel_scrolled)
        container_layout.addWidget(self.player_widget, stretch=1)

        self.controls = PlayerControls(self.player_container)
        self.controls.play_pause_clicked.connect(self._on_play_pause)
        self.controls.seek_requested.connect(self._on_seek)
        self.controls.open_requested.connect(self._on_open_video)
        self.controls.close_requested.connect(self._on_close_video)
        self.controls.btn_tracks.clicked.connect(self._show_tracks_menu)
        self.controls.btn_more.clicked.connect(self._show_more_menu)
        self.controls.slider_hover_moved.connect(self._on_timeline_hover_moved)
        self.controls.slider_hover_left.connect(self._on_timeline_hover_left)
        container_layout.addWidget(self.controls)

        main_layout.addWidget(self.player_container, stretch=1)

        # Tracks menu (popup)
        self.tracks_panel = TracksPanel(self)
        self.tracks_panel.mix_changed.connect(self._on_mix_changed)
        self.tracks_panel.master_volume_changed.connect(self._on_master_volume_changed)

        # Volume OSD indicator (top-right of player)
        self.volume_indicator = VolumeIndicator(self)


        self.addSubInterface(
            self.player_frame,
            FIF.PLAY,
            "Player",
            position=NavigationItemPosition.TOP,
        )

        # --- History page ---
        self.history_frame = QFrame()
        self.history_frame.setObjectName("HistoryFrame")
        history_layout = QVBoxLayout(self.history_frame)
        history_layout.setContentsMargins(10, 10, 10, 10)
        history_layout.setSpacing(0)

        self.history_panel = HistoryPanel(self.history_frame, lazy=True)
        history_layout.addWidget(self.history_panel)

        self.history_panel.file_selected.connect(
            self._on_history_file_selected
        )
        self.addSubInterface(
            self.history_frame,
            FIF.HISTORY,
            "History",
            position=NavigationItemPosition.TOP,
        )

        self.settings_frame = QFrame()
        self.settings_frame.setObjectName("SettingsFrame")
        settings_layout = QVBoxLayout(self.settings_frame)
        settings_layout.setContentsMargins(10, 10, 10, 10)
        settings_layout.setSpacing(0)

        from ui.components.settings_panel import SettingsPanel
        self.settings_panel = SettingsPanel(self.settings_frame, config=self.config)
        settings_layout.addWidget(self.settings_panel)

        self.settings_panel.history_preview_changed.connect(
            lambda _: self.history_panel.reload_history()
        )
        self.settings_panel.volume_boost_changed.connect(self.tracks_panel.set_allow_volume_200)
        self.settings_panel.blanket_fill_changed.connect(self._on_blanket_fill_changed)
        self.tracks_panel.set_allow_volume_200(self.settings_panel.config.allow_volume_200)

        # Restore persisted track levels and master volume
        saved_states: dict[int, tuple[int, bool]] = {}
        for k, v in self.settings_panel.config.track_settings.items():
            try:
                saved_states[int(k)] = (int(v["volume"]), bool(v["enabled"]))
            except (KeyError, ValueError, TypeError):
                continue
        self.tracks_panel.load_saved_states(saved_states)
        max_vol = 200 if self.settings_panel.config.allow_volume_200 else 100
        restored_master = max(0, min(max_vol, self.settings_panel.config.master_volume))
        self.tracks_panel.master_vol_slider.setValue(restored_master)

        self.addSubInterface(
            self.settings_frame,
            FIF.SETTING,
            "Settings",
            position=NavigationItemPosition.BOTTOM,
        )
        # Hide top menu and back buttons as requested
        self.navigationInterface.setMenuButtonVisible(False)
        self.navigationInterface.setReturnButtonVisible(False)

        # Shift navigation items down so they start below the TitleBar
        self.navigationInterface.panel.topLayout.insertSpacing(0, 48)

        # Visually center buttons: shift right to compensate for the 3px left indicator
        self.navigationInterface.panel.topLayout.setContentsMargins(7, 0, 1, 0)
        self.navigationInterface.panel.bottomLayout.setContentsMargins(7, 0, 1, 0)

        # Prevent the navigation panel from auto-expanding
        self.navigationInterface.setMinimumExpandWidth(99999)


        # Add visual separator between sidebar and content
        b_border = "border-left: 1px solid rgba(255, 255, 255, 0.08);"
        self.player_frame.setStyleSheet(f"QFrame#Player {{ {b_border} }}")
        self.history_frame.setStyleSheet(f"QFrame#HistoryFrame {{ {b_border} }}")
        self.settings_frame.setStyleSheet(f"QFrame#SettingsFrame {{ {b_border} }}")

        self.stackedWidget.currentChanged.connect(self._on_stack_current_changed)

    def _on_stack_current_changed(self, index: int) -> None:
        if hasattr(self, "history_frame") and hasattr(self, "history_panel"):
            if self.stackedWidget.widget(index) is self.history_frame:
                self.history_panel.reload_history()

    def _repaint_chrome(self) -> None:
        if hasattr(self, "navigationInterface"):
            self.navigationInterface.update()
        self.update()

    def _schedule_config_save(self) -> None:
        self._config_dirty = True
        self._config_save_timer.start()

    def _flush_config_save(self) -> None:
        if self._config_dirty:
            self._config_dirty = False
            try:
                save_config(self.config)
            except OSError:
                pass

    def resizeEvent(self, e: "QResizeEvent | None") -> None:
        super().resizeEvent(e)
        self.titleBar.move(0, 0)
        self.titleBar.resize(self.width(), self.titleBar.height())
        self.titleBar.raise_()
        if hasattr(self, "_nav_repaint_timer"):
            self._nav_repaint_timer.start()
        if hasattr(self, "volume_indicator") and self.volume_indicator.isVisible():
            vol = self.tracks_panel.master_vol_slider.value()
            self.volume_indicator.show_volume(vol, self.player_widget)
        if hasattr(self, "_blanket_fill_timer") and self.config.blanket_fill:
            self._blanket_fill_timer.start()



    # -- MPV lifecycle --------------------------------------------------

    def showEvent(self, event: "QShowEvent") -> None:  # type: ignore[name-defined]  # noqa: F821
        super().showEvent(event)
        if not self._mpv_initialized:
            self._mpv_initialized = True
            QTimer.singleShot(0, self._init_mpv)

    def _init_mpv(self) -> None:
        try:
            from core.player import MpvPlayer
        except (OSError, ImportError):
            self._show_error(
                "Playback Engine Unavailable",
                "mpv-2.dll could not be loaded. Run setup_binaries.py or place mpv-2.dll "
                "in the application folder.",
            )
            return
        if self.player is None:
            try:
                self.player = MpvPlayer(
                    wid=int(self.player_widget.winId())
                )
            except Exception as exc:
                self._show_error("Playback Engine Error", str(exc))
                return
            self.player.set_aspect_ratio_callback(
                self._player_bridge.aspect_changed.emit
            )
            if hasattr(self.player, "set_tracks_callback"):
                self.player.set_tracks_callback(
                    self._player_bridge.tracks_changed.emit
                )
            self.player.set_volume(self.tracks_panel.master_vol_slider.value())
            if self.config.blanket_fill:
                self.player.set_blanket_fill(
                    self.player_widget.width(),
                    self.player_widget.height(),
                    True,
                )
            if self._initial_file and os.path.isfile(self._initial_file):
                init_path = self._initial_file
                self._initial_file = None
                QTimer.singleShot(100, lambda: self.open_file(init_path))

    def _show_error(self, title: str, content: str) -> None:
        InfoBar.error(
            title=title,
            content=content,
            orient=Qt.Orientation.Horizontal,
            isClosable=True,
            position=InfoBarPosition.TOP_RIGHT,
            duration=5000,
            parent=self,
        )


    def changeEvent(self, event: QEvent | None) -> None:
        if event is not None and event.type() == QEvent.Type.WindowStateChange:
            if self.isMinimized():
                if hasattr(self, "timer") and self.timer.isActive():
                    self.timer.stop()
                if hasattr(self, "volume_indicator"):
                    self.volume_indicator.hide()
                if hasattr(self, "tracks_panel"):
                    self.tracks_panel.hide()
                if hasattr(self, "timeline_preview"):
                    self.timeline_preview.hide()
            elif self._current_filepath and hasattr(self, "timer") and not self.timer.isActive():
                self.timer.start()
        super().changeEvent(event)

    def closeEvent(self, e: "QCloseEvent | None") -> None:
        if hasattr(self, "_config_save_timer"):
            self._config_save_timer.stop()
        self._flush_config_save()
        if hasattr(self, "_mix_apply_timer"):
            self._mix_apply_timer.stop()
        if hasattr(self, "_resizer"):
            app_inst = QApplication.instance()
            if app_inst:
                app_inst.removeEventFilter(self._resizer)
        if hasattr(self, "timer") and self.timer.isActive():
            self.timer.stop()
        if hasattr(self, "volume_indicator"):
            self.volume_indicator.close()
        if hasattr(self, "tracks_panel"):
            self.tracks_panel.close()
        if hasattr(self, "timeline_preview"):
            self.timeline_preview.close()
        if hasattr(self, "preview_generator"):
            self.preview_generator.close()
        from core.thumbnail import get_thumbnail_manager
        get_thumbnail_manager().shutdown()
        if self.player:
            try:
                self.player.destroy()
            except Exception:
                pass
            self.player = None
        super().closeEvent(e)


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
                            self.open_file(filepath)
                            event.acceptProposedAction()
                            break

    # -- Slots ----------------------------------------------------------

    def open_file(self, filepath: str) -> None:
        """Public method to open and play a video file, switching view to player."""
        if not self.player:
            self._initial_file = filepath
            return
        self._open_file(filepath)

    def _open_file(self, filepath: str) -> None:
        if not self.player:
            self._show_error(
                "Playback Engine Unavailable",
                "Cannot open video because the playback engine is not initialized.",
            )
            return
        if not os.path.isfile(filepath):
            self._show_error(
                "File Not Found",
                f"The file no longer exists: {os.path.basename(filepath)}",
            )
            return
        log_perf("OPEN", f"Start _open_file: {filepath}")
        # Immediately switch view to player and hide sidebar for instant responsiveness
        self.stackedWidget.setCurrentWidget(self.player_frame)
        self.navigationInterface.hide()

        self._current_filepath = filepath
        filename = os.path.basename(filepath)
        self.video_title_label.setText(filename)
        self.setWindowTitle(f"Frostplay - {filename}")
        self.player_widget.hide_placeholder()

        log_perf("OPEN", "Calling player.open()")
        try:
            self.player.open(filepath)
        except Exception as exc:
            self._show_error("Failed to Open Media", str(exc))
            self._on_close_video()
            return
        log_perf("OPEN", "player.open() returned")

        self.preview_generator.load_video(filepath)
        tracks = self.player.get_tracks()
        if tracks:
            self.tracks_panel.set_tracks(tracks)

        if not self.timer.isActive():
            self.timer.start()

        log_perf("OPEN", "Calling add_to_history()")
        add_to_history(filepath)
        self.history_panel.invalidate()
        log_perf("OPEN", "add_to_history() returned")

        QTimer.singleShot(1500, lambda: self._capture_active_thumbnail(filepath))
        if self.config.blanket_fill:
            QTimer.singleShot(150, self._update_blanket_fill)
        log_perf("OPEN", "Finished _open_file")


    def _show_tracks_menu(self) -> None:
        if self.tracks_panel.isHidden():
            if self.player:
                self.tracks_panel.set_tracks(self.player.get_tracks(), emit_if_unchanged=False)
            # Ensure the panel has calculated its final size before positioning

            self.tracks_panel.adjustSize()

            # Place in the bottom right, above the player controls, clamped to monitor bounds
            top_right_of_controls = self.controls.mapToGlobal(QPoint(self.controls.width(), 0))
            target_x = top_right_of_controls.x() - self.tracks_panel.width() - 10
            target_y = top_right_of_controls.y() - self.tracks_panel.height() - 10

            screen = self.screen() or QApplication.primaryScreen()
            if screen is not None:
                geo = screen.availableGeometry()
                target_x = max(
                    geo.left() + 8,
                    min(target_x, geo.right() - self.tracks_panel.width() - 8),
                )
                target_y = max(
                    geo.top() + 8,
                    min(target_y, geo.bottom() - self.tracks_panel.height() - 8),
                )

            self.tracks_panel.move(target_x, target_y)
            self.tracks_panel.show()
        else:
            self.tracks_panel.hide()

    def _show_more_menu(self) -> None:
        menu = RoundMenu(parent=self)

        # Properties action
        prop_action = Action(FIF.INFO, "Properties", self)
        prop_action.setShortcut("Ctrl+I")
        prop_action.triggered.connect(lambda: QTimer.singleShot(50, self._show_properties_dialog))
        menu.addAction(prop_action)

        menu.addSeparator()

        # Speed submenu
        speed_menu = RoundMenu("Speed", parent=menu)
        speed_menu.setIcon(FIF.SPEED_HIGH)
        current_speed = self.player.get_speed() if self.player else 1.0

        speeds = [
            (0.25, "0.25x"),
            (0.5, "0.5x"),
            (1.0, "1.0x (Normal)"),
            (1.25, "1.25x"),
            (1.5, "1.5x"),
            (2.0, "2.0x"),
        ]


        for s_val, s_label in speeds:
            act = Action(s_label, self)
            act.setCheckable(True)
            if abs(current_speed - s_val) < 0.05:
                act.setChecked(True)
            act.triggered.connect(lambda checked, s=s_val: self._set_speed(s))
            speed_menu.addAction(act)

        menu.addMenu(speed_menu)

        # Blanket fill toggle action
        blanket_act = Action(FIF.ZOOM, "Blanket Fill", self)
        blanket_act.setCheckable(True)
        blanket_act.setChecked(self.config.blanket_fill)
        blanket_act.triggered.connect(self._toggle_blanket_fill)
        menu.addAction(blanket_act)

        # Pop up smoothly above btn_more
        pos = self.controls.btn_more.mapToGlobal(QPoint(0, 0))
        menu.exec(pos, aniType=MenuAnimationType.PULL_UP)

    def _set_speed(self, speed: float) -> None:
        if self.player:
            self.player.set_speed(speed)

    def _show_properties_dialog(self) -> None:
        if not self._current_filepath:
            return
        props = get_media_properties(self._current_filepath, self.player)
        dlg = PropertiesDialog(props, self)
        dlg.exec()

    def _on_open_video(self) -> None:
        filepath, _ = QFileDialog.getOpenFileName(
            self,
            "Open Video",
            self.config.default_folder or "",
            "Video Files (*.mp4 *.mkv *.avi *.mov *.webm *.wmv *.flv *.ts);;All Files (*)",
        )
        if filepath:
            self._open_file(filepath)

    def _on_close_video(self) -> None:
        if self.isFullScreen():
            self._toggle_fullscreen()
        if self.timer.isActive():
            self.timer.stop()
        self._mix_apply_timer.stop()
        self._pending_lavfi = None
        self._current_filepath = None
        if self.player:
            self.player.close()
        self.video_title_label.setText("")
        self.setWindowTitle("Frostplay")
        self.player_widget.show_placeholder()
        self.controls.set_duration(0.0)
        self.controls.update_position(0.0)
        self.tracks_panel.set_tracks([])
        self.tracks_panel.hide()
        if hasattr(self, "timeline_preview"):
            self.timeline_preview.hide()
        if hasattr(self, "preview_generator"):
            self.preview_generator.close()

        # Show sidebar again
        self.navigationInterface.show()

    def _on_timeline_hover_moved(self, seconds: float, x_in_slider: int) -> None:
        if self._current_filepath and self.controls.slider.isEnabled():
            pix = self.preview_generator.get_preview(seconds)
            self.timeline_preview.set_preview(seconds, pix)
            self.timeline_preview.position_above(self.controls.slider, x_in_slider)

    def _on_timeline_hover_left(self) -> None:
        if hasattr(self, "timeline_preview"):
            self.timeline_preview.hide()

    def _on_preview_frame_available(self, sec: int, pixmap: QPixmap) -> None:
        if hasattr(self, "timeline_preview") and self.timeline_preview.isVisible():
            self.timeline_preview.update_pixmap_if_matching(sec, pixmap)

    def _on_history_file_selected(self, filepath: str) -> None:
        log_perf("HISTORY", f"User selected file: {filepath}")
        self.open_file(filepath)

    def _on_mix_changed(self, selections: list[MixSelection]) -> None:
        if selections:
            saved = self.tracks_panel.get_saved_states()
            self.config.track_settings = {
                str(idx): {"volume": vol, "enabled": en}
                for idx, (vol, en) in saved.items()
            }
            self._schedule_config_save()
        if not self.player:
            return
        lavfi_str = build_lavfi_complex(selections)
        now = time.monotonic()
        if now - self._last_mix_apply_ts >= 0.035:
            self._mix_apply_timer.stop()
            self._pending_lavfi = None
            self._last_mix_apply_ts = now
            self.player.set_mix(lavfi_str)
        else:
            self._pending_lavfi = lavfi_str
            if not self._mix_apply_timer.isActive():
                self._mix_apply_timer.start()

    def _apply_pending_mix(self) -> None:
        if self._pending_lavfi is not None and self.player is not None:
            lavfi_str = self._pending_lavfi
            self._pending_lavfi = None
            self._last_mix_apply_ts = time.monotonic()
            self.player.set_mix(lavfi_str)

    def _on_master_volume_changed(self, volume: int) -> None:
        if self.config.master_volume != volume:
            self.config.master_volume = volume
            self._schedule_config_save()
        if self.player:
            self.player.set_volume(volume)

    def _on_player_wheel_scrolled(self, delta: int) -> None:
        if not self.config.wheel_volume_control:
            return

        current_vol = self.tracks_panel.master_vol_slider.value()
        step = 5 if delta > 0 else -5
        max_vol = 200 if self.config.allow_volume_200 else 100
        new_vol = max(0, min(max_vol, current_vol + step))
        self.tracks_panel.master_vol_slider.setValue(new_vol)
        self.volume_indicator.show_volume(new_vol, self.player_widget)

    def _capture_active_thumbnail(self, filepath: str) -> None:
        if self._current_filepath != filepath or not self.player or not self.player.is_playing():
            return
        from core.thumbnail import get_thumbnail_path
        thumb_path = get_thumbnail_path(filepath)
        if os.path.exists(thumb_path):
            return
        mpv_obj = getattr(self.player, "mpv", None)
        if mpv_obj is None:
            return
        fd, raw_tmp = tempfile.mkstemp(prefix="fp_cap_", suffix=".jpg")
        os.close(fd)
        try:
            if hasattr(mpv_obj, "command_async"):
                def _on_captured(err: object = None, *_args: object) -> None:
                    self._player_bridge.screenshot_captured.emit(
                        filepath, raw_tmp, not bool(err)
                    )
                mpv_obj.command_async("screenshot-to-file", raw_tmp, "video", callback=_on_captured)
            else:
                mpv_obj.command("screenshot-to-file", raw_tmp, "video")
                self._on_raw_screenshot_captured(filepath, raw_tmp, True)
        except Exception:
            try:
                if os.path.exists(raw_tmp):
                    os.remove(raw_tmp)
            except OSError:
                pass

    def _on_raw_screenshot_captured(self, filepath: str, raw_tmp: str, ok: bool) -> None:
        if not ok or not os.path.exists(raw_tmp) or os.path.getsize(raw_tmp) == 0:
            try:
                if os.path.exists(raw_tmp):
                    os.remove(raw_tmp)
            except OSError:
                pass
            return
        from core.thumbnail import get_thumbnail_manager
        get_thumbnail_manager().finalize_raw_screenshot(filepath, raw_tmp)


    def _update_player_state(self) -> None:
        if self.player:
            try:
                pos = self.player.get_position()
                dur = self.player.get_duration()
                if dur > 0:
                    self.controls.set_duration(dur)
                self.controls.update_position(pos)
                self.controls.set_playing_state(self.player.is_playing())
            except Exception:
                # Catch shutdown errors if the timer fires while mpv is closing
                pass

    def _on_play_pause(self) -> None:
        if self.player:
            self.player.play_pause()
            self.controls.set_playing_state(self.player.is_playing())

    def _on_seek(self, value: float) -> None:
        if self.player:
            self.player.seek(value)

    def _on_seek_left(self) -> None:
        if not self.player or not self._current_filepath:
            return
        step = 10.0 if self.player.is_playing() else 1.0
        pos = self.player.get_position()
        target = max(0.0, pos - step)
        self._on_seek(target)
        self.controls.update_position(target)

    def _on_seek_right(self) -> None:
        if not self.player or not self._current_filepath:
            return
        step = 10.0 if self.player.is_playing() else 1.0
        pos = self.player.get_position()
        target = min(self.player.get_duration(), pos + step)
        self._on_seek(target)
        self.controls.update_position(target)

    def _toggle_crop(self) -> None:
        if not self.player:
            return
        # Toggle panscan in mpv to fill the screen (crop) or show black bars
        mpv_obj = getattr(self.player, "mpv", None)
        if mpv_obj is not None:
            current = float(getattr(mpv_obj, "panscan", 0.0) or 0.0)
            setattr(mpv_obj, "panscan", 0.0 if current > 0.5 else 1.0)

    def _exit_fullscreen(self) -> None:
        if self.isFullScreen():
            self._toggle_fullscreen()

    def _toggle_fullscreen(self) -> None:
        pf_layout = self.player_frame.layout()
        pc_layout = self.player_container.layout()
        if self.isFullScreen():
            if self._was_maximized_before_fs:
                self.showMaximized()
            else:
                self.showNormal()
            self.titleBar.show()
            if not self._current_filepath:
                self.navigationInterface.show()
            if pf_layout is not None:
                pf_layout.setContentsMargins(10, 10, 10, 10)
            self.player_frame.setStyleSheet(
                "QFrame#Player { border-left: 1px solid rgba(255, 255, 255, 0.08); }"
            )
            if pc_layout is not None:
                pc_layout.setContentsMargins(10, 10, 10, 10)
            self.player_container.setStyleSheet("")
        else:
            self._was_maximized_before_fs = self.isMaximized()
            self.showFullScreen()
            self.titleBar.hide()
            self.navigationInterface.hide()
            if pf_layout is not None:
                pf_layout.setContentsMargins(0, 0, 0, 0)
            self.player_frame.setStyleSheet("QFrame#Player { border-left: none; }")
            if pc_layout is not None:
                pc_layout.setContentsMargins(0, 0, 0, 0)
            self.player_container.setStyleSheet(
                "SimpleCardWidget#PlayerContainer { "
                "background-color: black; border-radius: 0px; border: none; }"
            )
        QTimer.singleShot(50, self._update_blanket_fill)

    def _update_blanket_fill(self) -> None:
        if self.player and self.config.blanket_fill:
            self.player.set_blanket_fill(
                self.player_widget.width(),
                self.player_widget.height(),
                True,
            )

    def _on_blanket_fill_changed(self, enabled: bool) -> None:
        if self.player:
            self.player.set_blanket_fill(
                self.player_widget.width(),
                self.player_widget.height(),
                enabled,
            )

    def _toggle_blanket_fill(self) -> None:
        new_val = not self.config.blanket_fill
        self.config.blanket_fill = new_val
        self._schedule_config_save()
        if hasattr(self, "settings_panel"):
            self.settings_panel.blanket_fill_checkbox.blockSignals(True)
            self.settings_panel.blanket_fill_checkbox.setChecked(new_val)
            self.settings_panel.blanket_fill_checkbox.blockSignals(False)
        self._on_blanket_fill_changed(new_val)
