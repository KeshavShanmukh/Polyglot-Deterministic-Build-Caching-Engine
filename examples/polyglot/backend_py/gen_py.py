import json
import sys
from pathlib import Path

ir = json.loads(Path("schema/schema_ir.json").read_text(encoding="utf-8"))
lines = ['"""Auto-generated deterministic Python models."""', ""]
for ent in ir["entities"]:
    fields = ", ".join(repr(f) for f in ent["fields"])
    lines.append(f"class {ent['name']}:")
    lines.append(f"    FIELDS = ({fields},)")
    lines.append("")

Path(sys.argv[1]).write_text("\n".join(lines), encoding="utf-8")

