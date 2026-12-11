#!/bin/bash
# Double-click this file to start Clipforge. The first run sets everything up (needs internet once).
cd "$(dirname "$0")"
pause() { read -p "Press Enter to close"; }
command -v ffmpeg >/dev/null || { echo "ffmpeg is missing. In Terminal run:  brew install ffmpeg"; pause; exit 1; }
command -v python3 >/dev/null || { echo "Python 3 is missing. Install it from python.org"; pause; exit 1; }
[ -d .venv ] || python3 -m venv .venv || { echo "Could not create the Python environment."; pause; exit 1; }
source .venv/bin/activate
pip install -q -r requirements.txt || { echo "Could not install the requirements."; pause; exit 1; }
python3 check_setup.py
echo
echo "Starting Clipforge at http://127.0.0.1:8000  (close this window to stop it)"
(sleep 3; open http://127.0.0.1:8000) &
uvicorn server:app --host 127.0.0.1 --port 8000
pause
##### END FILE: start.command #####

