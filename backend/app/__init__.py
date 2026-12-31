import os
import sys
from pathlib import Path

# 将 backend/libs/ 加入 Python path，使 kb_utils 等模块可被导入
_libs_candidates = [
    str(Path(__file__).resolve().parent.parent / "libs"),
    os.path.join(os.getcwd(), "libs"),
]
for _p in _libs_candidates:
    if os.path.isdir(_p) and _p not in sys.path:
        sys.path.insert(0, _p)
        break
