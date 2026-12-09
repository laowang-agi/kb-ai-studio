"""
背景音乐混音器
支持上传BGM、保存BGM、随机选择BGM、为视频添加背景音乐
"""
import os
import random
import subprocess
import shutil
from pathlib import Path
from typing import Optional, List
from datetime import datetime

try:
    from libs.kb_utils.ffmpeg_resolver import resolve_ffmpeg_path
except ImportError:
    from kb_utils.ffmpeg_resolver import resolve_ffmpeg_path


class BGMMixer:
    """背景音乐混音器"""

    def __init__(self, bgm_dir: str = "assets/bgm"):
        """
        初始化BGM混音器

        Args:
            bgm_dir: BGM素材目录
        """
        self.bgm_dir = Path(bgm_dir)
        # 创建BGM目录
        self.bgm_dir.mkdir(parents=True, exist_ok=True)

        # 查找FFmpeg可执行文件
        self.ffmpeg_path = self._find_ffmpeg()

    def _find_ffmpeg(self) -> str:
        """
        查找FFmpeg可执行文件

        Returns:
            FFmpeg可执行文件路径
        """
        try:
            ffmpeg_path = resolve_ffmpeg_path()
            print(f"[+] 找到FFmpeg: {ffmpeg_path}")
            return ffmpeg_path
        except FileNotFoundError as exc:
            raise FileNotFoundError(
                "未找到FFmpeg可执行文件。请确保：\n"
                "1. FFmpeg已安装在项目的env/ffmpeg/bin/目录下，或\n"
                "2. FFmpeg已添加到系统PATH环境变量中"
            ) from exc

    
    def save_bgm(self, bgm_path) -> Optional[Path]:
        """
        保存用户上传的BGM到项目目录
        
        Args:
            bgm_path: 上传的BGM文件路径
            
        Returns:
            保存后的文件路径，失败返回None
        """
        try:
            source = Path(bgm_path)
            if not source.exists():
                print(f"[!] BGM文件不存在: {bgm_path}")
                return None
            
            # 使用原文件名（不添加时间戳），如果重复则覆盖
            dest_path = self.bgm_dir / source.name
            
            # 复制文件（如果已存在则覆盖）
            shutil.copy2(source, dest_path)
            if dest_path.exists():
                print(f"[+] BGM已保存到项目目录: {dest_path.name}")
            else:
                print(f"[+] BGM已覆盖: {dest_path.name}")
            
            return dest_path
            
        except Exception as e:
            print(f"[!] 保存BGM失败: {e}")
            return None
    
    def get_all_bgm_files(self) -> List[Path]:
        """
        获取BGM目录下的所有音频文件
        
        Returns:
            BGM文件路径列表
        """
        audio_extensions = {".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg"}
        
        bgm_files = [
            f for f in self.bgm_dir.iterdir()
            if f.is_file() and f.suffix.lower() in audio_extensions
        ]
        
        return sorted(bgm_files, key=lambda x: x.stat().st_mtime, reverse=True)  # 按修改时间倒序
    
    def get_random_bgm(self) -> Optional[Path]:
        """
        从BGM目录中随机选择一个BGM
        
        Returns:
            随机选择的BGM文件路径，如果没有文件则返回None
        """
        bgm_files = self.get_all_bgm_files()
        if not bgm_files:
            print(f"[!] BGM目录 '{self.bgm_dir}' 下没有音频文件")
            return None
        
        # 使用时间戳作为随机种子，确保每次调用都是真正随机的
        import time
        random.seed(time.time())
        
        selected = random.choice(bgm_files)
        print(f"[+] 随机选择BGM: {selected.name} (共{len(bgm_files)}个可选)")
        return selected
    
    def add_bgm_to_video(
        self,
        video_path,
        bgm_path,
        output_path,
        bgm_volume: float = 0.3,
        original_volume: float = 1.0,
        fade_in: float = 0.0,
        fade_out: float = 0.0
    ) -> str:
        """
        为视频添加背景音乐
        
        Args:
            video_path: 输入视频路径
            bgm_path: BGM音频路径
            output_path: 输出视频路径
            bgm_volume: BGM音量（0.0-5.0），0为静音，1为原音量，5为5倍音量
            original_volume: 原视频音量（0.0-5.0）
            fade_in: BGM淡入时长（秒）
            fade_out: BGM淡出时长（秒）
            
        Returns:
            输出视频路径
        """
        print(f"[+] 正在添加背景音乐...")
        print(f"    视频: {Path(video_path).name}")
        print(f"    BGM: {Path(bgm_path).name}")
        print(f"    BGM音量: {bgm_volume}")
        print(f"    原音量: {original_volume}")
        
        # 构建ffmpeg命令
        # 使用复杂滤镜链：
        # 1. 循环BGM以匹配视频长度
        # 2. 调节BGM音量和淡入淡出
        # 3. 调节原视频音量
        # 4. 混合两个音轨
        
        filter_complex = []
        
        # BGM处理：循环、音量调节、淡入淡出
        bgm_filters = [f"aloop=loop=-1:size=2e+09"]  # 循环播放
        
        if fade_in > 0 or fade_out > 0:
            fade_filter = []
            if fade_in > 0:
                fade_filter.append(f"afade=t=in:st=0:d={fade_in}")
            if fade_out > 0:
                # 淡出需要知道视频时长，这里先不加，可以后续优化
                pass
            if fade_filter:
                bgm_filters.append(",".join(fade_filter))
        
        # 混合音轨 - 优化方案，直接在处理阶段调整音量
        num_inputs = 2  # 当前有2个输入音轨

        # 1. 处理原视频音频 - 乘以输入数量以抵消amix的衰减
        filter_complex.append(f"[0:a]volume={original_volume * num_inputs}[original_adj]")

        # 2. 处理BGM音频 - 先应用循环、淡入淡出等处理，再乘以输入数量抵消衰减
        bgm_filters.append(f"volume={bgm_volume * num_inputs}")  # 调整BGM音量并抵消衰减
        filter_complex.append(f"[1:a]{','.join(bgm_filters)}[bgm_adj]")

        # 3. 混合两个经过调整的音轨
        filter_complex.append(f"[original_adj][bgm_adj]amix=inputs={num_inputs}:duration=first:dropout_transition=2[aout]")
        
        filter_str = ";".join(filter_complex)
        
        # 构建完整的ffmpeg命令
        cmd = [
            self.ffmpeg_path, '-y',
            '-i', str(video_path),      # 输入视频
            '-i', str(bgm_path),         # 输入BGM
            '-filter_complex', filter_str,
            '-map', '0:v',               # 使用原视频的视频流
            '-map', '[aout]',            # 使用混合后的音频流
            '-c:v', 'copy',              # 视频流直接复制（不重新编码）
            '-c:a', 'aac',               # 音频编码为AAC
            '-b:a', '192k',              # 音频码率
            '-shortest',                 # 以最短流为准（视频长度）
            str(output_path)
        ]
        
        # 执行命令
        try:
            print(f"[DEBUG] 执行FFmpeg命令:")
            print(f"[DEBUG] FFmpeg路径: {self.ffmpeg_path}")
            print(f"[DEBUG] 命令: {' '.join(cmd)}")

            result = subprocess.run(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding='utf-8',
                errors='ignore'
            )

            if result.returncode != 0:
                print(f"[!] FFmpeg 错误:")
                print(result.stderr)
                raise RuntimeError(f"FFmpeg执行失败，返回码: {result.returncode}")

            print(f"[+] 背景音乐添加完成: {Path(output_path).name}")
            return str(output_path)

        except FileNotFoundError as e:
            print(f"[!] FFmpeg可执行文件未找到: {e}")
            print(f"[!] 尝试的路径: {self.ffmpeg_path}")
            raise
        except Exception as e:
            print(f"[!] 添加背景音乐时出错: {e}")
            import traceback
            traceback.print_exc()
            raise


def add_bgm_to_video_simple(
    video_path,
    output_path,
    bgm_path = None,
    use_random: bool = False,
    bgm_volume: float = 0.3
) -> tuple:
    """
    便捷函数：为视频添加背景音乐
    
    Args:
        video_path: 输入视频路径
        output_path: 输出视频路径
        bgm_path: 上传的BGM文件路径（如果提供则使用此文件并保存到项目）
        use_random: 是否从项目BGM目录中随机选择
        bgm_volume: BGM音量（0.0-5.0）
        
    Returns:
        (输出视频路径, 使用的BGM文件路径或None)
        
    注意：
        如果 use_random=False 且 bgm_path=None，则直接复制视频不添加BGM
    """
    mixer = BGMMixer()
    
    # 确定使用哪个BGM文件
    final_bgm_path = None
    
    if use_random:
        # 从项目BGM目录中随机选择
        final_bgm_path = mixer.get_random_bgm()
        if not final_bgm_path:
            raise FileNotFoundError(
                f"BGM目录 (assets/bgm) 中没有音频文件！\n"
                f"请先上传BGM文件，系统会自动保存到该目录。"
            )
    elif bgm_path and os.path.exists(bgm_path):
        # 使用上传的BGM，并保存到项目目录
        saved_path = mixer.save_bgm(bgm_path)
        if saved_path:
            final_bgm_path = saved_path
        else:
            # 如果保存失败，直接使用上传的文件
            final_bgm_path = Path(bgm_path)
            print(f"[!] 保存BGM失败，直接使用上传文件")
    else:
        # 两个复选框都没勾选，直接复制视频不添加BGM
        print(f"[*] 未选择BGM，直接复制视频")
        shutil.copy2(video_path, output_path)
        return (output_path, None)
    
    if not final_bgm_path or not os.path.exists(final_bgm_path):
        raise FileNotFoundError(f"BGM文件不存在: {final_bgm_path}")
    
    # 添加BGM到视频
    result_video = mixer.add_bgm_to_video(
        video_path=video_path,
        bgm_path=str(final_bgm_path),
        output_path=output_path,
        bgm_volume=bgm_volume,
        original_volume=1.0
    )
    
    return (result_video, str(final_bgm_path))


def add_bgm_to_video_callback(video_path, use_random, bgm_file, bgm_volume):
    """
    Gradio回调函数：为视频添加背景音乐
    
    参数:
        video_path: 输入视频路径（来自第五步的字幕视频）
        use_random: 是否随机选择BGM
        bgm_file: 上传的BGM文件路径
        bgm_volume: BGM音量（0.0-5.0）
    
    返回:
        str: 输出视频路径
    """
    import gradio as gr
    
    try:
        if not video_path:
            gr.Warning("请先生成字幕视频（第五步）")
            return None
        
        # 生成输出路径
        video_name = Path(video_path).stem
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        output_path = f"results/MetaHuman/{video_name}_bgm_{timestamp}.mp4"
        
        # 调用简化版函数
        result = add_bgm_to_video_simple(
            video_path=video_path,
            output_path=output_path,
            bgm_path=bgm_file if bgm_file else None,
            use_random=use_random,
            bgm_volume=bgm_volume
        )
        
        gr.Info("BGM添加成功！")
        return result
        
    except FileNotFoundError as e:
        gr.Warning(str(e))
        return None
    except Exception as e:
        import traceback
        error_msg = f"添加BGM失败: {str(e)}\n{traceback.format_exc()}"
        print(error_msg)
        gr.Warning(f"添加BGM失败: {str(e)}")
        return None


if __name__ == "__main__":
    # 测试代码
    mixer = BGMMixer()
    
    # 测试获取所有BGM文件
    files = mixer.get_all_bgm_files()
    print(f"BGM目录 (assets/bgm): {len(files)} 个文件")
    for f in files:
        print(f"  - {f.name}")
    
    # 测试随机选择
    if files:
        random_bgm = mixer.get_random_bgm()
        if random_bgm:
            print(f"\n随机选择: {random_bgm.name}")
