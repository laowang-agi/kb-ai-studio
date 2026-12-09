# 账号管理模块说明

## 📦 目录结构

```
social_upload/
├── third_party/              # 浏览器环境（约1GB）
│   ├── chromium-with-codecs/ # 支持H.264的Chromium（用于视频号）
│   └── playwright/           # Playwright浏览器驱动
│
├── uploader/                 # 各平台上传器
│   ├── douyin_uploader/      # 抖音
│   ├── ks_uploader/          # 快手
│   ├── xhs_uploader/         # 小红书
│   └── tencent_uploader/     # 视频号
│
├── utils/                    # 工具函数
│   ├── base_social_media.py  # 基础媒体类
│   ├── stealth.min.js        # 反检测脚本
│   ├── constant.py           # 常量定义
│   └── log.py                # 日志工具
│
├── cookies/                  # Cookie存储目录
├── accounts.json             # 账号配置文件（JSON格式）
├── account_manager.py        # 账号管理核心模块
├── login_handlers.py         # 平台登录处理器
└── README.md                 # 本文档
```

## 🚀 使用方法

### 1. 添加账号

1. 在主界面底部找到 **"短视频平台账号管理"** 折叠区域
2. 点击展开，选择平台：
   - 抖音
   - 快手
   - 小红书
   - 视频号
3. 输入自定义账号名称（用于区分多个账号）
4. 点击 **"添加账号"** 按钮
5. 浏览器窗口会自动弹出，显示二维码
6. 使用对应平台的APP扫码登录
7. 登录成功后，账号会自动保存到列表

### 2. 账号存储

**不使用数据库**，所有账号信息保存在：
```
social_upload/accounts.json
```

格式示例：
```json
{
  "accounts": [
    {
      "id": "a1b2c3d4",
      "platform": "douyin",
      "account_name": "我的抖音账号",
      "cookie_file": "douyin_a1b2c3d4.json",
      "status": 1,
      "create_time": "2025-10-29 12:00:00"
    }
  ]
}
```

### 3. Cookie管理

每个账号的Cookie保存在：
```
social_upload/cookies/
├── douyin_a1b2c3d4.json
├── kuaishou_e5f6g7h8.json
└── ...
```

## 🔧 技术细节

### 浏览器路径配置

**不使用环境变量**，直接使用项目相对路径：

```python
# social_upload/account_manager.py
LOCAL_CHROME_PATH = BASE_DIR / "social_upload" / "third_party" / "chromium-with-codecs" / "chrome.exe"
PLAYWRIGHT_BROWSER_DIR = BASE_DIR / "social_upload" / "third_party" / "playwright"
```

### 依赖包（已安装到 `env/`）

- `playwright==1.48.0` - 浏览器自动化
- `aiofiles==23.2.1` - 异步文件操作
- `tenacity==8.2.3` - 重试机制

### 平台特殊说明

**视频号**：使用 `chromium-with-codecs` 浏览器，因为需要H.264编码支持

```python
# 视频号使用特殊浏览器
options = {
    'executable_path': str(LOCAL_CHROME_PATH),
    'args': ['--lang=en-GB']
}
```

## 📝 API 说明

### `login_account(platform, account_name)`

登录账号并保存Cookie

**参数：**
- `platform`: 平台名称（"抖音"/"快手"/"小红书"/"视频号"）
- `account_name`: 自定义账号名称

**返回：**
- `(True, "成功消息")` 或 `(False, "错误消息")`

### `get_all_accounts()`

获取所有已添加的账号

**返回：**
- `[[平台, 账号名, 状态, 操作], ...]`

### `delete_account(account_id)`

删除账号及其Cookie文件

**参数：**
- `account_id`: 账号ID

**返回：**
- `(True, "删除成功")` 或 `(False, "错误消息")`

## ⚠️ 注意事项

1. **首次使用**：确保 `env/` 中已安装 `playwright`（已完成）
2. **网络要求**：登录时需要访问对应平台的创作者中心
3. **Cookie有效期**：定期检查账号状态，Cookie可能失效
4. **多账号管理**：同一平台可以添加多个账号，通过自定义名称区分

## 🐛 故障排查

### 问题1：浏览器无法启动

**原因**：`third_party` 目录不完整

**解决**：
```bash
xcopy /E /I /Y "F:\social-auto-upload-main\third_party" "social_upload\third_party"
```

### 问题2：登录超时

**原因**：200秒内未扫码或网络问题

**解决**：重新点击"添加账号"

### 问题3：Cookie失效

**原因**：长时间未使用或平台安全策略

**解决**：删除旧账号，重新添加

## 📚 后续开发

- [ ] 实现账号状态检测
- [ ] 实现账号Cookie刷新
- [ ] 集成视频发布功能
- [ ] 添加批量发布功能

