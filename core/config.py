import json
import os
from dataclasses import asdict, dataclass, field, replace


def get_app_dir() -> str:
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    else:
        base = os.path.join(os.path.expanduser("~"), ".config")
    path = os.path.join(base, "Frostplay")
    os.makedirs(path, exist_ok=True)
    return path


CONFIG_PATH = os.path.join(get_app_dir(), "config.json")
DB_PATH = os.path.join(get_app_dir(), "mixer.db")


@dataclass
class Config:
    mpv_path: str | None = None
    ffmpeg_path: str | None = None
    default_folder: str | None = None
    show_history_thumbnails: bool = True
    wheel_volume_control: bool = True
    allow_volume_200: bool = False
    blanket_fill: bool = False
    master_volume: int = 100
    track_settings: dict[str, dict[str, int | bool]] = field(default_factory=dict)


_CONFIG_CACHE: dict[str, tuple[int, Config]] = {}


def _clone_config(cfg: Config) -> Config:
    return replace(
        cfg,
        track_settings={k: dict(v) for k, v in cfg.track_settings.items()},
    )


def _parse_track_settings(raw: object) -> dict[str, dict[str, int | bool]]:
    if not isinstance(raw, dict):
        return {}
    result: dict[str, dict[str, int | bool]] = {}
    for key, val in raw.items():
        if isinstance(val, dict):
            vol = val.get("volume", 100)
            enabled = val.get("enabled", True)
            if isinstance(vol, (int, float)) and isinstance(enabled, bool):
                clamped_vol = max(0, min(100, int(vol)))
                result[str(key)] = {"volume": clamped_vol, "enabled": enabled}
    return result


def load_config(config_path: str = CONFIG_PATH) -> Config:
    abs_path = os.path.abspath(config_path)
    try:
        st = os.stat(abs_path)
    except OSError:
        _CONFIG_CACHE.pop(abs_path, None)
        return Config()

    cached = _CONFIG_CACHE.get(abs_path)
    if cached is not None and cached[0] == st.st_mtime_ns:
        return _clone_config(cached[1])

    try:
        with open(abs_path, encoding="utf-8") as f:
            data = json.load(f)
    except (json.JSONDecodeError, OSError):
        return Config()

    if not isinstance(data, dict):
        return Config()

    raw_master = data.get("master_volume", 100)
    master_vol = int(raw_master) if isinstance(raw_master, (int, float)) else 100
    master_vol = max(0, min(200, master_vol))

    cfg = Config(
        mpv_path=data.get("mpv_path"),
        ffmpeg_path=data.get("ffmpeg_path"),
        default_folder=data.get("default_folder"),
        show_history_thumbnails=bool(data.get("show_history_thumbnails", True)),
        wheel_volume_control=bool(data.get("wheel_volume_control", True)),
        allow_volume_200=bool(data.get("allow_volume_200", False)),
        blanket_fill=bool(data.get("blanket_fill", False)),
        master_volume=master_vol,
        track_settings=_parse_track_settings(data.get("track_settings")),
    )
    _CONFIG_CACHE[abs_path] = (st.st_mtime_ns, _clone_config(cfg))
    return cfg


def save_config(config: Config, config_path: str = CONFIG_PATH) -> None:
    abs_path = os.path.abspath(config_path)
    os.makedirs(os.path.dirname(abs_path), exist_ok=True)
    tmp_path = f"{abs_path}.tmp"
    try:
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(asdict(config), f, indent=4)
        os.replace(tmp_path, abs_path)
    except OSError:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
        raise
    try:
        mtime_ns = os.stat(abs_path).st_mtime_ns
        _CONFIG_CACHE[abs_path] = (mtime_ns, _clone_config(config))
    except OSError:
        _CONFIG_CACHE.pop(abs_path, None)
