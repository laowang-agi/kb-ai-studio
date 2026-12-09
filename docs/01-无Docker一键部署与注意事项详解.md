# 01 · 无 Docker 一键部署与注意事项详解

这篇文档专门说明**无 Docker 的 Linux GPU 服务器或算力容器实例**怎么部署和排查常见问题（所有步骤均已在纯净 Ubuntu 22.04 + RTX 3090 无 Docker 实例上实测通过）。

---

## 一、`./start_server.sh` 自动做了哪几件事？

你不用手动去网盘下模型、不用装 Conda / Node 或自己编译前端页面，运行 `./start_server.sh` 后脚本会按顺序全自动完成：

1. **自动测速拉齐模型与桌面安装包（`scripts/download_models.py`，也可单独运行 `./start_server.sh pull-models`）**  
   若 `./models` 尚未配齐，脚本会自动测速从 **阿里魔搭社区（`laowangAGI/kb-ai-studio`，国内免代理百兆直连）** 或 **Hugging Face（`laowang-agi/kb-ai-studio`，海外百兆直连 + `hf-mirror.com` 备份）** 多线程断点续传拉取 `23.7 GB` 核心模型、36 款免费商用字体以及 `./models/desktop/` 双机桌面客户端（免手动解压、不占双倍硬盘）。
2. **启动前环境检查（也可单独运行 `./start_server.sh check`）**  
   检查剩余磁盘空间、`nvidia-smi` 显卡状态，以及 `./models` 目录里的模型权重和字体文件是否齐全，缺哪一项会直接提示。
3. **首次自动安装依赖（`scripts/bootstrap_inplace_linux.sh`）**  
   - 安装 `ffmpeg`、`supervisor`、`fontconfig` 等系统依赖（非 `root` 普通账号会自动调用 `sudo`，默认不修改宿主机的系统 APT 软件源）；
   - 在 `/opt/venv` 创建独立 Python 3.12 环境，装好 CUDA 12.8 版 PyTorch、TensorRT 和 ONNX Runtime GPU；
   - 安装 Node.js 24、无头 Chromium 浏览器，并在缺少前端构建产物时自动编译生成 `frontend-b/dist`。
   - 安装完成后会写入标记文件，后续再启动或重启都会直接跳过安装步骤。
4. **挂载三层目录、自动挂载桌面版下载并初始化数据库**  
   把只读的 `./models` 和可写的 `./runtime` 自动通过软链接对接到后端目录，自动发现 `./models/desktop/` 下的 Windows `.exe` 与苹果 `.dmg` 挂载至网页右上角 **「PC桌面版」**，并初始化 SQLite 数据库与本地加密密钥。
5. **拉起后台 9 个服务进程**  
   通过 `supervisord` 在后台启动主接口服务、2 个无头渲染器和 6 个队列 Worker 进程，接口就绪后在终端打印访问地址。

---

## 二、常用 `.env` 配置项

默认首次启动会自动从 [`.env.example`](../.env.example) 复制生成 `.env`。平时主要会改到的只有这 4 项：

```bash
# 1) 网页监听端口（默认 8777；需要换端口时取消注释修改）
KB_PORT=8888

# 2) 模型目录路径（默认 ./models；如果模型放在其他数据盘，直接填绝对路径）
KB_MODELS_DIR=/data/kb-models

# 3) 登录密码开关（默认 true 开启账号鉴权）
APP_AUTH_REQUIRED=true

# 4) 默认初始管理员账号与密码（仅在首次建库生效；登录后可在网页右上角点「改密」修改）
APP_ADMIN_USERNAME=admin
APP_ADMIN_PASSWORD=admin123456
```

修改 `.env` 保存后，执行 `./start_server.sh restart` 即可生效。

---

## 三、常见问题排查

### 1. 纯断网机房手动解压百度网盘离线模型包（可选备用）
联网机器运行 `./start_server.sh` 会自动从魔搭或 Hugging Face 拉齐 `./models`，无需手工解压。  
仅在无法访问公网的纯内网环境，可先安装基础工具 `apt-get update && apt-get install -y git zstd python3`（非 `root` 加 `sudo`），并在 `.env` 中设置 `KB_AUTO_DOWNLOAD_MODELS=false`，再将配套百度网盘的 6 分卷离线模型包流式解压到项目根目录：
```bash
cat /你的模型包存放目录/kb-ai-models-v1.0.tar.zst.part-* | tar --zstd -xf - -C ./
```
运行 `ls ./models` 看一下目录层级：正常展开后应该直接看到 `./models/core`、`./models/indextts2`、`./models/fonts` 等子目录；如果不小心解压多套了一层变成 `./models/models/core`，把里面一层挪出来再执行 `./start_server.sh restart`。

### 2. 默认管理员账号密码与如何修改密码 / 重置密码
- **首次登录默认账号**：`admin`
- **首次登录默认密码**：`admin123456`
- **日常改密**：使用默认密码登录网页工作台后，直接点击右上角用户名旁边的 **「改密」** 按钮即可修改（公网使用请务必第一时间修改默认密码）。也可以进入顶栏 **「管理后台」** 生成激活卡密发给团队成员各自注册独立账号。
- **忘记密码强制重置**：如果改完密码后不慎遗忘，编辑 `.env` 设置 `APP_ADMIN_PASSWORD=你的新密码` 并加上一行 `APP_ADMIN_RESET_PASSWORD=true`，执行 `./start_server.sh restart` 重置成功后记得删掉 `APP_ADMIN_RESET_PASSWORD=true`。

### 3. 在 `/admin` 后台开启「内容安全审核（NSFW）」
单人自用默认关闭以节省算力。团队共用或对外运营时，只要 `./models/content_safety` 已经随离线模型包放好，直接进 `/admin` 点开启即可，不需要联网去 HuggingFace 下载权重。

### 4. 用 RTX 4090 / 5090 / A100 显卡时首次合成的速度说明
模型包里自带的 `.engine` 文件是按 RTX 3090 (`sm86`) 架构预编译的（TensorRT 引擎不能跨显卡型号通用）。  
为了不用开机干等十分钟，4090 / 5090 开机后会先用通用的 PyTorch + ONNX CUDA 模式直接出片；同时后台进程会趁显卡空闲自动编译当前显卡专属的 TensorRT 引擎存入 `runtime/engines/`，编完后下一笔任务会自动切到原生 TensorRT 加速（可查看 `runtime/logs/role-trt-auto-builder.log` 了解编译进度）。

### 5. 日志出现 `h264_nvenc 不可用，自动回退 libx264 CPU 编码`
这不影响正常出片。部分算力容器宿主机只开放了显卡计算能力（`compute`），没有挂载视频编码驱动库（`video`），系统会自动回退到 CPU 多线程 `libx264` 压制字幕，成片画质一致。

### 6. 绑定自己的 HTTPS 域名（可选）
如果需要对外挂域名和 SSL 证书（或者在手机网页端直接使用麦克风录音），参考仓库内的 [`deploy/nginx/kb-ai-https.conf.example`](../deploy/nginx/kb-ai-https.conf.example) 配置 Nginx 转发到本机 `127.0.0.1:8777`，并在 `.env` 中开启 `KB_BIND_HOST=127.0.0.1`、`APP_AUTH_REQUIRED=true`、`APP_AUTH_COOKIE_SECURE=true`，重启服务即可。
