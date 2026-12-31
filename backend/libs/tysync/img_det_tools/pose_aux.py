import os, numpy as np, cv2, onnxruntime as ort

def _cuda_ep():
    if str(os.getenv("KB_LOW_VRAM_MODE", "") or "").strip().lower() in {"1", "true", "yes", "on", "auto"}:
        return [("CUDAExecutionProvider", {"device_id": 0, "arena_extend_strategy": "kSameAsRequested", "cudnn_conv_algo_search": "HEURISTIC", "cudnn_conv_use_max_workspace": "0"})]
    return ["CUDAExecutionProvider"]

class Headpose:

    def __init__(self, cpu=False, onnx_path=''):
        self.idx_tensor_yaw = [np.array(idx, dtype=(np.float32)) for idx in range(120)]
        self.idx_tensor = [np.array(idx, dtype=(np.float32)) for idx in range(66)]
        self.whenet_H = 224
        self.whenet_W = 224
        self.mean = [0.485, 0.456, 0.406]
        self.std = [0.229, 0.224, 0.225]
        try:
            self.whenet_session = ort.InferenceSession(onnx_path, providers=_cuda_ep() if (not cpu) else ([
             "CPUExecutionProvider"]))
        except Exception as e:
            try:
                raise e("load head pose onnx failed")
            finally:
                e = None
                del e

        else:
            self.whenet_input_name = self.whenet_session.get_inputs()[0].name
            self.whenet_output_names = [output.name for output in self.whenet_session.get_outputs()]
            self.whenet_output_shapes = [output.shape for output in self.whenet_session.get_outputs()]
            assert self.whenet_output_shapes[0] == [1, 120]
            assert self.whenet_output_shapes[1] == [1, 66]
            assert self.whenet_output_shapes[2] == [1, 66]

    def softmax(self, x):
        x -= np.max(x, axis=1, keepdims=True)
        a = np.exp(x)
        b = np.sum((np.exp(x)), axis=1, keepdims=True)
        return a / b

    def get_head_pose(self, image):
        croped_resized_frame = cv2.resize(image, (self.whenet_W, self.whenet_H))
        rgb = croped_resized_frame[..., ::-1]
        rgb = (rgb / 255.0 - self.mean) / self.std
        chw = rgb.transpose(2, 0, 1)
        nchw = np.asarray((chw[np.newaxis, :, :, :]), dtype=(np.float32))
        (yaw, roll, pitch) = self.whenet_session.run(output_names=(self.whenet_output_names),
          input_feed={(self.whenet_input_name): nchw})
        yaw = np.sum((self.softmax(yaw) * self.idx_tensor_yaw), axis=1) * 3 - 180
        pitch = np.sum((self.softmax(pitch) * self.idx_tensor), axis=1) * 3 - 99
        roll = np.sum((self.softmax(roll) * self.idx_tensor), axis=1) * 3 - 99
        (yaw, pitch, roll) = np.squeeze([yaw, pitch, roll])
        return (
         pitch, roll, yaw)


