from pathlib import Path

txt = Path("clipforge_all_code.txt").read_text(encoding="utf-8", errors="replace")
parts = txt.split("##### FILE:")

for p in parts[1:]:
    header, body = p.split("#####", 1)
    rel = header.strip().replace("\\", "/")
    if rel.startswith("clipforge/"):
        rel = rel[len("clipforge/"):]
    out = Path(rel)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(body.lstrip("\r\n"), encoding="utf-8")
    print("Wrote:", out)