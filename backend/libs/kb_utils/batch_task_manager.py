"""
批量任务管理器，用于管理口播视频的批量生成与发布任务。
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional


REQUIRED_STEP_KEYS = ["step1_copywriting", "step2_tts", "step3_metahuman"]
OPTIONAL_STEP_KEYS = ["step4_smart_edit", "step5_subtitle", "step6_bgm", "step7_title", "step8_publish"]
LEGACY_TASK_STEP_MAP = {
    "step1_extract": "step1_copywriting",
    "step2_rewrite": None,
    "step3_audio": "step2_tts",
    "step4_video": "step3_metahuman",
    "step5_smart_edit": "step4_smart_edit",
    "step6_subtitle": "step5_subtitle",
    "step7_bgm": "step6_bgm",
    "step8_title": "step7_title",
    "step9_publish": "step8_publish",
}


class BatchTaskManager:
    """批量任务管理器。"""

    def __init__(self, tasks_file: str = "batch_tasks.json"):
        self.tasks_file = Path(tasks_file)
        self.tasks: List[Dict[str, Any]] = []
        self.load_tasks()

    def load_tasks(self):
        try:
            if self.tasks_file.exists():
                with open(self.tasks_file, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    raw_tasks = data.get("tasks", [])
                    self.tasks = [self._migrate_legacy_task(task) for task in raw_tasks]
                    self.save_tasks()
        except Exception as exc:
            print(f"[警告] 加载任务文件失败: {exc}")
            self.tasks = []

    def save_tasks(self):
        try:
            self.tasks_file.parent.mkdir(parents=True, exist_ok=True)
            with open(self.tasks_file, "w", encoding="utf-8") as f:
                json.dump({"tasks": self.tasks}, f, ensure_ascii=False, indent=2)
        except Exception as exc:
            print(f"[错误] 保存任务文件失败: {exc}")

    def add_task(
        self,
        task_name: str,
        extraction_method: str,
        extraction_params: Dict,
        enable_rewrite: bool,
        rewrite_params: Dict,
        audio_params: Dict,
        video_params: Dict,
        enable_smart_edit: bool,
        smart_edit_params: Dict,
        enable_subtitle: bool,
        subtitle_params: Dict,
        enable_bgm: bool,
        bgm_params: Dict,
        enable_title_gen: bool,
        title_params: Dict,
        enable_publish: bool,
        publish_params: Dict,
        manual_text: str = None,
    ) -> str:
        task_id = str(uuid.uuid4())[:8]
        has_manual_text = bool((manual_text or "").strip())
        task = {
            "task_id": task_id,
            "task_name": task_name or f"任务{len(self.tasks) + 1}",
            "status": "待执行",
            "create_time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "start_time": None,
            "end_time": None,
            "duration": None,
            "steps": {
                "step1_copywriting": {
                    "method": extraction_method,
                    "params": extraction_params,
                    "rewrite_enabled": enable_rewrite and not has_manual_text,
                    "rewrite_params": rewrite_params,
                    "status": "已完成" if has_manual_text else "待执行",
                    "result": manual_text if has_manual_text else None,
                    "source_text": manual_text if has_manual_text else None,
                    "error": None,
                },
                "step2_tts": {
                    "params": audio_params,
                    "status": "待执行",
                    "result": None,
                    "error": None,
                },
                "step3_metahuman": {
                    "params": video_params,
                    "status": "待执行",
                    "result": None,
                    "error": None,
                },
                "step4_smart_edit": {
                    "enable": enable_smart_edit,
                    "params": smart_edit_params,
                    "status": "待执行" if enable_smart_edit else "跳过",
                    "result": None,
                    "error": None,
                },
                "step5_subtitle": {
                    "enable": enable_subtitle,
                    "params": subtitle_params,
                    "status": "待执行" if enable_subtitle else "跳过",
                    "result": None,
                    "error": None,
                },
                "step6_bgm": {
                    "enable": enable_bgm,
                    "params": bgm_params,
                    "status": "待执行" if enable_bgm else "跳过",
                    "result": None,
                    "error": None,
                },
                "step7_title": {
                    "enable": enable_title_gen,
                    "params": title_params,
                    "status": "待执行" if enable_title_gen else "跳过",
                    "result": None,
                    "error": None,
                },
                "step8_publish": {
                    "enable": enable_publish,
                    "params": publish_params,
                    "status": "待执行" if enable_publish else "跳过",
                    "result": None,
                    "error": None,
                },
            },
            "results": {
                "final_video_path": None,
                "publish_url": None,
                "total_steps": 0,
                "completed_steps": 1 if has_manual_text else 0,
                "failed_step": None,
            },
        }

        task["results"]["total_steps"] = self._count_enabled_steps(task)
        self.tasks.append(task)
        self.save_tasks()
        return task_id

    def delete_task(self, task_id: str) -> bool:
        original_count = len(self.tasks)
        self.tasks = [task for task in self.tasks if task["task_id"] != task_id]
        if len(self.tasks) < original_count:
            self.save_tasks()
            return True
        return False

    def clear_tasks(self, status_filter: Optional[str] = None) -> int:
        original_count = len(self.tasks)
        if status_filter:
            self.tasks = [task for task in self.tasks if task["status"] != status_filter]
        else:
            self.tasks = []
        deleted_count = original_count - len(self.tasks)
        if deleted_count > 0:
            self.save_tasks()
        return deleted_count

    def get_task(self, task_id: str) -> Optional[Dict]:
        return next((task for task in self.tasks if task["task_id"] == task_id), None)

    def get_all_tasks(self) -> List[Dict]:
        return self.tasks

    def get_pending_tasks(self) -> List[Dict]:
        return [task for task in self.tasks if task["status"] in ["待执行", "执行中"]]

    def update_task_status(self, task_id: str, status: str) -> bool:
        task = self.get_task(task_id)
        if not task:
            return False

        task["status"] = status
        if status == "执行中" and not task.get("start_time"):
            task["start_time"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        elif status in ["已完成", "失败", "已取消"] and not task.get("end_time"):
            task["end_time"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            if task.get("start_time"):
                try:
                    start = datetime.strptime(task["start_time"], "%Y-%m-%d %H:%M:%S")
                    end = datetime.strptime(task["end_time"], "%Y-%m-%d %H:%M:%S")
                    duration = int((end - start).total_seconds())
                    task["duration"] = f"{duration // 60}分{duration % 60}秒"
                except Exception:
                    pass

        self.save_tasks()
        return True

    def update_step_status(
        self,
        task_id: str,
        step_name: str,
        status: str,
        result: Optional[Any] = None,
        error: Optional[str] = None,
    ) -> bool:
        task = self.get_task(task_id)
        if not task or step_name not in task["steps"]:
            return False

        step = task["steps"][step_name]
        step["status"] = status
        if result is not None:
            step["result"] = result
        if error is not None:
            step["error"] = error

        task["results"]["total_steps"] = self._count_enabled_steps(task)
        task["results"]["completed_steps"] = self._count_completed_steps(task)
        if status == "失败":
            task["results"]["failed_step"] = step_name

        self.save_tasks()
        return True

    def get_task_list_for_display(self) -> List[List[str]]:
        result = []
        for task in self.tasks:
            if task["status"] == "已完成":
                continue
            total = task["results"]["total_steps"]
            completed = task["results"]["completed_steps"]
            progress = f"{completed}/{total}"
            if total > 0:
                progress = f"{completed}/{total} - {(completed / total) * 100:.1f}%"
            duration_suffix = f" ({task['duration']})" if task.get("duration") else ""
            result.append(
                [
                    task["task_id"],
                    task["task_name"],
                    task["status"] + duration_suffix,
                    progress,
                    task["create_time"],
                ]
            )
        return result

    def get_statistics(self) -> Dict[str, int]:
        stats = {"total": len(self.tasks), "待执行": 0, "执行中": 0, "已完成": 0, "失败": 0, "已取消": 0}
        for task in self.tasks:
            status = task["status"]
            if status in stats:
                stats[status] += 1
        return stats

    def generate_report(self) -> str:
        stats = self.get_statistics()
        report = "# 批量任务执行报告\n\n"
        report += f"生成时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n\n"
        report += "## 任务统计\n\n"
        report += f"- 总任务数: {stats['total']}\n"
        report += f"- 待执行: {stats['待执行']}\n"
        report += f"- 执行中: {stats['执行中']}\n"
        report += f"- 已完成: {stats['已完成']}\n"
        report += f"- 失败: {stats['失败']}\n"
        report += f"- 已取消: {stats['已取消']}\n\n"

        if not self.tasks:
            return report

        report += "## 任务详情\n\n"
        for task in self.tasks:
            report += f"### {task['task_name']} ({task['task_id']})\n\n"
            report += f"- 状态: {task['status']}\n"
            report += f"- 创建时间: {task['create_time']}\n"
            if task.get("start_time"):
                report += f"- 开始时间: {task['start_time']}\n"
            if task.get("end_time"):
                report += f"- 结束时间: {task['end_time']}\n"
            if task.get("duration"):
                report += f"- 执行时长: {task['duration']}\n"
            report += f"- 进度: {task['results']['completed_steps']}/{task['results']['total_steps']}\n"

            completed_steps = []
            failed_steps = []
            for step_name, step_info in task.get("steps", {}).items():
                if step_info.get("status") == "已完成":
                    completed_steps.append(step_name)
                elif step_info.get("status") == "失败":
                    failed_steps.append(f"{step_name} ({step_info.get('error', '未知错误')})")
            if completed_steps:
                report += f"- 已完成步骤: {', '.join(completed_steps)}\n"
            if failed_steps:
                report += f"- 失败步骤: {', '.join(failed_steps)}\n"

            if task["results"].get("final_video_path"):
                report += f"- 最终视频: {task['results']['final_video_path']}\n"
            if task["results"].get("publish_url"):
                report += f"- 发布链接: {task['results']['publish_url']}\n"
            report += "\n"

        return report

    def _count_enabled_steps(self, task: Dict[str, Any]) -> int:
        total = 0
        for key, step in task.get("steps", {}).items():
            if key in REQUIRED_STEP_KEYS or step.get("enable", False):
                total += 1
        return total

    def _count_completed_steps(self, task: Dict[str, Any]) -> int:
        completed = 0
        for key, step in task.get("steps", {}).items():
            if (key in REQUIRED_STEP_KEYS or step.get("enable", False)) and step.get("status") == "已完成":
                completed += 1
        return completed

    def _migrate_legacy_task(self, task: Dict[str, Any]) -> Dict[str, Any]:
        steps = task.get("steps", {})
        if "step1_copywriting" in steps and "step2_tts" in steps:
            task.setdefault("results", {})
            task["results"]["total_steps"] = self._count_enabled_steps(task)
            task["results"]["completed_steps"] = self._count_completed_steps(task)
            return task

        new_steps: Dict[str, Dict[str, Any]] = {}
        extract_step = dict(steps.get("step1_extract", {}))
        rewrite_step = dict(steps.get("step2_rewrite", {}))
        copywriting_result = rewrite_step.get("result") or extract_step.get("result")
        copywriting_status = "已完成" if copywriting_result and rewrite_step.get("status") == "已完成" else extract_step.get("status", "待执行")
        if rewrite_step.get("status") == "失败":
            copywriting_status = "失败"

        new_steps["step1_copywriting"] = {
            "method": extract_step.get("method", "manual"),
            "params": dict(extract_step.get("params", {})),
            "rewrite_enabled": bool(rewrite_step.get("enable", False)),
            "rewrite_params": dict(rewrite_step.get("params", {})),
            "status": copywriting_status,
            "result": copywriting_result,
            "source_text": extract_step.get("result"),
            "error": rewrite_step.get("error") or extract_step.get("error"),
        }

        for legacy_key, new_key in LEGACY_TASK_STEP_MAP.items():
            if new_key is None or legacy_key not in steps:
                continue
            new_steps[new_key] = dict(steps.get(legacy_key, {}))

        for step_key in OPTIONAL_STEP_KEYS + ["step2_tts", "step3_metahuman"]:
            new_steps.setdefault(step_key, {"status": "待执行" if step_key in REQUIRED_STEP_KEYS else "跳过", "result": None, "error": None})
        new_steps["step2_tts"].setdefault("params", {})
        new_steps["step3_metahuman"].setdefault("params", {})
        for step_key in OPTIONAL_STEP_KEYS:
            new_steps[step_key].setdefault("enable", False)
            new_steps[step_key].setdefault("params", {})
            new_steps[step_key].setdefault("status", "跳过")
            new_steps[step_key].setdefault("result", None)
            new_steps[step_key].setdefault("error", None)

        task["steps"] = new_steps
        task.setdefault("results", {})
        task["results"]["total_steps"] = self._count_enabled_steps(task)
        task["results"]["completed_steps"] = self._count_completed_steps(task)
        task["results"].setdefault("final_video_path", None)
        task["results"].setdefault("publish_url", None)
        task["results"].setdefault("failed_step", None)
        return task
