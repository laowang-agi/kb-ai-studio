import asyncio
import gc
import inspect
import os
import threading
import warnings

warnings.filterwarnings("ignore", category=FutureWarning)
warnings.filterwarnings("ignore", category=UserWarning)

_tts_v2_instance = None
_tts_v2_low_vram = None
_tts_v2_backend = None
_vllm_loop = None
_vllm_thread = None
_vllm_loop_lock = threading.Lock()

_BASE_DIR = os.path.dirname(os.path.abspath(__file__))
_DEFAULT_MODEL_DIR = os.path.join(_BASE_DIR, "checkpoints")
_DEFAULT_CFG_PATH = os.path.join(_DEFAULT_MODEL_DIR, "config.yaml")
_DEFAULT_VLLM_MODEL_DIR = os.path.join(
    _BASE_DIR,
    "checkpoints_vllm",
    "IndexTTS-2-vLLM",
)


def _env_bool(name: str, default: bool = False) -> bool:
    value = str(os.getenv(name, "")).strip().lower()
    if not value:
        return default
    return value in {"1", "true", "yes", "on", "y"}


def _env_float(name: str, default: float) -> float:
    value = str(os.getenv(name, "")).strip()
    if not value:
        return default
    try:
        return float(value)
    except ValueError:
        return default


def _use_vllm_backend() -> bool:
    return _env_bool("INDEXTTS2_USE_VLLM", False)


def _vllm_model_dir() -> str:
    return str(os.getenv("INDEXTTS2_VLLM_MODEL_DIR") or _DEFAULT_VLLM_MODEL_DIR)


def _configure_vllm_runtime() -> None:
    # vLLM forks worker processes by default. In a long-lived GPU worker, CUDA may
    # already be initialized by another task, so use spawn to avoid CUDA re-init
    # failures in the engine subprocess.
    os.environ.setdefault("VLLM_WORKER_MULTIPROC_METHOD", "spawn")


def _vllm_loop_runner(loop: asyncio.AbstractEventLoop) -> None:
    asyncio.set_event_loop(loop)
    loop.run_forever()


def _get_vllm_loop() -> asyncio.AbstractEventLoop:
    global _vllm_loop, _vllm_thread
    with _vllm_loop_lock:
        if _vllm_loop is not None and _vllm_loop.is_running():
            return _vllm_loop
        _vllm_loop = asyncio.new_event_loop()
        _vllm_thread = threading.Thread(
            target=_vllm_loop_runner,
            args=(_vllm_loop,),
            name="indextts2-vllm-loop",
            daemon=True,
        )
        _vllm_thread.start()
        return _vllm_loop


def _run_on_vllm_loop(coro):
    return asyncio.run_coroutine_threadsafe(coro, _get_vllm_loop()).result()


async def _create_vllm_instance(
    model_dir: str,
    use_fp16: bool,
    device,
    use_cuda_kernel: bool,
):
    _configure_vllm_runtime()
    from libs.voicevloning.indextts2.indextts.infer_vllm_v2 import IndexTTS2 as VllmIndexTTS2

    return VllmIndexTTS2(
        model_dir=model_dir,
        is_fp16=_env_bool("INDEXTTS2_VLLM_FP16", use_fp16),
        device=device,
        use_cuda_kernel=use_cuda_kernel,
        gpu_memory_utilization=_env_float("INDEXTTS2_VLLM_GPU_MEMORY_UTILIZATION", 0.25),
        qwenemo_gpu_memory_utilization=_env_float("INDEXTTS2_VLLM_QWENEMO_GPU_MEMORY_UTILIZATION", 0.10),
    )


async def _infer_vllm(tts, **kwargs):
    return await tts.infer(**kwargs)


async def _shutdown_if_supported(obj) -> None:
    if obj is None:
        return
    for method_name in ("shutdown", "close"):
        method = getattr(obj, method_name, None)
        if not callable(method):
            continue
        result = method()
        if inspect.isawaitable(result):
            await result
        return


async def _release_vllm_instance(tts) -> None:
    gpt_llm = getattr(getattr(tts, "gpt", None), "llm", None)
    qwen_llm = getattr(getattr(tts, "qwen_emo", None), "model", None)
    await _shutdown_if_supported(gpt_llm)
    await _shutdown_if_supported(qwen_llm)


def release_tts_v2_instance():
    """Release the cached IndexTTS2 instance and CUDA cache."""
    global _tts_v2_instance, _tts_v2_low_vram, _tts_v2_backend
    if _tts_v2_instance is None:
        return
    print("[V2] Releasing IndexTTS2 model and CUDA cache...")
    if _tts_v2_backend == "vllm":
        try:
            _run_on_vllm_loop(_release_vllm_instance(_tts_v2_instance))
        except Exception as exc:
            print(f"[V2] Failed to shutdown IndexTTS2 vLLM engine: {exc}")
    _tts_v2_instance = None
    _tts_v2_low_vram = None
    _tts_v2_backend = None

    gc.collect()
    try:
        import torch

        if torch.cuda.is_available():
            torch.cuda.empty_cache()
            torch.cuda.ipc_collect()
    except Exception:
        pass


def get_tts_v2_instance(
    cfg_path=_DEFAULT_CFG_PATH,
    model_dir=_DEFAULT_MODEL_DIR,
    use_fp16=True,
    device=None,
    low_vram=True,
    use_deepspeed=False,
    use_cuda_kernel=False,
):
    """Return the process-local IndexTTS2 singleton."""
    global _tts_v2_instance, _tts_v2_low_vram, _tts_v2_backend
    backend = "vllm" if _use_vllm_backend() else "local"

    if _tts_v2_instance is not None and _tts_v2_backend != backend:
        print(f"[V2] Backend switch: {_tts_v2_backend} -> {backend}; reinitializing model...")
        release_tts_v2_instance()

    if backend == "local" and _tts_v2_instance is not None and _tts_v2_low_vram != low_vram:
        print(f"[V2] low_vram mode switch: {_tts_v2_low_vram} -> {low_vram}; reinitializing model...")
        release_tts_v2_instance()

    if _tts_v2_instance is None:
        if backend == "vllm":
            vllm_model_dir = _vllm_model_dir()
            cfg = os.path.join(vllm_model_dir, "config.yaml")
            if not os.path.isfile(cfg):
                raise FileNotFoundError(
                    "INDEXTTS2_USE_VLLM=true but vLLM weights were not found. "
                    f"Expected config.yaml at: {cfg}"
                )
            print(f"[V2] Initializing IndexTTS2 vLLM backend from {vllm_model_dir}...")
            _tts_v2_instance = _run_on_vllm_loop(
                _create_vllm_instance(
                    vllm_model_dir,
                    use_fp16,
                    device,
                    use_cuda_kernel,
                )
            )
        else:
            print("[V2] Initializing local IndexTTS2 backend...")
            from libs.voicevloning.indextts2.indextts.infer_v2 import IndexTTS2

            _tts_v2_instance = IndexTTS2(
                cfg_path=cfg_path,
                model_dir=model_dir,
                use_fp16=use_fp16,
                device=device,
                low_vram=low_vram,
                use_deepspeed=use_deepspeed,
                use_cuda_kernel=use_cuda_kernel,
            )

        _tts_v2_low_vram = low_vram
        _tts_v2_backend = backend
        print(f"[V2] IndexTTS2 {backend} backend initialized.")
    return _tts_v2_instance


def tts_v2_infer(
    ref_audio,
    text,
    output_path,
    speaking_speed=1.0,
    emo_vector=None,
    emo_audio=None,
    emo_alpha=1.0,
    verbose=False,
    max_text_tokens_per_segment=120,
    low_vram=True,
    progress_callback=None,
    **kwargs,
):
    """Run IndexTTS2 inference and return the generated output path."""
    tts = get_tts_v2_instance(low_vram=low_vram)
    previous_progress = getattr(tts, "gr_progress", None)
    if progress_callback is not None:
        tts.gr_progress = progress_callback
    try:
        infer_kwargs = {
            "spk_audio_prompt": ref_audio,
            "text": text,
            "output_path": output_path,
            "speaking_speed": speaking_speed,
            "emo_vector": emo_vector,
            "emo_audio_prompt": emo_audio,
            "emo_alpha": emo_alpha,
            "verbose": verbose,
            **kwargs,
        }
        if _tts_v2_backend == "vllm":
            infer_kwargs["max_text_tokens_per_sentence"] = max_text_tokens_per_segment
            return _run_on_vllm_loop(_infer_vllm(tts, **infer_kwargs))

        infer_kwargs["max_text_tokens_per_segment"] = max_text_tokens_per_segment
        return tts.infer(**infer_kwargs)
    finally:
        if progress_callback is not None:
            tts.gr_progress = previous_progress
