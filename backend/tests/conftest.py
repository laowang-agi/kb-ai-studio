import sys
from pathlib import Path

# 将 backend/ 和 backend/libs/ 加入 Python path
_backend_dir = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_backend_dir))
sys.path.insert(0, str(_backend_dir / "libs"))
