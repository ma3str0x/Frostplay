import os
from datetime import datetime

LOG_FILE = os.path.join(
    os.environ.get("LOCALAPPDATA", os.path.expanduser("~")),
    "Frostplay",
    "perf_debug.log",
)

PERF_DEBUG_ENABLED = os.environ.get("FROSTPLAY_DEBUG", "").lower() in ("1", "true", "yes")


def log_perf(tag: str, detail: str = "") -> None:
    if not PERF_DEBUG_ENABLED:
        return
    try:
        os.makedirs(os.path.dirname(LOG_FILE), exist_ok=True)
        ts = datetime.now().strftime("%H:%M:%S.%f")[:-3]
        msg = f"[{ts}] [{tag}] {detail}\n"
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(msg)
    except Exception:
        pass


def clear_perf_log() -> None:
    try:
        if os.path.exists(LOG_FILE):
            os.remove(LOG_FILE)
    except Exception:
        pass
