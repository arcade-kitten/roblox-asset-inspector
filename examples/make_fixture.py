"""Generate a synthetic fixture only; no vendor or game asset."""
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"tests"))
from test_inspector import fixture,glb
path=Path(__file__).resolve().parent/"triangle.glb"
if not path.exists():
    path.write_bytes(glb(*fixture()))
print(path.name)
