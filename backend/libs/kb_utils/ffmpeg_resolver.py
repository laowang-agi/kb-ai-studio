import os
import shutil
from pathlib import Path


def get_repo_root() -> Path:
    return Path(__file__).resolve().parents[3]


def get_ffmpeg_bin_dir() -> Path:
    return get_repo_root() / "env" / "ffmpeg" / "bin"


def ensure_ffmpeg_on_path() -> None:
    bin_dir = get_ffmpeg_bin_dir()
    if not bin_dir.exists():
        return
    bin_text = str(bin_dir)
    path_parts = os.environ.get("PATH", "").split(os.pathsep)
    if not any(part.lower() == bin_text.lower() for part in path_parts if part):
        os.environ["PATH"] = bin_text + os.pathsep + os.environ.get("PATH", "")


def resolve_ffmpeg_binary(binary_name: str) -> str:
    env_path_name = "FFPROBE_PATH" if "ffprobe" in binary_name.lower() else "FFMPEG_PATH"
    explicit_path = os.getenv(env_path_name, "").strip()
    if explicit_path:
        candidate = Path(explicit_path)
        if candidate.exists():
            return str(candidate.resolve())

    explicit_bin_dir = os.getenv("FFMPEG_BIN_DIR", "").strip()
    candidate_dirs = []
    if explicit_bin_dir:
        candidate_dirs.append(Path(explicit_bin_dir))
    candidate_dirs.append(get_ffmpeg_bin_dir())

    for candidate_dir in candidate_dirs:
        candidate = candidate_dir / binary_name
        if candidate.exists():
            return str(candidate.resolve())

    ensure_ffmpeg_on_path()
    system_binary = shutil.which(binary_name)
    if system_binary:
        return system_binary

    raise FileNotFoundError(
        f"{binary_name} 未找到，请确认 FFMPEG_BIN_DIR/FFMPEG_PATH 已配置，"
        f"或存在 {get_ffmpeg_bin_dir()}"
    )


def resolve_ffmpeg_path() -> str:
    return resolve_ffmpeg_binary("ffmpeg.exe" if os.name == "nt" else "ffmpeg")


def resolve_ffprobe_path() -> str:
    return resolve_ffmpeg_binary("ffprobe.exe" if os.name == "nt" else "ffprobe")
