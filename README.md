<div align="center">

<img src="docs/banner.svg" width="100%" alt="字幕工坊 · SubStudio">

# 字幕工坊 · SubStudio

**Windows 本地字幕工作站：识别 → 翻译 → 校对 → 导出，一条流水线做完。**

[![Windows 10/11](https://img.shields.io/badge/Windows-10%20%2F%2011-0078D4?logo=windows&logoColor=white)](#系统要求)
[![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)](#从源码运行)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](#许可证)
[![Local first](https://img.shields.io/badge/Local--first-no%20account-14b8a6)](#隐私与数据)
[![No subscription](https://img.shields.io/badge/No%20subscription-own%20your%20workflow-0f172a)](#为什么是字幕工坊)

不需要登录 · 不上传项目 · 模型按需下载 · 单机单用户

</div>

---

## 下载

> 把下面链接中的 `你的用户名/SubStudio` 换成实际 GitHub 仓库地址。

| 方式 | 适合 | 说明 |
|---|---|---|
| **[Windows 安装包](../../releases/latest)** | 普通用户，推荐 | 安装后自带 Whisper tiny，可直接试用 |
| **[Windows 便携版](../../releases/latest)** | 不想安装 | 解压后双击 `启动字幕工坊.bat` |
| **[源码](../../releases/latest)** | 开发者 | 需要 Python 3.12，不含模型/运行时 |

安装包和便携版已经包含：

- 完整的 Python / WebView2 运行外壳；
- ffmpeg；
- Whisper tiny（约 75MB，安装后即可试跑）；
- 安装包还包含许可证和第三方说明。

更好的模型（SenseVoice、FireRedASR2、MOSS、large-v3-turbo 等）在软件内按需下载。

> 当前 GitHub Actions 构建的安装包未签名，Windows 可能提示“未知发布者”。  
> 选择“更多信息 → 仍要运行”即可。正式代码签名证书尚未配置。

---

## 目录

- [下载](#下载)
- [为什么是字幕工坊](#为什么是字幕工坊)
- [功能总览](#功能总览)
- [界面预览](#界面预览)
- [快速开始](#快速开始)
- [第一次做视频](#第一次做视频)
- [模型管理](#模型管理)
- [翻译服务](#翻译服务)
- [批量处理](#批量处理)
- [实时字幕](#实时字幕)
- [在线视频下载](#在线视频下载)
- [隐私与数据](#隐私与数据)
- [架构与技术栈](#架构与技术栈)
- [项目结构](#项目结构)
- [从源码运行](#从源码运行)
- [构建与打包](#构建与打包)
- [常见问题](#常见问题)
- [已知限制](#已知限制)
- [后续更新计划](#后续更新计划)
- [参与贡献](#参与贡献)
- [反馈与支持](#反馈与支持)
- [许可证](#许可证)

---

## 为什么是字幕工坊

大部分字幕工具解决的是“把声音变成文字”。  
字幕工坊关注的是“把一条视频完整做完，并且做得可控”。

| 你真正会遇到的问题 | 字幕工坊的做法 |
|---|---|
| 云服务要登录、要上传视频 | 默认本地运行；识别和渲染都在本机完成 |
| 一个模型不够用 | Whisper / SenseVoice / FireRedASR2 / Dolphin / MOSS 多引擎 |
| 长视频不知道做到哪了 | 每个视频独立状态、进度、阶段、预计时间 |
| 批量处理一刀切 | 区分已处理 / 未处理 / 处理中 / 已导出 |
| 翻译接口不好换 | OpenAI 兼容、Ollama、国内外云翻译随时切换 |
| 字幕改完还要找工具压制 | 内置字幕样式、渲染、软字幕封装、配音 |
| 关窗口后任务状态混乱 | 原生窗口关闭选择；退出任务明确标记失败 |
| 模型下载中断要从头来 | 模型下载可中断、继续、取消并清理 |
| 在线视频还要另找工具 | 按需下载 yt-dlp / lux，B 站、YouTube、VK 等链接直接下 |

一句话：

> **不用把素材传到别人服务器，也能把字幕从头做到成片。**

---

## 功能总览

### 语音识别

- **Whisper / faster-whisper**：多语言，支持 CUDA；turbo 版本适合显卡。
- **SenseVoice**：中文、英文、日文、韩文、粤语，CPU 也很快。
- **FireRedASR2**：中/英/粤质量优先，适合中文内容。
- **Dolphin**：多语种、方言，轻量 CPU 引擎。
- **MOSS 0.9B**：可选的本地大模型识别，支持说话人分离。
- 说话人分离与字幕分轨（默认关闭；需在模型管理下载约 43 MB 模型后开启）。
- 识别提示词、术语热词、Skill。
- 自动语言检测；也可手动指定源语言。

### 字幕与翻译

- 双语字幕 / 单语字幕。
- 字幕时间轴编辑、断句、合并、拆分。
- 手动修改原文与译文，撤销 / 重做。
- 低置信、过长、语速过快、未翻译等异常筛出。
- AI 校对：先出 diff，确认后再写入。
- 批量替换、术语表、翻译记忆。
- 翻译提示词 / Skill。
- 回译自检（可选）。
- 字幕样式：字体、字号、颜色、描边、位置、双语布局。
- 硬字幕成片、软字幕 MKV、字幕文件导出。
- 可选本地 TTS 配音与声音克隆。

### 视频项目与批处理

- 项目可包含多个视频（多集、多 P、多素材）。
- 单个视频独立设置，可覆盖项目默认设置。
- 批量重新翻译。
- 批量重新生成。
- 批量导出视频。
- 批量处理 / 导出可暂停、继续、取消；单个视频也可在任务页、项目列表或队列里暂停/继续。
- 已处理、未处理、处理中、已导出明确区分。
- 已导出的视频在批量导出时单独提示，可选择是否重新导出。
- 成片导出状态独立显示，不把“已完成”与“已导出”混在一起。

### 实时字幕

- 捕获系统声音（扬声器 / 耳机）或麦克风。
- Windows WASAPI loopback。
- 实时转录 / 实时翻译。
- 桌面字幕悬浮窗。
- 历史字幕导出。
- 适合直播、会议、网课、游戏、口述。

### 在线视频

- yt-dlp + lux 双引擎。
- B 站、YouTube、VK、抖音、小红书等链接。
- 可选清晰度：最佳 / 1080p / 720p / 仅音频。
- 浏览器 Cookie 或 cookies.txt。
- 下载完成自动创建项目。
- 可跳过识别，直接读取官方字幕。

### 本机能力

- 模型管理：下载 / 中断 / 继续 / 取消清理 / 卸载。
- GPU 加速包：cuBLAS + cuDNN 一键安装 / 卸载。
- 本地 HTTP 服务，网页界面。
- 原生 WebView2 窗口（Windows）。
- 托盘运行；关闭窗口不丢失后台任务。
- AI 助手：本地 Ollama 或 OpenAI 兼容接口。
- 画面理解：可选视觉模型，分析当前画面 / 总结内容。

---

## 界面预览

### 工作台

![字幕工坊工作台](docs/screenshots/overview.png)

### 字幕审核

![字幕审核](docs/screenshots/review.png)

> 截图中的项目是内置演示项目，不包含任何真实用户数据。

---

## 快速开始

### 方式一：安装包（推荐普通用户）

从 GitHub Releases 下载：

```text
SubStudio-Setup-x.y.z.exe
```

当前发布包由 GitHub Actions 构建，**未做代码签名**。  
Windows 可能提示“未知发布者”，选择“更多信息 → 仍要运行”即可。

安装后：

```text
安装包已自带 Whisper tiny
→ 可直接新建项目试用

想要更好效果：
设置 → 视频项目配置 → 语音识别 → 模型管理
→ 下载基础模型
```

### 方式二：便携版

下载：

```text
SubStudio-portable.zip
```

解压到普通目录，例如：

```text
D:\SubStudio
```

双击：

```text
启动字幕工坊.bat
```

便携版不写注册表，项目数据在程序目录的 `data/`。

### 方式三：源码运行

```powershell
git clone https://github.com/cjyayy/-.git
cd substudio

python -m venv .venv
.venv\Scripts\activate

pip install -r requirements.txt
python main.py
```

程序会启动本地服务并打开原生窗口。  
默认地址：

```text
http://127.0.0.1:55410/
```

没有登录，没有账号。

---

## 第一次做视频

```text
新建项目
→ 选择视频 / 拖入视频 / 粘贴链接
→ 添加视频
→ 回到项目
→ 点视频标题或「开始」
→ 处理完成
→ 打开字幕 / 审核
→ 修改字幕
→ 生成视频
```

关键点：

- 添加视频后**不会自动开始处理**。
- 未处理的视频没有「字幕」按钮。
- 已处理的视频，点标题和点「字幕」效果一致，都进入审核页。
- 只有带字幕的视频才能导出成片。

### 第一次使用模型

Release 的安装包 / 便携版已经自带 **Whisper tiny**，安装或解压后可以直接试跑。

如果想要更好的识别质量：

```text
设置 → 视频项目配置 → 语音识别 → 模型管理
→ 下载基础模型
```

基础组合约 550 MB：

- SenseVoice：基础语音识别
- 标点模型
- 说话人分离模型

源码版不包含模型，需要自行下载。

---

## 模型管理

| 模型 | 约大小 | 适合 | 设备 |
|---|---:|---|---|
| Whisper tiny | 75 MB | 快速试跑 | CPU / GPU |
| Whisper base | 145 MB | 轻量 | CPU / GPU |
| Whisper small | 484 MB | 均衡 | CPU / GPU |
| Whisper medium | 1530 MB | 更准 | CPU / GPU |
| Whisper large-v3 | 3090 MB | 质量优先 | 建议 GPU |
| Whisper large-v3-turbo | 1620 MB | 速度 + 质量 | 建议 GPU |
| SenseVoice | 228 MB | 中/日/韩/粤 | CPU |
| FireRedASR2 | 1177 MB | 中/英/粤质量 | CPU |
| Dolphin | 100 MB | 多语种/方言 | CPU |
| 标点模型 | 281 MB | FireRed / Dolphin 补标点 | CPU |
| 说话人分离 | 43 MB | 分轨 | CPU |
| MOSS 0.9B | 941 MB | 本地大模型 + 说话人 | GPU / Vulkan |
| GPU 加速包 | 约 1.2 GB | cuBLAS + cuDNN | NVIDIA |

### 下载行为

- 下载中可以中断；
- 中断后可以继续，保留已下载部分；
- 取消并清理会删除半截文件；
- 已安装模型可以卸载；
- 卸载前会确认；
- 下载任务和模型状态在界面中明确显示。

模型权重不随源码仓库分发。  
Release 的安装包 / 便携版会带 Whisper tiny；其他模型由程序按需下载。

---

## 翻译服务

### 大模型 / 本地模型

| 服务 | 说明 |
|---|---|
| OpenAI 兼容 | DeepSeek、硅基流动、OpenAI、LM Studio、vLLM 等 |
| Ollama | 本地模型，可离线 |
| 豆包 / 火山方舟 | 填 Endpoint ID |
| 通义千问 / DashScope | OpenAI 兼容 |
| Google Gemini | OpenAI 兼容接口 |

### 云厂商机翻

百度、腾讯云、阿里云、讯飞、**有道**、Azure、Google Cloud、DeepL、DeepLX。

### 免费接口

无需 Key 即可使用：

- **MyMemory**：公共接口，适合试玩和兜底；
- **Google 免费**：Google 移动端网页接口，需要能访问 Google，失败会自动回退微软；
- **微软免费**：Edge 免认证接口，通常国内可直连，失败会自动回退 Google。

免费接口是逐句机翻，可能限流、漏条，不保证长期稳定；重要项目建议使用大模型或云厂商 API。

### 翻译能力

- 字幕上下文批量翻译；
- 术语表；
- 翻译记忆；
- 翻译提示词 / Skill；
- 批量重新翻译；
- 回译自检；
- AI 润色 / 校对（先 diff，后写入）；
- 支持自定义外部翻译 runner。

> 云厂商和大模型接口需要你自己的 Key；本项目不内置任何付费 Key。

---

## 批量处理

在项目页勾选多个视频后，底部会出现：

```text
重新翻译    重新生成    导出视频    取消处理
```

顶部还提供：

```text
暂停批量    批量导出    批量处理
```

会明确区分：

```text
已处理    未处理    处理中    已导出
```

### 重新翻译

只处理已经有字幕的视频。  
未处理、处理中的视频会跳过，并在确认框中写清楚数量。

### 重新生成

已处理的视频会清空原字幕重新识别；  
未处理的视频会直接开始处理；  
处理中的视频跳过。

### 批量导出

- 只导出有字幕的视频；
- 显示预计时间；
- 显示有多少已经导出；
- 可选择是否重新导出已导出的视频；
- 支持单个视频暂停 / 继续 / 取消；
- 暂停后会在当前安全检查点停住，继续时保留进度；长视频的语音识别/说话人分离等阶段可能需要等到下一个进度点才真正停住。

### 退出时的任务状态

选择退出时，如果还有任务：

```text
还有 N 个任务正在处理中。

退出会中断这些任务，并把它们标记为失败。

[仍然退出]  [最小化到托盘]  [取消]
```

退出后：

```text
状态：失败
阶段：已退出
错误：程序已退出，任务中断；可重新处理
```

不会在后台继续跑，也不会显示成“已完成”。

---

## 实时字幕

```text
实时字幕 → 选择音频来源
→ 系统声音 / 麦克风
→ 开始
```

支持：

- 系统声音回环；
- 麦克风；
- 实时翻译；
- 字幕悬浮窗；
- 历史字幕导出；
- 字幕字体、字号、颜色、位置。

适合直播、会议、网课、游戏、口述。

---

## 在线视频下载

支持 yt-dlp 和 lux。

常见链接：

```text
B 站、YouTube、VK、抖音、小红书、Twitter/X 等
```

公开视频通常只需要链接。  
私有 / 好友可见 / 需要登录的视频，需要浏览器 Cookie 或 cookies.txt。

```text
不要把自己的 cookies.txt 发给别人。
```

VK 示例：

```text
https://vk.com/video-123456789_456239017
https://vkvideo.ru/video-...
```

公开 VK 视频不需要额外 API Key。  
需要登录的 VK 视频，用 Edge/Chrome 登录后选浏览器 Cookie。

---

## 隐私与数据

- 不需要注册、登录、手机号、邮箱。
- 项目文件、字幕、成片、模型默认都在本机。
- 不上传项目数据。
- 不内置遥测。
- API Key 只保存在本机 `data/settings.json`。
- 模型权重从公开镜像下载，遵循各自许可证。
- 只有你主动使用在线翻译 / 大模型 / 在线视频下载时，才会访问对应网络服务。

默认数据目录：

```text
安装版：程序目录\data
便携版：程序目录\data
源码版：仓库目录\data
```

建议备份：

```text
data\projects
data\substudio.db
data\settings.json
```

---

## 架构与技术栈

```mermaid
flowchart LR
    UI[Web UI / 原生 WebView2] --> API[Python HTTP API]
    API --> DB[(SQLite WAL)]
    API --> ASR[ASR Engines]
    API --> TR[Translation Providers]
    API --> RENDER[FFmpeg Render]
    API --> LIVE[Live Audio]
    ASR --> MODELS[(Local Models)]
    TR --> LOCAL[Ollama]
    TR --> CLOUD[Cloud APIs]
    RENDER --> OUT[(MP4 / MKV / SRT)]
    LIVE --> OVERLAY[Desktop Overlay]
```

| 层 | 技术 |
|---|---|
| 桌面窗口 | pywebview + WebView2（Windows） |
| 前端 | 原生 HTML / CSS / JavaScript SPA |
| 后端 | Python 3.12 标准库 `ThreadingHTTPServer` |
| 数据 | SQLite WAL |
| 识别 | faster-whisper / ctranslate2 / sherpa-onnx / MOSS |
| 媒体 | ffmpeg |
| 打包 | PyInstaller onedir + Inno Setup |
| 实时音频 | WASAPI loopback + PyAudioWPatch |
| OCR | RapidOCR |
| 字幕擦除 | LaMa inpainting（可选） |

本地 HTTP API 主要供内置前端使用，接口不是稳定公共 API；二次开发请阅读 `app/server.py`。

---

## 项目结构

```text
substudio/
├─ app/                 Python 后端
│  ├─ server.py         HTTP API
│  ├─ pipeline.py       识别 / 翻译 / 渲染流水线
│  ├─ asr.py            Whisper / faster-whisper
│  ├─ asr_sense.py      SenseVoice
│  ├─ asr_ext.py        FireRed / Dolphin / 标点
│  ├─ asr_moss.py       MOSS runner
│  ├─ translate.py      翻译服务
│  ├─ subtitle.py       字幕解析 / 断句
│  ├─ render.py         成片渲染
│  ├─ live.py           实时字幕
│  ├─ ui_host.py        原生 WebView2 窗口
│  ├─ tray.py           系统托盘
│  └─ close_ui.py       关闭确认窗口
├─ web/                 前端
├─ docs/                README 图片
├─ main.py              启动入口
├─ build.py             PyInstaller 构建
├─ requirements.txt     运行依赖
└─ data/                运行时生成（不要提交）
```

---

## 从源码运行

### 系统要求

- Windows 10 / 11 64 位
- Python 3.12
- 可选：NVIDIA 显卡（CUDA）
- WebView2 Runtime（Windows 10/11 一般已自带）

### 安装依赖

```powershell
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```

### 启动

```powershell
python main.py
```

如果 WebView2 不可用，程序会回退到 Edge/Chrome 窗口。

### 外部工具

源码仓库不包含：

- 模型权重；
- ffmpeg；
- yt-dlp；
- lux；
- 安装包；
- 用户数据。

ffmpeg 可通过 `imageio-ffmpeg` 安装，或放到 `data/bin/`。  
yt-dlp / lux 缺失时，程序会在在线视频页面提示下载。

---

## 构建与打包

依赖安装完成后：

```powershell
python build.py
```

输出：

```text
dist/SubStudio/SubStudio.exe
```

构建脚本使用 PyInstaller onedir，并收集：

- faster-whisper / ctranslate2；
- onnxruntime / sherpa-onnx；
- RapidOCR / OpenCV / Pillow；
- WebView2 / pywebview / pythonnet；
- 前端静态文件。

安装包使用 Inno Setup，脚本在 `installer/SubStudio.iss` 中维护。

### 签名说明

当前 GitHub Actions 构建的发布包**未做代码签名**。  
Windows SmartScreen 可能提示“未知发布者”，选择“更多信息 → 仍要运行”即可。  
要从根本上消除提示，需要配置正式的代码签名证书。

---

## 常见问题

<details>
<summary><b>第一次打开没有模型，能做什么？</b></summary>

Release 安装包已经自带 tiny，可以直接试；源码版可以先下载 Whisper tiny（75 MB），或下载基础组合（约 550 MB）。

</details>

<details>
<summary><b>必须登录吗？</b></summary>

不。单机版没有账号、登录、手机号。

</details>

<details>
<summary><b>没有 NVIDIA 显卡能用吗？</b></summary>

可以。Whisper / SenseVoice / FireRed / Dolphin 都支持 CPU，只是速度不同。

</details>

<details>
<summary><b>关闭窗口后任务会停吗？</b></summary>

不会。选择「最小化到托盘」后后台继续跑；要退出请选择「退出字幕工坊」。

</details>

<details>
<summary><b>退出时正在处理的项目会怎样？</b></summary>

会中断，并标记为失败，错误信息为“程序已退出，任务中断；可重新处理”。

</details>

<details>
<summary><b>字幕和成片在哪里？</b></summary>

项目目录下的 `data/projects/<项目 ID>/`。  
界面里也有「打开输出文件夹」。

</details>

<details>
<summary><b>为什么安装包提示未知发布者？</b></summary>

发布包由 GitHub Actions 构建，当前未做代码签名。  
Windows 可能提示未知发布者，选择“仍要运行”即可。正式代码签名证书需要额外购买和配置。


</details>

<details>
<summary><b>支持 macOS / Linux 吗？</b></summary>

当前只支持 Windows。实时字幕依赖 Windows WASAPI，原生窗口依赖 WebView2。

</details>

<details>
<summary><b>可以商用吗？</b></summary>

代码许可证见下文；第三方模型、ffmpeg、yt-dlp、云翻译服务各自遵循其许可证和服务条款。商用前请逐项确认。

</details>

---

## 已知限制

- **仅 Windows**：实时字幕和原生窗口按 Windows 实现。
- **源码不带模型**：源码版需要自行下载；Release 安装包自带 Whisper tiny。
- **不自带付费 Key**：云翻译 / 大模型需要自己的账号。
- **不绕过 DRM**：付费、会员、DRM 视频不能下载。
- **在线平台会变化**：yt-dlp / lux 需要保持更新。
- **MOSS 为可选组件**：完整版包含运行时，简略版不包含。
- **字幕质量取决于模型和素材**：方言、强背景音乐、多人重叠说话仍可能需要人工校对。
- **安装包未签名**：不是商业代码签名证书，SmartScreen 可能提示。

---

## 后续更新计划

完整路线图见 [`ROADMAP.md`](ROADMAP.md)。

| 方向 | 目标 | 状态 |
|---|---|---|
| **① 团队协作版** | 局域网多人共享项目、任务、审核和权限 | 规划中 |
| **② Android 版** | 手机查看项目、审核字幕、上传素材、控制任务 | 规划中 |
| **③ macOS / Linux 版** | 先服务端 + 浏览器，再补原生窗口和安装包 | 规划中 |

推进顺序：

```text
团队协作版
→ Android 配套客户端
→ macOS / Linux
```

原则：

- 单机模式永远保留；
- 不强制登录、不强制上云；
- 先把 Windows 单机版做稳，再扩展多人、多平台；
- 不承诺具体日期，按实际测试反馈推进。

---

## 参与贡献

欢迎：

- 提交可复现的 Bug；
- 提交识别 / 翻译 / 字幕时间轴相关的改进；
- 补充模型适配；
- 改进文档和使用说明；
- 提交 Pull Request。

提交 Bug 时请附：

```text
Windows 版本
显卡型号
使用的模型 / 翻译服务
复现步骤
日志（data/logs/app.log）
是否可复现
```

请不要在 Issue 中粘贴 API Key、Cookie、cookies.txt 或私人视频。

---

## 反馈与支持

### QQ 测试群

```text
760779355
```

欢迎加入测试群反馈 Bug、提出建议、交流使用问题。  
加群建议备注：`字幕工坊`

也可以在 GitHub 提 Issue：

https://github.com/cjyayy/-/issues

提交问题时请附：

```text
Windows 版本
是否使用 GPU
使用的模型 / 翻译服务
复现步骤
日志（data/logs/app.log）
```

请不要发送 API Key、Cookie、私人视频或含个人信息的字幕文件。

### 打赏支持

如果字幕工坊帮你省了时间，欢迎请作者喝杯咖啡。  
打赏完全自愿，不影响软件功能、更新和开源许可。

| 微信 | 支付宝 |
|:---:|:---:|
| <img src="docs/donate.png" width="260" alt="微信赞赏码"> | <img src="docs/alipay.jpg" width="260" alt="支付宝赞赏码"> |

更多说明见 [`SUPPORT.md`](SUPPORT.md)。

---

## 许可证

本项目代码采用 **MIT License**。

```text
MIT License
Copyright (c) 2026 SubStudio contributors
```

完整文本见 [`LICENSE`](LICENSE)。

这意味着你可以自由使用、修改、分发、商用和闭源分发本项目代码，但需要保留版权声明和许可证文本。

### 第三方组件与模型

MIT License **只覆盖本项目代码**，不覆盖：

- Whisper / SenseVoice / FireRedASR2 / Dolphin / MOSS 等模型权重；
- FFmpeg、yt-dlp、lux、pywebview、RapidOCR 等第三方组件；
- 百度、腾讯、阿里、讯飞、有道、Azure、Google、DeepL 等外部服务。

模型权重不随源码仓库分发。  
第三方组件和模型分别遵循其上游许可证；详见 [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md)。

商用、再分发或二次训练前，请自行核对对应模型和组件的许可证。


---

## 致谢

- [faster-whisper](https://github.com/SYSTRAN/faster-whisper)
- [CTranslate2](https://github.com/OpenNMT/CTranslate2)
- [sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx)
- [FFmpeg](https://ffmpeg.org/)
- [yt-dlp](https://github.com/yt-dlp/yt-dlp)
- [lux](https://github.com/iawia002/lux)
- [pywebview](https://pywebview.flowrl.com/)
- [RapidOCR](https://github.com/RapidAI/RapidOCR)
- 以及所有模型作者和开源社区

---

<div align="center">

**字幕工坊 · SubStudio**

把时间花在字幕上，而不是工具上。

</div>
