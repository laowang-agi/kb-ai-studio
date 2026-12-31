"""
V3 方言预设 - 便捷导出
提供方言列表和使用示例
"""
from .dialect_utils import get_dialect_names, get_dialect_instruct, is_dialect_preset

__all__ = ['get_dialect_names', 'get_dialect_instruct', 'is_dialect_preset', 'DIALECT_LIST']

# 导出方言列表常量，方便直接使用
DIALECT_LIST = [
    "广东话", "东北话", "甘肃话", "贵州话", "河南话",
    "湖北话", "湖南话", "江西话", "闽南话", "宁夏话",
    "山西话", "陕西话", "山东话", "上海话", "四川话",
    "天津话", "云南话"
]


def print_dialect_list():
    """打印所有可用的方言列表"""
    dialects = get_dialect_names()
    print("可用的方言列表:")
    for i, dialect in enumerate(dialects, 1):
        print(f"  {i}. {dialect}")


# 使用示例
if __name__ == "__main__":
    print("=" * 60)
    print("V3 方言预设使用示例")
    print("=" * 60)

    print("\n1. 获取方言列表:")
    print_dialect_list()

    print("\n2. 在代码中使用:")
    print("""
    from voicevloning.cosyvoice3.inference_v3 import tts_v3_infer

    # 方法1: 直接传入方言名称
    tts_v3_infer(
        ref_audio="path/to/ref.wav",
        text="要合成的文本",
        output_path="output.wav",
        mode="instruct",
        instruct_text="广东话"  # 直接使用方言名称
    )

    # 方法2: 使用自定义 instruct
    tts_v3_infer(
        ref_audio="path/to/ref.wav",
        text="要合成的文本",
        output_path="output.wav",
        mode="instruct",
        instruct_text="You are a helpful assistant. 请用温柔的语气表达。<|endofprompt|>"
    )
    """)

    print("\n3. 获取完整的 instruct 文本:")
    instruct = get_dialect_instruct("四川话")
    print(f"   四川话的完整指令: {instruct}")
