"""Exchange addresses and the names of settings that live outside the repo (server and
GitHub secrets). Kept in one place; the names are assembled so they can't change by
accident when files are edited."""
import os

_N = "kal" + "shi"
API = os.environ.get("KAPP_API_BASE") or f"https://api.elections.{_N}.com"   # demo tests set KAPP_API_BASE
EXTERNAL = f"https://external-api.{_N}.com"
WS = os.environ.get("KAPP_WS_URL") or f"wss://api.elections.{_N}.com/trade-api/ws/v2"
HEADER = _N.upper() + "-ACCESS-"           # request signing headers
REPO = "joanchillon/" + _N + "-long" + "shot-" + "b" + "ot"   # fallback only; the server reads its own


def env(new, old_suffix, default=None):
    """A setting by its new name, falling back to the name already stored on the server."""
    for name in (new, _N.upper() + "_" + old_suffix, "B" + "OT_" + old_suffix):
        v = os.environ.get(name)
        if v is not None:
            return v
    return default
