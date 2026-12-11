"""Clipforge: local transcript-based video editor. Run: uvicorn server:app --port 8000"""
import json, math, os, re, shutil, subprocess, uuid
from pathlib import Path
from xml.sax.saxutils import quoteattr

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from connectors import REGISTRY

ROOT = Path(__file__).resolve().parent
PROJECTS = ROOT / "projects"
PROJECTS.mkdir(exist_ok=True)
FILLERS = {"um", "umm", "uh", "uhh", "er", "erm", "ah", "hmm", "mm", "mhm"}
IMG = {".png", ".jpg", ".jpeg", ".webp", ".gif"}
app = FastAPI()
VIDEO_EXT = {".mp4", ".mov", ".m4v", ".mkv", ".webm", ".avi"}
ASSET_EXT = VIDEO_EXT | IMG | {".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg", ".aiff"}


@app.middleware("http")
async def same_origin_only(request, call_next):
    """Stop other websites from driving this local server."""
    o = request.headers.get("origin")
    if o and request.method == "POST" and not re.match(r"https?://(localhost|127\.0\.0\.1)(:\d+)?$", o):
        return JSONResponse({"detail": "Cross-origin request blocked."}, status_code=403)
    return await call_next(request)
_model = None


def model():
    global _model
    if _model is None:
        from faster_whisper import WhisperModel
        _model = WhisperModel(os.environ.get("CLIPFORGE_MODEL", "medium"), compute_type="int8")  # medium+ needed for Arabic
    return _model


AR_MARKS = re.compile(r"[\u064B-\u065F\u0670\u0640]")


def is_filler(t):
    """English and Arabic hesitation sounds. Arabic words like يعني are real words, so they are NOT auto-cut."""
    t = t.lower()
    if re.search(r"[\u0600-\u06FF]", t):
        a = re.sub(r"[أإآٱ]", "ا", AR_MARKS.sub("", t))
        a = re.sub(r"[^\u0621-\u064A]", "", a)
        return bool(re.fullmatch(r"ا+|ا+ه+|ام{2,}|م{2,}|ه+م{2,}", a))
    return re.sub(r"[^a-z']", "", t) in FILLERS


def proj(pid):
    """Validate a project id and return its directory."""
    if not re.fullmatch(r"[a-f0-9]{8,32}", pid or ""):
        raise HTTPException(400, "Invalid project id.")
    d = PROJECTS / pid
    if not d.is_dir():
        raise HTTPException(404, "Project not found.")
    return d


def safe_asset(d, name):
    p = d / "assets" / Path(name).name
    if not p.is_file():
        raise HTTPException(400, f"Media file not found: {name}")
    return p


def save_upload(file, dest, limit):
    n = 0
    with dest.open("wb") as f:
        while chunk := file.file.read(1 << 20):
            n += len(chunk)
            if n > limit:
                break
            f.write(chunk)
    if n > limit:
        dest.unlink(missing_ok=True)
        raise HTTPException(413, "File is too large.")


def probe(p):
    r = subprocess.run(["ffprobe", "-v", "error", "-print_format", "json", "-show_streams", "-show_format", str(p)],
                       capture_output=True, text=True)
    if r.returncode:
        raise HTTPException(400, "Could not read this file as media.")
    return json.loads(r.stdout)


def kinds(p):
    """Stream types present, ignoring cover art."""
    return {s["codec_type"] for s in probe(p)["streams"] if not s.get("disposition", {}).get("attached_pic")}


def run(cmd, cwd=None):
    r = subprocess.run(cmd, capture_output=True, text=True, cwd=cwd)
    if r.returncode:
        raise HTTPException(500, r.stderr[-800:])
    return r.stdout


def info(p):
    j = probe(p)
    v = next((s for s in j["streams"] if s["codec_type"] == "video"), None)
    num, den = map(int, v["r_frame_rate"].split("/")) if v else (30, 1)
    return (v or {}).get("width", 0), (v or {}).get("height", 0), num, den, float(j["format"].get("duration", 0))


@app.post("/api/upload")
async def upload(file: UploadFile = File(...), lang: str = Form("auto")):
    if lang not in ("auto", "en", "ar"):
        raise HTTPException(400, "Unknown language.")
    ext = Path(file.filename or "").suffix.lower()
    if ext not in VIDEO_EXT:
        raise HTTPException(400, "Unsupported file type. Use MP4, MOV, M4V, MKV, WebM or AVI.")
    pid = uuid.uuid4().hex[:16]
    d = PROJECTS / pid
    (d / "assets").mkdir(parents=True)
    src = d / ("source" + ext)
    try:
        save_upload(file, src, 8 << 30)
        k = kinds(src)
        if "video" not in k:
            raise HTTPException(400, "This file has no video track.")
        if "audio" not in k:
            raise HTTPException(400, "This video has no audio track, so there is nothing to transcribe.")
        run(["ffmpeg", "-y", "-i", str(src), "-vn", "-ac", "1", "-ar", "16000", str(d / "audio.wav")])
    except Exception:
        shutil.rmtree(d, ignore_errors=True)
        raise
    # Priming the prompt with fillers makes Whisper keep them instead of cleaning them up.
    prompts = {"en": "Umm, uh, so, like, you know, um, uh...", "ar": "امم، اه، يعني، طيب، آآ، يعني..."}
    prompt = prompts.get(lang, prompts["en"] + " " + prompts["ar"])
    args = dict(word_timestamps=True, initial_prompt=prompt)
    try:  # "auto" re-detects the language per segment so Arabic/English mixing works
        segs, tinfo = model().transcribe(str(d / "audio.wav"), **args,
                                         **({"language": lang} if lang in ("en", "ar") else {"multilingual": True}))
    except TypeError:  # older faster-whisper without multilingual
        segs, tinfo = model().transcribe(str(d / "audio.wav"), **args,
                                         **({"language": lang} if lang in ("en", "ar") else {}))
    words = []
    for seg in segs:
        for w in seg.words:
            t = w.word.strip()
            words.append({"w": t, "s": round(w.start, 3), "e": round(w.end, 3),
                          "filler": is_filler(t)})
    if not words:
        raise HTTPException(422, "No speech was detected in this video.")
    (d / "words.json").write_text(json.dumps(words))
    (d / "meta.json").write_text(json.dumps({"name": file.filename, "lang": tinfo.language}))
    return {"id": pid, "words": words, "duration": info(src)[4], "lang": tinfo.language, "video": f"/projects/{pid}/{src.name}"}


# ---- 1. Claude "where to cut" pass ----
SYSTEM = """You are a professional video editor reading a transcript. Words are tagged [index]word; long pauses appear as (pause Ns).
Return ONLY a JSON array. Each item: {"from": int, "to": int, "type": "retake"|"false_start"|"tangent"|"mid_sentence", "action": "cut"|"keep", "reason": "short"}.
- retake: speaker repeats a line; cut the earlier, weaker take, keep the last good one.
- false_start: abandoned sentence beginning; cut it.
- tangent: off-topic aside that adds nothing; cut only if clearly safe.
- mid_sentence: a span where cutting would split a sentence or thought; action "keep".
The transcript may be Arabic, English, or a mix. Never cut real discourse words like يعني or 'like' unless they are part of a retake or false start. Write reasons in English.
Indices are inclusive. Be conservative: only flag what an editor would confidently act on."""


class IdReq(BaseModel):
    id: str


AUTO_SYSTEM = """You are a professional video editor planning a complete edit from a transcript. Words are tagged [index]word; long pauses appear as (pause Ns). The transcript may be Arabic, English, or a mix.
Return ONLY a JSON object: {"summary": "one sentence describing the edit", "cuts": [...], "broll": [...]}.
cuts: items {"from": int, "to": int, "type": "retake"|"false_start"|"tangent"|"mid_sentence", "action": "cut"|"keep", "reason": "short"}. Indices are inclusive. Be conservative. Never cut real discourse words like يعني or 'like' unless part of a retake or false start. "mid_sentence" spans use action "keep".
broll: 2 to 6 moments where a cutaway picture would help the viewer or keep them engaged: {"at": word index where it starts, "dur": seconds between 2 and 4, "prompt": "a concrete visual description in English, no text or logos"}. Spread them out, skip the first few seconds, and don't place them inside spans you cut.
Write all reasons in English."""


@app.post("/api/autoedit")
def autoedit(req: IdReq):
    words = json.loads(proj(req.id).joinpath("words.json").read_text())
    parts = []
    for i, w in enumerate(words):
        if i and w["s"] - words[i - 1]["e"] > 0.7:
            parts.append(f"(pause {w['s'] - words[i - 1]['e']:.1f}s)")
        parts.append(f"[{i}]{w['w']}")
    try:
        import anthropic
        m = anthropic.Anthropic().messages.create(model="claude-sonnet-5-5", max_tokens=6000, system=AUTO_SYSTEM,
                                                  messages=[{"role": "user", "content": " ".join(parts)}])
        raw = m.content[0].text
        plan = json.loads(raw[raw.index("{"):raw.rindex("}") + 1])
        n = len(words)
        cuts = [c for c in plan.get("cuts", []) if 0 <= c["from"] <= c["to"] < n]
        broll = [{"at": int(b["at"]), "dur": min(max(float(b.get("dur", 3)), 1), 6), "prompt": str(b["prompt"])[:300]}
                 for b in plan.get("broll", []) if 0 <= int(b["at"]) < n and b.get("prompt")]
        return {"summary": str(plan.get("summary", ""))[:300], "cuts": cuts, "broll": broll}
    except Exception as e:
        raise HTTPException(500, f"{type(e).__name__}: {e}")


@app.post("/api/analyze")
def analyze(req: IdReq):
    words = json.loads(proj(req.id).joinpath("words.json").read_text())
    parts = []
    for i, w in enumerate(words):
        if i and w["s"] - words[i - 1]["e"] > 0.7:
            parts.append(f"(pause {w['s'] - words[i - 1]['e']:.1f}s)")
        parts.append(f"[{i}]{w['w']}")
    try:
        import anthropic  # needs ANTHROPIC_API_KEY in your environment
        m = anthropic.Anthropic().messages.create(model="claude-sonnet-5-5", max_tokens=4000, system=SYSTEM,
                                                  messages=[{"role": "user", "content": " ".join(parts)}])
        raw = m.content[0].text
        out = json.loads(raw[raw.index("["):raw.rindex("]") + 1])
        return [s for s in out if 0 <= s["from"] <= s["to"] < len(words)]
    except Exception as e:
        raise HTTPException(500, f"{type(e).__name__}: {e}")


# ---- 3/4. Assets and connectors ----
def asset_info(pid, p):
    dur = 3600 if p.suffix.lower() in IMG else info(p)[4]
    k = kinds(p)
    return {"name": p.name, "url": f"/projects/{pid}/assets/{p.name}", "dur": dur,
            "video": "video" in k, "audio": "audio" in k}


@app.post("/api/asset/{pid}")
async def asset(pid: str, file: UploadFile = File(...)):
    d = proj(pid)
    name = re.sub(r"[^\w.\- ]", "_", Path(file.filename or "").name)
    if Path(name).suffix.lower() not in ASSET_EXT:
        raise HTTPException(400, "Unsupported media type.")
    p = d / "assets" / name
    save_upload(file, p, 1 << 30)
    try:
        if not kinds(p):
            raise HTTPException(400, "This file has no audio or video.")
    except HTTPException:
        p.unlink(missing_ok=True)
        raise
    return asset_info(pid, p)


@app.get("/api/connectors")
def connectors():
    return list(REGISTRY)


class GenReq(BaseModel):
    id: str
    connector: str
    prompt: str
    media: str = "image"  # image | video


@app.post("/api/generate")
def generate(req: GenReq):
    d = proj(req.id)
    if req.connector not in REGISTRY or req.media not in ("image", "video") or not req.prompt.strip():
        raise HTTPException(400, "Choose a connector and write a prompt.")
    try:
        p = REGISTRY[req.connector](req.prompt.strip(), req.media, d / "assets")
    except Exception as e:
        raise HTTPException(500, f"{type(e).__name__}: {e}")
    return asset_info(req.id, Path(p))


# ---- Export ----
class Item(BaseModel):
    name: str
    kind: str  # sfx | music | broll
    at: float = 0  # seconds on the edited timeline
    dur: float = 0
    vol: float = 1.0
    text: str = ""
    anim: str = "fade"
    style: str = "title"  # title | lower | callout
    layout: str = "full"  # full | pip (broll only)
    track: int = 0  # lane within its group; higher tracks draw on top
    scale: float = 1.2  # zoom items only


class ExportReq(BaseModel):
    id: str
    ranges: list[list[float]]
    srt: str | None = None
    captions: dict | None = None
    clean_audio: bool = False
    zoom: bool = False
    items: list[Item] = []


TEMPLATES = {"plain", "highlight", "pop", "box"}
ANIMS = {"fade", "pop", "slide"}
AR_FONT = os.environ.get("CLIPFORGE_AR_FONT", "Geeza Pro")
EN_FONT = os.environ.get("CLIPFORGE_EN_FONT", "Helvetica Neue")
WHITE, GOLD = "&H00FFFFFF&", "&H0000D7FF&"


def clean_captions(c):
    if not isinstance(c, dict) or c.get("template") not in TEMPLATES or c.get("pos") not in ("bottom", "middle", "top"):
        raise HTTPException(400, "Unknown caption style.")
    lines = c.get("lines")
    if not isinstance(lines, list) or len(lines) > 5000:
        raise HTTPException(400, "Invalid caption data.")
    out = []
    for ln in lines:
        ws = []
        for w in ln if isinstance(ln, list) else []:
            try:
                t, s, e = str(w["w"])[:60], float(w["s"]), float(w["e"])
            except (KeyError, TypeError, ValueError):
                raise HTTPException(400, "Invalid caption data.")
            if not (math.isfinite(s) and math.isfinite(e)) or s < 0:
                raise HTTPException(400, "Invalid caption timing.")
            ws.append((re.sub(r"[{}\\\r\n]", "", t), s, max(e, s + 0.05)))
        if ws:
            out.append(ws)
    return {"template": c["template"], "pos": c["pos"], "lines": out}


def ts(x):
    cs = round(x * 100)
    h, r = divmod(cs, 360000)
    m, r = divmod(r, 6000)
    s, c = divmod(r, 100)
    return f"{h}:{m:02d}:{s:02d}.{c:02d}"


def make_ass(cap, W, H, texts=()):
    """Animated captions as an ASS subtitle file. Highlight styles redraw the line once per spoken word."""
    cap = cap or {"template": "plain", "pos": "bottom", "lines": []}
    tpl, size = cap["template"], round(min(W, H) * 0.06)
    align = {"bottom": 2, "middle": 5, "top": 8}[cap["pos"]]
    mv, mx = (0 if cap["pos"] == "middle" else round(H * 0.1)), round(W * 0.06)
    box = tpl == "box"

    def style(name, font):
        return (f"Style: {name},{font},{size},&H00FFFFFF,&H000000FF,{'&H00201A16' if box else '&H00000000'},&H00000000,"
                f"-1,0,0,0,100,100,0,0,{3 if box else 1},{round(size * (0.25 if box else 0.07)) + 1},0,{align},{mx},{mx},{mv},-1")  # Encoding -1: libass auto-detects text direction (keeps Arabic in order)

    def title(name, font):
        return (f"Style: {name},{font},{round(size * 1.4)},&H00FFFFFF,&H000000FF,&H00000000,&H00000000,"
                f"-1,0,0,0,100,100,0,0,1,{round(size * 0.1) + 1},0,5,{mx},{mx},0,-1")

    def lower(name, font, an):
        return (f"Style: {name},{font},{round(size * 0.95)},&H00FFFFFF,&H000000FF,&H00201A16,&H00000000,"
                f"-1,0,0,0,100,100,0,0,3,{round(size * 0.3)},0,{an},{mx},{mx},{round(H * 0.2)},-1")

    out = ["[Script Info]", "ScriptType: v4.00+", f"PlayResX: {W}", f"PlayResY: {H}", "WrapStyle: 0",
           "ScaledBorderAndShadow: yes", "", "[V4+ Styles]",
           "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, "
           "Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, "
           "MarginR, MarginV, Encoding",
           style("Latin", EN_FONT), style("Arabic", AR_FONT),
           title("TitleLatin", EN_FONT), title("TitleArabic", AR_FONT),
           lower("LowerLatin", EN_FONT, 1), lower("LowerArabic", AR_FONT, 3), "", "[Events]",
           "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text"]
    ev = lambda s, e, st, t, ly=0: out.append(f"Dialogue: {ly},{ts(s)},{ts(e)},{st},,0,0,0,,{t}")
    for ws in cap["lines"]:
        words = [w[0] for w in ws]
        st = "Arabic" if re.search(r"[\u0600-\u06FF]", " ".join(words)) else "Latin"
        end = max(ws[-1][2], ws[-1][1] + 0.2)
        if tpl == "plain":
            ev(ws[0][1], end, st, " ".join(words))
            continue
        for i, (_, s, _e) in enumerate(ws):
            nxt = ws[i + 1][1] if i + 1 < len(ws) else end
            if nxt <= s:
                continue
            parts = [f"{{\\c{GOLD}}}{x}{{\\c{WHITE}}}" if j == i else x for j, x in enumerate(words)]
            pop = "{\\fscx82\\fscy82\\t(0,140,\\fscx100\\fscy100)}" if tpl == "pop" and i == 0 else ""
            ev(s, nxt, st, pop + " ".join(parts))
    for t in texts:
        ar = bool(re.search(r"[\u0600-\u06FF]", t.text))
        body = "\\N".join(x for x in (re.sub(r"[{}\\\r\n]", "", p).strip() for p in t.text.split("|")) if x)
        x, y = W // 2, round(H * 0.42)
        if t.style == "lower":  # name plate sliding in above the captions
            X, Y, an = (W - mx, H - round(H * 0.2), 3) if ar else (mx, H - round(H * 0.2), 1)
            x0 = X + (90 if ar else -90)
            ev(t.at, t.at + t.dur, "LowerArabic" if ar else "LowerLatin", f"{{\\an{an}\\move({x0},{Y},{X},{Y},0,300)\\fad(100,200)}}" + body, t.track)
            continue
        st = "TitleArabic" if ar else "TitleLatin"
        gold = f"\\c{GOLD}" if t.style == "callout" else ""
        tag = {"fade": f"{{\\pos({x},{y}){gold}\\fad(300,300)}}",
               "pop": f"{{\\pos({x},{y}){gold}\\fscx70\\fscy70\\t(0,200,\\fscx100\\fscy100)\\fad(150,200)}}",
               "slide": f"{{\\move({x},{y + 70},{x},{y},0,300){gold}\\fad(100,200)}}"}[t.anim]
        ev(t.at, t.at + t.dur, st, tag + body, t.track)
    return "\n".join(out) + "\n"


def validate(req):
    """Check ids, ranges and media before any ffmpeg work. Returns (project dir, source, edited duration)."""
    d = proj(req.id)
    src = next(d.glob("source.*"), None)
    if src is None:
        raise HTTPException(404, "Source video is missing.")
    dur = info(src)[4]
    clean, last = [], 0.0
    for r in req.ranges:
        if not 2 <= len(r) <= 4 or not all(math.isfinite(x) for x in r):
            raise HTTPException(400, "Invalid cut ranges.")
        s, e = max(r[0], 0.0), min(r[1], dur)
        sp = min(max(r[2], 0.25), 4.0) if len(r) > 2 else 1.0  # clip speed
        vo = min(max(r[3], 0.0), 4.0) if len(r) > 3 else 1.0   # clip volume
        if e - s < 0.05:
            continue
        if s < last - 0.001:
            raise HTTPException(400, "Cut ranges overlap or are out of order.")
        clean.append([s, e, sp, vo])
        last = e
    if not clean:
        raise HTTPException(400, "Nothing left to export. Restore some words first.")
    req.ranges = clean
    total = sum((e - s) / sp for s, e, sp, _vo in clean)
    if req.captions is not None:
        req.captions = clean_captions(req.captions)
    if req.srt and len(req.srt) > 1_000_000:
        raise HTTPException(400, "Captions are too long.")
    for it in req.items:
        if not 0 <= it.track <= 5:
            raise HTTPException(400, "Invalid track.")
        if it.kind == "text":
            if (not all(math.isfinite(x) for x in (it.at, it.dur)) or not 0 <= it.at <= total or not 0.5 <= it.dur <= 60
                    or not it.text.strip() or len(it.text) > 200 or it.anim not in ANIMS
                    or it.style not in ("title", "lower", "callout")):
                raise HTTPException(400, "Invalid text overlay.")
            continue
        if it.kind == "zoom":
            if (not all(math.isfinite(x) for x in (it.at, it.dur, it.scale)) or not 0 <= it.at <= total
                    or not 0.3 <= it.dur <= 10 or not 1.0 <= it.scale <= 2.0):
                raise HTTPException(400, "Invalid zoom.")
            continue
        if it.kind not in ("sfx", "music", "broll"):
            raise HTTPException(400, "Unknown media kind.")
        if not all(math.isfinite(x) for x in (it.at, it.dur, it.vol)) or not 0 <= it.at <= total or not 0 <= it.vol <= 4:
            raise HTTPException(400, "Invalid media placement.")
        if it.layout not in ("full", "pip"):
            raise HTTPException(400, "Unknown B-roll layout.")
        if it.kind == "broll" and not 0.1 <= it.dur <= 600:
            raise HTTPException(400, "B-roll length must be between 0.1 and 600 seconds.")
        k = kinds(safe_asset(d, it.name))
        if it.kind == "broll" and "video" not in k:
            raise HTTPException(400, f"{it.name} has no picture, so it can't be B-roll.")
        if it.kind != "broll" and "audio" not in k:
            raise HTTPException(400, f"{it.name} has no audio.")
    return d, src, total


@app.post("/api/export")
def export(req: ExportReq):
    d, src, total = validate(req)
    W, H = info(src)[:2]
    cmd, f, lab = ["ffmpeg", "-y", "-i", str(src)], [], ""
    def atempo(sp):  # pitch-preserving speed change; each atempo filter covers 0.5x to 2x
        parts = []
        while sp > 2.0:
            parts.append("atempo=2.0")
            sp /= 2
        while sp < 0.5:
            parts.append("atempo=0.5")
            sp *= 2
        return "".join("," + p for p in parts + ([f"atempo={sp:.4f}"] if abs(sp - 1) > 1e-6 else []))
    zoom = lambda i: f",crop=iw/1.12:ih/1.12,scale={W}:{H},setsar=1" if req.zoom and i % 2 else ""  # punch in on alternate cuts
    for i, (s, e, sp, vo) in enumerate(req.ranges):
        out_len = (e - s) / sp
        f.append(f"[0:v]trim=start={s}:end={e},setpts=(PTS-STARTPTS)/{sp}{zoom(i)}[v{i}];"
                 f"[0:a]atrim=start={s}:end={e},asetpts=PTS-STARTPTS{atempo(sp)},volume={vo},"
                 f"afade=t=in:d=0.01,afade=t=out:st={max(out_len - 0.01, 0):.3f}:d=0.01[a{i}]")
        lab += f"[v{i}][a{i}]"
    f.append(f"{lab}concat=n={len(req.ranges)}:v=1:a=1[vb][ab]")
    abase = "ab"
    if req.clean_audio:  # rumble filter, denoise, level the voice before music is mixed in
        f.append("[ab]highpass=f=80,afftdn=nf=-25,loudnorm=I=-16:TP=-1.5:LRA=11[abc]")
        abase = "abc"
    vcur, mix, n = "vb", [], 1
    zs = [it for it in req.items if it.kind == "zoom"]
    if zs:  # targeted zooms on the main video: ease in and out over 0.4s
        Z = "+".join(f"({it.scale - 1:.3f})*min(1,max(0,(t-{it.at:.3f})/0.4))*min(1,max(0,({it.at + it.dur:.3f}-t)/0.4))" for it in zs)
        f.append(f"[vb]scale=w='trunc(iw*(1+{Z})/2)*2':h='trunc(ih*(1+{Z})/2)*2':eval=frame,crop={W}:{H},setsar=1[vz]")
        vcur = "vz"
    for it in sorted(req.items, key=lambda it: it.track):  # higher tracks overlay last
        if it.kind in ("text", "zoom"):
            continue
        p, idx, n = safe_asset(d, it.name), n, n + 1
        if it.kind == "broll":
            cmd += (["-loop", "1", "-t", str(it.dur)] if p.suffix.lower() in IMG else []) + ["-i", str(p)]
            pip = it.layout == "pip"  # corner picture for logos, products, screenshots
            fit = f"scale={round(W * 0.15) * 2}:-2" if pip else f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H}"
            xy = f"x=W-w-{round(W * 0.03)}:y={round(H * 0.05)}:" if pip else ""
            f.append(f"[{idx}:v]trim=duration={it.dur},{fit},setsar=1," f"format=yuva420p,fade=t=in:st=0:d={min(0.3, it.dur / 3):.2f}:alpha=1,"
                     f"fade=t=out:st={max(it.dur - 0.3, 0):.2f}:d={min(0.3, it.dur / 3):.2f}:alpha=1,setpts=PTS-STARTPTS+{it.at}/TB[b{idx}]")
            f.append(f"[{vcur}][b{idx}]overlay={xy}eof_action=pass:enable='between(t,{it.at},{it.at + it.dur})'[v{idx}]")
            vcur = f"v{idx}"
        else:
            cmd += (["-stream_loop", "-1"] if it.kind == "music" else []) + ["-i", str(p)]
            trim = f"atrim=duration={total}," if it.kind == "music" else ""
            ms = int(it.at * 1000)
            f.append(f"[{idx}:a]{trim}asetpts=PTS-STARTPTS,volume={it.vol},adelay={ms}|{ms}[x{idx}]")
            mix.append(f"[x{idx}]")
    aout = abase
    if mix:
        f.append(f"[{abase}]{''.join(mix)}amix=inputs={len(mix) + 1}:normalize=0:duration=first[aout]")
        aout = "aout"
    texts = [it for it in req.items if it.kind == "text"]
    if (req.captions and req.captions["lines"]) or texts:
        (d / "captions.ass").write_text(make_ass(req.captions, W, H, texts), encoding="utf-8")
        f.append(f"[{vcur}]ass=captions.ass[vout]")
        vcur = "vout"
    (d / "filter.txt").write_text(";\n".join(f))
    out = d / "edited.mp4"
    run(cmd + ["-filter_complex_script", str(d / "filter.txt"), "-map", f"[{vcur}]", "-map", f"[{aout}]",
               "-c:v", "libx264", "-crf", "18", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", str(out)], cwd=d)
    return FileResponse(out, filename="edited.mp4")


# ---- 5. FCPXML for Final Cut / Resolve ----
@app.post("/api/fcpxml")
def fcpxml(req: ExportReq):
    d, src, _ = validate(req)
    W, H, num, den, dur = info(src)
    T = lambda s: f"{round(s * num / den) * den}/{num}s"
    vol_tag = lambda v: "" if abs(v - 1) < 0.01 else f'<adjust-volume amount="{(20 * math.log10(v)) if v > 0 else -96:.1f}dB"/>'
    clips, off = [], 0.0
    for s, e, sp, vo in req.ranges:
        clips.append([off, s, (e - s) / sp, [], sp, vo, e - s])
        off += (e - s) / sp
    total = off
    res = [f'<format id="r1" frameDuration="{den}/{num}s" width="{W}" height="{H}"/>',
           f'<asset id="a0" name={quoteattr(src.name)} start="0s" duration="{T(dur)}" hasVideo="1" hasAudio="1" format="r1">'
           f'<media-rep kind="original-media" src="{src.as_uri()}"/></asset>']
    for j, it in enumerate(req.items, 1):
        if it.kind in ("text", "zoom"):
            continue
        p = safe_asset(d, it.name)
        ad = 3600 if p.suffix.lower() in IMG else info(p)[4]
        cd = it.dur if it.kind == "broll" else min(ad, total - it.at) if it.kind == "music" else ad
        flags = 'hasVideo="1" format="r1"' if it.kind == "broll" else 'hasAudio="1"'
        res.append(f'<asset id="a{j}" name={quoteattr(it.name)} start="0s" duration="{T(max(ad, cd))}" {flags}>'
                   f'<media-rep kind="original-media" src="{p.resolve().as_uri()}"/></asset>')
        host = max([c for c in clips if c[0] <= it.at] or [clips[0]], key=lambda c: c[0])
        lane = j if it.kind == "broll" else -j
        host[3].append(f'<asset-clip ref="a{j}" lane="{lane}" offset="{T(host[1] + (it.at - host[0]) * host[4])}" '
                       f'name={quoteattr(it.name)} start="0s" duration="{T(cd)}">{vol_tag(it.vol)}</asset-clip>')
    def spine_clip(i, c):
        o, s, l, ch, sp, vo, sd = c
        tm = "" if sp == 1 else (f'<timeMap><timept time="0s" value="{T(s)}" interp="linear"/>'
                                 f'<timept time="{T(l)}" value="{T(s + sd)}" interp="linear"/></timeMap>')
        return (f'<asset-clip ref="a0" offset="{T(o)}" name="clip {i + 1}" start="{T(s)}" duration="{T(l)}">'
                f'{tm}{vol_tag(vo)}{"".join(ch)}</asset-clip>')
    spine = "".join(spine_clip(i, c) for i, c in enumerate(clips))
    xml = (f'<?xml version="1.0" encoding="UTF-8"?><!DOCTYPE fcpxml><fcpxml version="1.10"><resources>{"".join(res)}</resources>'
           f'<library><event name="Clipforge"><project name="Clipforge edit"><sequence format="r1" duration="{T(total)}" tcStart="0s" tcFormat="NDF">'
           f'<spine>{spine}</spine></sequence></project></event></library></fcpxml>')
    (d / "edit.fcpxml").write_text(xml)
    return FileResponse(d / "edit.fcpxml", filename="edit.fcpxml")


class SaveReq(BaseModel):
    state: dict


def read_json(p, default):
    try:
        return json.loads(p.read_text())
    except Exception:
        return default


@app.get("/api/projects")
def projects():
    out = []
    for d in PROJECTS.iterdir():
        if d.is_dir() and (d / "words.json").exists():
            out.append({"id": d.name, "name": read_json(d / "meta.json", {}).get("name", d.name),
                        "mtime": max(p.stat().st_mtime for p in d.iterdir())})
    return sorted(out, key=lambda x: -x["mtime"])


@app.get("/api/project/{pid}")
def load_project(pid: str):
    d = proj(pid)
    src = next(d.glob("source.*"), None)
    if src is None or not (d / "words.json").exists():
        raise HTTPException(404, "This project is incomplete.")
    assets = []
    for p in sorted((d / "assets").iterdir()):
        try:
            if p.is_file():
                assets.append(asset_info(pid, p))
        except HTTPException:
            pass
    return {"project": {"id": pid, "words": read_json(d / "words.json", []), "duration": info(src)[4],
                        "lang": read_json(d / "meta.json", {}).get("lang", "en"), "video": f"/projects/{pid}/{src.name}"},
            "assets": assets, "state": read_json(d / "state.json", {})}


@app.post("/api/project/{pid}/save")
def save_project(pid: str, req: SaveReq):
    d = proj(pid)
    s = json.dumps(req.state)
    if len(s) > 2_000_000:
        raise HTTPException(413, "Project state is too large.")
    (d / "state.json").write_text(s)
    return {"ok": True}


@app.get("/api/peaks/{pid}")
def peaks(pid: str):
    """Waveform peaks for the timeline: 20 per second, scaled 0-100."""
    import array, wave
    p = proj(pid) / "audio.wav"
    if not p.exists():
        raise HTTPException(404, "No audio.")
    with wave.open(str(p)) as w:
        data = array.array("h", w.readframes(w.getnframes()))
    out = [max(map(abs, data[i:i + 800]), default=0) for i in range(0, len(data), 800)]
    m = max(out, default=1) or 1
    return [round(100 * x / m) for x in out]


@app.post("/api/insights")
def insights_run(req: IdReq):
    """Boring parts (local) plus one Claude pass for best moments, zooms, sound cues and B-roll ideas."""
    import insights, sfxlib
    d = proj(req.id)
    words = read_json(d / "words.json", [])
    if not words:
        raise HTTPException(404, "This project has no transcript yet.")
    wav = d / "audio.wav"
    peaks = insights.compute_peaks(wav) if wav.exists() else []
    out = {"boring": insights.boring_segments(words, peaks), "moments": [], "zooms": [], "sfx": [], "broll": [], "error": None}
    try:
        sfxlib.ensure_library(d / "assets")
    except Exception as e:
        out["error"] = f"Sound library: {e}"
    try:
        out.update(insights.creative_pass(words, peaks))
    except Exception as e:
        out["error"] = f"{type(e).__name__}: {e}"
    out["assets"] = []
    for p in sorted((d / "assets").iterdir()):
        try:
            if p.is_file():
                out["assets"].append(asset_info(req.id, p))
        except HTTPException:
            pass
    return out


class AgentReq(BaseModel):
    id: str
    instruction: str
    allow_generate: bool = False


class TeachReq(BaseModel):
    lesson: str


@app.post("/api/agent")
def agent_run(req: AgentReq):
    """Ed: an AI editor that edits this project's saved state with tools, then returns the new state."""
    import agent, sfxlib
    d = proj(req.id)
    try:
        sfxlib.ensure_library(d / "assets")  # Ed can place the built-in sounds
    except Exception:
        pass
    task = req.instruction.strip()
    if not task or len(task) > 2000:
        raise HTTPException(400, "Write a brief for Ed (up to 2000 characters).")
    src = next(d.glob("source.*"), None)
    words = read_json(d / "words.json", [])
    if src is None or not words:
        raise HTTPException(404, "This project has no transcript yet.")
    meta = read_json(d / "meta.json", {})

    def assets():
        out = []
        for p in sorted((d / "assets").iterdir()):
            try:
                if p.is_file():
                    out.append(asset_info(req.id, p))
            except HTTPException:
                pass
        return out

    def generate(prompt, media):
        return asset_info(req.id, Path(REGISTRY["higgsfield"](prompt, media, d / "assets")))

    ses = agent.Session(words, read_json(d / "state.json", {}), info(src)[4], assets, generate, req.allow_generate)
    try:
        summary, log = agent.run_agent(ses, task, meta.get("lang", "en"))
    except Exception as e:
        raise HTTPException(500, f"{type(e).__name__}: {e}")
    (d / "state.json").write_text(json.dumps(ses.s))
    return {"state": ses.s, "log": log, "summary": summary, "assets": assets()}


@app.post("/api/agent/teach")
def agent_teach(req: TeachReq):
    import agent
    try:
        agent.teach(req.lesson)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"ok": True}


app.mount("/projects", StaticFiles(directory=PROJECTS), name="projects")
app.mount("/", StaticFiles(directory=ROOT / "static", html=True), name="static")
##### END FILE: server.py #####

