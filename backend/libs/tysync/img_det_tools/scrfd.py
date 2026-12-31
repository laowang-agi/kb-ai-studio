# L.   7
from __future__ import division # 确保 / 总是执行浮点数除法 (在 Python 3 中默认如此，但在早期版本或特定情况下有用)
# L.   8
import datetime
# L.   9
import numpy as np
# L.  11
import onnxruntime # 用于运行 ONNX 模型
# L.  12
import os
# L.  13
import os.path as osp # os.path 的别名，方便路径操作
# L.  14
import cv2 # OpenCV 库，用于图像处理
# L.  15
import sys # 系统相关功能 (虽然在这个反编译的代码中没有直接使用其功能)


# L.  18
def softmax(z):
    """计算 softmax 函数"""
    # L.  19
    assert len(z.shape) == 2 # 确保输入是二维数组 (通常是 [N, C])
    # L.  20
    s = np.max(z, axis=1) # 找到每行的最大值，用于数值稳定性
    # L.  21
    s = s[:, np.newaxis] # 将 s 变形为列向量，以便广播
    # L.  22
    e_x = np.exp(z - s) # 计算指数部分 (减去最大值避免溢出)
    # L.  23
    div = np.sum(e_x, axis=1) # 计算每行的指数和
    # L.  24
    div = div[:, np.newaxis] # 将 div 变形为列向量，以便广播
    # L.  25
    return e_x / div # 计算 softmax 结果


# L.  28
def distance2bbox(points, distance, max_shape=None):
    """
    将距离预测解码为边界框 (bounding box)。

    Args:
        points (Tensor): 锚点坐标，形状为 (n, 2), [x, y]。
        distance (Tensor): 从给定点到4个边界的距离 (左, 上, 右, 下)，形状为 (n, 4)。
        max_shape (tuple): 图像的形状 (height, width)，用于限制边界框不出界。

    Returns:
        Tensor: 解码后的边界框，形状为 (n, 4), [x1, y1, x2, y2]。
    """
    # L.  40
    x1 = points[:, 0] - distance[:, 0] # 左边界 = 锚点x - 左距离
    # L.  41
    y1 = points[:, 1] - distance[:, 1] # 上边界 = 锚点y - 上距离
    # L.  42
    x2 = points[:, 0] + distance[:, 2] # 右边界 = 锚点x + 右距离
    # L.  43
    y2 = points[:, 1] + distance[:, 3] # 下边界 = 锚点y + 下距离
    # L.  44
    if max_shape is not None: # 如果提供了图像尺寸，则进行边界裁剪
        # L.  45
        x1 = np.clip(x1, a_min=0, a_max=max_shape[1]) # 裁剪 x1 到 [0, width]
        # L.  46
        y1 = np.clip(y1, a_min=0, a_max=max_shape[0]) # 裁剪 y1 到 [0, height]
        # L.  47
        x2 = np.clip(x2, a_min=0, a_max=max_shape[1]) # 裁剪 x2 到 [0, width]
        # L.  48
        y2 = np.clip(y2, a_min=0, a_max=max_shape[0]) # 裁剪 y2 到 [0, height]
    # L.  49
    # 使用 np.stack 将 x1, y1, x2, y2 合并成 [n, 4] 的数组
    # 注意：原始代码可能使用了 PyTorch 的 clamp 和 stack，这里用 NumPy 等效实现
    # 如果原始环境是 PyTorch，这里应该是 torch.clamp 和 torch.stack
    return np.stack([x1, y1, x2, y2], axis=-1)


# L.  52
def distance2kps(points, distance, max_shape=None):
    """
    将距离预测解码为关键点 (keypoints)。

    Args:
        points (Tensor): 锚点坐标，形状为 (n, 2), [x, y]。
        distance (Tensor): 从给定点到关键点的偏移量，形状为 (n, k*2)，其中k是关键点数量。
        max_shape (tuple): 图像的形状 (height, width)，用于限制关键点不出界。

    Returns:
        Tensor: 解码后的关键点，形状为 (n, k*2), [x1, y1, x2, y2, ..., xk, yk]。
    """
    # L.  64
    preds = [] # 用于存储解码后的关键点坐标 (x, y 交替)
    # L.  65
    # 遍历距离张量的列，步长为2 (每次处理一个关键点的 x, y 偏移)
    for i in range(0, distance.shape[1], 2):
        # L.  66
        # 计算关键点 x 坐标: 锚点 x + x 偏移量
        # points[:, i % 2] 对于所有 i 都是 points[:, 0] (锚点 x 坐标)
        px = points[:, i % 2] + distance[:, i]
        # L.  67
        # 计算关键点 y 坐标: 锚点 y + y 偏移量
        # points[:, i % 2 + 1] 对于所有 i 都是 points[:, 1] (锚点 y 坐标)
        py = points[:, i % 2 + 1] + distance[:, i + 1]
        # L.  68
        if max_shape is not None: # 如果提供了图像尺寸，则进行边界裁剪
            # L.  69
            px = np.clip(px, a_min=0, a_max=max_shape[1]) # 裁剪 px 到 [0, width]
            # L.  70
            py = np.clip(py, a_min=0, a_max=max_shape[0]) # 裁剪 py 到 [0, height]
        # L.  71
        preds.append(px) # 添加 x 坐标
        # L.  72
        preds.append(py) # 添加 y 坐标
    # L.  73
    # 使用 np.stack 将所有坐标堆叠起来，形成 [n, k*2] 的数组
    # 注意：同样，原始代码如果是 PyTorch，这里应该是 torch.clamp 和 torch.stack
    return np.stack(preds, axis=-1)


# L.  76
class SCRFD:
    # L.  78
    def __init__(self, model_file=None, session=None, cpu=False):
        # L.  79
        # import onnxruntime # 确保 onnxruntime 可用 (这里放在类内部可能是为了延迟导入)
        # L.  80
        self.model_file = model_file # ONNX 模型文件路径
        self.session = session # ONNX Runtime 推理会话
        self.taskname = "detection" # 任务名称
        self.batched = False # 模型输出是否包含 batch 维度 (稍后会根据模型自动判断)
        # L.  83
        if self.session is None: # 如果没有提供现成的 session
            # L.  84
            assert self.model_file is not None # 必须提供模型文件路径
            # L.  85
            assert osp.exists(self.model_file) # 确认模型文件存在
            # L.  86
            # 根据 cpu 参数选择执行提供者 (CPU 或 CUDA)
            if cpu:
                self.session = onnxruntime.InferenceSession(self.model_file, None, providers=["CPUExecutionProvider"])
            else:
                # L.  89
                # print("2222222检测人脸使用GPU") # 提示信息
                cuda_ep = ["CUDAExecutionProvider"]
                if str(os.getenv("KB_LOW_VRAM_MODE", "") or "").strip().lower() in {"1", "true", "yes", "on", "auto"}:
                    cuda_ep = [("CUDAExecutionProvider", {"device_id": 0, "arena_extend_strategy": "kSameAsRequested", "cudnn_conv_algo_search": "HEURISTIC", "cudnn_conv_use_max_workspace": "0"})]
                self.session = onnxruntime.InferenceSession(self.model_file, None, providers=cuda_ep)
        # L.  90
        self.center_cache = {} # 用于缓存生成的锚点中心坐标，加速计算
        # L.  91
        self.nms_thresh = 0.35 # 非极大值抑制 (NMS) 的阈值
        # L.  92
        self._init_vars() # 初始化模型的内部变量 (如输入输出名、步长等)

    # L.  94
    def _init_vars(self):
        """初始化模型的输入输出信息和配置"""
        # L.  95
        input_cfg = self.session.get_inputs()[0] # 获取第一个输入节点的信息
        # L.  96
        input_shape = input_cfg.shape # 获取输入形状
        # L.  97
        # 判断输入尺寸是否是动态的 (通常用字符串表示，如 'batch', 'height', 'width')
        if isinstance(input_shape[2], str):
            self.input_size = None # 动态尺寸
        else:
            # L. 100
            # 固定尺寸，存储为 (width, height)
            self.input_size = tuple(input_shape[2:4][::-1])
        # L. 101
        input_name = input_cfg.name # 获取输入节点的名称
        # L. 102
        outputs = self.session.get_outputs() # 获取所有输出节点的信息
        # L. 103
        # 检查第一个输出的维度，如果为3 (通常是 [batch, num_anchors, C])，则认为是有 batch 输出
        # 注意：这个判断可能不完全准确，更可靠的是检查输入是否允许 batch > 1
        if len(outputs[0].shape) == 3:
            self.batched = True
        # L. 104
        output_names = [] # 存储所有输出节点的名称
        # L. 105
        for o in outputs:
            # L. 106
            output_names.append(o.name)

        # L. 108
        self.input_name = input_name
        # L. 109
        self.output_names = output_names
        # L. 110
        self.use_kps = False # 是否输出关键点 (默认 False)
        # L. 111
        self._num_anchors = 1 # 每个位置的锚点数量 (默认 1)
        # L. 112
        # 根据输出节点的数量推断模型结构 (这是 SCRFD 模型的一个特点)
        if len(outputs) == 6: # 3个分数输出 + 3个 bbox 输出
            self.fmc = 3 # 特征图数量 (feature map count)
            self._feat_stride_fpn = [8, 16, 32] # 特征金字塔的步长
            self._num_anchors = 2 # 每个位置 2 个锚点
        # L. 116
        elif len(outputs) == 9: # 3 分数 + 3 bbox + 3 kps
            self.fmc = 3
            self._feat_stride_fpn = [8, 16, 32]
            self._num_anchors = 2
            self.use_kps = True # 包含关键点输出
        # L. 121
        elif len(outputs) == 10: # 5 分数 + 5 bbox (可能是更高分辨率或不同配置的模型)
            self.fmc = 5
            self._feat_stride_fpn = [8, 16, 32, 64, 128]
            self._num_anchors = 1
        # L. 126
        elif len(outputs) == 15: # 5 分数 + 5 bbox + 5 kps
            self.fmc = 5
            self._feat_stride_fpn = [8, 16, 32, 64, 128]
            self._num_anchors = 1
            self.use_kps = True

    # L. 132
    def prepare(self, ctx_id, **kwargs):
        """
        准备检测器，可以设置 NMS 阈值和输入尺寸。
        ctx_id: 设备 ID (< 0 表示 CPU，>= 0 通常表示 GPU ID，但这里简单处理)
        **kwargs: 其他参数，如 nms_thresh, input_size
        """
        # L. 133
        # 如果 ctx_id < 0，强制使用 CPU (这似乎与 __init__ 中的 cpu 标志有点重复或冲突)
        # 通常 prepare 用于更细致的设备或参数设置
        if ctx_id < 0:
            self.session.set_providers(["CPUExecutionProvider"])
        # L. 134
        # 允许在 prepare 阶段覆盖 NMS 阈值
        nms_thresh = kwargs.get("nms_thresh", None)
        # L. 135
        if nms_thresh is not None:
            # L. 136
            self.nms_thresh = nms_thresh
        # L. 137
        # 允许在 prepare 阶段设置输入尺寸 (如果模型本身没有固定尺寸)
        input_size = kwargs.get("input_size", None)
        # L. 138
        if input_size is not None:
            # L. 139
            # 如果模型已经有固定尺寸，则打印警告
            if self.input_size is not None:
                # L. 140
                # print("warning: det_size is already set in scrfd model, ignore")
                pass
            else:
                # L. 142
                # 否则，设置输入尺寸
                self.input_size = input_size

    # L. 144
    def forward(self, img, thresh):
        """
        执行模型的前向传播，获取原始输出。

        Args:
            img (np.ndarray): 预处理后的输入图像 (通常是 blob)。
            thresh (float): 分数阈值，用于初步过滤。

        Returns:
            tuple: 包含 scores_list, bboxes_list, kpss_list 的元组。
                   每个 list 包含来自不同 FPN 层级的、经过阈值过滤的预测。
        """
        # L. 145
        scores_list = [] # 存储每个层级的分数
        bboxes_list = [] # 存储每个层级的边界框
        kpss_list = []   # 存储每个层级的关键点 (如果 use_kps 为 True)
        # L. 147
        # 获取输入 blob 的尺寸 (width, height)
        input_size = tuple(img.shape[0:2][::-1]) # 注意：这里 img 应该是 blob，shape 顺序是 (N, C, H, W) 或 (C, H, W)
                                                # 因此 img.shape[0:2] 可能不正确，应该是 img.shape[2:4] 或类似
                                                # 但后面的代码直接用了 blob.shape[2] 和 blob.shape[3]，所以这里可能未使用
        # L. 148
        # 使用 OpenCV 的 dnn.blobFromImage 创建输入 blob
        # 1.0/128.0 = 0.0078125 (缩放因子)
        # input_size: 目标尺寸 (width, height)
        # (127.5, 127.5, 127.5): 均值
        # swapRB=False: ONNX 模型通常期望 BGR 格式
        blob = cv2.dnn.blobFromImage(img, 1.0 / 128.0, input_size, (127.5, 127.5, 127.5), swapRB=False)
        # L. 149
        # 运行 ONNX 推理
        net_outs = self.session.run(self.output_names, {self.input_name: blob})
        # L. 150
        input_height = blob.shape[2] # 获取 blob 的高度
        # L. 151
        input_width = blob.shape[3]  # 获取 blob 的宽度
        # L. 152
        fmc = self.fmc # 特征图数量
        # L. 153
        # 遍历每个特征金字塔层级 (FPN)
        for idx, stride in enumerate(self._feat_stride_fpn):
            # L. 154
            # 根据模型是否包含 batch 维度，提取输出
            if self.batched:
                # L. 155
                scores = net_outs[idx][0] # 分数 (移除 batch 维度)
                # L. 156
                bbox_preds = net_outs[idx + fmc][0] # 边界框预测 (移除 batch 维度)
                # L. 157
                # 边界框预测值需要乘以步长进行缩放
                bbox_preds = bbox_preds * stride
                # L. 158
                if self.use_kps: # 如果使用关键点
                    # L. 159
                    # 关键点预测也需要乘以步长
                    kps_preds = net_outs[idx + fmc * 2][0] * stride
            else: # 非 batch 输出
                # L. 161
                scores = net_outs[idx]
                # L. 162
                bbox_preds = net_outs[idx + fmc]
                # L. 163
                bbox_preds = bbox_preds * stride
                # L. 164
                if self.use_kps:
                    # L. 165
                    kps_preds = net_outs[idx + fmc * 2] * stride
            # L. 166
            # 计算当前层级特征图的高度和宽度
            height = input_height // stride
            # L. 167
            width = input_width // stride
            # L. 168
            K = height * width # 当前层级的锚点总数
            # L. 169
            # 使用 (height, width, stride) 作为 key 检查缓存
            key = (height, width, stride)
            # L. 170
            if key in self.center_cache: # 如果缓存中存在
                # L. 171
                anchor_centers = self.center_cache[key] # 直接从缓存读取
            else: # 如果缓存中不存在
                # L. 173
                # 使用 np.mgrid 生成网格坐标 (y, x)
                # [::-1] 转换为 (x, y)
                # astype(np.float32) 转换为浮点数
                anchor_centers = np.stack(np.mgrid[:height, :width][::-1], axis=-1).astype(np.float32)
                # L. 175
                # 将网格坐标乘以步长，得到在输入图像尺寸下的锚点中心坐标
                # reshape((-1, 2)) 将其变为 [K, 2] 的形状
                anchor_centers = (anchor_centers * stride).reshape((-1, 2))
                # L. 176
                # 如果每个位置有多个锚点 (e.g., _num_anchors = 2)
                if self._num_anchors > 1:
                    # L. 177
                    # 将 anchor_centers 复制 _num_anchors 次，并 reshape 成 [K * _num_anchors, 2]
                    anchor_centers = np.stack([anchor_centers] * self._num_anchors, axis=1).reshape((-1, 2))
                # L. 179
                # 将计算得到的锚点中心存入缓存 (限制缓存大小避免内存问题)
                if len(self.center_cache) < 100:
                    # L. 180
                    self.center_cache[key] = anchor_centers
            # L. 181
            # 找到分数大于等于阈值的索引
            pos_inds = np.where(scores >= thresh)[0]
            # L. 182
            # 使用 distance2bbox 将距离预测解码为边界框坐标
            # 注意：这里 distance2bbox 需要的是 Tensor，但 bbox_preds 是 NumPy array。
            # 这暗示原始代码可能是 PyTorch，或者 distance2bbox 内部处理了 NumPy array。
            # 假设 distance2bbox 可以处理 NumPy array。
            bboxes = distance2bbox(anchor_centers, bbox_preds)
            # L. 183
            # 获取满足阈值的分数和对应的边界框
            pos_scores = scores[pos_inds]
            # L. 184
            pos_bboxes = bboxes[pos_inds]
            # L. 185
            scores_list.append(pos_scores)
            # L. 186
            bboxes_list.append(pos_bboxes)
            # L. 187
            if self.use_kps: # 如果使用关键点
                # L. 188
                # 使用 distance2kps 解码关键点预测
                kpss = distance2kps(anchor_centers, kps_preds)
                # L. 190
                # 将 [N, K*2] reshape 为 [N, K, 2]
                kpss = kpss.reshape((kpss.shape[0], -1, 2))
                # L. 191
                # 获取满足阈值的关键点
                pos_kpss = kpss[pos_inds]
                # L. 192
                kpss_list.append(pos_kpss)
        # L. 193
        # 返回包含所有层级过滤后结果的列表
        return scores_list, bboxes_list, kpss_list

    # L. 195
    def detect(self, img, thresh=0.7, input_size=None, max_num=0, metric='default'):
        """
        检测图像中的人脸。

        Args:
            img (np.ndarray): 输入的原始图像 (BGR格式)。
            thresh (float): 检测阈值。
            input_size (tuple): 模型期望的输入尺寸 (width, height)。如果为 None，则使用模型内部的 input_size。
            max_num (int): 最多返回的检测框数量 (0 表示不限制)。
            metric (str): 当检测框数量超过 max_num 时，用于排序的指标 ('default' 或 'max')。

        Returns:
            tuple: (det, kpss)
                   det: 检测结果，形状为 (N, 5)，每行是 [x1, y1, x2, y2, score]。
                   kpss: 关键点结果，形状为 (N, K, 2)，如果模型不输出关键点则为 None。
        """
        # L. 196
        # 检查是否提供了 input_size，或者模型本身是否定义了 input_size
        # 注意：这里的逻辑 `if not input_size is not None:` 等价于 `if input_size is None:`
        #      `assert self.input_size is not None` 确保了如果没提供 input_size，模型必须有默认尺寸
        if input_size is None:
            assert self.input_size is not None, "Input size must be specified or already set in the model."
            input_size = self.input_size # 使用模型内部的 input_size
        else:
             # 如果提供了 input_size，则使用它 (会覆盖 prepare 中设置的，如果调用了的话)
             # 注意：反编译代码这里逻辑有点绕，原意应该是优先使用函数参数的 input_size
             # 简化理解：target_input_size = input_size if input_size is not None else self.input_size
             pass # 逻辑已在上面处理


        # L. 199
        # 计算图像的宽高比
        im_ratio = float(img.shape[0]) / img.shape[1] # height / width
        # L. 200
        # 计算模型输入尺寸的宽高比
        model_ratio = float(input_size[1]) / input_size[0] # height / width
        # L. 201
        # 根据宽高比确定缩放基准边，保持纵横比进行缩放
        if im_ratio > model_ratio: # 图像比模型更高
            # L. 202
            new_height = input_size[1] # 以模型高度为基准
            new_width = int(new_height / im_ratio) # 计算缩放后的宽度
        else: # 图像比模型更宽或比例相同
            # L. 204
            new_width = input_size[0] # 以模型宽度为基准
            # L. 205
            new_height = int(new_width * im_ratio) # 计算缩放后的高度
        # L. 206
        # 计算缩放比例，用于后续将检测结果还原到原图尺寸
        det_scale = float(new_height) / img.shape[0]
        # L. 207
        # 缩放图像
        resized_img = cv2.resize(img, (new_width, new_height))
        # L. 208
        # 创建一个目标尺寸的空白图像 (画布)
        det_img = np.zeros((input_size[1], input_size[0], 3), dtype=np.uint8)
        # L. 209
        # 将缩放后的图像粘贴到画布左上角
        det_img[:new_height, :new_width, :] = resized_img
        # L. 210
        # 调用 forward 进行推理，传入处理后的图像和阈值
        scores_list, bboxes_list, kpss_list = self.forward(det_img, thresh)
        # L. 211
        # 将来自不同 FPN 层级的预测结果合并
        scores = np.vstack(scores_list) # 合并分数
        # L. 212
        scores_ravel = scores.ravel() # 将分数展平为一维
        # L. 213
        # 获取按分数降序排列的索引
        order = scores_ravel.argsort()[::-1]
        # L. 214
        # 合并边界框，并除以缩放比例还原到原图尺寸
        bboxes = np.vstack(bboxes_list) / det_scale
        # L. 215
        if self.use_kps: # 如果有关键点
            # L. 216
            # 合并关键点，并除以缩放比例还原到原图尺寸
            kpss = np.vstack(kpss_list) / det_scale
        # L. 217
        # 将边界框和分数合并成一个数组 [N, 5]
        pre_det = np.hstack((bboxes, scores)).astype(np.float32, copy=False)
        # L. 218
        # 按照分数排序
        pre_det = pre_det[order, :]
        # L. 219
        # 执行 NMS (非极大值抑制)
        keep = self.nms(pre_det)
        # L. 220
        # 保留 NMS 后的结果
        det = pre_det[keep, :]
        # L. 221
        if self.use_kps: # 如果有关键点
            # L. 222
            # 同样根据分数排序和 NMS 结果筛选关键点
            kpss = kpss[order, :, :]
            # L. 223
            kpss = kpss[keep, :, :]
        else:
            # L. 225
            kpss = None # 没有关键点则为 None
        # L. 226
        # 如果设置了最大数量限制
        if max_num > 0 and det.shape[0] > max_num:
                # L. 228
                # 计算保留下来的检测框面积
                area = (det[:, 2] - det[:, 0]) * (det[:, 3] - det[:, 1])
                # L. 229
                # 计算图像中心点
                img_center = (img.shape[0] // 2, img.shape[1] // 2) # (center_y, center_x)
                # L. 230
                # 计算每个检测框中心点相对于图像中心点的偏移量
                offsets = np.vstack([
                    (det[:, 0] + det[:, 2]) / 2 - img_center[1], # x_offset
                    (det[:, 1] + det[:, 3]) / 2 - img_center[0]  # y_offset
                ])
                # L. 233
                # 计算偏移距离的平方
                offset_dist_squared = np.sum(np.power(offsets, 2.0), 0)
                # L. 234
                # 根据 metric 选择排序依据
                if metric == "max": # 只考虑面积
                    # L. 235
                    values = area
                else: # 'default'：面积减去偏移距离平方的加权值 (倾向于中心、面积大的框)
                    # L. 237
                    values = area - offset_dist_squared * 2.0
                # L. 238
                # 获取按 values 降序排列的索引
                bindex = np.argsort(values)[::-1]
                # L. 239
                # 只保留前 max_num 个索引
                bindex = bindex[0:max_num]
                # L. 240
                # 根据索引筛选最终的检测框
                det = det[bindex, :]
                # L. 241
                if kpss is not None: # 如果有关键点，也同步筛选
                    # L. 242
                    kpss = kpss[bindex, :]
        # L. 243
        # 返回最终的检测结果和关键点
        return det, kpss

    # L. 245
    def nms(self, dets):
        """执行非极大值抑制 (Non-Maximum Suppression)"""
        # L. 246
        nms_thresh = self.nms_thresh # 获取 NMS 阈值
        # L. 247
        x1 = dets[:, 0] # 所有框的 x1
        # L. 248
        y1 = dets[:, 1] # 所有框的 y1
        # L. 249
        x2 = dets[:, 2] # 所有框的 x2
        # L. 250
        y2 = dets[:, 3] # 所有框的 y2
        # L. 251
        scores = dets[:, 4] # 所有框的分数
        # L. 253
        # 计算所有框的面积 (注意 +1 是为了处理边界情况，宽度/高度至少为1)
        areas = (x2 - x1 + 1) * (y2 - y1 + 1)
        # L. 254
        # 获取按分数降序排列的索引
        order = scores.argsort()[::-1]
        # L. 256
        keep = [] # 用于存储最终保留的框的索引
        # L. 257
        # 循环直到所有框都被处理
        while order.size > 0:
            # L. 258
            i = order[0] # 选择当前分数最高的框
            # L. 259
            keep.append(i) # 保留这个框
            # L. 260
            # 计算当前框与其他剩余框的交集区域的左上角坐标
            # np.maximum 逐元素比较，取最大值
            xx1 = np.maximum(x1[i], x1[order[1:]])
            # L. 261
            yy1 = np.maximum(y1[i], y1[order[1:]])
            # L. 262
            # 计算当前框与其他剩余框的交集区域的右下角坐标
            # np.minimum 逐元素比较，取最小值
            xx2 = np.minimum(x2[i], x2[order[1:]])
            # L. 263
            yy2 = np.minimum(y2[i], y2[order[1:]])
            # L. 265
            # 计算交集区域的宽度和高度 (如果 xx2 < xx1 或 yy2 < yy1，则为0)
            w = np.maximum(0.0, xx2 - xx1 + 1)
            # L. 266
            h = np.maximum(0.0, yy2 - yy1 + 1)
            # L. 267
            # 计算交集面积
            inter = w * h
            # L. 268
            # 计算 IoU (Intersection over Union)
            # IoU = 交集面积 / (框i面积 + 其他框面积 - 交集面积)
            ovr = inter / (areas[i] + areas[order[1:]] - inter)
            # L. 270
            # 找到 IoU 小于等于阈值的框的索引 (这些框与当前框重叠不大，需要保留下来继续处理)
            inds = np.where(ovr <= nms_thresh)[0]
            # L. 271
            # 更新 order，只保留 IoU 不超过阈值的框
            # +1 是因为 ovr 的计算是相对于 order[1:] 的，所以索引需要加1对应回原始的 order
            order = order[inds + 1]
        # L. 273
        # 返回保留下来的框的索引
        return keep


# L. 302
def get_scrfd(name, download=False, root='~/.insightface/models', **kwargs):
    """
    获取 SCRFD 模型实例。

    Args:
        name (str): 模型名称 (如 '2p5gkps') 或模型文件路径。
        download (bool): 如果为 True，则尝试从 `root` 目录下载/查找模型文件。
        root (str): 模型存储的根目录。
        **kwargs: 其他传递给 SCRFD 构造函数的参数。

    Returns:
        SCRFD: SCRFD 检测器实例。
    """
    # L. 303
    if not download: # 如果不下载，则认为 name 是完整路径
        # L. 304
        assert os.path.exists(name) # 确认路径存在
        # L. 305
        return SCRFD(name, **kwargs) # 直接用路径初始化 SCRFD
    # L. 306
    # 如果需要下载，则导入模型管理工具 (这里假设是 .model_store)
    # 注意：在实际的 insightface 库中，可能是 from insightface.model_zoo import get_model_file
    from .model_store import get_model_file # 导入相对路径下的 get_model_file 函数
    # L. 307
    # 使用 get_model_file 获取模型文件的完整路径
    _file = get_model_file("scrfd_%s" % name, root=root)
    # L. 308
    return SCRFD(_file, **kwargs) # 使用获取到的文件路径初始化 SCRFD


# L. 312
def scrfd_2p5gkps(**kwargs):
    """便捷函数，用于获取 '2p5gkps' 版本的 SCRFD 模型 (默认启用下载)"""
    # L. 313
    return get_scrfd('2p5gkps', download=True, **kwargs)


# L. 316
# 当脚本作为主程序运行时执行
if __name__ == "__main__":
    # L. 317
    # import glob # 导入 glob 模块，用于查找文件路径 (虽然下面没动态使用)
    # L. 319
    # 初始化 SCRFD 检测器，指定 ONNX 模型文件路径
    detector = SCRFD(
        model_file="/workspace/codes/SimSwapAPI_mini/pretrain_models/insightface_func/scrfd_10g_bnkps.onnx"
    )
    # L. 322
    # 调用 prepare，ctx_id=-1 表示使用 CPU (会覆盖 __init__ 中可能设置的 GPU)
    detector.prepare(-1)
    # L. 323
    # 指定测试图像路径 (这里只有一个)
    img_paths = ["/workspace/codes/insightface-master/detection/scrfd/tests/data/t1.jpg"]
    # L. 324
    # 遍历图像路径
    for img_path in img_paths:
        # L. 325
        # 读取图像
        img = cv2.imread(img_path)
        # L. 327
        # 循环一次，用于计时 (这个循环只跑一次，意义不大，可能是测试代码残留)
        for _ in range(1):
            # L. 328
            ta = datetime.datetime.now() # 记录开始时间
            # L. 329
            # 执行检测，阈值为 0.5，输入尺寸固定为 (640, 640)
            bboxes, kpss = detector.detect(img, 0.5, input_size=(640, 640))
            # L. 331
            tb = datetime.datetime.now() # 记录结束时间
            # L. 332
            # 打印检测耗时 (毫秒)
            print("all cost:", (tb - ta).total_seconds() * 1000)

        # L. 333
        # 打印图像路径和检测到的边界框数量
        print(img_path, bboxes.shape)
        # L. 334
        # 如果检测到了关键点，打印其形状
        if kpss is not None:
            # L. 335
            print(kpss.shape)
        # L. 336
        # 遍历所有检测到的边界框
        for i in range(bboxes.shape[0]):
            # L. 337
            bbox = bboxes[i] # 获取当前边界框 [x1, y1, x2, y2, score]
            # L. 338
            # 将坐标和分数转换为整数 (注意：分数转整数会丢失精度，通常只转坐标)
            # 更好的做法: x1, y1, x2, y2 = bbox[:4].astype(np.int32); score = bbox[4]
            x1, y1, x2, y2, score = bbox.astype(np.int32) # 使用 int32 避免潜在溢出
            # L. 339
            # 在图像上绘制矩形框 (蓝色，线宽为 2)
            cv2.rectangle(img, (x1, y1), (x2, y2), (255, 0, 0), 2)
            # L. 340
            # 如果有关键点
            if kpss is not None:
                # L. 341
                kps = kpss[i] # 获取当前边界框对应的关键点 [K, 2]
                # L. 342
                # 遍历每个关键点
                for kp in kps:
                    # L. 343
                    # 将关键点坐标转为整数
                    kp = kp.astype(np.int32)
                    # L. 344
                    # 在图像上绘制圆形标记关键点 (红色，半径 1，线宽 2)
                    cv2.circle(img, tuple(kp), 1, (0, 0, 255), 2)

            # L. 345
            # 从完整路径中提取文件名
            filename = img_path.split("/")[-1]
            # L. 346
            # 打印输出文件名
            print("output:", filename)
            # L. 347
            # 将绘制了检测结果的图像保存到当前目录
            cv2.imwrite("./%s" % filename, img)