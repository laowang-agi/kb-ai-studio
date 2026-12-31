"""Filter noisy model logs for the local release console."""

from __future__ import annotations

import re
import sys
from collections import defaultdict

NOISY_PATTERNS = [
    "onnxruntime",
    "Sliding Window Attention",
    "NumExpr defaulting",
    "CUDAExecutionProvider",
    "Memcpy nodes are added",
    "VerifyEachNodeIsAssignedToAnEp",
    "Rerunning with verbose output",
    "use local wetext frontend:",
    "use wetext frontend",
    "input frame rate=",
    "synthesis text ",
    "yield speech len ",
    "torch.Size",
    "GPT2InferenceModel has generative capabilities",
    "prepare_inputs_for_generation",
    "GenerationMixin",
    "trust_remote_code=True",
    "huggingface.co/docs",
    "semantic_codec weights restored",
    "GPT weights restored",
    "s2mel weights restored",
    "bigvgan loaded",
    "campplus_model initialized",
    "Loading config.json",
    "Loading weights",
    "Removing weight norm",
    "TextNormalizer loaded",
    "bpe model loaded",
    ">> [DEBUG]",
    ">> gpt_",
    ">> s2mel_",
    ">> bigvgan_",
    ">> onload_time",
    ">> offload_time",
    ">> Total inference time",
    ">> Generated audio length",
    ">> RTF",
    ">> wav file saved",
    "Use the specified emotion vector",
    "Low VRAM mode",
    "cfm loaded",
    "length_regulator loaded",
    "gpt_layer loaded",
    "\u6b63\u5728\u52a0\u8f7d\u6570\u5b57\u4eba\u6a21\u578b:",
    "\u6570\u5b57\u4eba\u6a21\u578b\u52a0\u8f7d\u6210\u529f",
    "\u6240\u6709\u7ebf\u7a0b\u6c60\u5df2\u5173\u95ed",
]

PERCENT_RE = re.compile(r"(?P<percent>\d+)%")
TQDM_RE = re.compile(r"\|.*?\d+%|\d+/\d+ \[")
PATH_RE = re.compile(r"[A-Za-z]:\\[^\s,\uff0c]+")
SERVER_PATH_RE = re.compile(
    r"(?<![\w:])/(?:opt/kb-ai|app|tmp|var/tmp|home/ubuntu|mnt|data|workspace|root|usr(?:/local)?)[^\s,\uff0c)\]\}]+"
)
TASK_RE = re.compile(r"\[(task_[^\]]+)\]")


class _FilterState:
    def __init__(self) -> None:
        self.last_progress: dict[tuple[str, str], int] = defaultdict(lambda: -10)
        self.skip_warning_context_lines = 0


_DEFAULT_STATE = _FilterState()


def _friendly_release(line: str) -> str | None:
    if "Releasing OmniVoice model" in line or "Releasing CosyVoice3 model" in line or "Releasing IndexTTS2 model" in line:
        return "[\u914d\u97f3] \u5df2\u91ca\u653e\u663e\u5b58"
    if "Releasing TYSync models" in line:
        return "[\u53e3\u64ad\u751f\u6210] \u5df2\u91ca\u653e\u663e\u5b58"
    return None


def _friendly_model_load(line: str) -> str | None:
    if "[V3] Initializing OmniVoice model" in line or "[V3] Initializing CosyVoice3 model" in line:
        return "[\u914d\u97f3] \u6b63\u5728\u52a0\u8f7d TTS\u65b9\u6848\u4e8c\uff0c\u8bf7\u7a0d\u5019..."
    if "[V3] OmniVoice Ready" in line or "[V3] Ready" in line:
        return "[\u914d\u97f3] TTS\u65b9\u6848\u4e8c\u52a0\u8f7d\u5b8c\u6210"
    if "[V2]" in line and "IndexTTS2" in line and ("\u9996\u6b21\u8c03\u7528" in line or "Initializing" in line):
        return "[\u914d\u97f3] \u6b63\u5728\u52a0\u8f7d TTS\u65b9\u6848\u4e00\uff0c\u8bf7\u7a0d\u5019..."
    if "[V2] IndexTTS2" in line and "\u521d\u59cb\u5316\u5b8c\u6210" in line:
        return "[\u914d\u97f3] TTS\u65b9\u6848\u4e00\u52a0\u8f7d\u5b8c\u6210"
    if "\u6b63\u5728\u52a0\u8f7d\u6570\u5b57\u4eba\u6a21\u578b" in line:
        return "[\u53e3\u64ad\u751f\u6210] \u6b63\u5728\u52a0\u8f7d\u6570\u5b57\u4eba\u6a21\u578b\uff0c\u8bf7\u7a0d\u5019..."
    if "\u6570\u5b57\u4eba\u6a21\u578b\u52a0\u8f7d\u6210\u529f" in line:
        return "[\u53e3\u64ad\u751f\u6210] \u6570\u5b57\u4eba\u6a21\u578b\u52a0\u8f7d\u5b8c\u6210"
    return None


def _friendly_lip_progress(line: str, state: _FilterState) -> str | None:
    if "%" not in line:
        return None
    if "task_" not in line and "\u53e3\u578b\u63a8\u7406" not in line:
        return None
    match = PERCENT_RE.search(line)
    if not match:
        return None
    percent = int(match.group("percent"))
    task_match = TASK_RE.search(line)
    task = task_match.group(1) if task_match else "lip_sync"
    if "\u6392\u961f" in line:
        label = "\u7d20\u6750\u51c6\u5907"
    elif "\u5199\u5165" in line:
        label = "\u89c6\u9891\u5199\u5165"
    else:
        label = "\u53e3\u578b\u63a8\u7406"
    bucket = 100 if percent == 100 else (percent // 10) * 10
    key = (task, label)
    if bucket < 100 and bucket < state.last_progress[key] + 10:
        return ""
    state.last_progress[key] = bucket
    return f"[\u53e3\u64ad\u751f\u6210] {label} {percent}%"


def filter_line(raw_line: str, state: _FilterState | None = None) -> str | None:
    state = state or _DEFAULT_STATE
    line = raw_line.rstrip("\r\n")
    if state.skip_warning_context_lines > 0 and (line.startswith(" ") or line.startswith("	") or line.strip().startswith("^")):
        state.skip_warning_context_lines -= 1
        return ""
    if not line:
        return ""
    stripped = line.strip()
    if stripped.startswith("Microsoft Windows [Version KB-AI Server]"):
        return ""
    if stripped.startswith("(c) KB-AI Backend Task Console"):
        return ""
    if re.match(r"^C:\\kb-ai\\backend>", stripped):
        return ""

    friendly = _friendly_release(line) or _friendly_model_load(line)
    if friendly is not None:
        return friendly

    if "[task_" in line:
        is_tqdm_progress = TQDM_RE.search(line) and "%|" in line and ("it/s" in line or "s/it" in line)
        if is_tqdm_progress:
            return line
        if "%" in line:
            return ""
        if "已等待" in line:
            return ""

    friendly_progress = _friendly_lip_progress(line, state)
    if friendly_progress is not None:
        return friendly_progress

    if TQDM_RE.search(line):
        return ""
    if "SyntaxWarning:" in line:
        state.skip_warning_context_lines = 2
        return ""
    if "perhaps you missed a comma?" in line:
        return ""
    if re.match(r"^\s*File \".*\", line \d+", line):
        return ""
    if "\u63a8\u7406\u8fdb\u884c\u4e2d\uff0c\u5df2\u7b49\u5f85" in line:
        return ""
    if any(pattern in line for pattern in NOISY_PATTERNS):
        return ""

    line = PATH_RE.sub("[\u672c\u5730\u6587\u4ef6]", line)
    line = SERVER_PATH_RE.sub("[\u670d\u52a1\u5668\u6587\u4ef6]", line)
    return line


def filter_text(raw_text: str) -> str:
    """Filter stored task logs with the same rules as the release console."""
    state = _FilterState()
    output: list[str] = []
    for raw_line in str(raw_text or "").splitlines():
        filtered = filter_line(raw_line, state)
        if filtered is None or filtered == "":
            continue
        output.append(filtered)
    return "\n".join(output)


def main() -> int:
    for raw_line in sys.stdin:
        filtered = filter_line(raw_line)
        if filtered is None or filtered == "":
            continue
        print(filtered, flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

