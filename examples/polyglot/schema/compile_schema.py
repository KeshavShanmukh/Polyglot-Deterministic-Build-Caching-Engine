import json
import sys
from pathlib import Path

models = json.loads(Path("models.json").read_text(encoding="utf-8"))
ir = {
    "version": 1,
    "entities": sorted(models["entities"], key=lambda e: e["name"]),
}
Path(sys.argv[1]).write_text(
    json.dumps(ir, indent=2, sort_keys=True) + "\n",
    encoding="utf-8",
)

