import hashlib
import json
import sys
from pathlib import Path

inputs = [
    "backend_py/generated_models.py",
    "frontend_js/generated_models.mjs",
]
manifest = {
    path: hashlib.sha256(Path(path).read_bytes()).hexdigest()
    for path in sorted(inputs)
}
Path(sys.argv[1]).write_text(
    json.dumps(manifest, indent=2, sort_keys=True) + "\n",
    encoding="utf-8",
)

