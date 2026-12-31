"""
批量任务执行器。

这里的执行顺序已经对齐新的 8 步项目模型：
1. 创意文案
2. TTS 配音
3. 生成口播
4. 智能剪辑
5. 添加字幕
6. 背景音乐
7. 标题话题
8. 视频发布
"""

from __future__ import annotations

import json
import traceback
from datetime import datetime
from pathlib import Path
from typing import Dict, Generator

from .batch_task_manager import BatchTaskManager


def _sync_project_state(project_name: str, step_key: str, updates: dict) -> bool:
    """同步更新 project_state.json。"""
    try:
        state_file = Path(f"results/OralVideos/{project_name}/project_state.json")
        if not state_file.exists():
            return False

        with open(state_file, "r", encoding="utf-8") as f:
            state = json.load(f)

        state.setdefault("steps", {}).setdefault(step_key, {}).update(updates)
        state["last_updated"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        with open(state_file, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, indent=2)
        return True
    except Exception as exc:
        print(f"[警告] 同步项目状态失败: {exc}")
        return False


class BatchTaskExecutor:
    """批量任务执行器。"""

    def __init__(self, task_manager: BatchTaskManager):
        self.task_manager = task_manager

    def execute_all_tasks(
        self,
        extract_text_callback,
        rewrite_text_callback,
        generate_audio_callback,
        generate_video_callback,
        smart_edit_callback,
        add_subtitle_callback,
        add_bgm_callback,
        generate_title_callback,
        publish_video_callback,
    ) -> Generator[str, None, None]:
        pending_tasks = self.task_manager.get_pending_tasks()
        if not pending_tasks:
            yield "没有待执行的任务"
            return

        total_tasks = len(pending_tasks)
        success_count = 0
        failed_count = 0

        print(f"开始执行批量任务，共 {total_tasks} 个任务\n")

        for index, task in enumerate(pending_tasks, 1):
            task_id = task.get("task_id")
            task_name = task.get("task_name")

            print("\n" + "=" * 60)
            print(f"执行任务 {index}/{total_tasks}: {task_name}")
            print(f"任务ID: {task_id}")
            print("=" * 60)

            self.task_manager.update_task_status(task_id, "执行中")

            try:
                for step_msg in self._execute_single_task(
                    task,
                    extract_text_callback,
                    rewrite_text_callback,
                    generate_audio_callback,
                    generate_video_callback,
                    smart_edit_callback,
                    add_subtitle_callback,
                    add_bgm_callback,
                    generate_title_callback,
                    publish_video_callback,
                ):
                    yield step_msg

                result = self.task_manager.get_task(task_id) or {}
                self.task_manager.update_task_status(task_id, "已完成")
                success_count += 1
                print(f"\n[成功] 任务 '{task_name}' 执行成功")
                print(f"   最终视频: {result.get('results', {}).get('final_video_path', '未知')}")
                print(f"   耗时: {result.get('duration', '未知')}")
            except Exception as exc:
                self.task_manager.update_task_status(task_id, "失败")
                failed_count += 1
                print(f"\n[失败] 任务 '{task_name}' 执行失败")
                print(f"   错误: {exc}")
                print(f"   详情:\n{traceback.format_exc()}")

        print("\n" + "=" * 60)
        print("批量任务执行完成")
        print(f"执行时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
        print(f"总任务数: {total_tasks}")
        print(f"成功: {success_count}")
        print(f"失败: {failed_count}")
        if total_tasks > 0:
            print(f"成功率: {success_count / total_tasks * 100:.1f}%")
        print("=" * 60)

        yield "\n" + self.task_manager.generate_report()

    def _execute_single_task(
        self,
        task: Dict,
        extract_text_callback,
        rewrite_text_callback,
        generate_audio_callback,
        generate_video_callback,
        smart_edit_callback,
        add_subtitle_callback,
        add_bgm_callback,
        generate_title_callback,
        publish_video_callback,
    ) -> Generator[str, None, None]:
        task_id = task.get("task_id")

        print("\n[步骤 1/8] 创意文案")
        step1 = task["steps"]["step1_copywriting"]
        final_text = step1.get("result") or ""
        extracted_text = step1.get("source_text") or final_text

        if step1["status"] == "已完成" and final_text:
            print("   状态: 已完成（使用缓存）")
        else:
            method = step1["method"]
            step1_params = step1["params"]
            try:
                if not extract_text_callback:
                    raise ValueError("extract_text_callback 不能为空")

                print(f"   方法: {method}")
                extracted_text = extract_text_callback(method, **step1_params)
                if not extracted_text or not extracted_text.strip():
                    raise ValueError("提取的文本为空")

                final_text = extracted_text
                rewrite_status = "skipped"
                rewrite_error = ""
                rewrite_enabled = bool(step1.get("rewrite_enabled", False))
                rewrite_params = step1.get("rewrite_params", {})

                if rewrite_enabled:
                    if not rewrite_text_callback:
                        print("   仿写: 跳过（回调为空）")
                    else:
                        rewritten_text = rewrite_text_callback(extracted_text, **rewrite_params)
                        if rewritten_text and rewritten_text.startswith("[错误]"):
                            rewrite_status = "error"
                            rewrite_error = rewritten_text.replace("[错误] ", "")
                            print(f"   仿写失败: {rewrite_error}（继续使用原文）")
                        elif rewritten_text and rewritten_text.strip():
                            final_text = rewritten_text
                            rewrite_status = "success"
                            print(f"   仿写完成，长度 {len(final_text)}")
                        else:
                            raise ValueError("仿写后的文本为空")

                self.task_manager.update_step_status(
                    task_id,
                    "step1_copywriting",
                    "已完成",
                    result=final_text[:100] + "..." if len(final_text) > 100 else final_text,
                )
                step1["source_text"] = extracted_text
                _sync_project_state(
                    task_id,
                    "step1_copywriting",
                    {
                        "completed": True,
                        "method": method,
                        "link": step1_params.get("link", ""),
                        "original_text": extracted_text,
                        "rewrite_text": final_text if final_text != extracted_text else "",
                        "result_text": final_text,
                        "rewrite_status": rewrite_status,
                        "rewrite_error": rewrite_error,
                    },
                )
                print(f"   结果: 文案长度 {len(final_text)} 字符")
            except Exception as exc:
                self.task_manager.update_step_status(task_id, "step1_copywriting", "失败", error=str(exc))
                print(f"   失败: {exc}")
                raise

        print("\n[步骤 2/8] TTS 配音")
        step2 = task["steps"]["step2_tts"]
        audio_path = step2.get("result") or ""
        if step2["status"] == "已完成" and audio_path:
            print(f"   状态: 已完成（使用缓存）\n   音频: {audio_path}")
        else:
            step2_params = step2["params"]
            try:
                if not generate_audio_callback:
                    raise ValueError("generate_audio_callback 不能为空")
                audio_path = generate_audio_callback(final_text, **step2_params)
                if not audio_path:
                    raise ValueError("音频生成失败，返回路径为空")
                self.task_manager.update_step_status(task_id, "step2_tts", "已完成", result=audio_path)
                _sync_project_state(
                    task_id,
                    "step2_tts",
                    {
                        "completed": True,
                        "audio_path": audio_path,
                        "params": {
                            "voice_mode": step2_params.get("voice_mode"),
                            "speed": step2_params.get("speed", 1.0),
                        },
                    },
                )
                print(f"   结果: {audio_path}")
            except Exception as exc:
                self.task_manager.update_step_status(task_id, "step2_tts", "失败", error=str(exc))
                print(f"   失败: {exc}")
                raise

        print("\n[步骤 3/8] 生成口播")
        step3 = task["steps"]["step3_metahuman"]
        video_path = step3.get("result") or ""
        if step3["status"] == "已完成" and video_path:
            print(f"   状态: 已完成（使用缓存）\n   视频: {video_path}")
        else:
            step3_params = step3["params"]
            try:
                if not generate_video_callback:
                    raise ValueError("generate_video_callback 不能为空")
                video_path = generate_video_callback(audio_path, **step3_params)
                if not video_path:
                    raise ValueError("视频生成失败，返回路径为空")
                self.task_manager.update_step_status(task_id, "step3_metahuman", "已完成", result=video_path)
                _sync_project_state(task_id, "step3_metahuman", {"completed": True, "video_path": video_path})
                print(f"   结果: {video_path}")
            except Exception as exc:
                self.task_manager.update_step_status(task_id, "step3_metahuman", "失败", error=str(exc))
                print(f"   失败: {exc}")
                raise

        current_video = video_path

        print("\n[步骤 4/8] 智能剪辑")
        step4 = task["steps"]["step4_smart_edit"]
        if step4.get("enable"):
            if step4["status"] == "已完成" and step4.get("result"):
                current_video = step4["result"]
                print(f"   状态: 已完成（使用缓存）\n   视频: {current_video}")
            else:
                try:
                    if not smart_edit_callback:
                        self.task_manager.update_step_status(task_id, "step4_smart_edit", "跳过")
                        print("   状态: 跳过（回调为空）")
                    else:
                        edited_video = smart_edit_callback(current_video, **step4["params"])
                        if edited_video:
                            current_video = edited_video
                            self.task_manager.update_step_status(task_id, "step4_smart_edit", "已完成", result=current_video)
                            _sync_project_state(task_id, "step4_smart_edit", {"completed": True, "video_path": current_video})
                            print(f"   结果: {current_video}")
                        else:
                            self.task_manager.update_step_status(task_id, "step4_smart_edit", "跳过")
                            print("   状态: 跳过（返回路径为空）")
                except Exception as exc:
                    self.task_manager.update_step_status(task_id, "step4_smart_edit", "失败", error=str(exc))
                    print(f"   失败: {exc}")
        else:
            self.task_manager.update_step_status(task_id, "step4_smart_edit", "跳过")
            print("   状态: 跳过")

        print("\n[步骤 5/8] 添加字幕")
        step5 = task["steps"]["step5_subtitle"]
        if step5.get("enable"):
            if step5["status"] == "已完成" and step5.get("result"):
                current_video = step5["result"]
                print(f"   状态: 已完成（使用缓存）\n   视频: {current_video}")
            else:
                try:
                    if not add_subtitle_callback:
                        self.task_manager.update_step_status(task_id, "step5_subtitle", "跳过")
                        print("   状态: 跳过（回调为空）")
                    else:
                        subtitled_video = add_subtitle_callback(current_video, **step5["params"])
                        if subtitled_video:
                            current_video = subtitled_video
                            self.task_manager.update_step_status(task_id, "step5_subtitle", "已完成", result=current_video)
                            _sync_project_state(task_id, "step5_subtitle", {"completed": True, "video_path": current_video})
                            print(f"   结果: {current_video}")
                        else:
                            self.task_manager.update_step_status(task_id, "step5_subtitle", "跳过")
                            print("   状态: 跳过（返回路径为空）")
                except Exception as exc:
                    self.task_manager.update_step_status(task_id, "step5_subtitle", "失败", error=str(exc))
                    print(f"   失败: {exc}")
        else:
            self.task_manager.update_step_status(task_id, "step5_subtitle", "跳过")
            print("   状态: 跳过")

        print("\n[步骤 6/8] 背景音乐")
        step6 = task["steps"]["step6_bgm"]
        if step6.get("enable"):
            if step6["status"] == "已完成" and step6.get("result"):
                current_video = step6["result"]
                print(f"   状态: 已完成（使用缓存）\n   视频: {current_video}")
            else:
                try:
                    if not add_bgm_callback:
                        self.task_manager.update_step_status(task_id, "step6_bgm", "跳过")
                        print("   状态: 跳过（回调为空）")
                    else:
                        bgm_video = add_bgm_callback(current_video, **step6["params"])
                        if bgm_video:
                            current_video = bgm_video
                            self.task_manager.update_step_status(task_id, "step6_bgm", "已完成", result=current_video)
                            _sync_project_state(task_id, "step6_bgm", {"completed": True, "video_path": current_video})
                            print(f"   结果: {current_video}")
                        else:
                            self.task_manager.update_step_status(task_id, "step6_bgm", "跳过")
                            print("   状态: 跳过（返回路径为空）")
                except Exception as exc:
                    self.task_manager.update_step_status(task_id, "step6_bgm", "失败", error=str(exc))
                    print(f"   失败: {exc}")
        else:
            self.task_manager.update_step_status(task_id, "step6_bgm", "跳过")
            print("   状态: 跳过")

        task["results"]["final_video_path"] = current_video

        print("\n[步骤 7/8] 标题话题")
        step7 = task["steps"]["step7_title"]
        title_data = None
        if step7.get("enable"):
            if step7["status"] == "已完成" and step7.get("result"):
                title_data = step7["result"]
                print("   状态: 已完成（使用缓存）")
            else:
                try:
                    if not generate_title_callback:
                        self.task_manager.update_step_status(task_id, "step7_title", "跳过")
                        print("   状态: 跳过（回调为空）")
                    else:
                        step7_params = dict(step7["params"])
                        step7_params["metahuman_video"] = video_path
                        step7_params["smart_edit_video"] = task["steps"]["step4_smart_edit"].get("result", "")
                        step7_params["subtitle_video"] = task["steps"]["step5_subtitle"].get("result", "")
                        step7_params["bgm_video"] = task["steps"]["step6_bgm"].get("result", "")
                        step7_params["subtitle_skip"] = not task["steps"]["step5_subtitle"].get("enable", True)
                        step7_params["bgm_skip"] = not task["steps"]["step6_bgm"].get("enable", True)
                        title_data = generate_title_callback(final_text, **step7_params)
                        self.task_manager.update_step_status(task_id, "step7_title", "已完成", result=title_data)
                        if title_data:
                            _sync_project_state(
                                task_id,
                                "step7_title",
                                {
                                    "completed": True,
                                    "title": title_data.get("title", ""),
                                    "topic": title_data.get("topic", ""),
                                },
                            )
                        print("   结果: 标题生成完成")
                except Exception as exc:
                    self.task_manager.update_step_status(task_id, "step7_title", "失败", error=str(exc))
                    print(f"   失败: {exc}")
        else:
            self.task_manager.update_step_status(task_id, "step7_title", "跳过")
            print("   状态: 跳过")

        print("\n[步骤 8/8] 视频发布")
        step8 = task["steps"]["step8_publish"]
        if step8.get("enable"):
            if step8["status"] == "已完成" and step8.get("result"):
                publish_result = step8["result"]
                if isinstance(publish_result, dict):
                    task["results"]["publish_details"] = publish_result
                    publish_url = publish_result.get("url") or publish_result.get("link")
                    if publish_url:
                        task["results"]["publish_url"] = publish_url
                elif isinstance(publish_result, str):
                    task["results"]["publish_url"] = publish_result
                print("   状态: 已完成（使用缓存）")
            else:
                try:
                    if not publish_video_callback:
                        self.task_manager.update_step_status(task_id, "step8_publish", "跳过")
                        print("   状态: 跳过（回调为空）")
                    else:
                        step8_params = dict(step8["params"])
                        step8_params["smart_edit_video"] = task["steps"]["step4_smart_edit"].get("result", "")
                        step8_params["subtitle_video"] = task["steps"]["step5_subtitle"].get("result", "")
                        step8_params["subtitle_skip"] = not task["steps"]["step5_subtitle"].get("enable", True)
                        step8_params["bgm_skip"] = not task["steps"]["step6_bgm"].get("enable", True)
                        step8_params["source_video"] = video_path
                        step8_params["use_random_bgm"] = (
                            task["steps"]["step6_bgm"]["params"].get("bgm_random", False)
                            if task["steps"]["step6_bgm"].get("enable")
                            else False
                        )
                        step8_params["use_custom_bgm"] = (
                            bool(task["steps"]["step6_bgm"]["params"].get("bgm_custom_file"))
                            if task["steps"]["step6_bgm"].get("enable")
                            else False
                        )
                        publish_result = publish_video_callback(current_video, title_data, **step8_params)

                        if isinstance(publish_result, dict):
                            task["results"]["publish_details"] = publish_result
                            publish_url = publish_result.get("url") or publish_result.get("link")
                            if publish_url:
                                task["results"]["publish_url"] = publish_url
                        elif isinstance(publish_result, str):
                            task["results"]["publish_url"] = publish_result

                        self.task_manager.update_step_status(task_id, "step8_publish", "已完成", result=publish_result)
                        _sync_project_state(
                            task_id,
                            "step8_publish",
                            {
                                "completed": True,
                                "final_video": current_video,
                                "platforms": step8_params.get("platforms", []),
                                "accounts": step8_params.get("accounts", {}),
                                "cover_params": step8_params.get("cover_params", {}),
                            },
                        )
                        print("   结果: 发布成功")
                except Exception as exc:
                    self.task_manager.update_step_status(task_id, "step8_publish", "失败", error=str(exc))
                    print(f"   失败: {exc}")
        else:
            self.task_manager.update_step_status(task_id, "step8_publish", "跳过")
            print("   状态: 跳过")

        yield "[任务完成]"
