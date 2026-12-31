import json
import os
import secrets
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = Path(os.environ.get("MASAR_DATA", ROOT / "data"))


def _load_env_file():
    path = ROOT / ".env"
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip("\"'"))


_load_env_file()


def env(name, default=""):
    return os.environ.get(name) or default


ROUTING = env("ROUTING", "auto").lower()
GOOGLE_ROUTES_KEY = env("GOOGLE_ROUTES_KEY")
GOOGLE_BROWSER_KEY = env("GOOGLE_MAPS_BROWSER_KEY")
GOOGLE_TRAFFIC = env("GOOGLE_TRAFFIC", "0") == "1"
GOOGLE_REFRESH_MINUTES = float(env("GOOGLE_REFRESH_MINUTES", "0"))
OSRM_URL = env("OSRM_URL", "https://router.project-osrm.org").rstrip("/")
DEMO = env("DEMO", "1") == "1"

BUS_SPEED_KMH = 20      # average moving speed on campus; buses never plan faster
DWELL_SECONDS = 30      # doors, pulling in and out
BOARD_SECONDS = 2       # extra per person
MAX_WAIT_SECONDS = 600  # waits beyond this are heavily penalised


def pins():
    # random pins if not set
    driver, control = env("DRIVER_PIN"), env("CONTROL_PIN")
    if driver and control:
        return driver, control
    DATA.mkdir(parents=True, exist_ok=True)
    path = DATA / "pins.json"
    saved = json.loads(path.read_text()) if path.exists() else {}
    for name in ("driver", "control"):
        saved.setdefault(name, f"{secrets.randbelow(10**6):06d}")
    path.write_text(json.dumps(saved))
    return driver or saved["driver"], control or saved["control"]
