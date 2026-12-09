from .base_wrapper import ONNXModel
from pathlib import Path

# 尝试导入所有已知的包装器和工具函数
try:
    # 假设 TJMWrapper 和 OnnxModelPickable 在 .base_wrapper 中定义
    from .base_wrapper import TRTWrapper, TRTWrapperSelf, TJMWrapper, OnnxModelPickable
except ImportError:
    # 如果特定包装器是强制性的，可以定义占位符或引发更清晰的错误
    # 目前，只是简单跳过，如果在使用时未成功导入，则会发生运行时错误
    TRTWrapper = None
    TRTWrapperSelf = None
    TJMWrapper = None
    OnnxModelPickable = None
    # print("警告：部分模型包装器（TRT、TJM、Pickable ONNX）无法导入。")

try:
    # 根据注释猜测 load_encrypt_model 在 cv2box.utils 中
    from cv2box.utils import load_encrypt_model
except ImportError:
    load_encrypt_model = None
    # print("警告：无法从 cv2box.utils 导入 load_encrypt_model 工具函数。")


# from cv2box.utils import try_import

class ModelBase:
    def __init__(self, model_info, provider):
        self.model_path = model_info['model_path']

        if 'input_dynamic_shape' in model_info.keys():
            self.input_dynamic_shape = model_info['input_dynamic_shape']
        else:
            self.input_dynamic_shape = None

        if 'picklable' in model_info.keys():
            picklable = model_info['picklable']
        else:
            picklable = False

        # 检查 TRTWrapperSelf 是否已成功导入
        if 'trt_wrapper_self' in model_info.keys() and TRTWrapperSelf:
            TRTWrapper = TRTWrapperSelf

        # init model
        if Path(self.model_path).suffix == '.engine':
            # 在使用前检查 TRTWrapper 是否已导入
            if not TRTWrapper:
                raise ImportError("处理 .engine 模型需要 TRTWrapper，但无法导入。")
            self.model_type = 'trt'
            self.model = TRTWrapper(self.model_path)
        elif Path(self.model_path).suffix == '.tjm':
            # 在使用前检查 TJMWrapper 是否已导入
            if not TJMWrapper:
                raise ImportError("处理 .tjm 模型需要 TJMWrapper，但无法导入。")
            self.model_type = 'tjm'
            self.model = TJMWrapper(self.model_path, provider=provider)
        elif Path(self.model_path).suffix in ['.onnx', '.bin']:
            self.model_type = 'onnx'
            if not picklable:
                if 'encrypt' in model_info.keys():
                    # 在使用前检查 load_encrypt_model 是否已导入
                    if not load_encrypt_model:
                         raise ImportError("处理加密模型需要 load_encrypt_model，但无法导入。")
                    self.model_path = load_encrypt_model(self.model_path, key=model_info['encrypt'])
                # 假设 ONNXModel 总是可用的，因为它被直接导入
                self.model = ONNXModel(self.model_path, provider=provider, input_dynamic_shape=self.input_dynamic_shape)
            else:
                # 在使用前检查 OnnxModelPickable 是否已导入
                if not OnnxModelPickable:
                    raise ImportError("处理可序列化的 ONNX 模型需要 OnnxModelPickable，但无法导入。")
                self.model = OnnxModelPickable(self.model_path, provider=provider, )
        else:
            # 将错误类型改为更具体的 ValueError
            raise ValueError('请检查模型后缀，目前支持 engine/tjm/onnx。')
