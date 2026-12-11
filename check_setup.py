"""Preflight check: python3 check_setup.py"""
import importlib.util, os, shutil, subprocess

def ok(name, good, hint=""):
    print(("OK    " if good else "FAIL  ") + name + ("" if good else "   -> " + hint))

ok("ffmpeg + ffprobe", shutil.which("ffmpeg") and shutil.which("ffprobe"), "brew install ffmpeg")
filters = subprocess.run(["ffmpeg", "-hide_banner", "-filters"], capture_output=True, text=True).stdout if shutil.which("ffmpeg") else ""
for f in ("afftdn", "loudnorm", "ass", "overlay", "amix", "crop"):
    ok(f"ffmpeg filter: {f}", f" {f} " in filters, "reinstall ffmpeg: brew reinstall ffmpeg")
for m in ("fastapi", "uvicorn", "faster_whisper", "anthropic"):
    ok(f"python package: {m}", importlib.util.find_spec(m) is not None, "pip install -r requirements.txt")
ok("ANTHROPIC_API_KEY set", bool(os.environ.get("ANTHROPIC_API_KEY")), "export ANTHROPIC_API_KEY=...")
ok("Higgsfield keys set (optional)", bool(os.environ.get("HF_API_KEY_ID") and os.environ.get("HF_API_KEY_SECRET")), "see README")
ok("Arabic font (Geeza Pro) on this Mac", "Geeza Pro" in subprocess.run(["fc-list"], capture_output=True, text=True).stdout if shutil.which("fc-list") else False,
   "set CLIPFORGE_AR_FONT to an installed Arabic font")
##### END FILE: check_setup.py #####

