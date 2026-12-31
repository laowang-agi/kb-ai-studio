import re
from PIL import Image
from scipy import signal
import time, numpy as np, cv2
video_time = []
import multiprocessing.dummy as mp

class op:

    def __init__(self, caped_img2, wh, scrfd_detector, scrfd_predictor, hp, lm3d_std, img_size, driver_flag):
        self.manager = mp.Manager
        self.mp_dict = self.manager().dict()
        self.img_size = img_size
        self.target_size = self.img_size + int(self.img_size / 256) * 10
        for idx in caped_img2.keys():
            self.mp_dict[idx] = caped_img2[idx]
        else:
            self.wh = wh
            self.scrfd_detector = scrfd_detector
            self.scrfd_predictor = scrfd_predictor
            self.hp = hp
            self.pose_threshold = [[-70, 50], [-100, 100], [-70, 70]]
            self.driver_flag = driver_flag
            self.no_face = []

    def show(self):
        for idx in self.mp_dict.keys():
            print(self.mp_dict[idx], idx)

    def get_max_face(self, face_boxes):
        if face_boxes.shape[0] == 1:
            return face_boxes[0].astype(int)
        return face_boxes[np.nanargmax(np.abs(face_boxes[:, 2] - face_boxes[:, 0]) * np.abs(face_boxes[:, 3] - face_boxes[:, 1]))].astype(int)

    def loc_detect_face(self, idx):
        loc_dict = self.mp_dict[idx]
        img = loc_dict["imgs_data"]
        t0 = time.time()
        face_boxes, _ = self.scrfd_detector.get_bboxes(img)
        h, w = img.shape[:2]
        
        # 默认设置空列表，避免后续KeyError
        loc_dict["bounding_box_p"] = []
        
        if face_boxes.shape[0] > 0:
            x1, y1, x2, y2, score = self.get_max_face(face_boxes)
            x1 = max(0, x1 - int((x2 - x1) * 0.1))
            y1 = max(0, y1)
            x2 = min(w, x2 + int((x2 - x1) * 0.1))
            y2 = min(h, y2 + int((y2 - y1) * 0.1))
            face_img = img[int(y1):int(y2), int(x1):int(x2)]
            pots = self.scrfd_predictor.forward(face_img)[0]
            landmarks = np.array([[x1 + x, y1 + y] for x, y in pots.astype(np.int32)])
            xmin, ymin, w, h = cv2.boundingRect(np.array(landmarks))
            x_c = xmin + w / 2
            wh = w / h
            Xmin_3dmm = int(x_c - w / wh * 0.8)
            Xmax_3dmm = int(x_c + w / wh * 0.8)
            Ymin_3dmm = int(ymin - w / wh * 0.35)
            Ymax_3dmm = int(ymin + w / wh * 1.25)
            if Xmin_3dmm <= 0:
                Xmin_3dmm = 0
            if Ymin_3dmm <= 0:
                Ymin_3dmm = 0
            if Xmax_3dmm >= img.shape[1]:
                Xmax_3dmm = img.shape[1]
            if Ymax_3dmm >= img.shape[0]:
                Ymax_3dmm = img.shape[0]
            else:
                head_poses = self.hp.get_head_pose(img[int(Ymin_3dmm):int(Ymax_3dmm), int(Xmin_3dmm):int(Xmax_3dmm)])
                pose_ok = (self.pose_threshold[0][0] < head_poses[0] < self.pose_threshold[0][1] and
                           self.pose_threshold[1][0] < head_poses[1] < self.pose_threshold[1][1] and
                           self.pose_threshold[2][0] < head_poses[2] < self.pose_threshold[2][1])

                if pose_ok:
                    loc_dict["bounding_box_p"] = np.array((y1, y2, x1, x2))
                else:
                    print("侧脸检测不通过", head_poses)
                    loc_dict["bounding_box_p"] = []
        else:
            # 没有检测到人脸时，确保bounding_box_p已被设置为空列表
            print(f"警告：索引 {idx} 中未检测到人脸")
            # loc_dict["bounding_box_p"] 已经在上面设置为[]
        self.mp_dict[idx] = loc_dict

    def loc_crop_face(self, idx):
        loc_dict = self.mp_dict[idx]
        img = loc_dict["imgs_data"]
        
        # 检查bounding_box_p是否存在
        if "bounding_box_p" not in loc_dict:
            print(f"警告：索引 {idx} 没有bounding_box_p，可能是人脸检测失败")
            self.no_face.append(idx)
            loc_dict["bounding_box_p"] = [0.0, 100.0, 0.0, 100.0]
        
        dets = loc_dict["bounding_box_p"]
        if len(dets) == 0 or max(dets) == 0.0:
            self.no_face.append(idx)
            dets = [0.0, 100.0, 0.0, 100.0]
            self.mp_dict[idx]["bounding_box_p"] = [0.0, 0.0, 0.0, 0.0]
        
        if len(dets) > 0:
            try:
                t0 = time.time()
                face_img = img[int(dets[0]):int(dets[1]), int(dets[2]):int(dets[3])]
                
                # 确保裁剪区域有效
                if face_img.size == 0:
                    raise ValueError(f"裁剪后的人脸图像为空：dets={dets}")
                    
                face_landmarks = self.scrfd_predictor.forward(face_img)[0]
                landmarks = face_landmarks + np.array([dets[2], dets[0]])[np.newaxis]
                loc_dict["landmarks"] = landmarks
                xmin, ymin, w, h = cv2.boundingRect(np.array(landmarks).astype(np.int32))
                x_c = xmin + w / 2
                Xmin = int(x_c - w / self.wh * 0.75)
                Xmax = int(x_c + w / self.wh * 0.75)
                Ymin = int(ymin - w / self.wh * 0.15)
                Ymax = int(ymin + w / self.wh * 1.35)
                
                if Xmin <= 0:
                    Xmin = 0
                if Ymin <= 0:
                    Ymin = 0
                if Xmax >= img.shape[1]:
                    Xmax = img.shape[1]
                if Ymax >= img.shape[0]:
                    Ymax = img.shape[0]
                
                # 确保裁剪区域有效
                if Xmin >= Xmax or Ymin >= Ymax:
                    print(f"警告：索引 {idx} 裁剪区域无效 Xmin={Xmin}, Xmax={Xmax}, Ymin={Ymin}, Ymax={Ymax}")
                    self.no_face.append(idx)
                    return
                    
                loc_dict["bounding_box"] = np.array([Ymin, Ymax, Xmin, Xmax])
                lm_crop = np.zeros(landmarks.shape)
                lm_crop[..., 0] = self.target_size * (landmarks[..., 0] - Xmin) / (Xmax - Xmin)
                lm_crop[..., 1] = self.target_size * (landmarks[..., 1] - Ymin) / (Ymax - Ymin)
                
                img_crop = img[Ymin:Ymax, Xmin:Xmax]
                
                # 确保裁剪后的图像不为空
                if img_crop.size == 0:
                    print(f"警告：索引 {idx} 裁剪后的图像为空")
                    self.no_face.append(idx)
                    return
                    
                if self.driver_flag:
                    img_crop = cv2.cvtColor(cv2.resize(img_crop, (self.target_size, self.target_size), interpolation=(cv2.INTER_CUBIC)), cv2.COLOR_BGR2RGB)
                else:
                    img_crop = cv2.resize(img_crop, (self.target_size, self.target_size), interpolation=(cv2.INTER_CUBIC))
                    
                loc_dict["crop_lm"] = lm_crop
                loc_dict["crop_img"] = img_crop
                self.mp_dict[idx] = loc_dict
                
            except Exception as e:
                print(f"警告：索引 {idx} 处理人脸时出错: {str(e)}")
                self.no_face.append(idx)
                
                # 创建一个默认的填充图像
                default_img = np.zeros((self.target_size, self.target_size, 3), dtype=np.uint8)
                loc_dict["crop_img"] = default_img
                loc_dict["crop_lm"] = np.zeros((68, 2))  # 假设关键点数量为68
                self.mp_dict[idx] = loc_dict

    def smooth_(self):
        max_len = np.array([it for it in self.mp_dict.keys()]).max()
        bbx_smooth = np.zeros((max_len, 4))
        keylist = list(self.mp_dict.keys())
        keylist.sort()
        for it in keylist:
            if len(self.mp_dict[it]["bounding_box_p"]) != 4:
                bbx_smooth[it - 1, :] = bbx_smooth[it - 2, :]
            else:
                bbx_smooth[it - 1, :] = self.mp_dict[it]["bounding_box_p"]
        else:
            conv_core = np.ones((5, 1)) / 5
            bbx_smooth2 = signal.convolve2d(bbx_smooth, conv_core, boundary="symm", mode="same")
            bbx_smooth_dif = np.where(np.abs(bbx_smooth2 - bbx_smooth).sum(1) > 12)[0]
            bbx_smooth3 = bbx_smooth + 0
            bbx_smooth3[bbx_smooth_dif] = bbx_smooth[bbx_smooth_dif]
            bbx_smooth4 = signal.convolve2d(bbx_smooth3, conv_core, boundary="symm", mode="same")
            for it in self.mp_dict:
                loc_dict = self.mp_dict[it]
                loc_dict["bounding_box_p"] = bbx_smooth4[it - 1, :]
                self.mp_dict[it] = loc_dict

    def flow(self):
        for idx in self.mp_dict.keys():
            self.loc_detect_face(idx)
        
        for idx in self.mp_dict.keys():
            self.loc_crop_face(idx)
