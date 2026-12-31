#!/usr/bin/env python3
"""Generate a deterministic, physical-GPU-bound deployment compose file.

The generated file uses the real deployment compose as its complete base and
replaces only its GPU worker services. This keeps new-card workers identical to
the existing workers without duplicating an environment allow-list in this
script or relying on cross-file YAML anchors.
Each container sees one physical card as local ``cuda:0`` while
``APP_GPU_INDEX`` keeps accounting grouped by the physical card number.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
from pathlib import Path


DEFAULT_OUTPUT = "docker-compose.gpu-auto.yml"
DEFAULT_BASE_COMPOSE = "deploy/legacy-compose/docker-compose.server.yml"
BASE_BLOCKS = (
    ("x-kb-ai-env", "&kb-ai-env"),
    ("x-kb-ai-volumes", "&kb-ai-volumes"),
    ("x-kb-ai-service", "&kb-ai-service"),
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Generate KB-AI GPU worker compose override")
    parser.add_argument("--output", help=f"output compose path, default: {DEFAULT_OUTPUT} alongside the base file")
    parser.add_argument("--workers-per-gpu", type=int, default=2, help="GPU workers per physical GPU")
    parser.add_argument("--gpu-indices", default="", help="comma separated physical GPU indices; auto-detect if empty")
    parser.add_argument(
        "--base-compose",
        default=DEFAULT_BASE_COMPOSE,
        help=f"deployment compose file whose anchors are inherited, default: {DEFAULT_BASE_COMPOSE}",
    )
    parser.add_argument("--image", default="", help="optional image override; defaults to the base service image")
    parser.add_argument("--dry-run", action="store_true", help="print compose instead of writing it")
    return parser.parse_args()


def detect_gpu_indices() -> list[str]:
    try:
        completed = subprocess.run(
            ["nvidia-smi", "--query-gpu=index", "--format=csv,noheader"],
            check=True,
            capture_output=True,
            text=True,
        )
    except (OSError, subprocess.CalledProcessError) as exc:
        raise SystemExit(f"Failed to detect GPUs with nvidia-smi: {exc}") from exc

    indices = [line.strip() for line in completed.stdout.splitlines() if line.strip()]
    if not indices:
        raise SystemExit("No NVIDIA GPUs detected by nvidia-smi")
    return indices


def normalize_gpu_indices(raw: str) -> list[str]:
    if not raw.strip():
        return detect_gpu_indices()
    indices = [item.strip() for item in raw.split(",") if item.strip()]
    if not indices:
        raise SystemExit("--gpu-indices was provided but no usable index was found")
    for item in indices:
        if not item.isdigit():
            raise SystemExit(f"Invalid GPU index: {item!r}")
    if len(indices) != len(set(indices)):
        raise SystemExit(f"Duplicate GPU index in --gpu-indices: {raw!r}")
    return indices


def service_name(gpu_index: str, worker_index: int) -> str:
    return f"kb-ai-worker-gpu-{gpu_index}-{worker_index}"


def container_name(gpu_index: str, worker_index: int) -> str:
    return service_name(gpu_index, worker_index)


def indent(lines: list[str], spaces: int) -> list[str]:
    prefix = " " * spaces
    return [prefix + line if line else line for line in lines]


def resolve_base_compose(raw_path: str) -> Path:
    requested = Path(raw_path).expanduser()
    candidates = [requested]
    if not requested.is_absolute():
        candidates.append(Path(__file__).resolve().parents[1] / requested)
    for candidate in candidates:
        if candidate.is_file():
            return candidate.resolve()
    raise SystemExit(f"Base compose file not found: {raw_path}")


def extract_top_level_block(content: str, key: str, required_anchor: str) -> str:
    lines = content.splitlines()
    start = next((index for index, line in enumerate(lines) if line.startswith(f"{key}:")), None)
    if start is None:
        raise SystemExit(f"Base compose is missing required block: {key}")
    if required_anchor not in lines[start]:
        raise SystemExit(f"Base compose block {key} must declare anchor {required_anchor}")

    end = len(lines)
    for index in range(start + 1, len(lines)):
        line = lines[index]
        if line and not line[0].isspace():
            end = index
            break
    return "\n".join(lines[start:end]).rstrip()


def replace_gpu_worker_services(content: str, generated_service_lines: list[str]) -> str:
    lines = content.splitlines()
    services_start = next((index for index, line in enumerate(lines) if line == "services:"), None)
    if services_start is None:
        raise SystemExit("Base compose is missing the top-level services block")

    service_headers: list[tuple[int, str]] = []
    for index in range(services_start + 1, len(lines)):
        line = lines[index]
        if line.startswith("  ") and not line.startswith("    ") and line.endswith(":"):
            service_headers.append((index, line.strip()[:-1]))

    gpu_ranges: list[tuple[int, int]] = []
    for header_index, (start, name) in enumerate(service_headers):
        if not name.startswith("kb-ai-worker-gpu-"):
            continue
        end = service_headers[header_index + 1][0] if header_index + 1 < len(service_headers) else len(lines)
        gpu_ranges.append((start, end))
    if not gpu_ranges:
        raise SystemExit("Base compose does not define any kb-ai-worker-gpu-* service to replace")

    insert_at = gpu_ranges[0][0]
    replaced: list[str] = []
    inserted = False
    for index, line in enumerate(lines):
        if index == insert_at:
            replaced.extend(generated_service_lines)
            inserted = True
        if any(start <= index < end for start, end in gpu_ranges):
            continue
        replaced.append(line)
    if not inserted:
        raise SystemExit("Failed to insert generated GPU worker services")
    return "\n".join(replaced).rstrip() + "\n"


def render_worker_service(
    *,
    gpu_index: str,
    worker_index: int,
    image: str,
) -> list[str]:
    worker_id = f"gpu-{gpu_index}-{worker_index}"
    lines = [
        f"{service_name(gpu_index, worker_index)}:",
        "  <<: *kb-ai-service",
    ]
    if image:
        lines.append(f"  image: {json.dumps(image)}")
    lines.extend([
        f"  container_name: {container_name(gpu_index, worker_index)}",
        "  depends_on:",
        "    - kb-ai",
        '  command: ["python", "-m", "app.worker", "--queues", "gpu", "--concurrency", "1"]',
        "  environment:",
        "    <<: *kb-ai-env",
        '    APP_TASK_EXECUTION_MODE: "worker"',
        f'    APP_WORKER_ID: "{worker_id}"',
        f'    APP_GPU_INDEX: "{gpu_index}"',
        '    CUDA_VISIBLE_DEVICES: "0"',
        "  deploy:",
        "    resources:",
        "      reservations:",
        "        devices:",
        "          - driver: nvidia",
        f'            device_ids: ["{gpu_index}"]',
        "            capabilities: [gpu]",
    ])
    lines.append("")
    return lines


def render_compose(
    *,
    gpu_indices: list[str],
    workers_per_gpu: int,
    base_content: str,
    base_compose: Path,
    image: str,
) -> str:
    if workers_per_gpu < 1:
        raise SystemExit("--workers-per-gpu must be >= 1")
    for key, anchor in BASE_BLOCKS:
        extract_top_level_block(base_content, key, anchor)

    generated_service_lines: list[str] = []
    for gpu_index in gpu_indices:
        for worker_index in range(1, workers_per_gpu + 1):
            generated_service_lines.extend(indent(render_worker_service(
                gpu_index=gpu_index,
                worker_index=worker_index,
                image=image,
            ), 2))

    header = [
        "# Auto-generated by scripts/generate_gpu_workers.py.",
        "# Regenerate this file after changing the physical GPU count or workers per GPU.",
        f"# Complete deployment base: {base_compose.name}",
        "",
    ]
    rendered_base = replace_gpu_worker_services(base_content, generated_service_lines)
    return "\n".join(header) + rendered_base


def rebase_compose_paths(content: str, base_dir: Path, output_dir: Path) -> str:
    def rebase(match: re.Match[str]) -> str:
        relative = Path(os.path.relpath(base_dir / match["path"], output_dir)).as_posix()
        if not relative.startswith("."):
            relative = f"./{relative}"
        return match["prefix"] + relative

    # Legacy compose uses relative paths for its build contexts and local bind
    # sources. Dockerfile paths are relative to the context and keep their values.
    return re.sub(
        r"^(?P<prefix>[ \t]+(?:context:[ \t]+|-[ \t]+))(?P<path>\.{1,2}(?:/[^:\n]*)?)(?=:|$)",
        rebase,
        content,
        flags=re.M,
    )


def main() -> None:
    args = parse_args()
    gpu_indices = normalize_gpu_indices(args.gpu_indices)
    workers_per_gpu = int(args.workers_per_gpu)
    base_compose = resolve_base_compose(args.base_compose)
    base_content = base_compose.read_text(encoding="utf-8-sig")
    content = render_compose(
        gpu_indices=gpu_indices,
        workers_per_gpu=workers_per_gpu,
        base_content=base_content,
        base_compose=base_compose,
        image=args.image,
    )
    output = Path(args.output) if args.output else base_compose.with_name(DEFAULT_OUTPUT)
    if output.resolve().parent != base_compose.parent:
        content = rebase_compose_paths(content, base_compose.parent, output.resolve().parent)
    if args.dry_run:
        print(content, end="")
        return

    if output.resolve() == base_compose:
        raise SystemExit("Refusing to overwrite --base-compose with generated output")
    output.write_text(content, encoding="utf-8", newline="\n")
    print(
        f"Wrote {output} for {len(gpu_indices)} GPU(s), "
        f"{workers_per_gpu} worker(s) per GPU."
    )


if __name__ == "__main__":
    main()
