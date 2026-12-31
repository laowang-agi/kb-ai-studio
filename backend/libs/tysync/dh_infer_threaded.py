# -*- coding: utf-8 -*-
import gc
import os
import shutil
import sys
import tempfile
import uuid  # 仍可用于生成内部唯一标识符（如果需要）
# 在导入cv2box前设置环境变量
os.environ['CV_MULTI_MODE'] = 'multi-thread'  # 虽然这里用线程，但保留以防cv2box内部需要

# 添加警告过滤
import warnings
# 忽略 PyTorch 的特定警告
warnings.filterwarnings("ignore", category=UserWarning, module="torch")
# 忽略所有来自 torch.nn.functional 的警告
warnings.filterwarnings("ignore", module="torch.nn.functional")
# 忽略来自 ty_interface.py 文件的特定警告
warnings.filterwarnings("ignore", message="Creating a tensor from a list of numpy.ndarrays is extremely slow")
# 新增：忽略 torch.load 的 FutureWarning
warnings.filterwarnings("ignore", category=FutureWarning, message=".*You are using `torch.load` with `weights_only=False`.*")

import subprocess
import threading
import time
import traceback
from enum import Enum
from queue import Queue, Empty, Full # 使用线程安全的 queue
import cv2
import librosa
import numpy as np
import torch
import torch.serialization # <--- 新增导入
import numpy.core.multiarray # <--- 新增导入
from cv2box import CVImage
# Linker 和 CVVideoWriterThread 可能基于 multiprocessing，需要检查或重写
# 为了简单起见，这里暂时不使用它们，直接在 write_video_thread 中处理超分（如果需要）
# from cv2box.cv_gears import Linker, Queue as CVBoxQueue, CVVideoWriterThread 
from tysync.img_det_tools.img_det import FaceDetect, pfpld
from tysync.img_det_tools.pose_aux import Headpose
from tysync.img_lib.super_res import GFPGAN
from tysync.FaceFlowNet.ty_interface import DigitalHumanModel
from tysync.a3d_preprocess import op
from tysync.wenet.compute_ctc_att_bnf import get_weget
from tysync.wenet.compute_ctc_att_bnf import load_ppg_model
from tysync.y_utils.config import GlobalConfig # 假设这个配置类存在且可用

import concurrent.futures
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Dict, Any, Optional, List, Callable
import queue
import random
try:
    from libs.kb_utils.ffmpeg_resolver import resolve_ffmpeg_path
except ImportError:
    try:
        from kb_utils.ffmpeg_resolver import resolve_ffmpeg_path
    except ImportError:
        def resolve_ffmpeg_path():
            return "ffmpeg"
try:
    from libs.tysync.selection_helper import get_progress_bar
except ImportError:
    try:
        from selection_helper import get_progress_bar
    except ImportError:
        # Fallback if selection_helper is not available
        def get_progress_bar(*args, **kwargs):
            return None

# 删除全局超分开关
# global enable_super_resolution
# enable_super_resolution = False  # 删除这行


ProgressCallback = Callable[[Optional[float], str], None]
_progress_callbacks: Dict[str, ProgressCallback] = {}
_progress_callbacks_lock = threading.Lock()


MOTION_FRAME_CACHE_MB_ENV = "KB_DH_MOTION_FRAME_CACHE_MB"
MOTION_PIPELINE_QUEUE_BATCHES_ENV = "KB_DH_PIPELINE_QUEUE_BATCHES"
DEFAULT_MOTION_FRAME_CACHE_MB = 512
DEFAULT_PIPELINE_QUEUE_BATCHES = 2
DEFAULT_VIDEO_WRITER_QUEUE_TIMEOUT_SECONDS = 600
PIPELINE_ABORT_POLL_SECONDS = 0.2
MIN_PUBLISHED_VIDEO_BYTES = 1024


def _bounded_env_int(name: str, default: int, minimum: int, maximum: int) -> int:
    """Read a defensive integer setting without allowing unsafe memory limits."""
    raw = str(os.getenv(name, "") or "").strip()
    try:
        value = int(raw) if raw else int(default)
    except (TypeError, ValueError):
        value = int(default)
    return max(minimum, min(maximum, value))


def _motion_frame_cache_budget_bytes() -> int:
    # A 1080p BGR frame is about 5.9 MiB. 512 MiB keeps roughly 86 frames,
    # enough for the usual short reverse segments without ever caching a video.
    cache_mb = _bounded_env_int(
        MOTION_FRAME_CACHE_MB_ENV,
        DEFAULT_MOTION_FRAME_CACHE_MB,
        16,
        2048,
    )
    return cache_mb * 1024 * 1024


def _pipeline_queue_batches() -> int:
    # Queues contain uncompressed image batches. Keeping the historical size of
    # 50 can itself retain several GiB for 1080p input even after frame streaming.
    return _bounded_env_int(
        MOTION_PIPELINE_QUEUE_BATCHES_ENV,
        DEFAULT_PIPELINE_QUEUE_BATCHES,
        1,
        8,
    )


def _video_writer_queue_timeout_seconds() -> int:
    """Bound a stalled writer without making normal GPU batches time out."""
    return _bounded_env_int(
        "KB_DH_VIDEO_WRITER_QUEUE_TIMEOUT_SECONDS",
        DEFAULT_VIDEO_WRITER_QUEUE_TIMEOUT_SECONDS,
        30,
        3600,
    )


class PipelineAborted(RuntimeError):
    """Raised inside a pipeline stage when another stage has already failed."""


def _abortable_queue_put(
    target_queue: Queue,
    value: Any,
    abort_event: Optional[threading.Event],
    *,
    timeout: Optional[float] = None,
) -> None:
    """Put while polling a per-task abort event instead of blocking for minutes."""
    deadline = None if timeout is None else time.monotonic() + max(0.0, float(timeout))
    while True:
        if abort_event is not None and abort_event.is_set():
            raise PipelineAborted("数字人口型流水线已终止")
        wait_seconds = PIPELINE_ABORT_POLL_SECONDS
        if deadline is not None:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise Full
            wait_seconds = min(wait_seconds, remaining)
        try:
            target_queue.put(value, block=True, timeout=wait_seconds)
            return
        except Full:
            if deadline is not None and time.monotonic() >= deadline:
                raise


def _abortable_queue_get(
    source_queue: Queue,
    abort_event: Optional[threading.Event],
    *,
    timeout: Optional[float] = None,
) -> Any:
    """Get while polling a per-task abort event instead of waiting indefinitely."""
    deadline = None if timeout is None else time.monotonic() + max(0.0, float(timeout))
    while True:
        if abort_event is not None and abort_event.is_set():
            raise PipelineAborted("数字人口型流水线已终止")
        wait_seconds = PIPELINE_ABORT_POLL_SECONDS
        if deadline is not None:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise Empty
            wait_seconds = min(wait_seconds, remaining)
        try:
            return source_queue.get(block=True, timeout=wait_seconds)
        except Empty:
            if deadline is not None and time.monotonic() >= deadline:
                raise


def _signal_pipeline_abort(
    abort_event: Optional[threading.Event],
    abort_callback: Optional[Callable[[str], None]],
    reason: str,
) -> None:
    """Record a failure reason before waking every blocked pipeline stage."""
    if abort_callback is not None:
        try:
            abort_callback(reason)
            return
        except Exception as exc:
            print(f"数字人口型流水线记录终止原因失败: {exc}", flush=True)
    if abort_event is not None:
        abort_event.set()


class BoundedVideoFrameReader:
    """Random/sequential video reader with a strict byte-bounded LRU cache.

    Motion generalisation occasionally walks backwards over recently decoded
    frames. A small LRU preserves that performance characteristic while avoiding
    the previous all-frames list (which could retain tens of GiB).
    """

    def __init__(
        self,
        video_path: str,
        *,
        max_cache_bytes: Optional[int] = None,
        capture_factory: Optional[Callable[[str], Any]] = None,
    ) -> None:
        self.video_path = video_path
        self.max_cache_bytes = max(
            1,
            int(max_cache_bytes or _motion_frame_cache_budget_bytes()),
        )
        factory = capture_factory or cv2.VideoCapture
        self._capture = factory(video_path)
        if self._capture is None or not self._capture.isOpened():
            self.close()
            raise IOError(f"Cannot open driver video: {video_path}")

        self._cache: "OrderedDict[int, np.ndarray]" = OrderedDict()
        self.cache_bytes = 0
        self.peak_cache_bytes = 0
        self.peak_cache_frames = 0
        self.read_count = 0
        self.seek_count = 0
        self._next_decode_index: Optional[int] = None

    @property
    def cached_frame_count(self) -> int:
        return len(self._cache)

    def _seek(self, frame_index: int) -> None:
        result = self._capture.set(cv2.CAP_PROP_POS_FRAMES, frame_index)
        if result is False:
            raise IOError(
                f"Cannot seek driver video to frame {frame_index}: {self.video_path}"
            )
        self.seek_count += 1
        self._next_decode_index = frame_index

    def _remember(self, frame_index: int, frame: np.ndarray) -> None:
        frame_bytes = int(getattr(frame, "nbytes", 0) or 0)
        if frame_bytes <= 0 or frame_bytes > self.max_cache_bytes:
            return

        while self._cache and self.cache_bytes + frame_bytes > self.max_cache_bytes:
            _, evicted = self._cache.popitem(last=False)
            self.cache_bytes -= int(evicted.nbytes)

        self._cache[frame_index] = frame
        self.cache_bytes += frame_bytes
        self.peak_cache_bytes = max(self.peak_cache_bytes, self.cache_bytes)
        self.peak_cache_frames = max(self.peak_cache_frames, len(self._cache))

    def get(self, frame_index: int) -> np.ndarray:
        if frame_index < 0:
            raise IndexError(f"Driver frame index must be non-negative: {frame_index}")

        cached = self._cache.get(frame_index)
        if cached is not None:
            self._cache.move_to_end(frame_index)
            return cached

        if self._capture is None:
            raise RuntimeError("Driver video reader is already closed")
        if self._next_decode_index != frame_index:
            self._seek(frame_index)

        ok, frame = self._capture.read()
        self.read_count += 1
        if not ok or frame is None or not isinstance(frame, np.ndarray) or frame.size == 0:
            raise IOError(
                f"Cannot decode driver video frame {frame_index}; "
                "the video may be truncated or damaged"
            )

        self._next_decode_index = frame_index + 1
        self._remember(frame_index, frame)
        return frame

    def get_many(self, frame_indices: List[int]) -> List[np.ndarray]:
        """Decode a batch with forward runs, avoiding one seek per reverse frame.

        OpenCV/FFmpeg reverse seeking is expensive. For a descending run whose
        frames are no longer in the LRU, decode the bounded span once in forward
        order and then return it in the requested order.
        """
        if not frame_indices:
            return []
        if any(frame_index < 0 for frame_index in frame_indices):
            raise IndexError("Driver frame indices must be non-negative")

        results: List[Optional[np.ndarray]] = [None] * len(frame_indices)
        missing_by_index: Dict[int, List[int]] = {}
        for output_position, frame_index in enumerate(frame_indices):
            cached = self._cache.get(frame_index)
            if cached is not None:
                self._cache.move_to_end(frame_index)
                results[output_position] = cached
            else:
                missing_by_index.setdefault(frame_index, []).append(output_position)

        if missing_by_index:
            sorted_missing = sorted(missing_by_index)
            run_start = sorted_missing[0]
            run_end = run_start
            runs: List[tuple[int, int]] = []
            for frame_index in sorted_missing[1:]:
                if frame_index == run_end + 1:
                    run_end = frame_index
                else:
                    runs.append((run_start, run_end))
                    run_start = run_end = frame_index
            runs.append((run_start, run_end))

            for start, end in runs:
                if self._next_decode_index != start:
                    self._seek(start)
                for frame_index in range(start, end + 1):
                    ok, frame = self._capture.read()
                    self.read_count += 1
                    if not ok or frame is None or not isinstance(frame, np.ndarray) or frame.size == 0:
                        raise IOError(
                            f"Cannot decode driver video frame {frame_index}; "
                            "the video may be truncated or damaged"
                        )
                    self._next_decode_index = frame_index + 1
                    self._remember(frame_index, frame)
                    for output_position in missing_by_index[frame_index]:
                        results[output_position] = frame

        if any(frame is None for frame in results):
            raise RuntimeError("Driver frame batch decoder returned an incomplete batch")
        return [frame for frame in results if frame is not None]

    def close(self) -> None:
        capture = getattr(self, "_capture", None)
        self._capture = None
        if capture is not None:
            try:
                capture.release()
            except Exception:
                pass
        cache = getattr(self, "_cache", None)
        if cache is not None:
            cache.clear()
        self.cache_bytes = 0

    def __enter__(self) -> "BoundedVideoFrameReader":
        return self

    def __exit__(self, exc_type, exc_value, traceback_value) -> None:
        self.close()


def _register_progress_callback(task_id: str, callback: ProgressCallback | None) -> None:
    if callback is None:
        return
    with _progress_callbacks_lock:
        _progress_callbacks[task_id] = callback


def _clear_progress_callback(task_id: str) -> None:
    with _progress_callbacks_lock:
        _progress_callbacks.pop(task_id, None)


def _emit_progress_callback(task_id: str, progress: Optional[float], message: str) -> None:
    with _progress_callbacks_lock:
        callback = _progress_callbacks.get(task_id)
    if callback is None:
        return
    try:
        callback(progress, message)
    except Exception as exc:
        print(f"[口型推理][{task_id}] 进度回调失败: {exc}", flush=True)


def _log_infer_progress(task_id: str, message: str) -> None:
    _emit_progress_callback(task_id, None, message)
    print(f"[口型推理][{task_id}] {message}", flush=True)


def _log_infer_progress_bar(
    task_id: str,
    completed: int,
    total: int,
    last_percent: int,
    label: str = "进度",
) -> int:
    if total <= 0:
        return last_percent
    percent = max(0, min(100, int(completed * 100 / total)))
    if percent < 100 and percent < last_percent + 5:
        return last_percent
    _emit_progress_callback(task_id, percent / 100, f"{label} {percent}%")
    print(
        f"[PROGRESS_UPDATE][口型推理][{label}][{task_id}]: {percent:3d}% ({completed}/{total})",
        flush=True,
    )
    return percent


def create_continuous_sequence(total_frames: int, target_duration: float, fps: int, min_seconds: int = 5, max_seconds: int = 10) -> list:
    """
    创建完全连贯的序列，考虑目标时长
    """
    sequence = []
    current_pos = 0
    target_frames = int(target_duration * fps)

    if total_frames <= 0 or target_frames <= 0 or fps <= 0:
        print(f"警告: 无效的输入参数 total_frames={total_frames}, target_frames={target_frames}, fps={fps}。返回空序列。")
        return []

    while len(sequence) < target_frames:
        # 随机生成当前段落的长度
        segment_seconds = random.uniform(min_seconds, max_seconds)
        segment_frames = int(segment_seconds * fps)

        # 确保不会超出原始视频长度
        end_pos = min(current_pos + segment_frames, total_frames)

        # 向前移动
        forward = list(range(current_pos, end_pos))
        if not forward: # 如果 forward 为空，可能是 current_pos 已经接近 total_frames
             # print(f"警告: 生成的 forward 列表为空 current_pos={current_pos}, end_pos={end_pos}。尝试重置 current_pos。")
             current_pos = 0 # 重置到开头，尝试继续生成
             continue

        # 验证连续性
        if sequence and sequence[-1] + 1 != forward[0]: # 检查是否是严格连续 +1
             # print(f"警告: 序列不连续 sequence[-1]={sequence[-1]}, forward[0]={forward[0]}。尝试修复。")
             # 可以选择插入缺失的帧，或者简单地从新的位置开始
             # 这里选择简单地附加，允许跳跃（如果逻辑允许）
             # 或者，如果需要严格连续，可能需要更复杂的逻辑或调整生成方式
             pass # 暂时允许非严格连续

        sequence.extend(forward)

        # 如果到达原始视频末尾，从头开始，但确保连续性 (这里的逻辑可能需要调整以实现平滑过渡)
        if end_pos >= total_frames - 1:
             # print(f"到达视频末尾 end_pos={end_pos}, total_frames={total_frames}。重置到开头。")
             # 可以选择倒放一段再跳到开头，或者直接跳
             # 这里简单重置
             current_pos = 0
        else:
            # 回退并继续 (这里的逻辑可能需要调整以实现平滑过渡)
            # 简单的回退可能导致重复帧，考虑向前跳跃一小段
            backward_start = max(0, end_pos - int(random.uniform(1,3) * fps)) # 随机回退 1-3 秒
            backward = list(range(end_pos-1, backward_start, -1))
            if backward: # 仅在 backward 非空时添加
                sequence.extend(backward)
                current_pos = backward[-1] # 从回退的最后一帧继续
            else:
                current_pos = end_pos - 1 # 如果无法回退，从上一帧继续

    return sequence[:target_frames]  # 确保精确达到目标时长

# --- 定义一个任务数据类 ---
@dataclass
class TaskData:
    task_id: str  # 内部生成的唯一任务ID
    audio_path: str
    drivered_path: str
    output_file: str  # 直接使用完整输出文件路径
    fps: int = 0
    width: int = 0
    height: int = 0
    total_frames: int = 0 # 音频特征的帧数
    driver_total_frames: int = 0 # 驱动视频的总帧数
    driver_fps: int = 0          # 驱动视频的帧率
    audio_features: Any = None
    status: str = "pending"  # pending, processing, done, error
    result: Any = None
    error_message: str = ""
    use_super_resolution: bool = False  # 直接默认为False，不再使用None表示使用全局配置
    use_action_generalization: bool = False # <--- 新增：是否启用动作泛化
    start_frame: int = 0  # 视频起始帧位置 (在非泛化模式下可能有用)
    batch_size: int = 4  # batch_size字段，默认值为16
    paste_method: str = "direct"  # 贴回方式：direct/seamless/mask，mask时启用use_enhanced_blend
    pingpong_loop: bool = True  # 是否使用正序-倒序-正序循环，False则为正序-正序-正序
    abort_event: threading.Event = field(default_factory=threading.Event, repr=False)
    driver_done_event: threading.Event = field(default_factory=threading.Event, repr=False)
    transfer_done_event: threading.Event = field(default_factory=threading.Event, repr=False)
    writer_done_event: threading.Event = field(default_factory=threading.Event, repr=False)
    lifecycle_lock: threading.Lock = field(default_factory=threading.Lock, repr=False)
    abort_reason: str = ""
    driver_submitted: bool = False
    transfer_submitted: bool = False
    writer_submitted: bool = False
    cleanup_started: bool = False

# --- 添加一个全局线程池管理类 ---
class ThreadPoolManager:
    _instance = None
    
    @classmethod
    def instance(cls):
        if cls._instance is None:
            cls._instance = ThreadPoolManager()
        return cls._instance
    
    def __init__(self):
        # 初始化各种队列
        self.driver_task_queue = queue.Queue()
        self.transfer_task_queue = queue.Queue()
        self.writer_task_queue = queue.Queue()
        
        # 任务状态映射
        self.tasks: Dict[str, TaskData] = {}
        
        # 结果队列映射 (task_id -> Queue)
        self.result_queues: Dict[str, queue.Queue] = {}
        
        # 内部通信队列 (线程间)
        self.intermediate_queues: Dict[str, Dict[str, queue.Queue]] = {}
        self._resources_lock = threading.Lock()
        
        # 线程状态
        self.driver_threads_running = False
        self.transfer_threads_running = False
        self.writer_threads_running = False
        
        # 线程列表
        self.driver_threads: List[threading.Thread] = []
        self.transfer_threads: List[threading.Thread] = []
        self.writer_threads: List[threading.Thread] = []
        
        # 线程控制事件
        self.shutdown_event = threading.Event()
        
        # 线程池大小 (可配置)
        self.driver_pool_size = 1  # 可根据需要调整
        self.transfer_pool_size = 1  # 可根据需要调整
        self.writer_pool_size = 1  # 可根据需要调整
    
    def start_pools(self):
        """启动所有线程池"""
        if not self.driver_threads_running:
            self._start_driver_threads()
        if not self.transfer_threads_running:
            self._start_transfer_threads()
        if not self.writer_threads_running:
            self._start_writer_threads()
    
    def shutdown(self):
        """关闭所有线程池"""
        self.shutdown_event.set()
        # 向所有队列发送关闭信号
        for _ in range(len(self.driver_threads)):
            self.driver_task_queue.put(None)
        for _ in range(len(self.transfer_threads)):
            self.transfer_task_queue.put(None)
        for _ in range(len(self.writer_threads)):
            self.writer_task_queue.put(None)
        
        # 等待所有线程结束。超时仍存活时不能假装模型已释放；保留
        # 线程引用并让上层退出 worker，CUDA 进程销毁才是最终保障。
        all_threads = self.driver_threads + self.transfer_threads + self.writer_threads
        for t in all_threads:
            t.join(timeout=10)

        self.driver_threads = [t for t in self.driver_threads if t.is_alive()]
        self.transfer_threads = [t for t in self.transfer_threads if t.is_alive()]
        self.writer_threads = [t for t in self.writer_threads if t.is_alive()]
        self.driver_threads_running = bool(self.driver_threads)
        self.transfer_threads_running = bool(self.transfer_threads)
        self.writer_threads_running = bool(self.writer_threads)
        alive_threads = self.driver_threads + self.transfer_threads + self.writer_threads
        if alive_threads:
            names = ", ".join(t.name for t in alive_threads)
            raise RuntimeError(f"TYSync线程池停止超时: {names}")
        
        print("所有线程池已关闭。")
    
    def _start_driver_threads(self):
        """启动驱动视频处理线程池"""
        for i in range(self.driver_pool_size):
            t = threading.Thread(
                target=self._driver_worker_thread, 
                name=f"DriverPool-Worker-{i}",
                daemon=True
            )
            t.start()
            self.driver_threads.append(t)
        self.driver_threads_running = True
        # print(f"已启动 {self.driver_pool_size} 个驱动视频处理线程。")
        
    def _start_transfer_threads(self):
        """启动音频转换处理线程池"""
        for i in range(self.transfer_pool_size):
            t = threading.Thread(
                target=self._transfer_worker_thread, 
                name=f"TransferPool-Worker-{i}",
                daemon=True
            )
            t.start()
            self.transfer_threads.append(t)
        self.transfer_threads_running = True
        # print(f"已启动 {self.transfer_pool_size} ")
    
    def _start_writer_threads(self):
        """启动视频写入线程池"""
        for i in range(self.writer_pool_size):
            t = threading.Thread(
                target=self._writer_worker_thread, 
                name=f"WriterPool-Worker-{i}",
                daemon=True
            )
            t.start()
            self.writer_threads.append(t)
        self.writer_threads_running = True
        # print(f"已启动 {self.writer_pool_size} 个视频写入线程。")

    @staticmethod
    def _abort_task(task: TaskData, reason: str) -> None:
        reason = str(reason or "数字人口型流水线已终止")
        with task.lifecycle_lock:
            if not task.abort_reason:
                task.abort_reason = reason
            task.status = "error"
            task.error_message = task.abort_reason
            # The reason must be visible before blocked stages observe the event.
            task.abort_event.set()

    @staticmethod
    def _publish_result_once(result_queue: Optional[queue.Queue], value: Any) -> None:
        if result_queue is None:
            return
        try:
            result_queue.put_nowait(value)
        except Full:
            # Another stage already published the authoritative terminal result.
            pass

    def _get_task_resources(self, task_id: str) -> Optional[Dict[str, queue.Queue]]:
        with self._resources_lock:
            return self.intermediate_queues.get(task_id)

    def _get_result_queue(self, task_id: str) -> Optional[queue.Queue]:
        with self._resources_lock:
            return self.result_queues.get(task_id)
    
    def _driver_worker_thread(self):
        """驱动视频处理工作线程"""
        while not self.shutdown_event.is_set():
            task = None
            try:
                task = self.driver_task_queue.get(timeout=1)
                if task is None:
                    break
                task_id = task.task_id
                if task.abort_event.is_set():
                    continue
                resources = self._get_task_resources(task_id)
                if resources is None:
                    raise RuntimeError("驱动阶段资源已被提前清理")
                drivered_queue = resources["drivered_queue"]
                drivered_video_thread(
                    task_id,
                    drivered_queue,
                    task.drivered_path,
                    task.audio_features,
                    task.batch_size,
                    task.driver_total_frames,
                    task.driver_fps,
                    task.use_action_generalization,
                    start_frame=task.start_frame,
                    pingpong_loop=task.pingpong_loop,
                    abort_event=task.abort_event,
                    abort_callback=lambda reason, current=task: self._abort_task(current, reason),
                )
                if not task.abort_event.is_set():
                    task.status = "driver_done"
            except queue.Empty:
                continue
            except PipelineAborted:
                pass
            except Exception as e:
                print(f"驱动视频处理线程发生异常: {e}")
                if task is not None:
                    self._abort_task(task, f"驱动视频处理线程异常: {e}")
            finally:
                if task is not None:
                    task.driver_done_event.set()
                    self.driver_task_queue.task_done()
    
    def _transfer_worker_thread(self):
        """音频转换处理工作线程"""
        while not self.shutdown_event.is_set():
            task = None
            try:
                task = self.transfer_task_queue.get(timeout=1)
                if task is None:
                    break
                task_id = task.task_id
                if task.abort_event.is_set():
                    continue
                resources = self._get_task_resources(task_id)
                if resources is None:
                    raise RuntimeError("推理阶段资源已被提前清理")
                drivered_queue = resources["drivered_queue"]
                output_imgs_queue = resources["output_imgs_queue"]
                audio_transfer_thread(
                    drivered_queue,
                    output_imgs_queue,
                    task.batch_size,  # batch_size=4
                    global_digital_human_model,  # 使用全局预加载模型
                    global_scrfd_detector,
                    global_scrfd_predictor,
                    global_headpose_model,
                    task_id,
                    task.total_frames,
                    task.use_super_resolution,  # 传递任务的超分配置
                    task.paste_method,  # 传递贴回方式参数
                    abort_event=task.abort_event,
                    abort_callback=lambda reason, current=task: self._abort_task(current, reason),
                )
                if not task.abort_event.is_set():
                    task.status = "transfer_done"
            except queue.Empty:
                continue
            except PipelineAborted:
                pass
            except Exception as e:
                print(f"音频转换线程发生异常: {e}")
                if task is not None:
                    self._abort_task(task, f"音频转换线程异常: {e}")
            finally:
                if task is not None:
                    task.transfer_done_event.set()
                    self.transfer_task_queue.task_done()
    
    def _writer_worker_thread(self):
        """视频写入工作线程"""
        while not self.shutdown_event.is_set():
            task = None
            try:
                task = self.writer_task_queue.get(timeout=1)
                if task is None:
                    break
                task_id = task.task_id
                resources = self._get_task_resources(task_id)
                result_queue = self._get_result_queue(task_id)
                if resources is None or result_queue is None:
                    raise RuntimeError("写入阶段资源已被提前清理")
                output_imgs_queue = resources["output_imgs_queue"]
                temp_dir = os.path.dirname(task.output_file)
                write_succeeded = write_video_thread(
                    output_imgs_queue,
                    temp_dir,  # 临时目录
                    task.output_file,  # 输出文件完整路径
                    task_id,  # 内部任务ID
                    task.audio_path,  # 音频路径
                    result_queue,  # 结果队列
                    task.width,  # 宽度
                    task.height,  # 高度
                    task.fps,  # 帧率
                    expected_frames=task.total_frames,
                    abort_event=task.abort_event,
                    abort_callback=lambda reason, current=task: self._abort_task(current, reason),
                    abort_reason_getter=lambda current=task: current.abort_reason,
                )
                if write_succeeded:
                    task.status = "writer_done"
                else:
                    self._abort_task(task, task.abort_reason or "视频写入失败，未发布不完整文件")
            except queue.Empty:
                continue
            except PipelineAborted:
                pass
            except Exception as e:
                print(f"视频写入线程发生异常: {e}")
                if task is not None:
                    reason = f"视频写入线程异常: {e}"
                    self._abort_task(task, reason)
                    self._publish_result_once(self._get_result_queue(task.task_id), [False, reason])
            finally:
                if task is not None:
                    task.writer_done_event.set()
                    self.writer_task_queue.task_done()
    
    def submit_task(self, audio_path, drivered_path, output_file, use_super_resolution=False, use_action_generalization=False, start_frame=0, batch_size=16, paste_method="direct", pingpong_loop=True):
        """提交一个新任务到线程池"""
        # 确保线程池已启动
        self.start_pools()

        # 生成内部任务ID
        task_id = f"task_{uuid.uuid4().hex[:8]}"

        # 创建任务数据
        task = TaskData(
            task_id=task_id,
            audio_path=audio_path,
            drivered_path=drivered_path,
            output_file=output_file,
            use_super_resolution=use_super_resolution,
            use_action_generalization=use_action_generalization,
            start_frame=start_frame,
            batch_size=batch_size,
            paste_method=paste_method,
            pingpong_loop=pingpong_loop
        )
        
        # 创建此任务的中间队列
        pipeline_queue_batches = _pipeline_queue_batches()
        with self._resources_lock:
            self.intermediate_queues[task_id] = {
                "drivered_queue": queue.Queue(pipeline_queue_batches),
                "output_imgs_queue": queue.Queue(pipeline_queue_batches),
            }
            self.result_queues[task_id] = queue.Queue(1)
            self.tasks[task_id] = task
        
        return task
    
    def process_task(self, task):
        """处理一个任务的完整流程"""
        task_id = task.task_id
        
        try:
            # 1. 获取视频信息
            _log_infer_progress(task_id, "获取驱动视频信息")
            fps, width, height, fourcc = get_video_info(task.drivered_path)
            # 获取驱动视频总帧数 (需要调用 cv2)
            cap_temp = cv2.VideoCapture(task.drivered_path)
            if not cap_temp.isOpened():
                 raise IOError(f"无法打开驱动视频 {task.drivered_path} 以获取帧数。")
            driver_total_frames = int(cap_temp.get(cv2.CAP_PROP_FRAME_COUNT))
            cap_temp.release()

            task.fps = fps # 这里可能是音频对应的目标fps，但也可能是驱动视频fps，需要确认
            task.width = width
            task.height = height
            task.driver_total_frames = driver_total_frames # <--- 存储驱动视频总帧数
            task.driver_fps = fps                        # <--- 存储驱动视频帧率 (假设与输出FPS一致)
            _log_infer_progress(task_id, f"驱动视频信息完成，fps={fps}，size={width}x{height}，frames={driver_total_frames}")
            
            # 2. 获取音频特征
            _log_infer_progress(task_id, "开始提取音频特征")
            # 注意：这里的 fps 参数应为目标输出的 fps
            # 新增：预处理音频，解决ffmpeg可能的格式问题
            temp_dir = os.path.dirname(task.output_file)
            temp_audio_path = os.path.join(temp_dir, f"temp_audio_{task.task_id}.wav")
            os.makedirs(temp_dir, exist_ok=True)
            processed_audio_path = preprocess_audio(task.audio_path, temp_audio_path)
            
            audio_wenet_feature = get_aud_feat1(processed_audio_path, fps=task.fps, wenet_model=global_wenet_model)
            task.audio_features = audio_wenet_feature
            task.total_frames = len(audio_wenet_feature) # 这是音频特征长度
            _log_infer_progress(task_id, f"音频特征提取完成，feature_frames={task.total_frames}")
            
            # 3. 将任务提交到各个队列
            task.status = "processing"
            _log_infer_progress(task_id, "提交驱动/音频/写入线程，开始正式推理")
            
            # 更新任务中的音频路径，以便 writer 线程使用处理过的文件
            task.audio_path = processed_audio_path
            
            # 提交到驱动视频线程
            task.driver_submitted = True
            self.driver_task_queue.put(task)
            
            # 提交到音频转换线程
            task.transfer_submitted = True
            self.transfer_task_queue.put(task)
            
            # 提交到视频写入线程
            task.writer_submitted = True
            self.writer_task_queue.put(task)
            _log_infer_progress(task_id, "驱动线程、音频线程、写入线程已启动")
            
            # 4. 等待结果
            _log_infer_progress(task_id, "等待推理结果输出")
            waited_seconds = 0
            while True:
                try:
                    result_queue = self._get_result_queue(task_id)
                    if result_queue is None:
                        raise RuntimeError("任务结果资源已被提前清理")
                    state, result_path = result_queue.get(timeout=1)
                    break
                except Empty:
                    waited_seconds += 1
                    if task.abort_event.is_set() and task.writer_done_event.is_set():
                        state = False
                        result_path = task.abort_reason or "数字人口型流水线已终止"
                        break
            
            if state:
                task.status = "done"
                task.result = result_path
                _log_infer_progress(task_id, f"推理完成，output={result_path}")
                return 0, result_path
            else:
                task.status = "error"
                task.error_message = result_path
                _log_infer_progress(task_id, f"推理失败，reason={result_path}")
                return 1, f'生成错误: {result_path}'
            
        except Exception as e:
            self._abort_task(task, str(e))
            print(f"[{task_id}] 任务处理失败: {e}")
            traceback.print_exc()
            return 1, f"任务处理异常: {e}"
        finally:
            # 清理资源
            try:
                threading.Thread(
                    target=self._cleanup_task_resources,
                    args=(task_id,),
                    name=f"TYSyncCleanup-{task_id}",
                    daemon=True,
                ).start()
            except Exception as e:
                print(f"[{task_id}] 清理资源失败: {e}")
    
    def _cleanup_task_resources(self, task_id):
        """Remove task maps only after every submitted stage has stopped."""
        try:
            with self._resources_lock:
                task = self.tasks.get(task_id)
            if task is None:
                return
            with task.lifecycle_lock:
                if task.cleanup_started:
                    return
                task.cleanup_started = True

            stage_events = (
                (task.driver_submitted, task.driver_done_event),
                (task.transfer_submitted, task.transfer_done_event),
                (task.writer_submitted, task.writer_done_event),
            )
            # The per-task abort event makes queue waits wake within 200 ms. Do
            # not remove maps until all submitted stages confirm they exited.
            for submitted, done_event in stage_events:
                if submitted:
                    done_event.wait()

            if 'temp_audio_' in os.path.basename(task.audio_path) and os.path.exists(task.audio_path):
                try:
                    os.remove(task.audio_path)
                except OSError as exc:
                    print(f"[{task_id}] 清理临时音频失败: {exc}")

            with self._resources_lock:
                self.intermediate_queues.pop(task_id, None)
                self.result_queues.pop(task_id, None)
                self.tasks.pop(task_id, None)
        except Exception as e:
            print(f"[{task_id}] 清理资源时发生异常: {e}")

# --- 将全局变量声明提前，但不立即加载模型 ---
global_wenet_model = None
global_digital_human_model = None
global_scrfd_detector = None
global_scrfd_predictor = None
global_headpose_model = None
models_loaded = False
_is_loading_models = False  # 防止并发加载

def load_models():
    """加载所有需要的深度学习模型，只在第一次调用时执行实际加载"""
    global global_wenet_model, global_digital_human_model, global_scrfd_detector
    global global_scrfd_predictor, global_headpose_model, models_loaded
    global _is_loading_models
    
    # 如果模型已经加载或正在加载中，直接返回
    if models_loaded or _is_loading_models:
        return models_loaded
    
    # 设置加载中标志，防止并发加载
    _is_loading_models = True
    
    try:
        # print("正在加载模型...") # 可以取消注释以查看加载过程
        # Wenet 模型 (用于音频特征提取)
        try:
            # 使用 safe_globals 上下文管理器加载 Wenet 模型（如果可用）
            try:
                with torch.serialization.safe_globals([numpy.core.multiarray._reconstruct]):
                    global_wenet_model = load_ppg_model('models/train_conf_multi.yaml', 'models/wenetmodel.pt', 'cuda')
            except AttributeError:
                # PyTorch 版本不支持 safe_globals，直接加载
                global_wenet_model = load_ppg_model('models/train_conf_multi.yaml', 'models/wenetmodel.pt', 'cuda')
        except AttributeError as e:
             # 捕获 'NoneType' object has no attribute '__globals__' 错误
             if "'NoneType' object has no attribute '__globals__'" in str(e):
                  print("\n加载 Wenet 模型时发生 AttributeError（可能与 typeguard 或 ConformerEncoder 导入有关）。")
                  print(f"错误详情: {e}")
                  print("请检查 compute_ctc_att_bnf.py 和 encoder.py 文件中的导入和类定义。")
                  # 新增提示，指出 .pyd 和 typeguard 的冲突
                  print("\n*** 重要提示 ***")
                  print("这个错误经常发生在相关 Python 代码被编译成 .pyd 模块后。")
                  print("编译过程可能影响了 typeguard 库获取函数元信息的能力。")
                  print("请尝试以下方法解决：")
                  print("  1. 在编译 .pyd 之前，找到并注释掉 encoder.py 或 compute_ctc_att_bnf.py 中与 ConformerEncoder 相关的 @typechecked 装饰器。")
                  print("  2. 检查你的编译工具（如 Nuitka/Cython）是否有兼容性选项。")
                  print("*****************\n")
                  raise # 重新抛出异常，以便上层知道加载失败
             else:
                  print(f"加载 Wenet 模型时发生未预期的 AttributeError: {e}")
                  traceback.print_exc() # 打印其他 AttributeError 的 traceback
                  raise # 重新抛出其他 AttributeError
        except Exception as e_wenet:
             print(f"加载 Wenet 模型时发生错误: {e_wenet}")
             traceback.print_exc()
             raise # 重新抛出异常

        # 人脸检测相关 (在 audio_transfer_thread 和 DigitalHumanModel 中使用)
        global_scrfd_detector = FaceDetect(cpu=False, model_path='models/')
        global_scrfd_predictor = pfpld(cpu=False, model_path='models/')
        global_headpose_model = Headpose(cpu=False, onnx_path='models/hp_f32.onnx')

        # 数字人核心模型（传入检测器以支持自适应遮罩）
        global_digital_human_model = DigitalHumanModel(GlobalConfig.instance().blend_dynamic,
                                                     GlobalConfig.instance().chaofen_before,
                                                     face_blur_detect=True,  # 启用面部模糊检测，用于超分辨率
                                                     use_enhanced_blend=False,  # 默认False，会在audio_transfer_thread中根据paste_method动态设置
                                                     use_adaptive_mask=True,  # 启用自适应遮罩
                                                     face_detector=global_scrfd_detector,  # 传入人脸检测器
                                                     landmark_predictor=global_scrfd_predictor)  # 传入关键点检测器

        # print("全局模型加载完成。") # 可以取消注释以确认加载完成
        models_loaded = True
    except Exception as e:
        # 打印完整的错误信息和堆栈跟踪
        print(f"模型加载过程中发生错误: {e}")
        traceback.print_exc()
        models_loaded = False # 确保标记为加载失败
    finally:
        _is_loading_models = False
    
    return models_loaded

# --- 辅助函数 (保持不变或稍作调整) ---

def feature_extraction_wenet(audio_file, fps, wenet_model, mfccnorm=True, section=560000):
    """使用wenet模型提取音频特征 (传入已加载的wenet_model)"""
    t_start_feat = time.time()
    rate = 16000
    win_size = 20
    if type(audio_file) == str:
        sig, rate_read = librosa.load(audio_file, sr=rate, duration=None, mono=True)
        if rate_read != rate:
             # print(f"Audio file {audio_file} sample rate is {rate_read}, resampling to {rate}") # logger.warning -> print
             pass # 注释掉 print
    else:
        sig = audio_file
        # 如果传入的是数组，确保它是单声道
        if len(sig.shape) > 1:
            sig = np.mean(sig, axis=0)
    time_duration = len(sig) / rate
    if time_duration <= 0:
         raise ValueError("Audio duration is zero or negative.")
    cnts = range(int(time_duration * fps))
    if not cnts:
         raise ValueError(f"Calculated frame count is zero for duration {time_duration} and fps {fps}.")
         
    indexs = []
    t_get_weget_start = time.time()
    f_wenet_all = get_weget(sig, wenet_model, section) # 直接传入 sig 数据
    # print(f"[Feature Extraction] get_weget took {time.time() - t_get_weget_start:.4f}s") # logger.debug -> print
    
    total_wenet_frames = f_wenet_all.shape[0]
    if total_wenet_frames <= 20: # 确保有足够的帧用于窗口
         raise ValueError(f"Wenet feature frames ({total_wenet_frames}) too few.")

    for cnt in cnts:
        # 确保 c_count 不会超出 f_wenet_all 的索引范围
        # c_count 映射到 [win_size // 2, total_wenet_frames - win_size // 2 -1] 范围内更安全
        progress = cnt / (cnts[-1] + 1e-6) # 避免除以0
        target_frame_index = int(progress * (total_wenet_frames - win_size)) + win_size // 2
        target_frame_index = max(win_size // 2, min(target_frame_index, total_wenet_frames - win_size // 2 -1))

        start_idx = target_frame_index - win_size // 2
        end_idx = target_frame_index + win_size // 2
        indexs.append(f_wenet_all[start_idx:end_idx, ...])
        
    if not indexs:
         raise ValueError("No features extracted.")
    # print(f"[Feature Extraction] Total feature_extraction_wenet took {time.time() - t_start_feat:.4f}s") # logger.debug -> print
    return indexs

def get_aud_feat1(wav_fragment, fps, wenet_model):
    """获取音频特征 (传入已加载的wenet_model)"""
    t_start_get_aud = time.time()
    result = feature_extraction_wenet(wav_fragment, fps, wenet_model)
    # print(f"get_aud_feat1 overall took {time.time() - t_start_get_aud:.4f}s") # logger.debug -> print
    return result

def preprocess_audio(input_audio_path, output_audio_path):
    """将音频转换为标准PCM 16位立体声格式，以解决ffmpeg解码问题"""
    import subprocess

    ffmpeg_path = resolve_ffmpeg_path()

    cmd = [
        ffmpeg_path, '-y', '-i', input_audio_path,
        '-acodec', 'pcm_s16le',
        '-ac', '2',
        '-ar', '16000',
        output_audio_path
    ]
    try:
        # 隐藏ffmpeg输出，只在出错时打印
        subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except subprocess.CalledProcessError as e:
        print(f"音频预处理失败: {e}")
        raise
    return output_audio_path

def warp_imgs(imgs_data):
    caped_img2 = {idx: {'imgs_data': it, 'idx': idx} for it, idx in zip(imgs_data, range(len(imgs_data)))}
    return caped_img2

def get_video_info(video_file):
    """
    获取视频文件的基本信息
    Args:
        video_file: 视频文件路径
    Returns:
        tuple: 包含fps(帧率)、width(宽度)、height(高度)、fourcc(视频编码格式)的元组, 失败时返回 None 或抛出异常
    """
    cap = None
    try:
        cap = cv2.VideoCapture(video_file)
        if not cap.isOpened():
            raise IOError(f"Cannot open video file: {video_file}")
        # 获取视频帧率并四舍五入
        fps = round(cap.get(cv2.CAP_PROP_FPS))
        # 获取视频宽度
        width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
        # 获取视频高度
        height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
        # 获取视频编码格式
        fourcc = int(cap.get(cv2.CAP_PROP_FOURCC))
        
        # 添加一些基本校验
        if fps <= 0 or width <= 0 or height <= 0:
             # print(f"Invalid video properties for {video_file}: fps={fps}, w={width}, h={height}") # logger.warning -> print
             pass # 注释掉 print
             # 可以选择返回 None 或抛出异常，这里先返回有效值，让后续处理决定
             
        return (fps, width, height, fourcc)
    except Exception as e:
         print(f"获取视频信息时出错 {video_file}: {e}") # logger.error -> print (保留)
         raise # 将异常抛出，让调用者处理
    finally:
        if cap is not None:
            cap.release()

def get_complete_imgs(output_img_list, start_index, params):
    t_start_comp = time.time()
    out_shape, output_resize, drivered_imgs_data, Y1_list, Y2_list, X1_list, X2_list = params
    complete_imgs = []
    for i, mask_B_pre in enumerate(output_img_list):
        img_idx = start_index + i
        if img_idx >= len(drivered_imgs_data): continue # 边界检查
        image = drivered_imgs_data[img_idx].copy() # 操作副本避免修改原始列表
        y1, y2, x1, x2 = (Y1_list[img_idx], Y2_list[img_idx], X1_list[img_idx], X2_list[img_idx])
        
        # 检查坐标有效性
        if y2 <= y1 or x2 <= x1: continue # 无效区域，跳过

        try:
            mask_B_pre_resize = cv2.resize(mask_B_pre, (y2 - y1, x2 - x1)) # dsize is (width, height)
        except cv2.error as e:
            print(f"调整大小错误: {e}, 目标尺寸: ({y2-y1}, {x2-x1})") # logger.error -> print (保留)
            continue

        # 裁剪 mask_B_pre_resize 以适应边界情况 (逻辑需要仔细检查)
        # 这部分逻辑容易出错，确保数组切片不会导致维度不匹配或负索引
        paste_y1, paste_y2 = y1, y2
        paste_x1, paste_x2 = x1, x2
        
        mask_slice_y1, mask_slice_y2 = 0, mask_B_pre_resize.shape[1] # mask width
        mask_slice_x1, mask_slice_x2 = 0, mask_B_pre_resize.shape[0] # mask height

        if y1 < 0:
            paste_y1 = 0
            mask_slice_y1 = -y1
        if y2 > image.shape[1]: # image width
            paste_y2 = image.shape[1]
            mask_slice_y2 = image.shape[1] - y1 # original y1 needed here
        if x1 < 0:
            paste_x1 = 0
            mask_slice_x1 = -x1
        if x2 > image.shape[0]: # image height
            paste_x2 = image.shape[0]
            mask_slice_x2 = image.shape[0] - x1 # original x1 needed here

        # 再次检查切片后的尺寸是否匹配
        if (paste_y2 - paste_y1) != (mask_slice_y2 - mask_slice_y1) or \
           (paste_x2 - paste_x1) != (mask_slice_x2 - mask_slice_x1):
             print(f"边界检查后尺寸不匹配，图像索引 {img_idx}") # logger.error -> print (保留)
             print(f"目标形状: ({paste_x2-paste_x1}, {paste_y2-paste_y1}), 蒙版形状: ({mask_slice_x2-mask_slice_x1}, {mask_slice_y2-mask_slice_y1})") # logger.error -> print (保留)
             continue
        
        # 确保切片有效
        if mask_slice_x1 >= mask_slice_x2 or mask_slice_y1 >= mask_slice_y2: continue

        try:    
            image[paste_x1:paste_x2, paste_y1:paste_y2] = mask_B_pre_resize[mask_slice_x1:mask_slice_x2, mask_slice_y1:mask_slice_y2]
            image = cv2.resize(image, (out_shape[1] // output_resize, out_shape[0] // output_resize)) # dsize is (width, height)
            complete_imgs.append(image)
        except Exception as e:
             print(f"粘贴或调整图像大小时出错 {img_idx}: {e}") # logger.error -> print (保留)
             continue
             
    # print(f"[Post-Inference] get_complete_imgs (batch starting {start_index}) took {time.time() - t_start_comp:.4f}s") # logger.debug -> print
    return complete_imgs

def get_blend_imgs(batch_size, audio_data, face_data_dict, blend_dynamic, params, digital_human_model, frameId, exclude_nose=False): # <-- 添加 exclude_nose 参数
    """使用传入的 digital_human_model""" # <-- 更新文档字符串
    t_start_blend_batch = time.time()
    result_img_list = []
    # 检查 face_data_dict 是否为空或长度不匹配
    if not face_data_dict or len(face_data_dict) != len(params[2]): # params[2] is drivered_imgs_data
        # 使用 frameId 附近的上下文信息，因为 code 不再可用
        print(f"[Frame ~{frameId}] 人脸数据字典问题：为空或长度不匹配。人脸字典长度: {len(face_data_dict)}, 图像列表长度: {len(params[2])}") # logger.error -> print (保留)
        # 可能需要返回空列表或原始图像列表
        return params[2] # 返回原始图像作为后备

    num_batches = (len(audio_data) + batch_size - 1) // batch_size # 更安全的计算批次数

    total_inference_time = 0
    total_completion_time = 0

    for idx in range(num_batches):

        t_batch_loop_start = time.time()
        torch.cuda.empty_cache()

        start_index = idx * batch_size
        end_index = min(start_index + batch_size, len(audio_data))
        current_batch_size = end_index - start_index

        if current_batch_size <= 0: continue

        # 准备当前批次的 audio_data 和 face_data_dict 子集
        batch_audio_data = audio_data[start_index:end_index]
        batch_face_data = {i: face_data_dict.get(start_index + i) for i in range(current_batch_size) if (start_index + i) in face_data_dict}

        # 检查 batch_face_data 是否有效
        if not batch_face_data or len(batch_face_data) != current_batch_size:
             # 使用 frameId 附近的上下文信息
             # print(f"[Frame ~{frameId}] Missing face data for batch {idx+1}, frame indices {start_index} to {end_index-1}. Skipping inference for this batch.") # logger.warning -> print
             raw_imgs_batch = get_complete_imgs([], start_index, params) # 获取原始对齐图像
             result_img_list.extend(raw_imgs_batch)
             continue

        try:
            # --- 计时核心推理 ---
            t_infer_start = time.time()
            output_img_list = digital_human_model.inference_notraining(audio_data, face_data_dict, current_batch_size, start_index, blend_dynamic, params, frameId, exclude_nose=exclude_nose)
            t_infer_end = time.time()
            total_inference_time += (t_infer_end - t_infer_start)
            # --- 推理结束 ---

            # 检查 output_img_list 是否为空或长度不匹配
            if not output_img_list or len(output_img_list) != current_batch_size:
                # 使用 frameId 附近的上下文信息
                # print(f"[Frame ~{frameId}] Inference output length mismatch for batch {idx+1}. Expected {current_batch_size}, got {len(output_img_list)}. Filling with raw images.") # logger.warning -> print
                complete_imgs = get_complete_imgs([], start_index, params) # 获取原始对齐图像填充
            else:
                # --- 计时完成步骤 ---
                t_comp_start = time.time()
                complete_imgs = get_complete_imgs(output_img_list, start_index, params)
                t_comp_end = time.time()
                total_completion_time += (t_comp_end - t_comp_start)
                # --- 完成结束 ---

            result_img_list += complete_imgs
        except Exception as e:
             # 使用 frameId 附近的上下文信息
             print(f"[Frame ~{frameId}] 批次 {idx+1} 推理或完成过程中出错: {e}") # logger.error -> print (保留)
             traceback.print_exc() # 保留
             # 出错时填充原始图像
             complete_imgs = get_complete_imgs([], start_index, params) # 获取原始对齐图像
             result_img_list += complete_imgs

    # print(f"[Inference] get_blend_imgs total took {time.time() - t_start_blend_batch:.4f}s (Inference: {total_inference_time:.4f}s, Completion: {total_completion_time:.4f}s)")
    return result_img_list

# --- 线程目标函数 ---

def drivered_video_thread(code, drivered_queue: Queue, drivered_path, audio_wenet_feature, batch_size,
                          total_video_frames, fps, use_action_generalization, wh=0, start_frame=0,
                          pingpong_loop=True, abort_event=None, abort_callback=None):
    """视频驱动线程 (根据参数选择是否使用动作泛化, 泛化模式增加ping-pong并应用start_frame)

    pingpong_loop: 是否使用正序-倒序-正序循环，False则为正序-正序-正序
    """
    t_start_driver = time.time()
    total_put_time = 0
    put_count = 0
    cap = None
    motion_reader = None
    last_enqueued_percent = -5

    try:
        total_audio_frames = len(audio_wenet_feature)
        if total_audio_frames == 0:
             raise ValueError(f"[{code}] 音频特征列表为空。")

        # ============================================
        # ===   分支：启用动作泛化 (新逻辑 + Ping-Pong) ===
        # ============================================
        if use_action_generalization:
            # print(f'[{code}] 任务视频驱动线程启动 (动作泛化 + Ping-Pong模式)')
            target_duration = total_audio_frames / fps if fps > 0 else 0

            if total_video_frames <= 0 or target_duration <= 0:
                 raise ValueError(f"[{code}] 动作泛化模式下参数无效: total_video_frames={total_video_frames}, target_duration={target_duration:.2f}, fps={fps}")

            # Frames are decoded on demand. The bounded LRU retains only recent
            # frames for short reverse walks instead of retaining the full video.
            motion_reader = BoundedVideoFrameReader(drivered_path)
            _log_infer_progress(
                code,
                "动作衍生按需读取已启动，"
                f"帧缓存上限 {motion_reader.max_cache_bytes / 1024 / 1024:.0f} MiB",
            )


            # 2. 生成动作泛化序列
            # print(f"[{code}] (泛化模式) 生成基础动作泛化序列...")
            sequence_indices = create_continuous_sequence(
                total_frames=total_video_frames,
                target_duration=target_duration, # Use audio duration to guide length
                fps=fps,
                min_seconds=8,
                max_seconds=15
            )

            if not sequence_indices:
                 raise ValueError(f"[{code}] (泛化模式) 未能生成有效的帧序列。")

            # We don't need to force sequence_indices length to match audio_frames exactly here.
            # The ping-pong traversal will determine how many frames are actually picked,
            # up to total_audio_frames.

            # 3. 按批次发送数据 (使用 Ping-Pong 遍历 sequence_indices)
            current_audio_idx = 0 # Index for the audio features we need to process
            if not sequence_indices: # Double check sequence is not empty
                 raise ValueError(f"[{code}] (泛化模式) 生成的序列为空，无法继续。")

            # --- Ping-Pong Setup ---
            # Use start_frame (like random_frame in inference.py) to determine the starting point
            # Ensure start_frame is within the bounds of the generated sequence length
            if len(sequence_indices) > 0:
                 start_seq_idx = start_frame % len(sequence_indices)
            else:
                 # This case should ideally not happen if sequence generation is successful
                 start_seq_idx = 0
            # print(f"[{code}] (泛化模式) 序列长度: {len(sequence_indices)}, 初始帧参数: {start_frame}, Ping-Pong 起始索引: {start_seq_idx}")

            current_seq_idx = start_seq_idx
            step_stride = 1 # Start by moving forward
            # --- End Ping-Pong Setup ---

            while current_audio_idx < total_audio_frames:
                if abort_event is not None and abort_event.is_set():
                    raise PipelineAborted("数字人口型驱动阶段已终止")
                batch_end_audio_idx = min(current_audio_idx + batch_size, total_audio_frames)
                frame_indices_batch = []
                wenet_feature_batch = []

                # Collect frames for the current batch based on ping-pong traversal
                for i in range(current_audio_idx, batch_end_audio_idx): # Iterate based on audio needs

                    # --- Determine Direction ---
                    if pingpong_loop:
                        # 正序-倒序-正序循环
                        if step_stride == 1 and current_seq_idx >= len(sequence_indices) - 1:
                            step_stride = -1
                        elif step_stride == -1 and current_seq_idx <= start_seq_idx:
                            step_stride = 1
                    else:
                        # 正序-正序-正序循环
                        if current_seq_idx >= len(sequence_indices) - 1:
                            current_seq_idx = start_seq_idx
                    # --- End Direction Check ---

                    # Boundary check for safety
                    current_seq_idx = max(0, min(current_seq_idx, len(sequence_indices) - 1))

                    # Get the *driver frame index* from the sequence
                    frame_index_to_use = sequence_indices[current_seq_idx]

                    if not 0 <= frame_index_to_use < total_video_frames:
                        raise IndexError(
                            f"[{code}] Motion sequence produced invalid driver frame "
                            f"{frame_index_to_use}/{total_video_frames}"
                        )
                    frame_indices_batch.append(frame_index_to_use)
                    wenet_feature_batch.append(audio_wenet_feature[i])

                    # Move the sequence pointer for the *next* frame in the batch
                    current_seq_idx += step_stride

                drivered_batch = motion_reader.get_many(frame_indices_batch)
                if abort_event is not None and abort_event.is_set():
                    raise PipelineAborted("数字人口型驱动阶段已终止")

                # Send the batch if it contains data
                if drivered_batch:
                     try:
                         t_put_start = time.time()
                         _abortable_queue_put(
                             drivered_queue,
                             [list(drivered_batch), list(wenet_feature_batch), code, wh, batch_end_audio_idx],
                             abort_event,
                             timeout=600,
                         )
                         t_put_end = time.time()
                         total_put_time += (t_put_end - t_put_start)
                         put_count += 1
                         prepare_percent = int(batch_end_audio_idx * 100 / total_audio_frames)
                         if prepare_percent >= last_enqueued_percent + 10:
                             last_enqueued_percent = prepare_percent
                             _log_infer_progress(
                                 code,
                                 f"驱动帧准备 {prepare_percent}%（生成进度以推理阶段为准）",
                             )
                     except Full:
                         reason = f'[{code}] (泛化模式) Driver queue full.'
                         print(f'[{code}] (泛化模式) 驱动队列满，下游阻塞')
                         _signal_pipeline_abort(abort_event, abort_callback, reason)
                         if abort_event is None:
                             drivered_queue.put([False, reason, code])
                         return # Exit thread

                # Advance the audio index to the start of the next batch
                current_audio_idx = batch_end_audio_idx

        # ============================================
        # === 分支：禁用动作泛化 (原始/顺序逻辑)     ===
        # ============================================
        else:
            # 非泛化模式下，start_frame 控制视频文件的起始读取位置
            # ... (这部分代码已正确处理 start_frame, 保持不变) ...
            # print(f'[{code}] 任务视频驱动线程启动 (顺序模式)')
            drivered_list = []
            wenet_feature_list = []
            count_f = 0
            current_idx = 0 # 音频特征索引

            cap = cv2.VideoCapture(drivered_path)
            if not cap.isOpened():
                 raise IOError(f"[{code}] (顺序模式) Cannot open video file: {drivered_path}")

            # 设置起始帧 (如果提供了有效的 start_frame)
            current_video_frame = 0
            if start_frame > 0 and start_frame < total_video_frames:
                 #print(f"[{code}] (顺序模式) 从第 {start_frame} 帧开始处理视频。")
                 cap.set(cv2.CAP_PROP_POS_FRAMES, start_frame)
                 current_video_frame = start_frame
            elif start_frame >= total_video_frames:
                 print(f"[{code}] (顺序模式) 警告：设置的起始帧 {start_frame} 超出视频总帧数 {total_video_frames}，将从头开始。")

            is_forward = True # 控制视频读取方向

            while current_idx < total_audio_frames:
                 if abort_event is not None and abort_event.is_set():
                     raise PipelineAborted("数字人口型驱动阶段已终止")
                 # 读取视频帧 (正向或反向循环读取)
                 if is_forward:
                     ret, frame = cap.read()
                     current_video_frame += 1
                     if not ret or current_video_frame >= total_video_frames: # 到达末尾
                          if pingpong_loop:
                              # 正序-倒序-正序循环
                              is_forward = False
                              current_video_frame = total_video_frames - 2 # 准备从倒数第二帧回读
                              if current_video_frame < 0: # 如果视频只有1帧或0帧
                                  print(f"[{code}] (顺序模式) 视频太短无法循环。")
                                  break # 无法继续
                              cap.set(cv2.CAP_PROP_POS_FRAMES, current_video_frame)
                              ret, frame = cap.read()
                              if not ret: # 即使回退也读不到
                                  print(f"[{code}] (顺序模式) 无法读取倒数第二帧。")
                                  break
                          else:
                              # 正序-正序-正序循环：回到起始帧
                              current_video_frame = start_frame
                              cap.set(cv2.CAP_PROP_POS_FRAMES, current_video_frame)
                              ret, frame = cap.read()
                              current_video_frame += 1
                              if not ret:
                                  print(f"[{code}] (顺序模式) 无法读取起始帧。")
                                  break
                 else: # 倒序 (仅在 pingpong_loop=True 时会进入)
                     cap.set(cv2.CAP_PROP_POS_FRAMES, current_video_frame)
                     ret, frame = cap.read()
                     current_video_frame -= 1
                     if not ret or current_video_frame < 0: # 到达开头
                          is_forward = True
                          current_video_frame = 1 # 准备从第二帧开始
                          if current_video_frame >= total_video_frames: # 如果视频只有1帧
                              print(f"[{code}] (顺序模式) 视频太短无法循环。")
                              break # 无法继续
                          cap.set(cv2.CAP_PROP_POS_FRAMES, 0) # 先定位到第0帧
                          ret, frame = cap.read() # 读取第0帧
                          if not ret: # 读不到第0帧
                              print(f"[{code}] (顺序模式) 无法读取第一帧。")
                              break

                 if not ret: # 如果某种原因仍然读取失败
                    print(f"[{code}] (顺序模式) 无法读取视频帧 {current_video_frame}。跳过此音频帧。")
                    current_idx += 1 # 跳过对应的音频帧，但视频指针不动，下次尝试读取
                    continue # 尝试下一个音频帧

                 # 成功读取帧，添加到批次
                 drivered_list.append(frame)
                 wenet_feature_list.append(audio_wenet_feature[current_idx])
                 current_idx += 1
                 count_f += 1

                 # 发送批次
                 if count_f == batch_size or current_idx == total_audio_frames:
                     try:
                         t_put_start = time.time()
                         _abortable_queue_put(
                             drivered_queue,
                             [list(drivered_list), list(wenet_feature_list), code, wh, current_idx],
                             abort_event,
                             timeout=600,
                         )
                         t_put_end = time.time()
                         total_put_time += (t_put_end - t_put_start)
                         put_count += 1
                         prepare_percent = int(current_idx * 100 / total_audio_frames)
                         if prepare_percent >= last_enqueued_percent + 10:
                             last_enqueued_percent = prepare_percent
                             _log_infer_progress(
                                 code,
                                 f"驱动帧准备 {prepare_percent}%（生成进度以推理阶段为准）",
                             )
                         # 重置批次
                         count_f = 0
                         drivered_list = []
                         wenet_feature_list = []
                     except Full:
                         reason = f'[{code}] (顺序模式) Driver queue full.'
                         print(f'[{code}] (顺序模式) 驱动队列满，下游阻塞')
                         _signal_pipeline_abort(abort_event, abort_callback, reason)
                         if abort_event is None:
                             drivered_queue.put([False, reason, code])
                         if cap: cap.release()
                         return # 退出线程

        # ============================================
        # ===   共同的结束逻辑                     ===
        # ============================================
        # 处理完成,发送成功信号（低显存单槽队列 KB_DH_PIPELINE_QUEUE_BATCHES=1 下 GTX 1060 单批超分耗时 >5s，需与批次入队对齐超时并每 0.2s 轮询 abort_event）
        _abortable_queue_put(
            drivered_queue,
            [True, 'success', code],
            abort_event,
            timeout=_video_writer_queue_timeout_seconds(),
        )

    except PipelineAborted:
        return
    except Exception as e:
        print(f'[{code}] 任务视频驱动线程异常 (泛化模式: {use_action_generalization})')
        print(traceback.format_exc())
        reason = f'[{code}] 任务视频驱动线程异常:{e}'
        _signal_pipeline_abort(abort_event, abort_callback, reason)
        if abort_event is None:
            try:
                drivered_queue.put([False, reason, code], timeout=5)
            except Full:
                print(f"[{code}] 发送错误信号时驱动队列已满。")
            except Exception as e_put:
                print(f"[{code}] 发送异常信号到驱动队列时出错: {e_put}")
    finally:
        if cap is not None and cap.isOpened(): # 确保释放
             cap.release()
        if motion_reader is not None:
            print(
                f"[{code}] Motion frame reader closed: reads={motion_reader.read_count}, "
                f"seeks={motion_reader.seek_count}, "
                f"peak_cache={motion_reader.peak_cache_bytes / 1024 / 1024:.1f} MiB, "
                f"peak_frames={motion_reader.peak_cache_frames}",
                flush=True,
            )
            motion_reader.close()
        avg_put_time = (total_put_time / put_count) if put_count > 0 else 0
        # print(f"[{code}] 驱动线程结束。平均放入队列耗时: {avg_put_time:.4f}s")

def get_face_mask(mask_shape=(512, 512)):
    mask = np.zeros((512, 512)).astype(np.float32)
    cv2.ellipse(mask, (256, 256), (220, 160), 90, 0, 360, (255, 255, 255), -1)
    thres = 20
    mask[:thres, :] = 0
    mask[-thres:, :] = 0
    mask[:, :thres] = 0
    mask[:, -thres:] = 0
    mask = cv2.stackBlur(mask, (201, 201))
    mask = mask / 255.0
    mask = cv2.resize(mask, mask_shape)
    return mask[..., np.newaxis]

def get_single_face(bboxes, kpss, image, crop_size, mode='mtcnn_512', apply_roi=True):
    from tysync.img_lib.img_align.img_align_tools import apply_roi_func, norm_crop
    assert mode in ['default', 'mtcnn_512', 'mtcnn_256', 'arcface_512', 'arcface', 'default_95']
    if bboxes.shape[0] == 0:
        return (None, None)
    det_score = bboxes[..., 4]
    best_index = np.argmax(det_score)
    new_kpss = None
    if kpss is not None:
        new_kpss = kpss[best_index]
    if apply_roi:
        roi, roi_box, roi_kpss = apply_roi_func(image, bboxes[best_index], new_kpss)
        align_img, mat_rev = norm_crop(roi, roi_kpss, crop_size, mode=mode)
        return (align_img, mat_rev, roi_box)
    align_img, M = norm_crop(image, new_kpss, crop_size, mode=mode)
    return (align_img, M)
face_mask = get_face_mask()
need_chaofen_flag = False
get_firstface_frame = False

def chaofen_src(frame_list, gfpgan, fd, frame_id, face_blur_detect, code):
    global get_firstface_frame
    global need_chaofen_flag
    s_chao = time.time()

    # 如果没有 face_blur_detect，跳过模糊检测，直接进行超分
    # Force super-resolution whenever the product-level enhancement switch is on.
    if True:
        need_chaofen_flag = not any(frame.shape[0] >= 3840 or frame.shape[1] >= 3840 for frame in frame_list)
        get_firstface_frame = True
        if need_chaofen_flag:
            _log_infer_progress(code, "画质增强已开启，当前批次按强制超分处理")
        else:
            _log_infer_progress(code, "画质增强已开启，但 4K 素材跳过超分")
    elif frame_id == 4 or not get_firstface_frame:
        chaofen_flag = False
        firstface_frame = False
        for frame in frame_list:
            if frame.shape[0] >= 3840 or frame.shape[1] >= 3840:
                chaofen_flag = False
                firstface_frame = True
                # print('[%s] -> video frame shape is 4k, skip chaofen') # logger.info -> print
                break
            bboxes_scrfd, kpss_scrfd = fd.get_bboxes(frame)
            if len(bboxes_scrfd) == 0:
                continue
            face_image_, mat_rev_, roi_box_ = get_single_face(bboxes_scrfd, kpss_scrfd, frame, crop_size=512, mode='mtcnn_512', apply_roi=True)
            face_attr_res = face_blur_detect.forward(face_image_)
            blur_threshold = face_attr_res[0][-2]
            # print('[%s] -> frame_id:[%s] 模糊置信度:[%s]', code, frame_id, blur_threshold) # logger.info -> print
            if blur_threshold > GlobalConfig.instance().blur_threshold:
                # print('[%s] -> need chaofen .', code) # logger.info -> print
                chaofen_flag = True
            else:
                chaofen_flag = False
            firstface_frame = True
            break
        need_chaofen_flag = chaofen_flag
        get_firstface_frame = firstface_frame
    if not need_chaofen_flag:
        return frame_list
    new_frame_list = []
    for i in range(len(frame_list)):
        frame = frame_list[i]
        # 重要: 复制帧以避免修改原始数据 (在动作泛化模式下,同一帧可能被多次使用)
        frame = frame.copy()
        bboxes_scrfd, kpss_scrfd = fd.get_bboxes(frame)
        if len(bboxes_scrfd) == 0:
            new_frame_list.append(frame)
            continue
        face_image_, mat_rev_, roi_box_ = get_single_face(bboxes_scrfd, kpss_scrfd, frame, crop_size=512, mode='mtcnn_512', apply_roi=True)
        face_restore_out_ = gfpgan.forward(face_image_)
        restore_roi = CVImage(None).recover_from_reverse_matrix(face_restore_out_, frame[roi_box_[1]:roi_box_[3], roi_box_[0]:roi_box_[2]], mat_rev_, img_fg_mask=face_mask)
        frame[roi_box_[1]:roi_box_[3], roi_box_[0]:roi_box_[2]] = restore_roi
        new_frame_list.append(frame)
    torch.cuda.empty_cache()
    # print('[%s] -> chaofen  cost:%ss', frame_id, time.time() - s_chao) # logger.info -> print
    return new_frame_list



def audio_transfer_thread(drivered_queue: Queue, output_imgs_queue: Queue, batch_size,
                           dh_model: DigitalHumanModel,
                           face_detector: FaceDetect,
                           predictor: pfpld,
                           headpose_model: Headpose,
                           code: str, # 使用内部生成的 task_id 替代 work_id
                           total_frames: int,
                           use_super_resolution: bool = False,
                           paste_method: str = "direct",
                           abort_event=None,
                           abort_callback=None):  # 新增paste_method参数
    """音频转换处理线程 (使用预加载的模型), 管理帧级进度条"""
    t_start_transfer = time.time()
    total_batches = 0
    total_get_wait_time = 0
    total_op_time = 0
    total_blend_imgs_time = 0
    total_put_wait_time = 0
    output_resize = 1
    pbar = None # 初始化进度条变量
    last_logged_percent = -5
    processed_frames = 0
    
    # 根据paste_method动态设置use_enhanced_blend和exclude_nose
    original_use_enhanced_blend = dh_model.use_enhanced_blend  # 保存原始值
    exclude_nose = False  # 默认不排除鼻子
    
    if paste_method == "mask":
        dh_model.use_enhanced_blend = True  # 启用增强融合
        # print(f"[{code}] paste_method=mask，启用use_enhanced_blend")
    elif paste_method == "mask_nose":
        # 新增：mask_nose模式 - 保留鼻子
        exclude_nose = True  # 启用鼻子排除
        # print(f"[{code}] paste_method=mask_nose，启用exclude_nose")
    else:
        dh_model.use_enhanced_blend = False  # 禁用增强融合
        # print(f"[{code}] paste_method={paste_method}，禁用use_enhanced_blend")

    try:
        if hasattr(dh_model, "reset_occlusion_temporal_state"):
            dh_model.reset_occlusion_temporal_state()

        # print("audio_transfer_thread11111111111111111111111111111111111111")
        pbar = get_progress_bar(range(total_frames), f"[口型推理][{code}]", total_frames)
        # print("audio_transfer_thread22222222222222222222222222222222222222")
        while True:
            if abort_event is not None and abort_event.is_set():
                raise PipelineAborted("数字人口型推理阶段已终止")
            t_loop_start = time.time()
            batch_op_time = 0
            batch_blend_imgs_time = 0
            batch_put_wait_time = 0
            img_list = [] # 初始化 img_list 以防 get 失败但后续仍需使用 len(img_list)

            try:
                # --- 计时队列等待 ---
                t_get_start = time.time()
                queue_values = _abortable_queue_get(drivered_queue, abort_event)
                t_get_end = time.time()
                batch_get_wait_time = t_get_end - t_get_start
                total_get_wait_time += batch_get_wait_time
                # --- 等待结束 ---

                # 处理队列数据
                if len(queue_values) == 3:
                    # 任务完成或异常信号处理
                    signal_flag, message, received_code = queue_values # 注意：这里收到的是 driver 线程的 code
                    if isinstance(signal_flag, bool):
                         if signal_flag:
                              # print('[{}] 音频转换线程收到任务完成信号'.format(code)) # logger.info -> print
                              # 确保进度条达到 100%
                              if pbar and pbar.n < total_frames:
                                  pbar.n = total_frames
                                  pbar.refresh()
                                  last_logged_percent = _log_infer_progress_bar(code, pbar.n, total_frames, last_logged_percent)
                              _abortable_queue_put(
                                  output_imgs_queue,
                                  [True, 'success', code],
                                  abort_event,
                                  timeout=_video_writer_queue_timeout_seconds(),
                              )
                              torch.cuda.empty_cache()
                              break # 退出循环
                         else:
                              print('[{}] 音频转换线程收到上游异常信号: {}'.format(code, message)) # logger.error -> print (保留)
                              reason = str(message or "上游驱动阶段失败")
                              _signal_pipeline_abort(abort_event, abort_callback, reason)
                              if abort_event is None:
                                  output_imgs_queue.put([False, reason, code])
                              torch.cuda.empty_cache()
                              break # 退出循环
                    else:
                         print(f"[{code}] Received unexpected signal format: {queue_values}") # logger.warning -> print
                         reason = "Unknown data format received"
                         _signal_pipeline_abort(abort_event, abort_callback, reason)
                         if abort_event is None:
                             output_imgs_queue.put([False, reason, code])
                         break # 退出

                elif len(queue_values) == 5:
                    # 正常情况处理 (解包时忽略收到的 code, 使用传入的 code)
                    img_list, audio_feature_list, _, wh, frameId = queue_values
                    # print('[{}] 音频转换线程收到消息, frameId:{}'.format(code, frameId)) # logger.debug -> print
                    # total_batches += 1 # 计数移到成功处理后
                else:
                     # 未知格式
                     print(f"音频转换线程收到意外的数据格式: {queue_values}") # logger.error -> print (保留)
                     reason = "Unknown data format received"
                     _signal_pipeline_abort(abort_event, abort_callback, reason)
                     if abort_event is None:
                         output_imgs_queue.put([False, reason, code])
                     break # 退出

                # --- 开始处理正常数据 ---
                if not img_list:
                     continue # 处理下一批

                out_shape = img_list[0].shape

                # 超分处理 (仅当参数为True时执行)
                # print("use_super_resolution ", use_super_resolution)
                if use_super_resolution:
                    img_list = chaofen_src(img_list, dh_model.gfpgan, face_detector, frameId, dh_model.face_attr, code)

                # 图像预处理
                caped_drivered_img2 = warp_imgs(img_list)
                if wh == 0 or wh == -1:
                     wh = getattr(dh_model, 'drivered_wh', 1.0)

                # 人脸检测和关键点提取
                t_op_start = time.time()
                try:
                     drivered_op = op(caped_drivered_img2, wh, face_detector, predictor, headpose_model, None, dh_model.img_size, False)
                     drivered_op.flow()
                     drivered_face_dict = drivered_op.mp_dict
                except Exception as e_op:
                     print(f"[{code}] 人脸检测/对齐 (op) 时出错: {e_op}") # logger.error -> print (保留)
                     traceback.print_exc() # 保留
                     reason = f"[{code}] Face detection/alignment failed: {e_op}"
                     _signal_pipeline_abort(abort_event, abort_callback, reason)
                     if abort_event is None:
                         output_imgs_queue.put([False, reason, code])
                     break
                t_op_end = time.time()
                batch_op_time = t_op_end - t_op_start
                total_op_time += batch_op_time
                # print(f'[{code}] --------------------------Batch op() took {batch_op_time:.4f}s') # logger.debug -> print

                if not drivered_face_dict:
                     # print(f"[{code}] No faces detected in batch starting at frameId {frameId - len(img_list) + 1}. Sending raw images.") # logger.warning -> print
                     raw_complete_imgs = []
                     for img in img_list:
                          try:
                               resized_img = cv2.resize(img, (out_shape[1] // output_resize, out_shape[0] // output_resize))
                               raw_complete_imgs.append(resized_img)
                          except Exception as e_resize:
                               print(f"[{code}] 调整原始图像大小时出错: {e_resize}") # logger.error -> print (保留)
                     if raw_complete_imgs:
                          _abortable_queue_put(
                              output_imgs_queue,
                              [0, 0, raw_complete_imgs],
                              abort_event,
                              timeout=60,
                          )
                          # --- 更新进度条 ---
                          processed_frames += len(img_list)
                          if pbar:
                               pbar.set_postfix_str(f"frame={frameId}")
                               pbar.update(len(img_list))
                          last_logged_percent = _log_infer_progress_bar(code, processed_frames, total_frames, last_logged_percent)
                          total_batches += 1
                     continue # 处理下一批

                # 提取人脸边界框坐标
                x1_list, x2_list, y1_list, y2_list = ([], [], [], [])
                expected_keys = range(len(img_list))
                for idx in expected_keys:
                    face_data = drivered_face_dict.get(idx)
                    if face_data and 'bounding_box' in face_data and len(face_data['bounding_box']) == 4:
                        facebox = face_data['bounding_box']
                        x1_list.append(facebox[0])
                        x2_list.append(facebox[1])
                        y1_list.append(facebox[2])
                        y2_list.append(facebox[3])
                    else:
                        # print(f"[{code}] Missing or invalid bounding_box for index {idx} in batch.") # logger.warning -> print
                        x1_list.append(0); x2_list.append(0); y1_list.append(0); y2_list.append(0)

                # 处理异常帧
                first_valid_idx = -1
                drivered_exceptlist = []
                for i in expected_keys:
                    face_data = drivered_face_dict.get(i)
                    if face_data and 'bounding_box_p' in face_data and len(face_data['bounding_box_p']) == 4:
                         if first_valid_idx == -1: first_valid_idx = i
                    else:
                         drivered_exceptlist.append(i)

                if first_valid_idx != -1:
                     first_valid_data = drivered_face_dict[first_valid_idx]
                     for i in drivered_exceptlist:
                         if i < first_valid_idx:
                              drivered_face_dict[i] = first_valid_data.copy()
                elif drivered_exceptlist:
                     print(f"[{code}] 批次（起始帧 {frameId - len(img_list) + 1}）中的所有帧都存在检测问题。无法进行融合。") # logger.error -> print (保留)
                     raw_complete_imgs = []
                     for img in img_list:
                          try:
                               resized_img = cv2.resize(img, (out_shape[1] // output_resize, out_shape[0] // output_resize))
                               raw_complete_imgs.append(resized_img)
                          except Exception as e_resize:
                               print(f"[{code}] 调整原始图像大小时出错: {e_resize}") # logger.error -> print (保留)
                     if raw_complete_imgs:
                          _abortable_queue_put(
                              output_imgs_queue,
                              [0, 0, raw_complete_imgs],
                              abort_event,
                              timeout=60,
                          )
                          # --- 更新进度条 ---
                          processed_frames += len(img_list)
                          if pbar:
                               pbar.set_postfix_str(f"frame={frameId}")
                               pbar.update(len(img_list))
                          last_logged_percent = _log_infer_progress_bar(code, processed_frames, total_frames, last_logged_percent)
                          total_batches += 1
                     continue

                # 生成输出图像
                params = [out_shape, output_resize, img_list, y1_list, y2_list, x1_list, x2_list]
                t_blend_start = time.time()
                output_imgs = get_blend_imgs(batch_size, audio_feature_list, drivered_face_dict, GlobalConfig.instance().blend_dynamic, params, dh_model, frameId, exclude_nose=exclude_nose) # <-- 添加 exclude_nose 参数
                t_blend_end = time.time()
                batch_blend_imgs_time = t_blend_end - t_blend_start
                total_blend_imgs_time += batch_blend_imgs_time
                # print(f'[{code}] get_blend_imgs() took {batch_blend_imgs_time:.4f}s') # logger.debug -> print

                # 处理无人脸的帧
                if hasattr(drivered_op, 'no_face') and len(drivered_op.no_face) != 0:
                    batch_start_idx = frameId - len(img_list)
                    for no_face_idx in drivered_op.no_face:
                        try:
                            no_face_idx = int(no_face_idx)
                        except (TypeError, ValueError):
                            continue

                        # op.flow() receives the current batch as 0..N-1 keys, so no_face
                        # is usually already batch-local. Keep the old global-frame fallback
                        # for compatibility with callers that may pass absolute keys.
                        relative_candidates = []
                        if 0 <= no_face_idx < len(img_list):
                            relative_candidates.append(no_face_idx)
                        global_relative_idx = no_face_idx - batch_start_idx
                        if 0 <= global_relative_idx < len(img_list) and global_relative_idx not in relative_candidates:
                            relative_candidates.append(global_relative_idx)

                        for relative_idx in relative_candidates:
                            if not (0 <= relative_idx < len(output_imgs) and relative_idx < len(img_list)):
                                continue
                            try:
                                output_imgs[relative_idx] = cv2.resize(img_list[relative_idx], (out_shape[1] // output_resize, out_shape[0] // output_resize))
                            except Exception as e_resize_noface:
                                print(f"[{code}] 调整无人脸帧 {no_face_idx} 大小时出错: {e_resize_noface}")

                # 输出处理结果
                t_put_start = time.time()
                _abortable_queue_put(
                    output_imgs_queue,
                    [0, 0, output_imgs],
                    abort_event,
                    timeout=60,
                )
                t_put_end = time.time()
                batch_put_wait_time = t_put_end - t_put_start
                total_put_wait_time += batch_put_wait_time

                # --- 更新进度条 ---
                processed_frames += len(img_list)
                if pbar:
                    pbar.set_postfix_str(f"frame={frameId}")
                    pbar.update(len(img_list))
                last_logged_percent = _log_infer_progress_bar(code, processed_frames, total_frames, last_logged_percent)
                total_batches += 1 # 成功处理并放入队列后再增加批次计数

                # print('audio_transfer_thread >>>>> 发送完成数据大小:{}, frameId:{}, loop_cost:{}s'.format(len(output_imgs), frameId, time.time() - t_loop_start)) # logger.debug -> print
                torch.cuda.empty_cache()

            except Full:
                 reason = f"[{code}] Output frame queue is full; writer is not consuming."
                 _signal_pipeline_abort(abort_event, abort_callback, reason)
                 print(f"[{code}] 输出队列已满，下游消费者可能缓慢或已停止。") # logger.error -> print (保留)
                 break
            except PipelineAborted:
                break
            except Empty:
                time.sleep(0.1)
                continue
            except Exception as e:
                print(f"[{code}] 未捕获异常 in audio_transfer_thread") # logger.error -> print (保留)
                print(traceback.format_exc()) # logger.error -> print (保留)
                reason = f'[{code}] 数字人处理失败: {e}'
                _signal_pipeline_abort(abort_event, abort_callback, reason)
                if abort_event is None:
                    try:
                        output_imgs_queue.put([False, reason, code], timeout=5)
                    except Full:
                         print(f"[{code}] 发送错误信号时输出队列已满。") # logger.error -> print (保留)
                    except Exception as e_put:
                         print(f"[{code}] 发送异常信号到输出队列时出错: {e_put}") # logger.error -> print (保留)
                break # 发生严重错误，退出线程

    finally:
        # 恢复原始use_enhanced_blend值
        dh_model.use_enhanced_blend = original_use_enhanced_blend
        
        # --- 确保进度条关闭 ---
        if pbar:
            # 如果是因为 break 退出，可能进度没满，补满它
            if (abort_event is None or not abort_event.is_set()) and pbar.n < total_frames:
                 pbar.n = total_frames
                 pbar.refresh()
            pbar.close()
        # --- 关闭结束 ---

        # --- 线程结束，打印统计信息 ---
        avg_get_wait = (total_get_wait_time / total_batches) if total_batches > 0 else 0
        avg_op_time = (total_op_time / total_batches) if total_batches > 0 else 0
        avg_blend_time = (total_blend_imgs_time / total_batches) if total_batches > 0 else 0
        avg_put_wait = (total_put_wait_time / total_batches) if total_batches > 0 else 0
        # print(f">>> 音频转换线程 ({threading.get_ident()}) 正常退出.") # logger.info -> print
        # print(f"    Total time: {time.time() - t_start_transfer:.4f}s, Batches processed: {total_batches}") # logger.info -> print
        # print(f"    Avg Get Wait: {avg_get_wait:.4f}s") # logger.info -> print
        # print(f"    Avg op() Time: {avg_op_time:.4f}s") # logger.info -> print
        # print(f"    Avg get_blend_imgs() Time: {avg_blend_time:.4f}s") # logger.info -> print
        # print(f"    Avg Put Wait: {avg_put_wait:.4f}s") # logger.info -> print
        sys.stdout.flush()

def _win_long_path(path: str) -> str:
    if os.name != "nt" or not path:
        return path
    abs_path = os.path.abspath(path)
    if abs_path.startswith("\\\\?\\"):
        return abs_path
    if len(abs_path) >= 240:
        if abs_path.startswith("\\\\"):
            return "\\\\?\\UNC\\" + abs_path[2:]
        return "\\\\?\\" + abs_path
    return path


def _writer_staging_path(output_file: str, task_id: str) -> str:
    del task_id
    output_dir = os.path.dirname(output_file) or "."
    filename = os.path.basename(output_file)
    _stem, extension = os.path.splitext(filename)
    extension = extension or ".mp4"
    short_name = f".{uuid.uuid4().hex[:8]}.partial{extension}"
    candidate = os.path.join(output_dir, short_name)
    if os.name == "nt" and len(os.path.abspath(candidate)) >= 240:
        runtime_dir = os.environ.get("KB_RUNTIME_DIR", "").strip()
        short_dir = os.path.join(runtime_dir, "temp_uploads") if runtime_dir else tempfile.gettempdir()
        short_candidate = os.path.join(short_dir, short_name)
        if len(os.path.abspath(short_candidate)) < len(os.path.abspath(candidate)):
            return short_candidate
    return candidate


def _is_task_scoped_output(path: str) -> bool:
    normalized_parts = os.path.normpath(path).replace("\\", "/").split("/")
    return ".tasks" in normalized_parts


def _remove_failed_video_artifact(path: str, task_id: str) -> None:
    try:
        target = _win_long_path(path)
        if target and os.path.isfile(target):
            os.remove(target)
    except Exception as cleanup_error:
        print(f"[{task_id}] 清理未完成视频失败: {path}: {cleanup_error}")


def _validate_staged_video(
    path: str,
    *,
    expected_frames: int,
    expected_width: int,
    expected_height: int,
) -> tuple[bool, str]:
    """Fail closed unless the staged MP4 is complete and decodable."""
    if not os.path.isfile(path):
        return False, "FFmpeg 未生成输出文件"
    try:
        file_size = os.path.getsize(path)
    except OSError as exc:
        return False, f"无法读取输出文件: {exc}"
    if file_size < MIN_PUBLISHED_VIDEO_BYTES:
        return False, f"输出文件不完整（仅 {file_size} 字节）"

    capture = cv2.VideoCapture(path)
    try:
        if not capture.isOpened():
            return False, "输出视频无法解码"
        encoded_frames = int(round(capture.get(cv2.CAP_PROP_FRAME_COUNT) or 0))
        encoded_width = int(round(capture.get(cv2.CAP_PROP_FRAME_WIDTH) or 0))
        encoded_height = int(round(capture.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0))
    finally:
        capture.release()

    if encoded_frames != expected_frames:
        return False, f"输出视频帧数不完整（{encoded_frames}/{expected_frames}）"
    if encoded_width != int(expected_width) or encoded_height != int(expected_height):
        return False, (
            "输出视频分辨率异常"
            f"（{encoded_width}x{encoded_height}，预期 {expected_width}x{expected_height}）"
        )
    return True, ""


def write_video_thread(output_imgs_queue: Queue, temp_dir, output_file, task_id, audio_path, result_queue: Queue, width, height, fps,
                       watermark_switch=0, digital_auth=0, expected_frames=None,
                       abort_event=None, abort_callback=None, abort_reason_getter=None):
    """Encode into a private staging file and publish only a complete MP4."""
    del temp_dir, watermark_switch, digital_auth
    result_path = str(output_file)
    staging_path = _writer_staging_path(result_path, str(task_id))
    os.makedirs(_win_long_path(os.path.dirname(staging_path) or "."), exist_ok=True)
    os.makedirs(_win_long_path(os.path.dirname(result_path) or "."), exist_ok=True)

    ffmpeg_process = None
    received_frames = 0
    last_written_percent = -5
    failure_reason = ""
    upstream_completed = False
    return_code = None

    try:
        try:
            # ThreadPoolManager passes the authoritative feature count. The
            # duration fallback preserves compatibility for direct callers.
            if expected_frames is not None:
                total_expected_frames = int(expected_frames)
            else:
                duration_seconds = float(librosa.get_duration(filename=audio_path))
                total_expected_frames = int(duration_seconds * float(fps))
        except Exception as exc:
            total_expected_frames = 0
            failure_reason = f"无法确定输出视频帧数: {exc}"
        if total_expected_frames <= 0 and not failure_reason:
            failure_reason = "音频时长无效，无法确定输出视频帧数"
        if failure_reason:
            raise RuntimeError(failure_reason)
        if abort_event is not None and abort_event.is_set():
            failure_reason = (
                str(abort_reason_getter() or "")
                if abort_reason_getter is not None
                else ""
            ) or "数字人口型流水线已终止"
            raise PipelineAborted(failure_reason)

        ffmpeg_path = resolve_ffmpeg_path()
        ffmpeg_process = subprocess.Popen([
            ffmpeg_path,
            "-v", "error",
            "-y",
            "-f", "rawvideo",
            "-vcodec", "rawvideo",
            "-s", f"{width}x{height}",
            "-pix_fmt", "bgr24",
            "-r", str(fps),
            "-i", "-",
            "-i", audio_path,
            "-c:v", "libx264",
            "-preset", "ultrafast",
            "-pix_fmt", "yuv420p",
            "-tune", "zerolatency",
            "-crf", "15",
            "-threads", "4",
            "-c:a", "aac",
            "-b:a", "160k",
            "-ac", "2",
            "-movflags", "+faststart",
            staging_path,
        ], stdin=subprocess.PIPE, stderr=subprocess.PIPE)

        while not upstream_completed and not failure_reason:
            if abort_event is not None and abort_event.is_set():
                failure_reason = (
                    str(abort_reason_getter() or "")
                    if abort_reason_getter is not None
                    else ""
                ) or "数字人口型流水线已终止"
                break
            try:
                queue_data = _abortable_queue_get(
                    output_imgs_queue,
                    abort_event,
                    timeout=_video_writer_queue_timeout_seconds(),
                )
            except Empty:
                failure_reason = "等待数字人口型帧超时，任务已终止"
                break
            except PipelineAborted:
                failure_reason = (
                    str(abort_reason_getter() or "")
                    if abort_reason_getter is not None
                    else ""
                ) or "数字人口型流水线已终止"
                break

            if not isinstance(queue_data, (list, tuple)) or not queue_data:
                failure_reason = "视频写入线程收到无效数据"
                break

            if isinstance(queue_data[0], bool):
                if len(queue_data) < 2:
                    failure_reason = "视频写入线程收到无效结束信号"
                    break
                state, reason = bool(queue_data[0]), str(queue_data[1] or "")
                if not state:
                    failure_reason = reason or "上游数字人处理失败"
                    break
                upstream_completed = True
                break

            if len(queue_data) != 3 or queue_data[0] != 0 or queue_data[1] != 0:
                failure_reason = "视频写入线程收到未知数据格式"
                break

            frames = queue_data[2]
            if not isinstance(frames, (list, tuple)):
                failure_reason = "视频帧批次格式无效"
                break

            for result_img in frames:
                if result_img is None or not hasattr(result_img, "shape") or len(result_img.shape) < 2:
                    failure_reason = f"第 {received_frames + 1} 帧无效"
                    break
                if result_img.shape[0] <= 0 or result_img.shape[1] <= 0:
                    failure_reason = f"第 {received_frames + 1} 帧尺寸无效"
                    break
                if result_img.shape[1] != width or result_img.shape[0] != height:
                    try:
                        result_img = cv2.resize(result_img, (width, height))
                    except Exception as exc:
                        failure_reason = f"第 {received_frames + 1} 帧缩放失败: {exc}"
                        break

                frame_bytes = result_img.tobytes()
                try:
                    bytes_written = ffmpeg_process.stdin.write(frame_bytes)
                    if bytes_written is not None and bytes_written != len(frame_bytes):
                        raise BrokenPipeError(
                            f"FFmpeg 管道仅写入 {bytes_written}/{len(frame_bytes)} 字节"
                        )
                except (BrokenPipeError, OSError) as exc:
                    failure_reason = f"FFmpeg 视频管道异常中断: {exc}"
                    _signal_pipeline_abort(abort_event, abort_callback, failure_reason)
                    break

                received_frames += 1
                last_written_percent = _log_infer_progress_bar(
                    task_id,
                    received_frames,
                    total_expected_frames,
                    last_written_percent,
                    "写入进度",
                )

        if not failure_reason and received_frames != total_expected_frames:
            failure_reason = (
                "数字人口型帧不完整"
                f"（收到 {received_frames} 帧，预期 {total_expected_frames} 帧）"
            )

    except Exception as exc:
        if not failure_reason:
            failure_reason = f"视频帧队列处理异常: {exc}"
        print(f"[{task_id}] 视频写入线程处理异常: {exc}")
        print(traceback.format_exc())
    finally:
        if failure_reason:
            _signal_pipeline_abort(abort_event, abort_callback, failure_reason)
        if ffmpeg_process is not None:
            try:
                if ffmpeg_process.stdin:
                    ffmpeg_process.stdin.close()
            except (BrokenPipeError, OSError) as exc:
                if not failure_reason:
                    failure_reason = f"关闭 FFmpeg 输入管道失败: {exc}"
            try:
                return_code = ffmpeg_process.wait(timeout=30)
            except Exception as exc:
                if not failure_reason:
                    failure_reason = f"等待 FFmpeg 完成失败: {exc}"
                try:
                    ffmpeg_process.kill()
                    return_code = ffmpeg_process.wait(timeout=5)
                except Exception:
                    return_code = None

    if return_code != 0:
        stderr_text = ""
        try:
            if ffmpeg_process is not None and ffmpeg_process.stderr:
                stderr_value = ffmpeg_process.stderr.read()
                if isinstance(stderr_value, bytes):
                    stderr_text = stderr_value.decode("utf-8", errors="replace").strip()
                else:
                    stderr_text = str(stderr_value or "").strip()
        except Exception:
            stderr_text = ""
        return_details = f"，{stderr_text}" if stderr_text else ""
        failure_reason = failure_reason or f"FFmpeg 编码失败（退出码 {return_code}{return_details}）"

    if not failure_reason:
        valid, validation_error = _validate_staged_video(
            staging_path,
            expected_frames=total_expected_frames,
            expected_width=width,
            expected_height=height,
        )
        if not valid:
            failure_reason = validation_error

    if not failure_reason:
        try:
            src_replace = _win_long_path(staging_path)
            dst_replace = _win_long_path(result_path)
            try:
                os.replace(src_replace, dst_replace)
            except OSError:
                shutil.move(src_replace, dst_replace)
        except Exception as exc:
            failure_reason = f"发布完整视频失败: {exc}"

    if failure_reason:
        _signal_pipeline_abort(abort_event, abort_callback, failure_reason)
        _remove_failed_video_artifact(staging_path, str(task_id))
        if _is_task_scoped_output(result_path):
            _remove_failed_video_artifact(result_path, str(task_id))
        print(f"[{task_id}] 视频写入失败，未发布不完整文件: {failure_reason}")
        try:
            result_queue.put_nowait([False, failure_reason])
        except Exception as put_error:
            print(f"[{task_id}] 发送失败结果时出错: {put_error}")
        return False

    try:
        result_queue.put_nowait([True, result_path])
    except Exception as put_error:
        # Publication succeeded, but callers must not mistake an undeliverable
        # result for a completed task. Task-scoped output is safe to discard.
        if _is_task_scoped_output(result_path):
            _remove_failed_video_artifact(result_path, str(task_id))
        print(f"[{task_id}] 发送成功结果时出错: {put_error}")
        return False
    return True

# --- 主调用函数 (使用线程池) ---
def hy_fun_threaded_pooled(audio_path, drivered_path, output_file, use_super_resolution=False, use_action_generalization=False, start_frame=0, batch_size=16, paste_method="direct", pingpong_loop=True, progress_callback=None):
    """使用线程池执行数字人转换任务，复用已创建的线程

    pingpong_loop: 是否使用正序-倒序-正序循环，False则为正序-正序-正序
    """
    t_total_start = time.time()
    
    if not models_loaded:
        print("模型未能成功加载。正在中止任务。")
        return (1, "模型加载失败")

    # 获取线程池管理器实例
    pool_manager = ThreadPoolManager.instance()

    # 提交任务时传递参数
    task = pool_manager.submit_task(
        audio_path,
        drivered_path,
        output_file,
        use_super_resolution,
        use_action_generalization,
        start_frame,
        batch_size,
        paste_method,
        pingpong_loop
    )
    _register_progress_callback(task.task_id, progress_callback)
    lip_backend = getattr(global_digital_human_model, "model_backend", "unknown")
    sr_backend = "disabled"
    if use_super_resolution:
        sr_model = getattr(global_digital_human_model, "gfpgan", None)
        sr_backend = getattr(sr_model, "runtime_provider", "enabled")
    _log_infer_progress(
        task.task_id,
        f"runtime backend: lip_sync={lip_backend}, super_resolution={sr_backend}, "
        f"action_generalization={bool(use_action_generalization)}",
    )
    _log_infer_progress(
        task.task_id,
        f"任务入池，audio={os.path.basename(audio_path)}，driver={os.path.basename(drivered_path)}，batch_size={batch_size}，paste_method={paste_method}",
    )

    # 处理任务
    try:
        result = pool_manager.process_task(task)
        _log_infer_progress(task.task_id, f"任务结束，status_code={result[0]}")
    finally:
        _clear_progress_callback(task.task_id)

    # print(f"[{task.task_id}] hy_fun_threaded_pooled 执行完成。总耗时: {time.time() - t_total_start:.4f}秒 (泛化: {use_action_generalization})")
    return result

# --- 修改启动线程池函数，在启动线程前加载模型 ---
def start_thread_pools():
    """启动所有线程池，并确保模型已加载"""
    # 先加载模型，只有成功加载后才启动线程池
    if not load_models():
        print("模型加载失败，无法启动线程池。") # load_models 内部已有详细打印
        return False

    # 模型加载成功，启动线程池
    ThreadPoolManager.instance().start_pools()
    # print("线程池已启动。") # 添加启动成功提示
    return True

# --- 启动和关闭函数 ---
def release_models():
    """Release TYSync global models, thread pools and CUDA cache."""
    global global_wenet_model, global_digital_human_model, global_scrfd_detector
    global global_scrfd_predictor, global_headpose_model, models_loaded, _is_loading_models

    if not models_loaded and ThreadPoolManager._instance is None:
        return

    print("[LipSync] Releasing TYSync models and CUDA cache...")
    if ThreadPoolManager._instance is not None:
        ThreadPoolManager._instance.shutdown()
        ThreadPoolManager._instance = None

    global_wenet_model = None
    global_digital_human_model = None
    global_scrfd_detector = None
    global_scrfd_predictor = None
    global_headpose_model = None
    models_loaded = False
    _is_loading_models = False

    gc.collect()
    try:
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
            torch.cuda.ipc_collect()
    except Exception:
        pass


def shutdown_thread_pools():
    """关闭所有线程池"""
    ThreadPoolManager.instance().shutdown()

# --- 示例调用 (修改) ---
if __name__ == '__main__':
    # 启动线程池
    if not start_thread_pools(): # 检查启动是否成功
        print("错误：线程池启动失败，无法继续执行任务。")
        sys.exit(1) # 如果启动失败则退出

    try:
        # 确保输出目录存在
        output_directory = './result_threaded'
        os.makedirs(output_directory, exist_ok=True)
        
        # 检查输入文件是否存在
        audio_file = '20s.wav'
        video_file = 'd1.mp4'
        if not os.path.exists(audio_file) or not os.path.exists(video_file):
            print(f"错误：输入文件 {audio_file} 或 {video_file} 不存在。请确保文件在当前目录下。")
            sys.exit(1)

        if not models_loaded:
            print("错误：模型未能成功加载，无法执行任务。")
            sys.exit(1)

        # 模拟多次调用
        for i in range(5):
            task_id = f"task_{uuid.uuid4().hex[:8]}"
            # 交替启用/禁用动作泛化
            enable_generalization = (i % 2 == 0) # 偶数次调用启用泛化
            print(f"\n===== 开始第 {i+1} 次调用 (task_id: {task_id}, 动作泛化: {enable_generalization}) =====")
            overall_start_time = time.time()

            output_path = os.path.join(output_directory, f"{task_id}_gen_{enable_generalization}.mp4")

            result = hy_fun_threaded_pooled(
                audio_file,
                video_file,
                output_path, # 使用包含泛化状态的文件名
                use_super_resolution=True, # 或者根据需要设置
                use_action_generalization=enable_generalization, # <--- 传递控制参数
                batch_size=8 # 调整 batch_size 示例
            )

            overall_end_time = time.time()
            print(f"===== 第 {i+1} 次调用结束 =====")
            print(f"hy_fun_threaded_pooled 函数返回结果 ({task_id}):", result)
            print(f"本次总耗时 ({task_id}):", overall_end_time - overall_start_time)
            sys.stdout.flush()

            time.sleep(1) # 模拟调用间隔

        print("\n所有模拟调用完成。")

    finally:
        # 关闭线程池
        shutdown_thread_pools()




# 调用示例
# status_code, result_message = hy_fun_threaded_pooled(
#     audio_path=audio_path,    
#     drivered_path=video_path,
#     output_file=final_video,
#     use_super_resolution=use_sr,
#     use_action_generalization=deduplicate_frames,
#     start_frame=random_frame,
#     batch_size=batch_size  # 新增：传入batch_size参数
# )
