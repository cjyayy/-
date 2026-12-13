# 第三方组件与模型说明

本项目代码使用 MIT License（见 `LICENSE`）。

以下组件、模型和服务**不适用**本项目的 MIT License，请以各项目上游的许可证和服务条款为准。
本文档只做整理，不构成法律意见；发布或商用前请自行核对具体版本和许可证。

## 主要运行依赖

| 组件 | 用途 | 上游许可证（以上游为准） |
|---|---|---|
| Python | 运行时 | PSF License |
| faster-whisper | Whisper 推理 | MIT |
| CTranslate2 | 推理运行时 | MIT |
| sherpa-onnx | FireRed / Dolphin 等 | Apache-2.0 |
| ONNX Runtime | 推理运行时 | MIT |
| FFmpeg | 音视频处理 | LGPL-2.1+ / GPL（取决于构建） |
| PyAV | 媒体封装 | BSD-3-Clause |
| OpenCV | 图像处理 | Apache-2.0 |
| RapidOCR | 硬字幕 OCR | Apache-2.0 |
| Pillow | 图像处理 | HPND |
| pywebview | 原生窗口 | BSD-3-Clause |
| pythonnet | .NET 互操作 | MIT |
| clr-loader | .NET 运行时加载 | MIT |
| PyAudioWPatch | WASAPI 回环采集 | MIT（以上游为准） |
| OpenCC | 简繁转换 | Apache-2.0 |
| yt-dlp | 在线视频下载 | Unlicense（以上游为准） |
| lux | 在线视频下载 | MIT |
| Inno Setup | Windows 安装包 | 上游自定义许可证 |

## 模型权重

模型权重**不随源码仓库分发**，由程序按需下载或由用户自行提供。

包括但不限于：

- Whisper / faster-whisper 模型
- SenseVoice
- FireRedASR2
- Dolphin
- MOSS
- 标点模型
- 说话人分离模型
- VITS / ZipVoice 等 TTS 模型
- LaMa 等图像修复模型
- 视觉理解模型

每个模型都有自己的许可证和使用限制。  
商用、再分发、二次训练前，请查看对应模型仓库的 LICENSE。

## 外部服务

以下能力需要用户自己配置账号或 Key，并遵守对应服务条款：

- OpenAI / DeepSeek / 硅基流动等大模型 API
- Ollama 本地服务
- 百度翻译
- 腾讯云翻译
- 阿里云翻译
- 讯飞翻译
- 有道翻译
- Azure Translator
- Google Cloud Translation
- DeepL
- DeepLX
- MyMemory

本项目不内置任何付费 Key，也不对第三方服务的可用性、价格、内容审查或数据处理负责。

## 系统组件

- Microsoft Edge WebView2 Runtime：受 Microsoft 软件许可条款约束。
- Windows 系统组件、字体、驱动：受各自许可证约束。

## 分发提醒

如果你分发本项目的安装包或便携版，请同时保留：

- 本项目 `LICENSE`
- 本说明文件
- 所用 FFmpeg 构建对应的许可证文本
- 其他随包分发的第三方组件许可证

如果只分发源码，模型权重和第三方二进制不会随仓库提供，但仍需遵守你自行下载/使用的组件许可证。
