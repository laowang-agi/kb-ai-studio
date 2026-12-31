# 第三方模型权重、字体与独立运行组件许可说明 (Third-Party Licenses)

本项目自研源码基于 [Apache License 2.0](./LICENSE) 开源（详见 [NOTICE](./NOTICE)）。为方便开发者与个人创作者研究学习及开箱体验，配套模型仓、容器/云镜像及离线整合包中免费附带了以下上游开源模型权重、字体文件及独立命令行运行工具。

> **重要提示**：各第三方组件均按其上游原始许可证原样免费提供（本项目不就任何第三方权重收取任何费用）。其中部分上游预训练权重含有**非商业用途限制**或**大型企业规模授权门槛**；任何下载者在使用、二次分发或将其用于商业活动前，须自行查阅并独立遵守对应上游权利人的许可证条款，一切合规责任由使用者自行承担。

---

## 一、第三方预训练人工智能模型权重

| 组件名称 | 上游项目 / 权利人 | 上游许可证类型 | 许可要点说明 |
| :--- | :--- | :--- | :--- |
| **IndexTTS2 主权重** | `bilibili/index-tts` (Bilibili) | **bilibili Model Use License**（代码 `Apache-2.0`） | 允许免费再分发及个人/中小团队使用；月活跃用户超 1 亿或年营收超 1 亿元人民币的实体商业使用须向 Bilibili 另行申请许可，且不得用于训练竞品语音模型。上游协议全文见 https://github.com/index-tts/index-tts/blob/main/LICENSE |
| **IndexTTS2 附属组件**（`MaskGCT` / `w2v-bert-2.0` / `BigVGAN v2` / `campplus` / `WeTextProcessing` / `OpenVoice`） | OpenMMLab/Amphion、Meta、NVIDIA、FunASR、WeNet、MyShell | `MIT` / `Apache-2.0` / `FunASR Model License` | 保留各上游项目版权与协议声明。 |
| **OmniVoice 预训练权重**（V3 跨语种语音克隆） | `k2-fsa/OmniVoice` | **`CC-BY-NC-4.0`（仅限非商业用途）**（代码 `Apache-2.0`） | 因上游训练数据包含非商用语料，该预训练权重**仅限个人学习、学术研究及非商业公益用途**，禁止直接用于商业收费运营。音频分词器子模块适用 **Boson Higgs Audio 2 Community License**（Built with Boson Higgs Audio 2）。详见 https://huggingface.co/k2-fsa/OmniVoice |
| **ClearerVoice-Studio / MossFormer2_SE_48K**（人声降噪） | `modelscope/ClearerVoice-Studio`（通义实验室） | `Apache-2.0` | 允许免费使用、修改与再分发，保留上游 Apache-2.0 版权归属。 |
| **Faster-Whisper & OpenAI Whisper**（`large-v3-turbo`） | OpenAI / SYSTRAN / `mobiuslabsgmbh` | `MIT` | 允许免费使用与再分发，保留 MIT 版权声明。 |
| **SenseVoiceSmall**（短视频语音识别） | `FunAudioLLM/SenseVoice` & `FunASR` | `Apache-2.0` / `FunASR Model License` | 允许免费使用与随包再分发，禁止单独倒卖裸模型权重。 |
| **GFPGANv1.4**（人脸修复超分） | `TencentARC/GFPGAN`（Copyright (C) 2021 THL A29 Limited, a Tencent company） | `Apache-2.0` | 代码与仓库以 Apache-2.0 发布（注：上游训练数据集 FFHQ 为 `CC-BY-NC-SA 4.0`，商业场景请知悉上游数据集条款）。 |
| **WeNet 语音编码器** | `wenet-e2e/wenet` | `Apache-2.0` | 保留上游 Apache-2.0 版权声明。 |
| **SCRFD 人脸检测预训练权重**（`scrfd.onnx` / `sfd_500m_640.onnx`） | `deepinsight/insightface` | **InsightFace Non-Commercial Research License**（代码 `MIT`） | 上游官方预训练权重仅限非商业研究用途；商业场景请联系 InsightFace 获取商业授权或自行替换商用人脸检测权重。 |
| **FaceFlowNet 唇形驱动与人脸关键点/姿态辅助权重** | 项目数字人合成模块及社区开源研究实现（DINet / PFLD / HeadPose） | 研究参考按原样提供 | 仅供数字人音视频技术学习与研究参考；商业化大规模运营请使用者自行完成权重权属核验或使用自有训练权重。 |
| **离线内容安全双模型**（`Freepik/nsfw_image_detector`、`Falconsai/nsfw_image_detection`） | Freepik / Falcons.ai | `MIT` / `Apache-2.0` | 允许免费使用与再分发，保留上游版权归属。 |

---

## 二、随包附带字体文件许可说明

配套模型目录 `models/fonts/` 已剔除商业收费字库及禁止随包分发的字库，包含以下两类字体文件（使用者用于商业场景前请自行前往各字体权利人官方页面核对最新授权范围）：

1. **开源字体（`SIL Open Font License 1.1`）**：含 `尚古明体`、`小鹤简明体`、`库珀正楷 1.2`、`台北黑体 Bold`、`仙人掌明体`、`香萃潮汐宋`，以及前端与容器基础字库 `Noto Sans SC` / `文泉驿正黑`。可按 `SIL OFL 1.1` 自由使用与随包分发（不得单独仅出售字体文件本身）。
2. **第三方公开免费字体**：含 `阿里巴巴普惠体 3.0`（版权归阿里巴巴集团所有）、`淘宝买菜体`、`站酷文艺体`（站酷 × 刘兵克工作室）、`程荣光刻楷`、`光良酒-干杯体`（四川光良酒业 × 刘兵克）。上述字体仅随本免费开源工具原样无偿附带供用户在本地渲染字幕与封面使用，**严禁任何第三方修改字库、单独售卖字库使用权或将其拆入收费商业安装包牟利**；商业软件发行方请前往各字体权利人官方网站独立获取。

---

## 三、独立源码参考与随包二进制运行工具

- **`social_upload` 多平台发布辅助模块**：部分适配器源自 `dreammis/social-auto-upload`（`MIT License`），保留上游 MIT 版权声明。
- **`FFmpeg`（Windows 离线包 `env/ffmpeg/` 独立命令行程序）与 `osslsigncode`（Linux 容器镜像内独立签名命令行工具）**：均适用 **`GNU General Public License v3.0 (GPL-3.0)`**（其中 Windows 随附 FFmpeg 为 `gyan.dev essentials_build` 纯 GPLv3 构建，未启用 `nonfree`）。本系统仅通过操作系统标准进程命令行（`subprocess`）独立调用，不进行任何库级静态或动态链接。依据 GPL-3.0 第 6 条，GPL-3.0 协议全文可参阅 https://www.gnu.org/licenses/gpl-3.0.txt ，对应上游源码可分别自 https://github.com/FFmpeg/FFmpeg （及构建说明 https://www.gyan.dev/ffmpeg/builds/ ）与 https://github.com/mtrojnar/osslsigncode 获取。
- **`GSAP`（`hyperframes-renderer` 动画运行库）**：适用 GreenSock Standard "No Charge" License（https://gsap.com/community/standard-license/ ）。
- **便携 `Python` / `Node.js` / `Electron` / `Playwright Chromium` 及 `NVIDIA CUDA / cuDNN / TensorRT` 运行时动态库**：分别适用 PSF License、MIT / BSD-3-Clause / LGPL（详见安装包内 `LICENSE.electron.txt` 与 `LICENSES.chromium.html`）以及 NVIDIA Software License Agreement（*This software contains libraries provided by NVIDIA Corporation*）。
