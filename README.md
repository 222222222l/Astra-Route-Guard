# Astra Route Guard 1.9.0 · 个人版

[main 主线](https://github.com/222222222l/Astra-Route-Guard/tree/main) 用于 Windows Codex 桌面端和个人 ChatGPT 登录。使用 Sub2API 内部 API 请下载 [company 支线](https://github.com/222222222l/Astra-Route-Guard/tree/company)。两个版本共用用户级安装位置，请在不同电脑或 Windows 用户上安装。

## 安装与升级

1. 准备 Windows x64、带 Tcl/Tk 的 Python 3.11 或更新版本、已登录 ChatGPT 的 Codex 桌面端。首次安装固定版音频 CLI 还需要 npm。默认安装路径需避免空格和命令行特殊字符。
2. 完全退出 Codex，下载 main 分支 ZIP 并完整解压。双击 **Install-Desktop.cmd**。它使用独立 Python 环境，安装依赖，并在缺失时通过 npm 安装 0.179.0 的 Windows x64 音频 CLI。不会替换桌面内核。可原位升级个人版 1.8.0。
3. 核对七项 trusted 后重新打开 Codex。日常任务仍在原来的聊天窗口提交。音频额度按实际服务计算。安装或修改规则本身不会提交在线探测。

个人版在临时只读线程通过固定的本机 CLI 和个人登录发出合成音频，预检使用 high 档，正式开发保持你选的推理档。独立探测和正式请求可能走不同后端。仅为能核实的 openai 提供商发送音频。未核实、明确改派、回显错误或音频拒绝都会停止受保护的操作。工具不会更改模型或切换到公司网关。

## 桌面设置

安装后双击桌面的 **Route Guard Settings**，也可以打开解压目录的 `Settings.cmd`。首次升级后完全退出 Codex 再打开一次。此后保存设置无需重启，面板也无需常驻。保存作用于下一回合，进行中的检查与熔断沿用本轮设置。

1. 左侧选择范围。**全局默认**对所有主会话提供基础设置。**新对话**只覆盖首次保存新对话规则后创建的会话。保留任意新对话规则时，编辑不会重置起点。全部恢复继承并保存后，下一次设置会重新计时。
2. 要单独设置某个聊天，在左侧按名称、项目文件夹或会话 ID 搜索。可显示归档，重名时用末尾 8 位区分。选择会话后，在右侧只改需要的档位。切换不同范围不会丢弃待保存的修改。
3. 按当前回合实际报告的推理强度选择检查方式，再按需设置重连和压缩复检。修改继承行的复检开关会将该行设为独立规则。批量设置会把两项复检恢复为开启。选择继承可撤销覆盖。
4. 看“实际使用”列核对结果，点击 **保存设置** 或按 Ctrl + S。总开关暂停时，包括关键标记和子代理在内的后续回合暂停检测，重新开启后恢复已有规则。

各档独立匹配，优先级从高到低为 **指定会话 → 新对话 → 全局默认 → 内置默认**。例如新对话的 XHigh 可以用双检，某个历史会话的 XHigh 可以只做指纹，未改过的 Persistent 继续只做音频。新对话判定优先使用 Codex 会话 UUIDv7 的创建时间，其他 ID 使用本地索引的创建时间。读不到时间时仅适用单独设置和全局规则。

| 方式 | 正常提交时的行为 |
| --- | --- |
| 关闭 | 跳过此档检测及关键标记，不沿用历史回执 |
| 仅监测 | 不主动探测，保留可见模型异常等拦截，允许手动标记 |
| 仅音频 | 先发合成音频，检查预期回显 |
| 仅指纹 | 在本回合收集三条数字序列并本地评分，疑似 6.2 时也不发音频 |
| 音频 + 指纹 | 先核对音频，再在本回合收集三条指纹 |

启用时，开头的 `【关键】` 指定本轮音频，`【关键】【指纹】` 指定本轮双检，优先于自动选择。子代理仍只在派发者明确标记时启用。设置针对 GPT-6.3 Astra 的本地主会话。界面列出可匹配的档位，实际可选项由 Codex 提供。未知档位默认仅监测，可在获得本轮元数据后补检。其他模型不自动发送探测，关键标记仍要求 6.3。关闭复检会让旧检查在对应事件后继续有效，建议重要任务保留两项复检。

面板只在本机读取会话索引的标题、项目、日期、模型、档位与标识等元数据，不打开聊天正文。设置保存在 `%LOCALAPPDATA%\CodexRouteGuard\desktop\detection.json`，仅含开关、规则、时间和会话标识摘要。面板不读取密钥或发送模型请求。文件损坏时请先备份并修复，钩子无法核对时会阻断受保护操作。列表为空时先刷新，确认使用了相同的 Codex 用户目录。

### 查看规则有没有生效

在目标会话运行 `python -X utf8 -B verify_turn.py`，工作目录不同时使用脚本绝对路径。查看 `policy.source` 的 thread、new、all、default、paused，以及 `policy.effort` 和 `policy.mode`。手动标记以 `audio.trigger` 为准。仅指纹的 `audio.status=disabled` 且 `total=0`，还需检查 `fingerprint.verdict=consistent`、后续工具及 `code=0`。仅监测返回 22，关闭返回 30，均不代表检测通过。旧进程没有 policy 字段时先重启 Codex。

## 未自定义时的默认行为

| 回合 | 默认行为 |
| --- | --- |
| 本地主会话选择 GPT-6.3 Astra + Persistent | 每个新回合自动发送一次合成音频，包括纯文字提问。无需标记 |
| 6.3 Astra 其他档位 | 平时只监测。在任务开头写 `【关键】` 启用音频 |
| 6.3 Astra 任意档位，开头写 `【关键】【指纹】` | 音频通过后，在正式回合收三条数字指纹。本轮音频证据复用一次，不因疑似 6.2 另发相同音频 |
| 派发子任务 | 由主智能体在子任务开头写同样的单标记或双标记。普通子任务不自动发送音频，不继承主回合放行 |
| 其他模型 | 平时不干预。请求关键保护时拦截 |

桌面插件已移除答题。音频会消耗额度，按次计费环境可能产生费用。探测使用本地生成的 1.2 秒、440 Hz、24 kHz 单声道 WAV 和固定回显要求，不读取麦克风，也不把项目文件或业务提示拼入探测消息。指纹会增加三次数字提交的生成和工具开销，评分在本地完成。

### 音频的证据边界

官方规格中，[GPT-6.3 Astra](https://developers.openai.com/api/docs/models/gpt-6.3-astra)接受音频，[GPT-6.2 Astra](https://developers.openai.com/api/docs/models/gpt-6.2-astra)不支持。[官方说明](https://developers.openai.com/api/docs/guides/audio-understanding#formats-and-limits)把目前 Responses API 的音频理解支持限定在 6.3 Astra。其他接口也有支持音频的型号，例如 [GPT-Audio](https://developers.openai.com/api/docs/models/gpt-audio)。[产品说明](https://help.openai.com/en/articles/6825453-chatgpt-release-notes)也说明了音频功能的开放范围会随客户端和账号变化。

一次通过只表明本次路径对携带音频的请求返回了预期结果。网关可能剥离音频后仅按文字回显，也可能把音频和后续文本分流。即使确实处理了音频，也无法为后续任务逐请求担保。拒绝、超时、格式或权限问题也不能单独用来判定降为 6.2。指纹反映当前回合的样本相似度，可能误判。两种方法都不能证明推理预算、账号连续性或开发质量。

### 重连、压缩与停止条件

- 正常在 `UserPromptSubmit` 同步预检，未通过时阻止提交。若提交时没有足够的回合元数据，后续才识别到 Persistent，则在首个受支持工具前补检并拒绝该次操作。未识别到模式或没有触发钩子的场景没有保护保证。
- 音频明确被拒、回显不符、配置无法验证、权限或额度异常时停止。探测本身只在识别到临时传输故障时等待 2 秒，再试 1 次。探测次数按插件尝试计，底层传输重连由客户端控制。
- 在受保护回合的任意阶段，识别到正式采样重试、断流或超时，或收到压缩完成事件时，撤销旧放行。仅网页工具超时或仅开始压缩不会触发。默认在下一次受支持工具前暂停，按该轮启用的项目复检。过期探测结果不予采用。
- 同一段连续断流合并。120 秒内第 1、2、3 次及以上波动从最近一次起分别等待 2、20、45 秒。网络复核每回合最多 6 组，未恢复到业务工具时最多连续 3 组。压缩不重置总预算。明确改派、模型不一致、取消、权限或额度异常等直接停止。
- 指纹模式下，初次检测未通过即停止。重连或压缩后评分不足最多补两组数字，退避 2、5 秒，冲突须连续两组独立命中。双检的评分重试沿用当前有效的音频。恢复时插件拒绝旧工具请求，提示检查工作区和外部回执后继续未完成的步骤。插件不重发业务命令。仍需为外部写入设计幂等保护。
- [Codex 请求钩子](https://learn.chatgpt.com/docs/hooks#premodelrequest-and-postmodelrequest)只提供诊断，无法阻止原生重连或向每条正式请求注入音频。工具拦截限受支持的调用。恢复阶段需要续做时，Stop 或 SubagentStop 最多提示一次。客户端已结束的回合无法由钩子重启。仅在派发事件带有子代理标识和子任务提示时才可验证该子回合。

### 如何读回执

在目标聊天中要求 Codex 运行核验脚本。自动保护用 `--require-persistent --save`，单标记用 `--save`，双标记用 `--require-fp --save`。命令只查本机记录，无额外模型请求。请核对以下字段。

- `scope=live`、`code=0`、`audio.status=accepted`、`guard.passed=2` 表示当前阶段音频已获预期回显，并且检查过后续工具。纯文字请求没有后续工具证据。旧版无音频回执的记录不能用于新版放行。
- `audio.trigger` 区分 persistent、marked 和 child_marked。`audio.stage` 为最新探测发生的钩子，`audio.attempts` 为这次尝试数，`audio.total` 为本轮累计尝试数。重连或压缩复核后 stage 通常为 PreToolUse。
- 默认 `fingerprint=null`。开启指纹时需额外核对 `fingerprint.n=3` 和 `fingerprint.verdict=consistent`。指纹子项中的 audio 仅表示分类器是否用到现有音频结果。音频检查结果看顶层 audio。
- `network_recovery.rechecks` 和 `merged` 记录网络复核组和合并次数。`post_compact.completed` 记录压缩完成次数。没有对应事件时这些记录可为空。
- `code=22` 表示仅监测，`21` 表示已熔断，其他非零值表示没有满足核验要求。实际后端和池账号仍为 unknown。


## 维护与复测

安装目录为 `%LOCALAPPDATA%\CodexRouteGuard\desktop`，升级时保存旧版回执、钩子和本地数据库备份。离线测试使用合成数据和临时工作目录，桌面回环测试使用模拟音频传输。独立 CLI 的传统手动菜单不会在桌面钩子中运行。

```powershell
python -B -X utf8 -m unittest -q
python -B -X utf8 hook_setup.py check
python -B -X utf8 desktop_fixture.py $env:CODEX_APP_RUNTIME_CLI_PATH --settings-only
```

- [Dubias](https://github.com/Ikaleio/dubias) 的 Python SDK 0.4.0 和 lmfpd-data 0.0.1797940686959 随仓库提供，授权见 [MIT 许可](LICENSE-Dubias.txt)。评分从本地 `v16/engine/offline` 读取，不请求指纹网站。[排名方法](https://lm.ikale.io/docs/principles/ranking/)和[数据说明](https://lm.ikale.io/docs/reference/data/)解释了置信度和留出集。
- `fixtures/` 只有公开留出集里标注为 6.2 Astra 和 6.3 Astra 的 xhigh、group-2、repeat 2 数字序列及要求数量。用于测试程序控制流程，不能据此估算实际识别准确率。
- 随附检测数据 shared_detector.bin 的 SHA-256 为 `3910a6041914fdcee18b55bbd7e210a1d59164087365d81e934023549a8b0a82`。安装脚本和检测引擎使用摘要校验。修改引擎后应重新审核实际变化并更新摘要。
