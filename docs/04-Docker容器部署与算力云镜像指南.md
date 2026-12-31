# 04 · Docker 容器部署与算力云镜像指南

这篇文档专门说明**两大一线算力平台一键镜像（优云智算 / 仙宫云）**以及**带 Docker 的独立云服务器 / 物理机**怎么最快跑起来（所有步骤均已在全新空白 Ubuntu 22.04 + RTX 3090 / 4090 实例与两大算力平台上从零实测通过）。

---

## 一、一线算力平台镜像一键开机（优云智算 / 仙宫云 · 零命令）

如果你本地电脑没有大显存 NVIDIA 显卡，也不想自己敲命令行配环境，直接使用老王在 **优云智算** 与 **仙宫云** 封装好的预置镜像 **`kb-ai-studio-v1.0-final`** 是最省心的方式（两家镜像均同时内置了 `RTX 3090` 与 `RTX 4090` 双显卡架构原生 `TensorRT` 加速引擎、离线审核模型及 `v1.6.1` 苹果/Windows 双端桌面安装包）：

1. **按平台创建实例并一键打开网页端**（显卡选 `RTX 3090` 或 `RTX 4090 / 4090 D` `24GB` 单卡即可）：
   - **优云智算（CompShare）**：选择 **`kb-ai-studio-v1.0-final`** 镜像创建实例（系统盘保持默认即可，镜像只读层不占系统盘额度），状态变为「运行中」约 `8 秒` 后，直接点击实例卡片右上角的 **`[↗ 口播工作台]`** 按钮；
   - **仙宫云（Xiangongyun）**：选择 **`kb-ai-studio-v1.0-final`** 镜像创建实例，开机自动拉起 9 进程，直接点击实例卡片上的 **`KB口播工作台`**（或默认 **`WebUI`**，`80` 与 `8777` 双端口直通）即可打开工作台；
2. **默认账号登录与改密**  
   - 默认管理员账号：**`admin`**
   - 默认初始密码：**`admin123456`**
   - 登录后请第一时间点击网页右上角用户名旁的 **「改密」** 修改为你的个人强密码；再到 **「全局设置 → 核心模型设置」** 填入 `DeepSeek API Key` 测试连接通过，即可开始创作。
3. **关机省费提醒**  
   平时不制作视频时，在算力平台控制台直接点 **「关机」**（注意不要误点释放销毁，除非你已把重要项目包导出备份），关机期间不收 GPU 显卡算力费，你的音色、数字人底片和历史作品都会保留在实例里，下次开机自动恢复。

---

## 二、带 Docker 的云服务器 / 独立物理机部署（适合自有服务器与多卡对外运营）

整个 Docker 方案采用**「纯代码运行镜像 + 只读 `./models` 挂载 + 可写 `./runtime` 挂载」**三层分离设计：镜像里不包含 23.7 GB 模型权重和用户数据，升级代码或重装容器时，模型与历史作品毫发无损。

### 第一步：拉取仓库并安装 Docker 显卡容器底座（已装好可跳过）

全新购买的 Ubuntu 22.04 / 24.04 云服务器通常只预装了显卡驱动（`nvidia-smi` 可见），还没有装 Docker 和 `nvidia-container-toolkit`。直接执行仓库内置的一键安装命令即可（非 `root` 普通账号如 `ubuntu` 会自动调用 `sudo`，并自动测速选择国内最快源与镜像加速）：

```bash
sudo apt-get update && sudo apt-get install -y git python3
git clone https://github.com/laowang-agi/kb-ai-studio.git
cd kb-ai-studio

# 全新云主机未装 Docker 时执行这一行，自动装齐 Docker Engine + Compose v2 + NVIDIA 容器运行时
./start_server.sh install-docker
```

### 第二步：一行命令全自动拉齐模型与现成镜像并启动（零网盘手动下载）

不需要自己去网盘下载压缩包解压，也不需要等待本地编译 Docker 镜像，直接执行：

```bash
./start_server.sh
```

脚本会自动按顺序完成：
1. **自动测速拉齐 `./models`**：若 `./models` 尚未就绪，自动测速从 **阿里魔搭社区（[`laowangAGI/kb-ai-studio`](https://www.modelscope.cn/models/laowangAGI/kb-ai-studio)，国内免代理百兆直连）** 或 **Hugging Face（[`laowang-agi/kb-ai-studio`](https://huggingface.co/laowang-agi/kb-ai-studio)，海外百兆直连）** 多线程断点续传拉齐 `23.7 GB` 核心模型与桌面安装包（若想把模型放在独立大容量数据盘如 `/data/kb-models`，提前在 `.env` 配一行 `KB_MODELS_DIR=/data/kb-models` 即可；也可单独执行 `./start_server.sh pull-models` 预拉取）；
2. **自动测速拉取现成预编译运行镜像**：默认自动测速从 **`ghcr.m.daocloud.io/laowang-agi/kb-ai-studio:latest`（国内加速）** 或 **`ghcr.io/laowang-agi/kb-ai-studio:latest`（GitHub 官方镜像仓）** 直接拉取预编译好的单容器运行镜像（已内置双平台桌面安装包），`10 秒` 直接拉起全部 9 个服务进程。

---

### 补充可选启动方式（纯断网离线导入 / 二开本地重编）

#### 选法 A：纯内网断网机房 · 预拉取模型与运行镜像离线导入
如果目标机器处于完全无法访问公网的内网机房，可先在任意一台可联网机器上拉齐模型并导出预编译镜像，再拷入内网导入：

```bash
# 1. 在联网机器上拉齐 ./models 并导出预编译 Docker 镜像
./start_server.sh pull-models
docker pull ghcr.m.daocloud.io/laowang-agi/kb-ai-studio:latest
docker tag ghcr.m.daocloud.io/laowang-agi/kb-ai-studio:latest ghcr.io/laowang-agi/kb-ai-studio:latest
docker save ghcr.io/laowang-agi/kb-ai-studio:latest | zstd -T0 -o kb-ai-docker-image.tar.zst

# 2. 将源码目录（含 ./models）与 kb-ai-docker-image.tar.zst 拷入内网机器后导入并启动
zstd -dc kb-ai-docker-image.tar.zst | docker load
echo "KB_AUTO_DOWNLOAD_MODELS=false" >> .env
./start_server.sh
```

#### 选法 B：二次开发修改源码后本地重新构建镜像
如果你修改了前后端源码，需要基于本地代码重新构建运行镜像并平滑替换容器，直接执行：

```bash
./start_server.sh build
```

---

## 三、配套 Windows 与苹果 macOS 桌面客户端使用说明（三种部署方案通用）

为避免云服务器机房固定 IP 发片或多用户共用同一服务器 IP 登录引发平台风控，**云端服务端网页端默认关闭自动发布，并在网页端添加账号前附带服务器 IP 扫码风控确认提醒**；网页端主要负责云端显卡推理与 1~7 步视频制作，当你需要用到 **Step 8 本机扫码授权（抖音、快手、小红书、微信视频号）、本机查看作品与一键多平台自动发布** 时，配合 **PC 桌面版（`v1.6.1`）** 即可让平台登录态留在各自电脑宽带环境，并在首次二次验证后自动将最新授信加密回写服务端数据库：

1. **怎么下载安装（三种方案开箱全通）**：
   - **优云智算 / 仙宫云镜像 / 带 Docker 部署 / 无 Docker 原地一键部署**：服务端均已预置（或由 `./start_server.sh` 从魔搭 / Hugging Face 自动拉取挂载至 `./models/desktop`）最新的 `v1.6.1` 双平台安装包。服务启动后，直接在浏览器点击工作台右上角的 **「PC桌面版」**，即可按你的电脑系统一键下载 **Windows 64 位安装包（`.exe`）** 或 **Apple Silicon 苹果安装包（`.dmg`）**。
2. **怎么连接你的服务器**：
   - 首次打开桌面客户端时，若本机 `127.0.0.1:8777` 未运行服务，会自动弹出 **「连接口播系统服务器」** 向导；
   - 填入你在浏览器访问工作台时的完整地址（例如 `http://你的服务器公网IP:8777` 或优云智算 / AutoDL 的外部服务地址），点击 **「测试并进入工作台」** 即可自动保存并进入；
   - 后续如果换了新的云主机 IP 或想切回本机显卡，随时按快捷键 **`Ctrl + Shift + S`**（苹果电脑为 **`⌘ + Shift + S`**）或在顶部菜单 **「服务器 → 切换口播服务器地址」** 即可一键切换。

---

## 四、常用运维命令与多显卡自动扩容

### 1. 日常运维（与无 Docker 模式完全统一）
```bash
./start_server.sh status    # 查看容器内 9 个进程运行状态与渲染器/数据库健康度
./start_server.sh logs      # 实时查看容器内各队列进程日志
./start_server.sh restart   # 秒级平滑重启容器（约 8~12 秒恢复就绪）
./start_server.sh stop      # 优雅停止并卸载容器（用户数据保留在 ./runtime）
```

### 2. 多张 RTX 3090 / 4090 自动横向扩容
`docker-compose.quickstart.yml` 默认开启 `NVIDIA_VISIBLE_DEVICES: all` 与 `KB_MULTI_GPU_AUTO=true`。  
当宿主机插有 2 张或 4 张显卡时，容器启动会自动识别全部显卡，为每张显卡分别拉起 2 个独立推理槽位（如 4 张 3090 自动拉起 `worker-gpu-0-1` ~ `worker-gpu-3-2` 共 8 路并发 GPU 进程），无需手工改进程配置文件。

### 3. 防火墙与端口放行提示
Docker 默认监听宿主机 `8777` 端口（可在 `.env` 中通过 `KB_PORT` 修改）。在阿里云、腾讯云、优云智算等独立云虚拟机上部署完后，记得在云厂商控制台的 **「安全组 / 防火墙」** 放行 `TCP 8777` 入站规则，即可通过 `http://<公网IP>:8777` 登录使用。
