import os
import tensorrt as trt
import sys
# 添加项目根目录到Python路径
sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), '../../../../')))

def build_engine(onnx_file_path, engine_file_path, fp16_mode=True, max_batch_size=1):
    """
    将ONNX模型转换为TensorRT引擎
    
    参数:
        onnx_file_path: ONNX模型路径
        engine_file_path: 输出的TensorRT引擎路径
        fp16_mode: 是否使用FP16精度
        max_batch_size: 最大批处理大小
    """
    TRT_LOGGER = trt.Logger(trt.Logger.WARNING)
    EXPLICIT_BATCH = 1 << (int)(trt.NetworkDefinitionCreationFlag.EXPLICIT_BATCH)
    
    with trt.Builder(TRT_LOGGER) as builder, \
         builder.create_network(EXPLICIT_BATCH) as network, \
         trt.OnnxParser(network, TRT_LOGGER) as parser:
        
        # 设置构建器配置
        config = builder.create_builder_config()
        
        # 使用set_memory_pool_limit替代max_workspace_size
        # 对于TensorRT 8.4及以上版本
        try:
            config.set_memory_pool_limit(trt.MemoryPoolType.WORKSPACE, 1 << 30)  # 1GB
        except AttributeError:
            # 对于较旧版本的TensorRT
            try:
                config.max_workspace_size = 1 << 30  # 1GB
            except AttributeError:
                print("警告: 无法设置工作区大小，使用默认值")
        
        if fp16_mode:
            if builder.platform_has_fast_fp16:
                print("使用FP16模式")
                config.set_flag(trt.BuilderFlag.FP16)
            else:
                print("平台不支持FP16，使用FP32模式")
        
        # 解析ONNX模型
        print(f"开始解析ONNX模型: {onnx_file_path}")
        with open(onnx_file_path, 'rb') as model:
            if not parser.parse(model.read()):
                for error in range(parser.num_errors):
                    print(f"解析错误 {error}: {parser.get_error(error)}")
                return False
        
        # 构建引擎
        print("开始构建TensorRT引擎...")
        # 对于TensorRT 8.0及以上版本，使用build_serialized_network
        try:
            serialized_engine = builder.build_serialized_network(network, config)
            if serialized_engine is None:
                print("引擎构建失败!")
                return False
            
            # 保存引擎
            print(f"将TensorRT引擎保存到: {engine_file_path}")
            with open(engine_file_path, 'wb') as f:
                f.write(serialized_engine)
        except AttributeError:
            # 对于较旧版本的TensorRT
            engine = builder.build_engine(network, config)
            if engine is None:
                print("引擎构建失败!")
                return False
            
            # 保存引擎
            print(f"将TensorRT引擎保存到: {engine_file_path}")
            with open(engine_file_path, 'wb') as f:
                f.write(engine.serialize())
        
        print("引擎构建并保存成功!")
        return True

if __name__ == "__main__":
    # 设置模型路径
    onnx_model_path = "models/GNv1.4.onnx"  # 修改为您的ONNX模型路径
    engine_path = "models/GNv1.4.engine"    # 输出的TensorRT引擎路径
    
    # 构建引擎
    success = build_engine(onnx_model_path, engine_path, fp16_mode=True)
    
    if success:
        print("转换完成!")
    else:
        print("转换失败!")