# 离线日语朗读

「悄悄话」保持原有三种模式和中文历史。勾选朗读后，普通回复、智能回复和本地模型回复共用同一个语音入口。记忆、私人待办、文件整理报告和 DSH 任务不自动朗读。听写仍是 Windows 本机普通话识别。

## 使用

将可信的完整 `voice-ja` 放在 `main.py` 或桌宠 EXE 旁，重启。到「个性设置 → 朗读音色」试听并选自动或 CPU，再在「悄悄话」勾选「日语朗读」。全新含包安装默认开启，旧手帐保留原有开关。系统中文可以随时切回。移动或移除语音包前先退出桌宠。

「个性设置 → 朗读回复与互动」控制聊天和动作语音。关闭「对话气泡」仍可朗读。完整版预置 294 段日语语音，覆盖 43 组互动与主动对话中的 262 句。连点同类动作会合并，连续动作按顺序播放，最多保留两句、每句等待不超过 7 秒。全局勿扰、听写、停止朗读都会阻止后续播报。DSH 仅使用固定状态台词，关闭「主动搭话」可让这些提示静音。

日语由本机生成，无需另外安装 VoiceStudio。语音包面向 Windows 10 1903 及之后的 Windows x64 系统。常用台词使用配套音频，未命中的中文回复由本机 OPUS-MT 翻译，再由 OmniVoice 按句合成。自动模式优先使用支持 Vulkan 的独立显卡。首次处理新句子可能需几十秒，CPU 较慢。遇到显卡兼容问题可切换至 CPU。两分钟没有请求会释放模型。音色是 AI 合成，和官方配音无关。译文、人名、数字和长句发音可能有误，重要信息以屏幕原文为准。

本仓库不含音色、录音、语音模型权重或可执行语音引擎。请只用有权使用的音源。无需将聊天记录、音频、密钥或个人配置提交到 GitHub。

## 接口与构建

- Windows x64、Python 3.14。单独的构建环境可使用 `numpy==2.5.4`、`CTranslate2==4.9.5`、`sentencepiece==0.2.3` 和 `PyInstaller==6.22.3`。运行 `python -m PyInstaller --distpath build/voice-runtime voice/ElainaSpeech.spec`。把生成的 `voice-ja` 目录复制到桌宠旁，补齐下列文件。普通桌宠开发和单元测试不需要这些依赖。
- `engine` 使用 [audio.cpp 0.9.10-preview](https://github.com/0xShug0/audio.cpp/releases/tag/v0.9.10-preview) Windows x64 Vulkan portable **lib** 包的 libs 目录 DLL，ABI 0.8。翻译使用 CPU。检查来源、校验值和组件许可。
- `omnivoice.gguf` 使用 [OmniVoice Q8_0](https://huggingface.co/audio-cpp/audio.cpp-gguf/tree/0dc9c9307387635eb7731ae879671026c6994824/OmniVoice-GGUF) 的单文件 GGUF。上游 [k2-fsa/OmniVoice](https://huggingface.co/k2-fsa/OmniVoice) 标注 CC BY-NC，遵守非商业限制。
- `translation` 放置 [OPUS-MT zh-ja](https://huggingface.co/Helsinki-NLP/opus-mt-tc-big-zh-ja/tree/a197089b5eccabf27d94305e56d937b2bf009e83) 的 CTranslate2 int8 导出文件 `model.bin`、`config.json`、`shared_vocabulary.json` 和原始 `source.spm`。导出使用单独的 Python 3.11 环境与 CTranslate2 4.4 的 TransformersConverter。模型的中文 SentencePiece 和日文词表使用不同字符串，编码时按数字索引映射。
- `sample.wav` 是有许可的干净日语合成样音，单声道 24000 Hz、PCM 16 位、1 至 20 秒。`sample.txt` 为相应的 UTF-8 日语原文。请勿加入原始录音、VoiceStudio 数据库、私密配置或无关提示音。
- 可选的 `phrases` 为同规格的常用台词 WAV。文件名由 `src.japanese_voice.phrase_file` 计算。无预制音频时，程序会合成 `src/voice_lines.py` 指定的日语台词。其他中文文本本机翻译后合成。
- 主程序启动语音工作进程前比对运行代码指纹。若自行构建了引擎，审核全部可执行文件和依赖后，在仓库根运行 `python -c "from pathlib import Path; from src.voice_pack import runtime_digest; print(runtime_digest(Path('voice-ja')))"`。只为自己审核过的构建更新 `src/voice_pack.py` 中的 `APPROVED_RUNTIME`，重新构建桌宠。不要为来源不明的下载件更改校验值。
- 桌宠以匿名标准输入输出管道连接 `ElainaSpeech.exe --pipe`。每条请求是一行 UTF-8 JSON，含 language 和 text，最长 4096 字符。响应由 4 字节小端长度和单声道 24 kHz 有符号 16 位 PCM 组成。长度为零表示本轮结束，主程序每次写入一个换行请求下一段。命令行无聊天正文。取消后清空进程缓存，不在磁盘保留动态回复或音频。
