"""Build the one-file interactive preview: page.html + rules.json + the bot's pixel frames + engine.mjs (run from backend/ with the venv).
  python ../tools/gummy-life-preview/build.py <out.html>"""
import json
import sys
from pathlib import Path

sys.path.insert(0, ".")
from app.gummy_game import sprite  # noqa: E402

here = Path(__file__).resolve().parent
ex = sprite.export()
frames = {k: [["".join("%x" % v for v in row) for row in fr] for fr in frs] for k, frs in ex["looks"].items()}
engine = (here / "engine.mjs").read_text(encoding="utf-8").replace("export function makeEngine", "function makeEngine")
page = (here / "page.html").read_text(encoding="utf-8")
page = page.replace("__RULES__", (Path("app/gummy_game/rules.json")).read_text(encoding="utf-8"))
page = page.replace("__SPRITES__", json.dumps({"n": ex["n"], "palette": ex["palette"], "looks": frames}, separators=(",", ":")))
page = page.replace("__ENGINE__", engine)
Path(sys.argv[1]).write_text(page, encoding="utf-8")
print(len(page))
