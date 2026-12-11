START HERE (Mac)
  In Terminal:  cd clipforge && bash start.command      (or double-click start.command after: chmod +x start.command)
  It sets everything up the first time, starts the server and opens http://127.0.0.1:8000.
  Always use that address. Opening static/index.html directly, or any hosted/preview link, will NOT work:
  the page needs the Python server behind it (you would see "405 Not Allowed" on upload).

# Clipforge (step 1: transcript-based cutting)

Setup (Terminal, once):
    brew install ffmpeg
    cd clipforge
    python3 -m venv .venv && source .venv/bin/activate
    pip install -r requirements.txt

Run:
    uvicorn server:app --port 8000
Then open http://localhost:8000

Claude pass needs:   export ANTHROPIC_API_KEY=your_key
Higgsfield:          export HIGGSFIELD_API_KEY=your_key  (then finish connectors.py)
Re-run `pip install -r requirements.txt` after updating.

Languages: pick Auto, English or Arabic next to "Open video". Arabic needs the medium model or larger
(default is medium, ~1.5 GB first download). For more accuracy: export CLIPFORGE_MODEL=large-v3

Run it only on your own Mac:  uvicorn server:app --host 127.0.0.1 --port 8000

Higgsfield (docs.higgsfield.ai): create a key at console.higgsfield.ai, then
    export HF_API_KEY_ID=...   export HF_API_KEY_SECRET=...
Images work out of the box (Soul v2 Standard). For video, set a text-to-video model id from your account:
    export HIGGSFIELD_VIDEO_MODEL=...

Editing the timeline
  Click a clip to select it (right panel: speed 0.25x-4x, volume 0-200%).
  S splits at the playhead (snaps to the nearest word boundary), Delete removes the selected clip,
  Cmd/Ctrl+Z undoes, Cmd/Ctrl+Shift+Z redoes. Drag B-roll, text and audio between lanes (V2/V3, T1/T2, A2/A3);
  higher tracks draw on top. Items you place at the playhead follow their word when you cut or change speed;
  dragging one by hand detaches it.
Ed (AI editor): skills live in agent/skills/*.md, lessons you teach him in agent/lessons.md.

AI insights (Insights tab)
  Analyze video -> best moments, boring parts, zoom spots, sound-effect cues, B-roll ideas. Nothing is applied until you press a button.
  Boring parts are detected locally (speed, loudness, repetition, filler, new ideas) and work without a key.
  The rest uses your ANTHROPIC_API_KEY. Zooms get their own lane (ZM); the built-in sounds are made on first use in ./sfx.
  B-roll generation needs Higgsfield keys (see above) and asks before spending credits.
##### END FILE: README.md #####

