from tysync.FaceFlowNet.config.check_cfg import TestOptions
import torchvision.transforms as transforms
from tysync.FaceFlowNet.models.voiceanimation_model import L2FaceAudioModel
from tysync.FaceFlowNet.util.util import *
import torch
import time
import math
from torch.nn import functional as F
import torch.nn as nn
from tysync.img_lib.super_res import GFPGAN
import numpy as np
import cv2
import os
import io
import struct
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

try:
    from tysync.FaceFlowNet.trt_dinet import LipSyncTRTEngine
except Exception:
    try:
        from libs.tysync.FaceFlowNet.trt_dinet import LipSyncTRTEngine
    except Exception:
        LipSyncTRTEngine = None

_DLP_PAYLOAD_MAGIC = b"\x8f\x19DLP\x0d\x0a\x1a\x00"
_DLP_PAYLOAD_VERSION = 1
_DLP_KEY_MASK = 0xA7
_DLP_EMBEDDED_KEY = (
    186, 63, 120, 32, 219, 91, 102, 158,
    217, 89, 226, 47, 22, 23, 80, 104,
    31, 0, 161, 142, 241, 206, 41, 17,
    63, 155, 120, 202, 221, 237, 215, 192,
)


def _get_dlp_secret():
    external_key = os.environ.get("DLP_MODEL_KEY", "").strip()
    if external_key:
        return external_key.encode("utf-8")
    return bytes(value ^ _DLP_KEY_MASK for value in _DLP_EMBEDDED_KEY)


def _derive_dlp_key(salt):
    return PBKDF2HMAC(
        algorithm=hashes.SHA256(),
        length=32,
        salt=salt,
        iterations=320000,
    ).derive(_get_dlp_secret())


def _load_protected_payload(model_path):
    with open(model_path, "rb") as file_obj:
        blob = file_obj.read()

    header_len = len(_DLP_PAYLOAD_MAGIC) + 1 + 16 + 12
    if len(blob) < header_len or blob[:len(_DLP_PAYLOAD_MAGIC)] != _DLP_PAYLOAD_MAGIC:
        return torch.load(model_path, map_location="cpu", weights_only=False)

    cursor = len(_DLP_PAYLOAD_MAGIC)
    version = blob[cursor]
    cursor += 1
    if version != _DLP_PAYLOAD_VERSION:
        raise RuntimeError("Protected model version is not supported")

    salt = blob[cursor:cursor + 16]
    cursor += 16
    nonce = blob[cursor:cursor + 12]
    cursor += 12

    key = _derive_dlp_key(salt)
    plaintext = AESGCM(key).decrypt(nonce, blob[cursor:], blob[:cursor])
    if len(plaintext) < 8:
        raise RuntimeError("Protected model payload is invalid")

    payload_len = struct.unpack(">Q", plaintext[:8])[0]
    payload = plaintext[8:8 + payload_len]
    if payload_len <= 0 or len(payload) != payload_len:
        raise RuntimeError("Protected model payload length is invalid")

    return torch.load(io.BytesIO(payload), map_location="cpu", weights_only=False)


def _env_flag(name, default=False):
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _env_float(name, default):
    value = os.environ.get(name)
    if value is None:
        return default
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _env_int(name, default):
    value = os.environ.get(name)
    if value is None:
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _value_item(value):
    if isinstance(value, np.ndarray) and value.shape == ():
        return value.item()
    if hasattr(value, "item") and not isinstance(value, (str, bytes)):
        try:
            return value.item()
        except Exception:
            pass
    return value


def _model_array(value):
    if isinstance(value, torch.Tensor):
        return value.detach().cpu().numpy()
    return np.asarray(value)


def _model_tensor(value):
    if isinstance(value, torch.Tensor):
        return value.detach().float()
    return torch.tensor(value, dtype=torch.float32)


def _load_trt_metadata(metadata_path):
    metadata = np.load(metadata_path, allow_pickle=True)
    required = ["model_input_size", "fuse_mask", "nblend", "wh", "input_mask", "input_mask_re"]
    missing = [key for key in required if key not in metadata.files]
    if missing:
        raise KeyError(f"TRT metadata missing keys: {missing}")
    return {key: metadata[key] for key in required}


def _resolve_models_dir():
    return os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..", "models"))


def _try_load_trt_runtime(models_dir):
    if not _env_flag("LIP_SYNC_TRT_ENABLED", False):
        return None, None
    if LipSyncTRTEngine is None:
        raise RuntimeError("LipSyncTRTEngine is not importable")

    engine_path = os.environ.get(
        "LIP_SYNC_TRT_ENGINE_PATH",
        os.path.join(models_dir, "dinet_v1_20240131_wrapped_fp16.engine"),
    )
    metadata_path = os.environ.get(
        "LIP_SYNC_TRT_METADATA_PATH",
        os.path.join(models_dir, "dinet_v1_20240131.metadata.npz"),
    )
    if not os.path.exists(engine_path):
        raise FileNotFoundError(f"TensorRT engine not found: {engine_path}")
    if not os.path.exists(metadata_path):
        raise FileNotFoundError(f"TensorRT metadata not found: {metadata_path}")

    metadata = _load_trt_metadata(metadata_path)
    runner = LipSyncTRTEngine(engine_path)
    return metadata, runner



class DigitalHumanModel:
    def __init__(self, blend_dynamic=False, chaofen_before=False, face_blur_detect=None, use_enhanced_blend=True, 
                 use_adaptive_mask=False, face_detector=None, landmark_predictor=None, exclude_nose=False):
        self.blend = True
        self.use_enhanced_blend = use_enhanced_blend  # 是否使用增强融合方案（扩大遮罩+羽化）
        self.use_adaptive_mask = use_adaptive_mask  # 是否使用自适应遮罩（完整版人脸检测）
        self.exclude_nose = exclude_nose  # 是否排除鼻子区域（保留原画鼻子）
        self.face_detector = face_detector  # 人脸检测器
        self.landmark_predictor = landmark_predictor  # 关键点检测器
        self.blend_dynamic = blend_dynamic
        self.occlusion_enabled = _env_flag("LIP_SYNC_OCCLUSION_ENABLED", blend_dynamic == "auto_xseg_lmk")
        self.mouth_hidden_threshold = _env_float("LIP_SYNC_MOUTH_HIDDEN_THRESHOLD", 0.45)
        self.mouth_visible_threshold = _env_float("LIP_SYNC_MOUTH_VISIBLE_THRESHOLD", 0.75)
        self.face_visible_threshold = _env_float("LIP_SYNC_FACE_VISIBLE_THRESHOLD", 0.60)
        self.partial_occlusion_skip = _env_flag("LIP_SYNC_PARTIAL_OCCLUSION_SKIP", True)
        self.occlusion_resume_threshold = _env_float("LIP_SYNC_OCCLUSION_RESUME_THRESHOLD", 0.85)
        self.occlusion_hold_frames = _env_int("LIP_SYNC_OCCLUSION_HOLD_FRAMES", 8)
        self.occlusion_resume_stable_frames = _env_int("LIP_SYNC_OCCLUSION_RESUME_STABLE_FRAMES", 4)
        self.occlusion_fade_in_frames = _env_int("LIP_SYNC_OCCLUSION_FADE_IN_FRAMES", 6)
        self.occlusion_fade_out_frames = _env_int("LIP_SYNC_OCCLUSION_FADE_OUT_FRAMES", 4)
        self.occlusion_min_infer_alpha = _env_float("LIP_SYNC_OCCLUSION_MIN_INFER_ALPHA", 0.05)
        self.mouth_roi_expand_pixels = _env_int("LIP_SYNC_MOUTH_ROI_EXPAND_PIXELS", 18)
        self.occlusion_guard_pixels = _env_int("LIP_SYNC_OCCLUSION_GUARD_PIXELS", 8)
        self.occlusion_debug = _env_flag("LIP_SYNC_OCCLUSION_DEBUG", False)
        self.reset_occlusion_temporal_state()

        self.opt = TestOptions().parse()
        self.opt.isTrain = False

        models_dir = _resolve_models_dir()
        self.trt_engine = None
        self.model_backend = "torch"

        # 加载受保护的运行时资源
        model_path = os.path.join(models_dir, 'dlp.onnx')
        model_path = os.path.abspath(model_path)

        temp_model = None
        try:
            temp_model, self.trt_engine = _try_load_trt_runtime(models_dir)
            if self.trt_engine is not None:
                self.model_backend = "trt"
                print("[LipSync][TRT] 数字人主模型将使用 TensorRT 推理", flush=True)
        except Exception as trt_exc:
            if _env_flag("LIP_SYNC_TRT_STRICT", False):
                raise
            print(f"[LipSync][TRT] TensorRT 初始化失败，回退 PyTorch: {trt_exc}", flush=True)
            temp_model = None
            self.trt_engine = None

        if temp_model is None:
            print(f"正在加载数字人模型: {model_path}")

            try:
                temp_model = _load_protected_payload(model_path)
                print("数字人模型加载成功")
            except FileNotFoundError:
                print(f"错误：模型文件未找到: {model_path}")
                raise
            except Exception as e:
                print(f"加载模型文件时出错: {e}")
                raise

        # 检查加载的模型字典内容
        if self.trt_engine is None and ('model_name' not in temp_model or 'model_input_size' not in temp_model):
             print("错误：加载的模型字典缺少必要的键")
             raise KeyError("加载的模型字典结构不符合预期。")

        self.img_size = int(_model_array(temp_model['model_input_size']).reshape(-1)[0])
        self.fuse_mask = _model_array(temp_model['fuse_mask'])

        # 调整融合蒙版大小
        self.fuse_mask = cv2.resize(self.fuse_mask, (self.img_size, self.img_size))

        # 创建CUDA张量
        # 确保 temp_model 包含这些键
        required_keys = ['input_mask_re', 'input_mask', 'fuse_mask', 'nblend', 'wh']
        if self.trt_engine is None:
            required_keys.append('face_G')
        if any(key not in temp_model for key in required_keys):
             print("错误：加载的模型字典缺少必要的键")
             raise KeyError("加载的模型字典结构不符合预期。")

        self.mask_re_cuda = _model_tensor(temp_model['input_mask_re']).unsqueeze(0).unsqueeze(0).cuda().half()
        self.mask_cuda = _model_tensor(temp_model['input_mask']).unsqueeze(0).unsqueeze(0).cuda().half()
        self.fuse_mask_cuda = _model_tensor(self.fuse_mask).unsqueeze(0).unsqueeze(0).cuda().repeat(1, 3, 1, 1).half()
        self.nblend = bool(_value_item(temp_model['nblend']))
        self.drivered_wh = float(_value_item(temp_model['wh']))

        # 初始化模型
        self.model = None
        if self.trt_engine is None:
            self.opt.netG = temp_model['model_name']
            self.opt.dataloader_size = self.img_size
            self.opt.ngf = temp_model['model_ngf']
            self.model = L2FaceAudioModel(self.opt)
            try:
                self.model.netG.load_state_dict(temp_model['face_G'])
                # print("成功加载 face_G 状态字典到 L2FaceAudioModel。")
            except Exception as e_state_dict:
                print(f"加载 face_G 状态字典时出错: {e_state_dict}")
                raise
            self.model.netG.cuda()
            self.model.eval()

        self.xseg = None
        # 如果启用了 XSeg 分割
        if blend_dynamic in ('xseg', 'xseg_lmk', 'auto_xseg_lmk') or os.environ.get("LIP_SYNC_XSEG_ENABLED", "").lower() == "true":
            from tysync.xseg import XsegNet
            self.xseg = XsegNet(provider='gpu')

        # 如果启用了超分辨率处理
        if chaofen_before == 1:
            self.gfpgan = GFPGAN(model_type='GFPGANv1.4', provider='gpu')

        # 如果启用了面部模糊检测
        self.face_blur_detect = face_blur_detect
        if self.face_blur_detect:
            from tysync.img_quality_tool.fattr import FaceAttr
            self.face_attr = FaceAttr(model_name='face_attr_mbnv3', provider='gpu')

    def tensor_norm(self, img_tensor, mask=None):
        # 对张量进行标准化处理
        img_tensor = img_tensor / 127.5 - 1
        if mask is not None:
            return (img_tensor + 1) * mask - 1
        return img_tensor

    def tensor_norm_no_training(self, img_tensor, mask=None):
        # 无训练模式下的张量标准化
        img_tensor = img_tensor / 255
        if mask is not None:
            return img_tensor * mask
        return img_tensor

    def _infer_trt_netg(self, mask_B, B_img_, lab):
        if self.trt_engine is None:
            raise RuntimeError("TensorRT engine is not loaded")
        if lab.dim() == 4 and lab.shape[1] == 1:
            lab = lab.squeeze(1)
        if lab.dim() != 3:
            raise ValueError(f"Unexpected audio feature shape for TRT: {tuple(lab.shape)}")
        audio_feature = lab
        if audio_feature.shape[1] != 256 and audio_feature.shape[2] == 256:
            audio_feature = audio_feature.transpose(1, 2)
        if audio_feature.shape[1] != 256:
            raise ValueError(f"TRT audio feature must be [B, 256, T], got {tuple(audio_feature.shape)}")
        if mask_B.shape[1] != 3 or B_img_.shape[1] != 3:
            raise ValueError(
                f"TRT image inputs must be [B, 3, H, W], got "
                f"source={tuple(mask_B.shape)}, ref={tuple(B_img_.shape)}"
            )
        return self.trt_engine.infer(mask_B, B_img_, audio_feature)

    def inference(self, audio_info, face_data_dict, this_batch, start_idx, params=None):
        # 音频驱动的人脸合成推理
        audio_idx, wenet_feature = audio_info

        # 初始化列表存储图像和蒙版数据
        B_img_list = []
        B_img__list = []
        mask_B_list = []
        mask_B_pre_list = []
        lab_list = []

        # 处理批次中的每个图像
        for i in range(this_batch):
            img_idx = start_idx + i

            # 使用GFPGAN修复面部图像
            mask_B_pre = self.gfpgan.forward(face_data_dict[img_idx]['crop_img'])

            # 裁剪面部区域
            mask_B = mask_B_pre[int(0 * self.img_size / 256):int(-10 * self.img_size / 256),
                     int(5 * self.img_size / 256):int(-5 * self.img_size / 256)]

            # 复制图像数据并转换为PyTorch张量
            B_img = mask_B.copy()
            # 修改这一行，将transpose(2, 0, 1)改为permute(2, 0, 1)
            # mask_B = torch.from_numpy(mask_B[..., [2, 1, 0]]).transpose(2, 0, 1)
            mask_B = torch.from_numpy(mask_B[..., [2, 1, 0]]).permute(2, 0, 1)

            B_img_ = B_img.copy()
            # B_img_ = torch.from_numpy(B_img_[..., [2, 1, 0]]).transpose(2, 0, 1)
            B_img_ = torch.from_numpy(B_img_[..., [2, 1, 0]]).permute(2, 0, 1)

            # 将处理后的数据添加到列表
            B_img_list.append(torch.from_numpy(B_img.transpose(2, 0, 1)))
            B_img__list.append(B_img_)
            mask_B_pre_list.append(mask_B_pre)
            mask_B_list.append(mask_B)

            # 提取音频特征
            lab = wenet_feature.transpose(1, 0)[audio_idx[start_idx + i][0]:audio_idx[start_idx + i][1]][
                np.newaxis, ...]
            lab_list.append(lab)

        # 记录模型处理时间
        model_st = time.time()
        torch.cuda.synchronize()

        if this_batch > 0:
            # 转换数据到GPU
            lab = torch.tensor(np.array(lab_list)).cuda()
            mask_B = torch.stack(mask_B_list).cuda().half()
            mask_B = self.tensor_norm(mask_B, mask=self.mask_cuda.repeat(this_batch, 3, 1, 1))

            B_img_ = torch.stack(B_img__list).cuda().half()
            B_img_ = self.tensor_norm(B_img_, mask=self.mask_re_cuda.repeat(this_batch, 3, 1, 1))

            B_img = torch.stack(B_img_list).cuda().half()
            B_img = self.tensor_norm(B_img)

            # 使用生成模型生成面部
            if self.trt_engine is not None:
                fake_B = self._infer_trt_netg(mask_B, B_img_, lab)[..., [2, 1, 0], :, :]
            else:
                fake_B = self.model.netG(lab, torch.cat((mask_B, B_img_), 1))[..., [2, 1, 0], :, :]

            # 如果启用了混合模式
            if self.nblend:
                fake_B = torch.where(self.mask_re_cuda == 0, B_img, fake_B)

            # 创建复制的融合蒙版
            self.fuse_mask_cuda_copy = self.fuse_mask_cuda.repeat(this_batch, 1, 1, 1)

            # 融合生成的面部与原始图像
            fuse_res = fake_B * self.fuse_mask_cuda_copy + (1 - self.fuse_mask_cuda_copy) * B_img

        torch.cuda.synchronize()
        model_et = time.time()

        # 处理输出图像
        output_img_list = []
        for i in range(this_batch):
            # 将结果转换回原始图像的格式
            fuse_res[i] = (fuse_res[i] + 1) * 127.5
            fuse_res[i] = fuse_res[i].permute(1, 2, 0).byte().cpu().numpy()

            # 将生成的脸部放回原始图像
            mask_B_pre_list[i][int(0 * self.img_size / 256):int(-10 * self.img_size / 256),
            int(5 * self.img_size / 256):int(-5 * self.img_size / 256)] = fuse_res[i]

            output_img_list.append(mask_B_pre_list[i])

        return output_img_list

    def inference1(self, audio_info, face_data_dict, this_batch, start_idx, params=None):
        # 类似inference但不使用GFPGAN
        B_img_list = []
        B_img__list = []
        mask_B_list = []
        mask_B_pre_list = []
        lab_list = []

        for i in range(this_batch):
            img_idx = start_idx + i
            mask_B_pre = face_data_dict[img_idx]['crop_img']

            mask_B = mask_B_pre[int(0 * self.img_size / 256):int(-10 * self.img_size / 256),
                     int(5 * self.img_size / 256):int(-5 * self.img_size / 256)]

            B_img = mask_B.copy()
            mask_B = torch.from_numpy(mask_B[..., [2, 1, 0]]).transpose(2, 0, 1)

            B_img_ = B_img.copy()
            B_img_ = torch.from_numpy(B_img_[..., [2, 1, 0]]).transpose(2, 0, 1)

            B_img_list.append(torch.from_numpy(B_img.transpose(2, 0, 1)))
            B_img__list.append(B_img_)
            mask_B_pre_list.append(mask_B_pre)
            mask_B_list.append(mask_B)

            lab = audio_info[start_idx + i].transpose(1, 0)
            lab_list.append(lab)

        model_st = time.time()
        torch.cuda.synchronize()

        if this_batch > 0:
            lab = torch.tensor(np.array(lab_list)).cuda()
            mask_B = torch.stack(mask_B_list).cuda().half()
            mask_B = self.tensor_norm(mask_B, mask=self.mask_cuda.repeat(this_batch, 3, 1, 1))

            B_img_ = torch.stack(B_img__list).cuda().half()
            B_img_ = self.tensor_norm(B_img_, mask=self.mask_re_cuda.repeat(this_batch, 3, 1, 1))

            B_img = torch.stack(B_img_list).cuda().half()
            B_img = self.tensor_norm(B_img)

            if self.trt_engine is not None:
                fake_B = self._infer_trt_netg(mask_B, B_img_, lab)[..., [2, 1, 0], :, :]
            else:
                fake_B = self.model.netG(mask_B, B_img_, lab)[..., [2, 1, 0], :, :]

            if self.nblend:
                fake_B = torch.where(self.mask_re_cuda == 0, B_img, fake_B)

            self.fuse_mask_cuda_copy = self.fuse_mask_cuda.repeat(this_batch, 1, 1, 1)
            fuse_res = fake_B * self.fuse_mask_cuda_copy + (1 - self.fuse_mask_cuda_copy) * B_img

        torch.cuda.synchronize()
        model_et = time.time()

        output_img_list = []
        for i in range(this_batch):
            fuse_res[i] = (fuse_res[i] + 1) * 127.5
            fuse_res[i] = fuse_res[i].permute(1, 2, 0).byte().cpu().numpy()

            mask_B_pre_list[i][int(0 * self.img_size / 256):int(-10 * self.img_size / 256),
            int(5 * self.img_size / 256):int(-5 * self.img_size / 256)] = fuse_res[i]

            output_img_list.append(mask_B_pre_list[i])

        return output_img_list

    def get_face_mask(self, img, landmarks):
        # 根据面部特征点生成面部蒙版
        imgshape = img.shape[0]
        landmarks = landmarks.astype(int)

        # 选择特定区域的特征点
        wanted_numpy = np.concatenate([landmarks[2:15], landmarks[29:30]])

        # 创建空白蒙版
        mask = np.zeros((imgshape, imgshape), dtype=np.uint8)

        # 创建凸包并填充
        wanted_numpy = cv2.convexHull(wanted_numpy)
        cv2.fillConvexPoly(mask, wanted_numpy, 255)

        # 计算中点并添加椭圆
        mid_point = (landmarks[5, :] + landmarks[11, :]) // 2
        axis_x = (abs(landmarks[11, 0] - landmarks[5, 0]) + 3 * (imgshape // 266)) // 2
        axis_y = 60 * (imgshape // 266)
        cv2.ellipse(mask, (mid_point[0], mid_point[1]), (axis_x, axis_y), 0, 0, 180, (255, 255, 255), -1)

        # 处理蒙版
        amask = (mask > 0).astype(np.uint8) * 255

        # 定义核大小和迭代次数
        kernel_size = (5 * (imgshape // 266) + 1, 5 * (imgshape // 266) + 1)
        iterations = 1

        # 创建结构元素并膨胀蒙版
        kernel = cv2.getStructuringElement(cv2.MORPH_RECT, kernel_size)
        eroded_mask = cv2.dilate(amask, kernel, iterations=iterations)
        return eroded_mask

    def get_face_mask2(self, img, landmarks, delta):
        # 另一种面部蒙版生成方法
        wanted_numpy = landmarks.astype(int)

        # 创建空白蒙版
        mask = np.zeros((img.shape[0], img.shape[1]), dtype=np.uint8)

        # 创建凸包并填充
        wanted_numpy = cv2.convexHull(wanted_numpy)
        cv2.fillConvexPoly(mask, wanted_numpy, 255)

        # 处理蒙版
        amask = (mask > 0).astype(np.uint8) * 255

        # 定义核大小和迭代次数
        kernel_size = (5, 5)
        iterations = 1

        # 创建结构元素并膨胀蒙版
        kernel = cv2.getStructuringElement(cv2.MORPH_RECT, kernel_size)
        amask = cv2.dilate(amask, kernel, iterations=iterations)

        # 应用高斯模糊
        eroded_mask = cv2.GaussianBlur(amask, (5, 5), 0)

        return amask

    def _crop_bounds(self, crop_img):
        y_start = int(5 * self.img_size / 256)
        y_end = int(-5 * self.img_size / 256)
        x_start = int(5 * self.img_size / 256)
        x_end = int(-5 * self.img_size / 256)
        if y_start >= crop_img.shape[0] + y_end or x_start >= crop_img.shape[1] + x_end:
            return None
        return y_start, y_end, x_start, x_end

    def _make_mouth_roi_mask(self, crop_img, landmarks, bounds):
        if landmarks is None or len(landmarks) < 68:
            return None
        y_start, y_end, x_start, x_end = bounds
        mouth_points = landmarks[48:68].astype(np.int32)
        if mouth_points.size == 0:
            return None

        roi = np.zeros(crop_img.shape[:2], dtype=np.uint8)
        cv2.fillConvexPoly(roi, cv2.convexHull(mouth_points), 255)

        expand_px = max(1, int(self.mouth_roi_expand_pixels * self.img_size / 256))
        kernel_size = expand_px * 2 + 1
        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (kernel_size, kernel_size))
        roi = cv2.dilate(roi, kernel, iterations=1)

        roi = roi[y_start:y_end, x_start:x_end]
        if roi.size == 0:
            return None
        roi = cv2.resize(roi, (self.img_size, self.img_size), interpolation=cv2.INTER_NEAREST)
        return (roi > 0).astype(np.uint8)

    def _mask_visibility_score(self, xseg_mask_u8, roi_mask):
        if roi_mask is None:
            return 1.0
        roi = roi_mask > 0
        if not np.any(roi):
            return 1.0
        visible = xseg_mask_u8.astype(np.float32) / 255.0
        return float(visible[roi].mean())

    def _mouth_visibility_score(self, xseg_mask_u8, mouth_roi_mask):
        return self._mask_visibility_score(xseg_mask_u8, mouth_roi_mask)

    def _build_occlusion_guard(self, hard_mask_u8):
        guard_px = max(0, int(self.occlusion_guard_pixels * self.img_size / 256))
        if guard_px <= 0:
            return None
        hard = (hard_mask_u8 > 127).astype(np.uint8)
        occlusion = (1 - hard) * 255
        kernel_size = guard_px * 2 + 1
        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (kernel_size, kernel_size))
        guard = cv2.dilate(occlusion, kernel, iterations=1)
        return guard.astype(np.float32) / 255.0

    def _apply_hard_occlusion(self, weight, hard_mask_u8, guard_mask=None):
        hard_weight = hard_mask_u8.astype(np.float32) / 255.0
        weight = weight * hard_weight
        if guard_mask is not None:
            weight = weight * (1.0 - guard_mask)
        return weight

    def reset_occlusion_temporal_state(self):
        self.occlusion_temporal_state = {
            "alpha": 1.0,
            "hold": 0,
            "visible_streak": 0,
            "last_frame_idx": None,
        }

    def _resolve_global_frame_idx(self, local_img_idx, frameId, params):
        if frameId is None or params is None or len(params) < 3:
            return local_img_idx
        try:
            return int(frameId) - len(params[2]) + int(local_img_idx)
        except Exception:
            return local_img_idx

    def _update_occlusion_temporal_alpha(self, frame_idx, score):
        state = self.occlusion_temporal_state
        last_frame_idx = state.get("last_frame_idx")
        reset = last_frame_idx is None or frame_idx != last_frame_idx + 1
        if reset:
            starts_visible = score >= self.mouth_visible_threshold
            state["alpha"] = 1.0 if starts_visible else 0.0
            state["hold"] = 0 if starts_visible else self.occlusion_hold_frames
            state["visible_streak"] = self.occlusion_resume_stable_frames if starts_visible else 0

        if score < self.mouth_visible_threshold:
            target_alpha = 0.0
            state["hold"] = self.occlusion_hold_frames
            state["visible_streak"] = 0
        elif state["hold"] > 0:
            target_alpha = 0.0
            state["hold"] -= 1
            state["visible_streak"] = 0
        elif state["alpha"] >= 0.999:
            target_alpha = 1.0
            if score >= self.occlusion_resume_threshold:
                state["visible_streak"] = self.occlusion_resume_stable_frames
        elif score >= self.occlusion_resume_threshold:
            state["visible_streak"] += 1
            target_alpha = 1.0 if state["visible_streak"] >= self.occlusion_resume_stable_frames else 0.0
        else:
            target_alpha = 0.0
            state["visible_streak"] = 0

        alpha = float(state["alpha"])
        if target_alpha > alpha:
            step = 1.0 / max(1, self.occlusion_fade_in_frames)
            alpha = min(target_alpha, alpha + step)
        elif target_alpha < alpha:
            step = 1.0 / max(1, self.occlusion_fade_out_frames)
            alpha = max(target_alpha, alpha - step)

        state["alpha"] = alpha
        state["last_frame_idx"] = frame_idx
        return alpha, target_alpha

    def _legacy_inference_notraining(self, audio_info, face_data_dict, this_batch, start_idx, blend_dynamic, params=None,
                                     frameId=None, exclude_nose=False):
        # 无训练模式的推理
        t_method_start = time.time()
        # print(f"[inference_notraining] Starting for batch start_idx={start_idx}, size={this_batch}") # 注释掉

        # --- 计时: 数据准备循环 ---
        t_prep_start = time.time()
        B_img_list = []
        B_img__list = []
        mask_B_list = []
        mask_B_pre_list = []
        blend_mask_list = []
        blend_hard_mask_list = []
        lab_list = []
        
        for i in range(this_batch):
            img_idx = start_idx + i
            if img_idx not in face_data_dict or 'crop_img' not in face_data_dict[img_idx]:
                 print(f"[无训练推理] 图像索引 {img_idx} 缺少数据，跳过。") # logger.warning -> print (保留) -> 中文翻译
                 # 需要填充空数据或标记，否则后续 stack 会出错
                 # 暂不处理，依赖后续检查
                 continue
                 
            mask_B_pre = face_data_dict[img_idx]['crop_img']

            # 裁剪面部区域 (这里的裁剪定义了处理的边界)
            # 添加检查，防止索引超出范围或计算出无效大小
            y_start = int(5 * self.img_size / 256) # 注意：这里使用了固定的比例裁剪，而非人脸轮廓
            y_end = int(-5 * self.img_size / 256)
            x_start = int(5 * self.img_size / 256)
            x_end = int(-5 * self.img_size / 256)
            
            # 确保切片有效
            if y_start >= mask_B_pre.shape[0] + y_end or x_start >= mask_B_pre.shape[1] + x_end:
                 print(f"[无训练推理] 图像索引 {img_idx} 的裁剪索引无效，跳过。") # logger.warning -> print (保留) -> 中文翻译
                 continue

            mask_B = mask_B_pre[y_start:y_end, x_start:x_end]
            if mask_B.size == 0: # 检查裁剪结果是否为空
                 print(f"[无训练推理] 图像索引 {img_idx} 裁剪后的 mask_B 为空，跳过。") # logger.warning -> print (保留) -> 中文翻译
                 continue

            B_img = mask_B.copy()
            mask_B = torch.from_numpy(mask_B[..., [2, 1, 0]]).permute(2, 0, 1) # HWC,BGR -> CHW,RGB

            B_img_ = B_img.copy()
            B_img_ = torch.from_numpy(B_img_[..., [2, 1, 0]]).permute(2, 0, 1) # HWC,BGR -> CHW,RGB

            # 根据混合模式生成相应的蒙版
            hard_mask = None
            if blend_dynamic in ('lmk', 'xseg_lmk'):
                 if 'crop_lm' not in face_data_dict[img_idx]:
                      print(f"[无训练推理] lmk 混合模式缺少 'crop_lm'，图像索引 {img_idx}。") # logger.warning -> print (保留) -> 中文翻译
                      # 可能需要回退到默认蒙版或跳过
                      blend_mask = self.fuse_mask # 使用默认蒙版作为后备？
                 else:
                      lm = face_data_dict[img_idx]['crop_lm']
                      blend_mask = self.get_face_mask(mask_B_pre, lm) # get_face_mask 可能也需要计时
                      blend_mask = blend_mask[y_start:y_end, x_start:x_end]
                      if blend_mask.size == 0:
                           blend_mask = self.fuse_mask # Fallback
                      else:
                           blend_mask = cv2.resize(blend_mask, (self.img_size, self.img_size))

                 if blend_dynamic == 'xseg_lmk':
                      t_xseg_start = time.time()
                      xseg_mask_out = self.xseg.forward(B_img, postprocess=True) # B_img 是 HWC, BGR
                      xseg_mask_out = (xseg_mask_out * 255).astype(np.uint8)
                      xseg_mask_out = cv2.resize(xseg_mask_out, (self.img_size, self.img_size))
                      hard_mask = xseg_mask_out
                      blend_mask = (
                          (blend_mask.astype(np.float32) / 255.0) *
                          (xseg_mask_out.astype(np.float32) / 255.0) *
                          255.0
                      ).astype(np.uint8)
                 blend_mask_list.append(blend_mask)

            elif blend_dynamic == 'xseg':
                 t_xseg_start = time.time()
                 xseg_mask_out = self.xseg.forward(B_img, postprocess=True) # B_img 是 HWC, BGR
                 # print(f"[inference_notraining] XSeg forward took {time.time() - t_xseg_start:.4f}s") # 注释掉
                 blend_mask = (xseg_mask_out * 255).astype(np.uint8)
                 blend_mask = cv2.resize(blend_mask, (self.img_size, self.img_size))
                 hard_mask = blend_mask
                 blend_mask_list.append(blend_mask)

            # B_img (HWC, BGR) -> transpose -> (C, H, W), BGR
            B_img_list.append(torch.from_numpy(B_img.transpose(2, 0, 1))) 
            B_img__list.append(B_img_) # B_img_ (CHW, RGB)
            mask_B_pre_list.append(mask_B_pre) # (HWC, BGR)
            mask_B_list.append(mask_B) # mask_B (CHW, RGB)
            blend_hard_mask_list.append(hard_mask)

            # 检查 audio_info 长度
            if img_idx >= len(audio_info):
                print(f"[无训练推理] 图像索引 {img_idx} 超出 audio_info 范围 (长度 {len(audio_info)})。跳过音频特征。") # logger.warning -> print (保留) -> 中文翻译
                # 需要决定如何处理，填充0或报错？填充0可能导致后续torch.tensor失败
                # 暂时跳过该样本
                B_img_list.pop()
                B_img__list.pop()
                mask_B_pre_list.pop()
                mask_B_list.pop()
                if blend_mask_list: blend_mask_list.pop()
                if blend_hard_mask_list: blend_hard_mask_list.pop()
                continue
                 
            lab = audio_info[img_idx].transpose(1, 0) # (C, T) -> (T, C) ? 确认维度
            lab_list.append(lab)
            
        t_prep_end = time.time()
        # print(f"[inference_notraining] Data preparation loop took {t_prep_end - t_prep_start:.4f}s for {len(lab_list)} valid samples.") # 注释掉
        
        # 在继续之前检查是否有有效的样本被处理
        if not lab_list:
            print("[无训练推理] 数据准备循环未处理有效样本。返回空列表。") # logger.warning -> print (保留) -> 中文翻译
            return []

        # --- 计时: Tensor转换与GPU传输 ---
        t_gpu_start = time.time()
        try:
            lab = torch.tensor(np.array(lab_list)).cuda() # (B, T, C?)
            mask_B = torch.stack(mask_B_list).cuda() # (B, C, H, W), RGB
            B_img_ = torch.stack(B_img__list).cuda() # (B, C, H, W), RGB
            B_img = torch.stack(B_img_list).cuda() # (B, C, H, W), BGR
        except Exception as e_stack:
            print(f"[无训练推理] torch.stack 或 .cuda() 时出错: {e_stack}") # logger.error -> print (保留) -> 中文翻译
            return [] # 返回空列表表示失败
            
        # --- 计时: 输入归一化 ---
        t_norm_start = time.time()
        # tensor_norm_no_training: / 255, * mask (如果提供)
        mask_B = self.tensor_norm_no_training(mask_B, mask=self.mask_cuda.repeat(len(lab_list), 3, 1, 1))
        B_img_ = self.tensor_norm_no_training(B_img_, mask=self.mask_re_cuda.repeat(len(lab_list), 3, 1, 1))
        B_img = self.tensor_norm_no_training(B_img) # B_img (B, C, H, W), BGR, Normalized [0, 1]
        t_norm_end = time.time()
        # print(f"[inference_notraining] Input normalization took {t_norm_end - t_norm_start:.4f}s") # 注释掉
        # --- 归一化结束 ---

        t_gpu_end = time.time()
        # print(f"[inference_notraining] Tensor conversion & GPU transfer took {t_gpu_end - t_gpu_start:.4f}s") # 注释掉
        # --- GPU传输结束 ---
        
        # --- 计时: 核心模型推理 (netG) ---
        t_netg_start = time.time()
        with torch.no_grad(): # 确保在推理模式
            # 输入 mask_B (RGB, norm), B_img_ (RGB, norm)
            if self.trt_engine is not None:
                fake_B = self._infer_trt_netg(mask_B, B_img_, lab)
            else:
                fake_B = self.model.netG(mask_B, B_img_, lab) # 输出 fake_B (RGB, norm [-1, 1]?) - 需要确认输出范围
        # 将模型输出 fake_B 从 RGB 转为 BGR
        fake_B = fake_B[..., [2, 1, 0], :, :] # fake_B (BGR, norm [-1, 1]?)
        torch.cuda.synchronize() # 确保 GPU 计算完成
        t_netg_end = time.time()
        # print(f"[inference_notraining] >> Core self.model.netG took {t_netg_end - t_netg_start:.4f}s <<") # 注释掉
        # --- 推理结束 ---

        # --- 计时: Blending 逻辑 ---
        t_blend_start = time.time()
        if self.nblend:
            # 注意：B_img 是 BGR, Normalized [0, 1]
            # fake_B 是 BGR, Normalized [-1, 1]? - 如果是，需要调整范围
            # 假设 fake_B 也是 [0, 1] 范围，如果不是，需要 (fake_B + 1) / 2
            # fake_B_adjusted = (fake_B + 1) / 2 if fake_B.min() < 0 else fake_B # 假设的调整
            fake_B_adjusted = fake_B # 先假设范围一致
            
            # mask_re_cuda 应该扩展到 B C H W
            mask_re_cuda_expanded = self.mask_re_cuda.repeat(len(lab_list), 3, 1, 1)
            
            fake_B = torch.where(mask_re_cuda_expanded == 0, B_img, fake_B_adjusted)

        # ═══════════════════════════════════════════════════════════════
        # ★★★ 融合方案选择 ★★★
        # ═══════════════════════════════════════════════════════════════
        if self.use_enhanced_blend and blend_dynamic in ('xseg', 'lmk', 'xseg_lmk'):
            # ═══════════════════════════════════════════════════════════════
            # ★★★ 新方案：扩大遮罩 + 羽化融合 ★★★
            # 原理：扩大遮罩覆盖下巴边缘，羽化过渡平滑自然
            # ═══════════════════════════════════════════════════════════════
            fuse_res_list = []
            for i in range(len(lab_list)):
                # 转换为 NumPy (CPU)
                fake_B_np = (fake_B[i].permute(1, 2, 0).cpu().numpy() * 255).astype(np.uint8)  # 生成脸
                B_img_np = (B_img[i].permute(1, 2, 0).cpu().numpy() * 255).astype(np.uint8)    # 原画
                mask_np = blend_mask_list[i].astype(np.uint8)  # 原始遮罩
                hard_mask_np = None
                if i < len(blend_hard_mask_list) and blend_hard_mask_list[i] is not None:
                    hard_mask_np = blend_hard_mask_list[i].astype(np.float32) / 255.0
                
                # 确保遮罩是单通道
                if len(mask_np.shape) == 3:
                    mask_np = mask_np[:, :, 0]
                
                # ═══════════════════════════════════════════════════════════════
                # ★★★ 步骤1：扩大遮罩（各向异性膨胀，覆盖下巴边缘） ★★★
                # ═══════════════════════════════════════════════════════════════
                kernel_width = 25   # 左右扩大
                kernel_bottom = 25  # 下面扩大
                kernel_top = 5      # 上面少扩大（避免接近眼睛）
                
                # 左右扩大
                kernel_lr = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (kernel_width, 1))
                expanded_mask = cv2.dilate(mask_np, kernel_lr, iterations=1)
                
                # 下面扩大
                kernel_b = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (1, kernel_bottom))
                expanded_mask = cv2.dilate(expanded_mask, kernel_b, iterations=1)
                
                # 上面少量扩大
                kernel_t = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (1, kernel_top))
                expanded_mask = cv2.dilate(expanded_mask, kernel_t, iterations=1)
                
                # ═══════════════════════════════════════════════════════════════
                # ★★★ 步骤2：羽化遮罩边缘（高斯模糊） ★★★
                # ═══════════════════════════════════════════════════════════════
                blur_size = 15  # 羽化宽度（边缘过渡带宽度）
                feathered_mask = cv2.GaussianBlur(expanded_mask.astype(np.float32), (blur_size, blur_size), 0)
                feathered_mask = feathered_mask / 255.0  # 归一化到 [0, 1]
                
                # ═══════════════════════════════════════════════════════════════
                # ★★★ 排除鼻子区域（保留原画的鼻子）- 独立控制 ★★★
                # ═══════════════════════════════════════════════════════════════
                img_idx = start_idx + i
                if exclude_nose and 'crop_lm' in face_data_dict[img_idx]:
                    lm = face_data_dict[img_idx]['crop_lm'].copy()
                    
                    # 坐标转换：从 crop_img 坐标系转换到 feathered_mask 坐标系
                    # 1. 减去裁剪偏移
                    lm[:, 0] -= x_start  # x坐标
                    lm[:, 1] -= y_start  # y坐标
                    
                    # 2. 缩放到 img_size
                    crop_h = mask_B_pre.shape[0] - y_start + y_end  # 实际裁剪后高度
                    crop_w = mask_B_pre.shape[1] - x_start + x_end  # 实际裁剪后宽度
                    scale_x = self.img_size / crop_w
                    scale_y = self.img_size / crop_h
                    lm[:, 0] = lm[:, 0] * scale_x
                    lm[:, 1] = lm[:, 1] * scale_y
                    
                    # 提取鼻子关键点（landmarks 27-35 是鼻子区域）
                    nose_points = lm[27:36].astype(int)
                    
                    # 创建鼻子区域遮罩
                    nose_mask = np.zeros_like(feathered_mask, dtype=np.uint8)
                    cv2.fillConvexPoly(nose_mask, cv2.convexHull(nose_points), 255)
                    
                    # 稍微扩大鼻子区域以确保完全覆盖
                    nose_kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))
                    nose_mask = cv2.dilate(nose_mask, nose_kernel, iterations=1)
                    
                    # 鼻子边缘羽化（高斯模糊，让边缘柔和过渡）
                    nose_blur_size = 21  # 羽化宽度，越大越柔和
                    nose_mask = cv2.GaussianBlur(nose_mask.astype(np.float32), (nose_blur_size, nose_blur_size), 0)
                    nose_mask = nose_mask / 255.0  # 归一化到 [0, 1]
                    
                    # 从遮罩中减去鼻子区域（鼻子区域设为0，保留原画）
                    feathered_mask = feathered_mask * (1 - nose_mask)
                # ═══════════════════════════════════════════════════════════════
                
                # ═══════════════════════════════════════════════════════════════
                # ★★★ 步骤3：Gamma校正（调整过渡曲线） ★★★
                # ═══════════════════════════════════════════════════════════════
                gamma = 0.7  # <1.0 让边缘更锐利，减少背景模糊
                feathered_mask = np.power(feathered_mask, gamma)
                if hard_mask_np is not None:
                    # XSeg 的黑色遮挡洞必须保持为“保留原画”，不能被羽化/膨胀重新填白。
                    feathered_mask = feathered_mask * hard_mask_np
                
                # ═══════════════════════════════════════════════════════════════
                # ★★★ 步骤4：加权融合 ★★★
                # ═══════════════════════════════════════════════════════════════
                weight_3ch = np.expand_dims(feathered_mask, axis=2)
                fused_np = (fake_B_np * weight_3ch + B_img_np * (1 - weight_3ch)).astype(np.uint8)
                
                # 转换回 Tensor (Normalized [0, 1])
                fused_tensor = torch.from_numpy(fused_np.astype(np.float32) / 255).permute(2, 0, 1).cuda()
                fuse_res_list.append(fused_tensor)
            
            fuse_res = torch.stack(fuse_res_list)
            # ═══════════════════════════════════════════════════════════════
        
        else:
            # ═══════════════════════════════════════════════════════════════
            # ★★★ 原始方案：标准融合 ★★★
            # ═══════════════════════════════════════════════════════════════
            # 处理融合蒙版
            if blend_dynamic in ('xseg', 'lmk', 'xseg_lmk'):
                weights = []
                t_blur_total = 0
                for i in range(len(lab_list)): # 使用有效样本数 len(lab_list)
                    t_blur_start = time.time()
                    # 应用栈模糊处理 (目的是平滑融合区域内部的过渡)
                    # 注意：这里的 blend_mask_list[i] 已经是方形的了 (resize过)
                    weight = cv2.stackBlur(blend_mask_list[i],
                                           (16 * int(self.img_size / 256) + 1,
                                            16 * int(self.img_size / 256) + 1), 0) / 255
                    if i < len(blend_hard_mask_list) and blend_hard_mask_list[i] is not None:
                        hard_weight = blend_hard_mask_list[i].astype(np.float32) / 255.0
                        weight = weight * hard_weight
                    t_blur_end = time.time()
                    t_blur_total += (t_blur_end - t_blur_start)
                    
                    # ═══════════════════════════════════════════════════════════════
                    # ★★★ 排除鼻子区域（原始融合方案）- 独立控制 ★★★
                    # ═══════════════════════════════════════════════════════════════
                    img_idx = start_idx + i
                    if exclude_nose and 'crop_lm' in face_data_dict[img_idx]:
                        lm = face_data_dict[img_idx]['crop_lm'].copy()
                        
                        # 计算裁剪区域参数（与上面一致）
                        mask_B_pre = mask_B_pre_list[i]
                        y_start = int(5 * self.img_size / 256)
                        y_end = int(-5 * self.img_size / 256)
                        x_start = int(5 * self.img_size / 256)
                        x_end = int(-5 * self.img_size / 256)
                        
                        # 坐标转换
                        lm[:, 0] -= x_start
                        lm[:, 1] -= y_start
                        crop_h = mask_B_pre.shape[0] - y_start + y_end
                        crop_w = mask_B_pre.shape[1] - x_start + x_end
                        scale_x = self.img_size / crop_w
                        scale_y = self.img_size / crop_h
                        lm[:, 0] = lm[:, 0] * scale_x
                        lm[:, 1] = lm[:, 1] * scale_y
                        
                        # 提取鼻子关键点
                        nose_points = lm[27:36].astype(int)
                        
                        # 创建鼻子区域遮罩
                        nose_mask = np.zeros_like(weight, dtype=np.uint8)
                        cv2.fillConvexPoly(nose_mask, cv2.convexHull(nose_points), 255)
                        
                        # 扩大鼻子区域
                        nose_kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))
                        nose_mask = cv2.dilate(nose_mask, nose_kernel, iterations=1)
                        
                        # 鼻子边缘羽化
                        nose_blur_size = 21
                        nose_mask = cv2.GaussianBlur(nose_mask.astype(np.float32), (nose_blur_size, nose_blur_size), 0)
                        nose_mask = nose_mask / 255.0
                        
                        # 从遮罩中减去鼻子区域
                        weight = weight * (1 - nose_mask)
                    # ═══════════════════════════════════════════════════════════════
                    
                    weight = torch.tensor(weight).unsqueeze(0).cuda().repeat(3, 1, 1)
                    weights.append(weight)
                # print(f"[inference_notraining] Blend mask blurring took {t_blur_total:.4f}s") # 注释掉
                self.fuse_mask_cuda_copy = torch.stack(weights).cuda() # 得到的融合权重仍然是作用于方形区域
            else:
                # 默认的 fuse_mask 也通常是方形或作用于方形区域
                self.fuse_mask_cuda_copy = self.fuse_mask_cuda.repeat(len(lab_list), 1, 1, 1)

            # 根据不同混合模式进行融合 (fake_B 和 B_img 都是 BGR, Normalized [0, 1])
            fuse_res = fake_B * self.fuse_mask_cuda_copy + (1 - self.fuse_mask_cuda_copy) * B_img
            # ═══════════════════════════════════════════════════════════════
            
        t_blend_end = time.time()
        # print(f"[inference_notraining] Blending logic took {t_blend_end - t_blend_start:.4f}s") # 注释掉
        # --- Blending结束 ---

        # --- 计时: 输出处理循环 ---
        t_postproc_start = time.time()
        output_img_list = []
        # 使用有效样本数 len(lab_list)
        for i in range(len(lab_list)): 
            # 将结果转换回原始图像格式
            # fuse_res[i] 是 (C, H, W), BGR, Normalized [0, 1]
            current_fuse_tensor = fuse_res[i] * 255
            # 转换为 NumPy (H, W, C), BGR
            current_fuse_numpy = current_fuse_tensor.permute(1, 2, 0).byte().cpu().numpy()

            # 将生成的面部放回原始图像 (mask_B_pre_list[i] 是 BGR HWC)
            # 需要确保索引 i 对应正确的 mask_B_pre_list 条目
            # 如果 preparation loop 中有 continue，这里的索引会错位
            # 修正：需要基于有效样本的原始索引来获取 mask_B_pre
            # (这部分逻辑变得复杂，暂时假设 preparation loop 中没有 continue 或已正确处理)
            
            # 假设 mask_B_pre_list 的长度与 lab_list 一致
            if i < len(mask_B_pre_list):
                 target_img = mask_B_pre_list[i].copy() # 操作副本
                 
                 # 重新计算裁剪区域 (与 preparation loop 中一致)
                 y_start = int(5 * self.img_size / 256)
                 y_end = int(-5 * self.img_size / 256)
                 x_start = int(5 * self.img_size / 256)
                 x_end = int(-5 * self.img_size / 256)
                 
                 # 确保粘贴区域有效
                 if y_start < target_img.shape[0] + y_end and x_start < target_img.shape[1] + x_end:
                      # 检查 current_fuse_numpy 的形状是否与目标区域匹配
                      target_h = (target_img.shape[0] + y_end) - y_start
                      target_w = (target_img.shape[1] + x_end) - x_start
                      if current_fuse_numpy.shape[0] == target_h and current_fuse_numpy.shape[1] == target_w:
                           target_img[y_start:y_end, x_start:x_end] = current_fuse_numpy
                           output_img_list.append(target_img)
                      else:
                           print(f"[无训练推理] 索引 {i} 处粘贴时形状不匹配。融合结果: {current_fuse_numpy.shape}, 目标区域: ({target_h}, {target_w})。跳过粘贴。") # logger.warning -> print (保留) -> 中文翻译
                           output_img_list.append(target_img) # 添加原始未修改图像
                 else:
                      print(f"[无训练推理] 索引 {i} 的粘贴区域无效。跳过粘贴。") # logger.warning -> print (保留) -> 中文翻译
                      output_img_list.append(target_img) # 添加原始未修改图像
            else:
                 print(f"[无训练推理] 索引 {i} 超出 mask_B_pre_list 范围。") # logger.error -> print (保留) -> 中文翻译
                 # 可能需要填充一个默认图像

        t_postproc_end = time.time()
        # print(f"[inference_notraining] Post-processing loop took {t_postproc_end - t_postproc_start:.4f}s") # 注释掉
        # --- 输出处理结束 ---

        t_method_end = time.time()
        # print(f"[inference_notraining] Finished for batch start_idx={start_idx}. Total time: {t_method_end - t_method_start:.4f}s") # 注释掉
        
        # 确保返回列表长度与预期批次大小一致，如果 preparation loop 中有跳过，需要填充
        # (这部分逻辑也较复杂，暂时返回实际生成的列表)
        return output_img_list

    def inference_notraining(self, audio_info, face_data_dict, this_batch, start_idx, blend_dynamic, params=None,
                             frameId=None, exclude_nose=False):
        auto_occlusion = blend_dynamic == 'auto_xseg_lmk'
        effective_blend_dynamic = 'xseg_lmk' if auto_occlusion else blend_dynamic
        output_slots = [None] * this_batch

        B_img_list = []
        B_img__list = []
        mask_B_list = []
        mask_B_pre_list = []
        blend_mask_list = []
        blend_hard_mask_list = []
        blend_guard_mask_list = []
        blend_alpha_list = []
        infer_slots = []
        infer_img_indices = []
        lab_list = []

        occlusion_stats = {"visible": 0, "partial": 0, "hidden": 0}
        occlusion_scores = []
        occlusion_face_scores = []
        occlusion_alphas = []

        for i in range(this_batch):
            img_idx = start_idx + i
            if img_idx not in face_data_dict or 'crop_img' not in face_data_dict[img_idx]:
                print(f"[无训练推理] 图像索引 {img_idx} 缺少数据，跳过。")
                continue

            mask_B_pre = face_data_dict[img_idx]['crop_img']
            bounds = self._crop_bounds(mask_B_pre)
            if bounds is None:
                print(f"[无训练推理] 图像索引 {img_idx} 的裁剪索引无效，跳过。")
                output_slots[i] = mask_B_pre.copy()
                continue

            if img_idx >= len(audio_info):
                print(f"[无训练推理] 图像索引 {img_idx} 超出 audio_info 范围 (长度 {len(audio_info)})。跳过音频特征。")
                output_slots[i] = mask_B_pre.copy()
                continue

            y_start, y_end, x_start, x_end = bounds
            mask_B_crop = mask_B_pre[y_start:y_end, x_start:x_end]
            if mask_B_crop.size == 0:
                print(f"[无训练推理] 图像索引 {img_idx} 裁剪后的 mask_B 为空，跳过。")
                output_slots[i] = mask_B_pre.copy()
                continue

            B_img = mask_B_crop.copy()
            B_img_ = B_img.copy()
            blend_mask = None
            hard_mask = None
            guard_mask = None
            infer_alpha = 1.0

            if effective_blend_dynamic in ('lmk', 'xseg_lmk'):
                if 'crop_lm' not in face_data_dict[img_idx]:
                    print(f"[无训练推理] lmk 混合模式缺少 'crop_lm'，图像索引 {img_idx}。")
                    blend_mask = self.fuse_mask
                else:
                    lm = face_data_dict[img_idx]['crop_lm']
                    blend_mask = self.get_face_mask(mask_B_pre, lm)
                    blend_mask = blend_mask[y_start:y_end, x_start:x_end]
                    if blend_mask.size == 0:
                        blend_mask = self.fuse_mask
                    else:
                        blend_mask = cv2.resize(blend_mask, (self.img_size, self.img_size), interpolation=cv2.INTER_NEAREST)

                if effective_blend_dynamic == 'xseg_lmk':
                    if self.xseg is None:
                        raise RuntimeError("XSeg is required for xseg_lmk/auto_xseg_lmk")
                    xseg_mask_out = self.xseg.forward(B_img, postprocess=True)
                    xseg_mask_out = (xseg_mask_out * 255).astype(np.uint8)
                    xseg_mask_out = cv2.resize(xseg_mask_out, (self.img_size, self.img_size), interpolation=cv2.INTER_NEAREST)
                    hard_mask = xseg_mask_out

                    if auto_occlusion and self.occlusion_enabled:
                        mouth_roi = self._make_mouth_roi_mask(mask_B_pre, face_data_dict[img_idx].get('crop_lm'), bounds)
                        mouth_score = self._mouth_visibility_score(xseg_mask_out, mouth_roi)
                        face_roi = (blend_mask > 0).astype(np.uint8) if blend_mask is not None else None
                        face_score = self._mask_visibility_score(xseg_mask_out, face_roi)
                        score = min(mouth_score, face_score / max(0.01, self.face_visible_threshold) * self.mouth_visible_threshold)
                        occlusion_scores.append(score)
                        occlusion_face_scores.append(face_score)
                        global_frame_idx = self._resolve_global_frame_idx(img_idx, frameId, params)
                        if self.partial_occlusion_skip:
                            infer_alpha, _target_alpha = self._update_occlusion_temporal_alpha(global_frame_idx, score)
                            occlusion_alphas.append(infer_alpha)
                        if score < self.mouth_hidden_threshold:
                            occlusion_stats["hidden"] += 1
                        elif score < self.mouth_visible_threshold:
                            occlusion_stats["partial"] += 1
                        else:
                            occlusion_stats["visible"] += 1

                        if self.partial_occlusion_skip and infer_alpha <= self.occlusion_min_infer_alpha:
                            output_slots[i] = mask_B_pre.copy()
                            continue
                        if not self.partial_occlusion_skip and score < self.mouth_hidden_threshold:
                            output_slots[i] = mask_B_pre.copy()
                            continue

                        if score < self.mouth_visible_threshold:
                            guard_mask = self._build_occlusion_guard(xseg_mask_out)

                    blend_mask = (
                        (blend_mask.astype(np.float32) / 255.0) *
                        (xseg_mask_out.astype(np.float32) / 255.0) *
                        255.0
                    ).astype(np.uint8)

            elif effective_blend_dynamic == 'xseg':
                if self.xseg is None:
                    raise RuntimeError("XSeg is required for xseg mode")
                xseg_mask_out = self.xseg.forward(B_img, postprocess=True)
                blend_mask = (xseg_mask_out * 255).astype(np.uint8)
                blend_mask = cv2.resize(blend_mask, (self.img_size, self.img_size), interpolation=cv2.INTER_NEAREST)
                hard_mask = blend_mask

            B_img_list.append(torch.from_numpy(B_img.transpose(2, 0, 1)))
            B_img__list.append(torch.from_numpy(B_img_[..., [2, 1, 0]]).permute(2, 0, 1))
            mask_B_list.append(torch.from_numpy(mask_B_crop[..., [2, 1, 0]]).permute(2, 0, 1))
            mask_B_pre_list.append(mask_B_pre)
            blend_mask_list.append(blend_mask)
            blend_hard_mask_list.append(hard_mask)
            blend_guard_mask_list.append(guard_mask)
            blend_alpha_list.append(infer_alpha)
            infer_slots.append(i)
            infer_img_indices.append(img_idx)
            lab_list.append(audio_info[img_idx].transpose(1, 0))

        if auto_occlusion and self.occlusion_enabled and (self.occlusion_debug or occlusion_stats["hidden"] or occlusion_stats["partial"]):
            score_text = ",".join(f"{score:.2f}" for score in occlusion_scores[:8])
            face_score_text = ",".join(f"{score:.2f}" for score in occlusion_face_scores[:8])
            alpha_text = ",".join(f"{alpha:.2f}" for alpha in occlusion_alphas[:8])
            print(
                f"[LipSync][Occlusion] frame~{frameId} "
                f"visible={occlusion_stats['visible']} partial={occlusion_stats['partial']} "
                f"hidden={occlusion_stats['hidden']} scores=[{score_text}] face=[{face_score_text}] alpha=[{alpha_text}]",
                flush=True,
            )

        if not lab_list:
            if all(slot is not None for slot in output_slots):
                return output_slots
            print("[无训练推理] 数据准备循环未处理有效样本。返回空列表。")
            return []

        try:
            lab = torch.tensor(np.array(lab_list)).cuda()
            mask_B = torch.stack(mask_B_list).cuda()
            B_img_ = torch.stack(B_img__list).cuda()
            B_img = torch.stack(B_img_list).cuda()
        except Exception as e_stack:
            print(f"[无训练推理] torch.stack 或 .cuda() 时出错: {e_stack}")
            return []

        mask_B = self.tensor_norm_no_training(mask_B, mask=self.mask_cuda.repeat(len(lab_list), 3, 1, 1))
        B_img_ = self.tensor_norm_no_training(B_img_, mask=self.mask_re_cuda.repeat(len(lab_list), 3, 1, 1))
        B_img = self.tensor_norm_no_training(B_img)

        with torch.no_grad():
            if self.trt_engine is not None:
                fake_B = self._infer_trt_netg(mask_B, B_img_, lab)
            else:
                fake_B = self.model.netG(mask_B, B_img_, lab)
        fake_B = fake_B[..., [2, 1, 0], :, :]
        torch.cuda.synchronize()

        if self.nblend:
            mask_re_cuda_expanded = self.mask_re_cuda.repeat(len(lab_list), 3, 1, 1)
            fake_B = torch.where(mask_re_cuda_expanded == 0, B_img, fake_B)

        if self.use_enhanced_blend and effective_blend_dynamic in ('xseg', 'lmk', 'xseg_lmk'):
            fuse_res_list = []
            for i in range(len(lab_list)):
                fake_B_np = (fake_B[i].permute(1, 2, 0).cpu().numpy() * 255).astype(np.uint8)
                B_img_np = (B_img[i].permute(1, 2, 0).cpu().numpy() * 255).astype(np.uint8)
                mask_np = blend_mask_list[i].astype(np.uint8)
                if len(mask_np.shape) == 3:
                    mask_np = mask_np[:, :, 0]

                kernel_lr = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (25, 1))
                expanded_mask = cv2.dilate(mask_np, kernel_lr, iterations=1)
                kernel_b = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (1, 25))
                expanded_mask = cv2.dilate(expanded_mask, kernel_b, iterations=1)
                kernel_t = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (1, 5))
                expanded_mask = cv2.dilate(expanded_mask, kernel_t, iterations=1)

                feathered_mask = cv2.GaussianBlur(expanded_mask.astype(np.float32), (15, 15), 0) / 255.0

                img_idx = infer_img_indices[i]
                if exclude_nose and 'crop_lm' in face_data_dict[img_idx]:
                    mask_B_pre = mask_B_pre_list[i]
                    bounds = self._crop_bounds(mask_B_pre)
                    if bounds is not None:
                        y_start, y_end, x_start, x_end = bounds
                        lm = face_data_dict[img_idx]['crop_lm'].copy()
                        lm[:, 0] -= x_start
                        lm[:, 1] -= y_start
                        crop_h = mask_B_pre.shape[0] - y_start + y_end
                        crop_w = mask_B_pre.shape[1] - x_start + x_end
                        lm[:, 0] = lm[:, 0] * (self.img_size / crop_w)
                        lm[:, 1] = lm[:, 1] * (self.img_size / crop_h)
                        nose_points = lm[27:36].astype(int)
                        nose_mask = np.zeros_like(feathered_mask, dtype=np.uint8)
                        cv2.fillConvexPoly(nose_mask, cv2.convexHull(nose_points), 255)
                        nose_kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))
                        nose_mask = cv2.dilate(nose_mask, nose_kernel, iterations=1)
                        nose_mask = cv2.GaussianBlur(nose_mask.astype(np.float32), (21, 21), 0) / 255.0
                        feathered_mask = feathered_mask * (1 - nose_mask)

                feathered_mask = np.power(feathered_mask, 0.7)
                if blend_hard_mask_list[i] is not None:
                    feathered_mask = self._apply_hard_occlusion(
                        feathered_mask,
                        blend_hard_mask_list[i],
                        blend_guard_mask_list[i],
                    )

                weight_3ch = np.expand_dims(feathered_mask, axis=2)
                fused_np = (fake_B_np * weight_3ch + B_img_np * (1 - weight_3ch)).astype(np.uint8)
                fuse_res_list.append(torch.from_numpy(fused_np.astype(np.float32) / 255).permute(2, 0, 1).cuda())
            fuse_res = torch.stack(fuse_res_list)
        else:
            if effective_blend_dynamic in ('xseg', 'lmk', 'xseg_lmk'):
                weights = []
                for i in range(len(lab_list)):
                    weight = cv2.stackBlur(blend_mask_list[i],
                                           (16 * int(self.img_size / 256) + 1,
                                            16 * int(self.img_size / 256) + 1), 0) / 255
                    if blend_hard_mask_list[i] is not None:
                        weight = self._apply_hard_occlusion(
                            weight,
                            blend_hard_mask_list[i],
                            blend_guard_mask_list[i],
                        )
                    img_idx = infer_img_indices[i]
                    if exclude_nose and 'crop_lm' in face_data_dict[img_idx]:
                        mask_B_pre = mask_B_pre_list[i]
                        bounds = self._crop_bounds(mask_B_pre)
                        if bounds is not None:
                            y_start, y_end, x_start, x_end = bounds
                            lm = face_data_dict[img_idx]['crop_lm'].copy()
                            lm[:, 0] -= x_start
                            lm[:, 1] -= y_start
                            crop_h = mask_B_pre.shape[0] - y_start + y_end
                            crop_w = mask_B_pre.shape[1] - x_start + x_end
                            lm[:, 0] = lm[:, 0] * (self.img_size / crop_w)
                            lm[:, 1] = lm[:, 1] * (self.img_size / crop_h)
                            nose_points = lm[27:36].astype(int)
                            nose_mask = np.zeros_like(weight, dtype=np.uint8)
                            cv2.fillConvexPoly(nose_mask, cv2.convexHull(nose_points), 255)
                            nose_kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))
                            nose_mask = cv2.dilate(nose_mask, nose_kernel, iterations=1)
                            nose_mask = cv2.GaussianBlur(nose_mask.astype(np.float32), (21, 21), 0) / 255.0
                            weight = weight * (1 - nose_mask)

                    weights.append(torch.tensor(weight).unsqueeze(0).cuda().repeat(3, 1, 1))
                self.fuse_mask_cuda_copy = torch.stack(weights).cuda()
            else:
                self.fuse_mask_cuda_copy = self.fuse_mask_cuda.repeat(len(lab_list), 1, 1, 1)

            fuse_res = fake_B * self.fuse_mask_cuda_copy + (1 - self.fuse_mask_cuda_copy) * B_img

        if auto_occlusion and self.occlusion_enabled and blend_alpha_list:
            for i, alpha in enumerate(blend_alpha_list):
                if alpha < 0.999:
                    fuse_res[i] = fuse_res[i] * alpha + B_img[i] * (1.0 - alpha)

        for i, slot in enumerate(infer_slots):
            current_fuse_numpy = (fuse_res[i] * 255).permute(1, 2, 0).byte().cpu().numpy()
            target_img = mask_B_pre_list[i].copy()
            bounds = self._crop_bounds(target_img)
            if bounds is not None:
                y_start, y_end, x_start, x_end = bounds
                target_h = (target_img.shape[0] + y_end) - y_start
                target_w = (target_img.shape[1] + x_end) - x_start
                if current_fuse_numpy.shape[0] == target_h and current_fuse_numpy.shape[1] == target_w:
                    target_img[y_start:y_end, x_start:x_end] = current_fuse_numpy
                else:
                    print(f"[无训练推理] 索引 {i} 处粘贴时形状不匹配。融合结果: {current_fuse_numpy.shape}, 目标区域: ({target_h}, {target_w})。跳过粘贴。")
            output_slots[slot] = target_img

        if all(slot is not None for slot in output_slots):
            return output_slots
        return []

    def blendImages(self, src, dst, featherAmount=0.1):
        # 图像混合方法
        torch.cuda.synchronize()

        src_gpu = src
        dst_gpu = dst

        # 使用权重进行混合
        composed_gpu = self.w_gpu * src_gpu + (1 - self.w_gpu) * dst_gpu
        composedImg = composed_gpu

        return composedImg
