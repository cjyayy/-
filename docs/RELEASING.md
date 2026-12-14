# GitHub Release 发布清单

本文档给维护者使用。普通用户只需要看 README 的「下载」区。

---

## 一、发布前

### 1. 版本同步

需要同时修改：

```text
app/common.py          APP_VERSION
installer/SubStudio.iss  MyAppVersion（或由 ISCC /DMyAppVersion=... 传入）
README.md              版本说明（如果写了具体版本）
```

GitHub Actions 会从 tag 自动传入版本号：

```text
v1.27.9 → 1.27.9
```

### 2. 确认模型许可

Release 安装包默认带：

```text
data/models/fw-tiny
```

Whisper tiny 是 MIT 许可，可随安装包分发。

不要随意把 SenseVoice、FireRedASR2、MOSS、VibeVoice 等模型塞进安装包，除非已经核对该模型许可证允许再分发。

### 3. 本地自测

```powershell
python main.py --new
```

至少确认：

- 原生窗口能打开；
- 关闭按钮弹出退出/托盘选择；
- 有任务时最小化到托盘正常；
- 退出后任务状态为失败；
- 新装环境能直接用 Whisper tiny 识别；
- 字幕审核、生成视频正常；
- 在线视频页面能打开。

---

## 二、GitHub Actions 自动构建

工作流：

```text
.github/workflows/release.yml
```

触发方式：

```text
push tag v1.27.9
```

或者手动：

```text
Actions → Build Windows Release → Run workflow（必须填写 version，例如 1.27.10）
```

工作流会：

1. 安装 Python 3.12 与依赖；
2. 下载 Whisper tiny；
3. 运行 PyInstaller 构建 `SubStudio.exe`；
4. 安装 Inno Setup；
5. 构建安装包；
6. 构建便携版；
7. 生成源码 zip；
8. 生成 SHA256SUMS.txt；
9. 创建/更新 GitHub Release。

---

## 三、Release Assets

一次完整发布应包含：

```text
SubStudio-Setup-<version>.exe
SubStudio-<version>-portable.zip
SubStudio-<version>-src.zip
SHA256SUMS.txt
```

### Actions 构建的安装包是否签名？

默认 Actions 构建的安装包是**未签名**的。  
如果直接发布，Windows 会提示未知发布者。

当前发布流程**不**上传自签名证书/安装证书脚本，也不要把本地签名包和
CI 未签名包混在同一个 Release 里。若以后配置正式代码签名，再把签名步骤
接进 CI，并同步更新 README 的签名说明。

---

## 四、发布步骤

### 1. 提交并打 tag

```powershell
git add .
git commit -m "release: v1.27.9"
git tag v1.27.9
git push origin main --tags
```

### 2. 等工作流完成

打开：

```text
GitHub → Actions → Build Windows Release
```

确认：

- 安装包构建成功；
- 便携版构建成功；
- Release 已创建；
- 所有 assets 已上传。

### 3. 检查 Release 页面

确认文件：

```text
SubStudio-Setup-1.27.9.exe
SubStudio-1.27.9-portable.zip
SubStudio-1.27.9-src.zip
SHA256SUMS.txt
```

测试下载其中一个安装包，至少在一台干净 Windows 上安装一次。

### 4. 检查 README 下载链接

README 使用相对链接：

```text
../../releases/latest
```

在 GitHub 仓库首页会自动指向当前仓库的 Releases 页面。  
如果你改了仓库名、使用 GitHub Pages 或把 README 单独分发，请改成实际地址。

### 5. 发布后验证

- 下载 portable，解压，双击 bat；
- 下载 installer，安装，确认自带 tiny；
- 关闭窗口，选择退出/托盘；
- 有任务时最小化/退出；
- 检查项目数据未被覆盖。

---

## 五、不要提交到仓库

以下内容已经在 `.gitignore`：

```text
data/
models/
runtime/
dist/
build/
_build/
release/
*.db
settings.json
cookies.txt
*.exe
*.zip
```

模型、项目、数据库、Cookie、构建产物都不要进源码仓库。

---

## 六、常见失败

### Actions 找不到 ffmpeg

`build.py` 会自动从 `imageio_ffmpeg` 包补一份。  
如果失败，确认依赖里有：

```text
imageio-ffmpeg
```

### Inno Setup 找不到

工作流用 Chocolatey 安装：

```text
choco install innosetup --no-progress -y
```

### 安装包没有 tiny

检查工作流是否执行了：

```text
Download bundled Whisper tiny model
```

并确认：

```text
data/models/fw-tiny/model.bin
data/models/fw-tiny/.complete
```

### 安装包太大

当前带 tiny 的安装包会多约 75MB。  
如果 GitHub Release 资产超限，可以把模型拆成单独的 `model-pack.zip`，但这会让“安装后直接用”变差。

---

## 七、发布后的推荐文案

```text
字幕工坊 v1.27.9

Windows 本地字幕工作站。
安装包已带 Whisper tiny，安装后即可直接试用。
更多模型（SenseVoice / FireRedASR2 / MOSS / turbo）可在软件内下载。

下载：
- 安装包（推荐）
- 便携版
- 源码

注意：安装包由 CI 构建，当前未签名，Windows 可能提示未知发布者。
```
