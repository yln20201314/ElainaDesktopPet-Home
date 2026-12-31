# 伊蕾娜桌宠 · 旅行手帐

<img align="right" src="assets/elaina/idle/001.png" width="158" alt="伊蕾娜桌宠待机画面">

Windows x64 · v2.3.1 · 非官方同人项目

桌宠开发 **[@yln20201314](https://github.com/yln20201314)** ｜ [B 站 UID 1736824114](https://space.bilibili.com/1736824114) ｜ 抖音号 `yln201314999`

**非商业源码公开** · [使用许可](LICENSE) · [操作与隐私说明](GUIDE.md) · [署名与素材说明](CREDITS.txt)

这是一款带旅行手帐的 Windows 桌宠，支持陪伴互动、待办与专注计时、本机记忆、语音和可选的桌面 Agent。这里提供伊蕾娜桌宠 2.3.1 的源码和运行需要的 89 份素材。无需另找素材，也不需要 API Key 即可开始互动。

允许个人非商业使用、学习、修改，以及依照 GitHub 平台条款 Fork 并提交改进。请保留署名和许可，改版注明改动。未经许可禁止商用、收费代装、转售及另行分发。具体范围及例外见 [LICENSE](LICENSE)。本许可包含商业使用限制，不属于 OSI 开源许可。

## 2.3.1 更新

- 修复朗读时聊天区域变矮、最新回复被遮住的问题。上翻看聊天记录时，朗读栏变化会保留阅读位置。
- 所有互动菜单动作、左右键拖放、起飞与着陆、点心、换装和出游都可以朗读。关闭气泡仍能听到声音。到「个性设置」打开「朗读回复与互动」。
- 本次补齐了 43 组共 262 句气泡的日语译文。配套日语音频和模型仅随完整版提供。DSH 只会使用固定提示语，不朗读任务正文。

## 2.3.0 更新

- **中文聊天，日语朗读**。普通、智能和本地模式共用本机日语语音接口。可选语音包中的常用台词直接播放，新回复在本机翻译和合成。保留 Windows 中文朗读及普通话听写。角色声音为 AI 合成，非官方原声。
- **可选 DSH 插件**。支持 DeepSeek Harness 的思考、工具调用、等待确认、完成和失败提醒。普通聊天不转发。发送任务需要先在目标会话输入 `/elaina`，再到桌宠中检查并确认。详见[插件安装与使用](plugins/dsh-elaina-pet/README.md)。
- 这里保留原有 89 项运行素材，新增内容仅为源码、台词与说明。**仓库不提供合成音色、参考录音、模型或安装包**。无语音包也能运行完整桌宠及 DSH 插件。语音接口见[离线日语朗读](voice/README.md)。

## 下载和启动

1. 使用 Windows x64，准备好 [Python 3.14 x64](https://www.python.org/downloads/windows/)，确保终端能执行 `python`。
2. [下载完整源码 ZIP](https://github.com/yln20201314/ElainaDesktopPet-Home/archive/refs/heads/main.zip) 并完整解压，或用 Git 克隆本仓库。
3. 双击 `start.bat`。如果缺少 PySide6 6.12.0，按 Y 同意在项目内的 `.venv` 中联网安装依赖。完成后打开桌宠和手帐。已有对应环境时可离线启动。

只想双击 EXE 试用、电脑没有 Python，可直接查看下方的 [Windows 试用包](#作者发布的-windows-试用包)。

左键拖动，松开后自然下落。右键拖动，松开后留在原处。中键点桌宠打开旅行手帐，试试「添加待办 整理笔记，然后专注25分钟」。查看计划后再确认执行。

应用每次启动默认为普通模式。按 Alt + 6 进入对话，可以改用本机 Ollama 或自行填写云端 API Key。智能模式会把本次消息和部分上下文发送给所选服务。源码版的手帐、开机启动项、Windows 凭据名称和环境变量与作者试用包分开，详见[使用手册](GUIDE.md)。

DSH 默认关闭。使用 Node.js 运行 `node --test tests/dsh_events.test.mjs` 可离线检查插件。

## 开发与测试

在项目根目录打开 PowerShell，执行下列命令。若已有项目虚拟环境，可以跳过第一行。听写可选，编译听写组件和打包需要 Windows .NET Framework 4.x 与 System.Speech。中文听写和朗读需要对应的系统语音组件。

```powershell
python -m venv .venv
$env:Path = "$PWD\.venv\Scripts;$env:Path"
python -m pip install -r requirements-build.txt
python tools/build_voice.py
python main.py --self-test
python -m pytest -q --basetemp ".pytest-tmp-validation-$([guid]::NewGuid().ToString('N'))"
python main.py --panel
```

退出桌宠后运行 `.\build.bat` 即可构建，输出目录为 `dist/2.3.1/ElainaDesktopPetSource/`。要在本机验证 ZIP 和 MSI 的打包流程，还需安装 .NET SDK，运行 `dotnet tool install wix --tool-path build/publisher --version 4.0.6`，再运行 `.\build.bat release` 和 `python tools/audit_release.py`。第三方软件遵循[各自许可](licenses/NOTICE.txt)。

## 作者发布的 Windows 试用包

以下校验值仅适用于作者单独提供的伊蕾娜桌宠试用包。自行构建的版本有独立程序名和数据路径，文件校验值也会不同。

免安装包的下载入口会随宣传视频一起发布。请看 [B 站作者页](https://space.bilibili.com/1736824114) 对应视频的**置顶评论**，或在抖音搜索作者账号 `yln201314999`，查看对应的**视频简介**。关注自愿。普通模式离线可用，智能模式需自备 API Key，使用服务商的模型可能产生费用。

核对文件名和 SHA-256 后再解压。先退出旧版本，完整解压到新目录，保留 `_internal` 和 `voice-ja`，双击 `ElainaDesktopPet.exe`。作者原版未做 Windows Authenticode 签名。文件校验用于核对下载内容是否与作者记录一致，无法单独证明安全性或版权归属。

| 版本 | 文件名 | ZIP 的 SHA-256 |
| --- | --- | --- |
| 2.3.1（含日语语音包） | `ElainaDesktopPet-2.3.1-win-x64-JP.zip` | `28a2a5269cfa74e103c2aca5ec85c919f1dccea7296bea55a985e4fe9f73bcfc` |
| 2.3.0（历史记录） | `ElainaDesktopPet-2.3.0-win-x64-JP.zip` | `99c9c9a89328d62145d1de4c63656c138d25818e02c5bbda3c76f94e61fe93a8` |
| 2.2.2（历史记录） | `ElainaDesktopPet-2.2.2-win-x64.zip` | `7413b96009e46779f4664a40a076b3ad4cffa0710b9b7ec13c870d9c1ea40f2d` |
| 2.2.1（历史记录） | `ElainaDesktopPet-2.2.1-win-x64.zip` | `f174ad61ba9a2b01393b92d80fde7dfbe8597365695b6f0b157043d9b87e207a` |

在下载目录的 PowerShell 中可运行以下只读命令，比较完整的 64 位结果。

```powershell
(Get-FileHash -Algorithm SHA256 -LiteralPath '.\ElainaDesktopPet-2.3.1-win-x64-JP.zip').Hash
```

2.2.2 在手帐和托盘增加开发者署名，整合图片资源并在启动时核验。2.2.1 的旧分享已取消。该版随包文档中「未对外发布」是构建阶段的旧说明，曾创建试用分享。新说明不追溯改变旧版的许可。

## 署名与边界

本项目与《魔女之旅》原作方无隶属关系。角色、原画及第三方内容的权利归各自权利人。部分素材使用 AI 辅助生成或编辑，开发者只就依法有权许可的原创部分作出说明。请勿把他人改版冒充为上述账号的原版发布。欢迎转发本页。
