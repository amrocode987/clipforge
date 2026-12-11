"""Connector registry. Each connector turns (prompt, media, out_dir) into a media file and returns its Path.
media is "image" or "video". Add a connector with @connector("name")."""
import json, os, time, urllib.error, urllib.parse, urllib.request
from pathlib import Path

REGISTRY = {}


def connector(name):
    def wrap(fn):
        REGISTRY[name] = fn
        return fn
    return wrap


# ---- Higgsfield (docs: https://docs.higgsfield.ai) ----
HF_BASE = "https://api.higgsfield.ai"
HF_FAILED = {"failed", "nsfw", "canceled", "cancelled"}


def _hf(url, body=None):
    key, secret = os.environ.get("HF_API_KEY_ID"), os.environ.get("HF_API_KEY_SECRET")
    if not (key and secret):
        raise RuntimeError("Set HF_API_KEY_ID and HF_API_KEY_SECRET (create them at console.higgsfield.ai).")
    if not (urllib.parse.urlparse(url).hostname or "").endswith("higgsfield.ai"):
        raise RuntimeError("Refusing to send Higgsfield credentials to another host.")
    req = urllib.request.Request(url, headers={"Authorization": f"Key {key}:{secret}", "Content-Type": "application/json"},
                                 data=None if body is None else json.dumps(body).encode(),
                                 method="GET" if body is None else "POST")
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"Higgsfield {e.code}: {e.read().decode(errors='replace')[:400]}")


@connector("higgsfield")
def higgsfield(prompt: str, media: str, out_dir: Path) -> Path:
    # Image default is Soul v2 Standard. Video model ids differ per account: copy one from the
    # Higgsfield model docs into HIGGSFIELD_VIDEO_MODEL (e.g. "vendor/model/version").
    model = os.environ.get("HIGGSFIELD_VIDEO_MODEL", "") if media == "video" else \
        os.environ.get("HIGGSFIELD_IMAGE_MODEL", "higgsfield-ai/soul/v2/standard")
    if not model:
        raise RuntimeError("Set HIGGSFIELD_VIDEO_MODEL to a text-to-video model id from your Higgsfield account.")
    sub = _hf(f"{HF_BASE}/{model.strip('/')}", {"prompt": prompt})
    status_url = sub.get("status_url") or f"{HF_BASE}/requests/{sub['request_id']}/status"
    deadline = time.time() + 600
    while True:
        st = _hf(status_url)
        s = st.get("status")
        if s == "completed":
            break
        if s in HF_FAILED:
            raise RuntimeError(f"Higgsfield request {s}. {st.get('error') or st.get('detail') or ''}")
        if time.time() > deadline:
            raise RuntimeError("Higgsfield took longer than 10 minutes.")
        time.sleep(3)
    url = (st.get("video") or {}).get("url") or next((i.get("url") for i in st.get("images") or []), None)
    if not url:
        raise RuntimeError("Higgsfield finished but returned no media URL.")
    ext = Path(urllib.parse.urlparse(url).path).suffix or (".mp4" if media == "video" else ".png")
    out = out_dir / f"hf_{str(sub.get('request_id', 'x'))[:8]}{ext}"
    urllib.request.urlretrieve(url, out)
    return out
##### END FILE: connectors.py #####

