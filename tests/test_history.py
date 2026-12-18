from pathlib import Path
from typing import Any

from db.history import add_to_history, clear_history, get_history, remove_from_history
from db.schema import init_db
from ui.components.history_panel import HistoryPanel


def test_add_and_get_history(tmp_path: Path) -> None:
    db_path = str(tmp_path / "test.db")
    init_db(db_path)

    # Initially empty
    assert len(get_history(db_path=db_path)) == 0

    # Add items
    add_to_history("C:/movies/video1.mkv", db_path)
    add_to_history("C:/movies/video2.mp4", db_path)

    history = get_history(db_path=db_path)
    assert len(history) == 2
    assert history[0] == "C:/movies/video2.mp4"  # Most recent first
    assert history[1] == "C:/movies/video1.mkv"

    # Add video1 again to test grouping and ordering
    add_to_history("C:/movies/video1.mkv", db_path)

    history_updated = get_history(db_path=db_path)
    assert len(history_updated) == 2  # Grouped, unique items
    assert history_updated[0] == "C:/movies/video1.mkv"  # video1 is now most recent
    assert history_updated[1] == "C:/movies/video2.mp4"


def test_remove_and_clear_history(tmp_path: Path) -> None:
    db_path = str(tmp_path / "test_manage.db")
    init_db(db_path)

    add_to_history("C:/movies/a.mkv", db_path)
    add_to_history("C:/movies/b.mp4", db_path)
    add_to_history("C:/movies/a.mkv", db_path)

    remove_from_history("C:/movies/a.mkv", db_path)
    assert get_history(db_path=db_path) == ["C:/movies/b.mp4"]

    clear_history(db_path)
    assert get_history(db_path=db_path) == []


def test_history_panel_search_and_clear(qtbot: Any, tmp_path: Path) -> None:
    db_path = str(tmp_path / "test_panel.db")
    add_to_history("C:/videos/alpha_clip.mkv", db_path)
    add_to_history("C:/videos/beta_movie.mp4", db_path)

    panel = HistoryPanel(db_path=db_path)
    qtbot.addWidget(panel)

    assert panel.visible_count() == 2
    assert panel.btn_clear.isEnabled() is True

    panel.search_edit.setText("alpha")
    assert panel.visible_count() == 1

    panel.search_edit.setText("")
    assert panel.visible_count() == 2

    panel._on_clear_history()
    assert panel.visible_count() == 0
    assert panel.btn_clear.isEnabled() is False

    # Lazy initialization skips DB query until reload_history() is invoked
    add_to_history("C:/videos/gamma.mkv", db_path)
    lazy_panel = HistoryPanel(db_path=db_path, lazy=True)
    qtbot.addWidget(lazy_panel)
    assert lazy_panel.list_widget.count() == 0
    lazy_panel.reload_history()
    assert lazy_panel.visible_count() == 1
