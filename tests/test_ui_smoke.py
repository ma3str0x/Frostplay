from pathlib import Path
from typing import Any

from core.config import Config, load_config, save_config
from ui.main_window import MainWindow


def test_main_window_creation(qtbot: Any) -> None:
    """Smoke test to ensure the main window can be created and doesn't crash."""
    # Note: qtbot automatically manages the application instance in pytest-qt
    window = MainWindow()
    qtbot.addWidget(window)
    assert window is not None
    assert window.windowTitle() == "Frostplay"


def test_config_roundtrip(tmp_path: Path) -> None:
    cfg_path = str(tmp_path / "config.json")
    cfg = Config(
        master_volume=140,
        track_settings={
            "1": {"volume": 45, "enabled": True},
            "2": {"volume": 80, "enabled": False},
        },
    )
    save_config(cfg, config_path=cfg_path)

    loaded = load_config(config_path=cfg_path)
    assert loaded.master_volume == 140
    assert loaded.track_settings["1"] == {"volume": 45, "enabled": True}
    assert loaded.track_settings["2"] == {"volume": 80, "enabled": False}


def test_player_controls_time_format_and_disabled_slider(qtbot: Any) -> None:
    from PyQt6.QtCore import QPointF, Qt
    from PyQt6.QtGui import QMouseEvent

    from ui.components.player_controls import PlayerControls

    controls = PlayerControls()
    qtbot.addWidget(controls)

    assert controls._format_time(-5.0) == "00:00"
    assert controls._format_time(65.0) == "01:05"
    assert controls._format_time(3661.0) == "01:01:01"

    # Disabled slider must ignore mouse clicks
    controls.slider.setRange(0, 100)
    controls.slider.setValue(0)
    controls.slider.resize(200, 30)
    assert controls.slider.isEnabled() is False

    click = QMouseEvent(
        QMouseEvent.Type.MouseButtonPress,
        QPointF(100.0, 15.0),
        Qt.MouseButton.LeftButton,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    controls.slider.mousePressEvent(click)
    assert controls.slider.value() == 0


def test_hotkeys_ignored_when_typing_in_search(qtbot: Any) -> None:
    window = MainWindow()
    qtbot.addWidget(window)
    window.show()

    # Switch to History page and focus SearchLineEdit
    window.stackedWidget.setCurrentWidget(window.history_frame)
    window.history_panel.search_edit.setFocus()

    qtbot.keyClicks(window.history_panel.search_edit, "fcb test")
    assert window.history_panel.search_edit.text() == "fcb test"
    assert window.isFullScreen() is False


def test_arrow_keys_step_1s_when_paused_and_10s_when_playing(qtbot: Any) -> None:
    from core.fake_player import FakePlayer
    from core.types import Track

    window = MainWindow()
    qtbot.addWidget(window)
    fake = FakePlayer(tracks=[Track(index=1, language="eng", codec="aac")])
    fake.current_position = 20.0
    window.player = fake
    window._current_filepath = "dummy.mkv"

    # Paused -> seek ±1s
    assert fake.is_playing() is False
    window._on_seek_right()
    assert fake.get_position() == 21.0
    window._on_seek_left()
    assert fake.get_position() == 20.0

    # Playing -> seek ±10s
    fake.play_pause()
    assert fake.is_playing() is True
    window._on_seek_right()
    assert fake.get_position() == 30.0
    window._on_seek_left()
    assert fake.get_position() == 20.0

