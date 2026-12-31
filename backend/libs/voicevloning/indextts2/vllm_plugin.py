"""vLLM plugin entry point for the IndexTTS2 custom GPT model."""

from __future__ import annotations

import sys
from pathlib import Path


def register() -> None:
    libs_dir = Path(__file__).resolve().parents[2]
    libs_dir_text = str(libs_dir)
    if libs_dir_text not in sys.path:
        sys.path.insert(0, libs_dir_text)

    import voicevloning.indextts2.patch_vllm  # noqa: F401
