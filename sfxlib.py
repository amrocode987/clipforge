"""Built-in sound-effect library, synthesised with ffmpeg so nothing needs downloading.
Files are created in ./sfx on first use and copied into a project's assets as sfx_<name>.wav."""
import shutil, subprocess
from pathlib import Path

LIB = Path(__file__).resolve().parent / "sfx"
RECIPES = {
    "whoosh": "anoisesrc=d=0.7:c=pink:a=0.5,highpass=f=250,lowpass=f=4000,afade=t=in:d=0.3,afade=t=out:st=0.35:d=0.35,volume=3",
    "pop": "aevalsrc='0.8*sin(2*PI*(1100-5000*t)*t)*exp(-28*t)':d=0.2:s=44100",
    "ding": "aevalsrc='0.5*sin(2*PI*1320*t)*exp(-4*t)+0.25*sin(2*PI*1980*t)*exp(-6*t)':d=1.4:s=44100",
    "click": "aevalsrc='(random(0)*2-1)*exp(-220*t)*0.8':d=0.1:s=44100",
    "riser": "anoisesrc=d=2:c=white:a=0.4,highpass=f=400,volume='min(1,t/2)':eval=frame,afade=t=out:st=1.85:d=0.15",
    "impact": "aevalsrc='0.9*sin(2*PI*55*t)*exp(-5*t)+0.4*(random(0)*2-1)*exp(-35*t)':d=1.2:s=44100",
}


def ensure_library(dest: Path):
    """Create any missing library sounds, then copy them all into dest. Returns the copied paths."""
    LIB.mkdir(exist_ok=True)
    dest.mkdir(parents=True, exist_ok=True)
    out = []
    for name, graph in RECIPES.items():
        src = LIB / f"{name}.wav"
        if not src.exists():
            r = subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", graph, "-ac", "2", "-ar", "44100", str(src)],
                               capture_output=True, text=True)
            if r.returncode:
                raise RuntimeError(f"Could not create the '{name}' sound: {r.stderr[-200:]}")
        target = dest / f"sfx_{name}.wav"
        if not target.exists():
            shutil.copy(src, target)
        out.append(target)
    return out
##### END FILE: sfxlib.py #####

