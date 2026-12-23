# Astra Route Guard 1.8.1

**使用 Windows Codex 桌面端和公司 Sub2API 时，安装一次即可。** 日常直接在原来的聊天窗口提交工作。无需另开程序、执行预检、复制 API Key 或设置 `ASTRA_*`。默认只在 GPT-6.3 Astra + Persistent 的本地主回合自动执行合成音频预检。

## 公司版 1.8.1 兼容性修复

- 升级时完全退出公司电脑上的 Codex，下载最新私有仓库后运行 `Install-Desktop.cmd`。可从 1.8.0 原位升级。个人版保留 1.8.0 和原来的本地 CLI 通道。
- 公司桌面版和独立 Responses 预检已改用 [Responses 的内联音频格式](https://developers.openai.com/api/docs/guides/audio-understanding#send-a-recording-inline)，在 `input_audio` 项的 `audio_url` 字段传递 WAV 数据 URL。独立 [Chat Completions](https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create) 模式仍使用嵌套的 `input_audio.data` 和 `format`。没有自动切换协议、改换账号或增加请求次数。
- 旧版沿用了 Chat Completions 格式，严格的 Responses 网关可能返回缺少 `audio_url` 的 HTTP 400。新版将可识别的音频字段错误标为 `audio_format_error`，保持拦截。此时应检查接口和协议转换。单凭这一错误无法判定改派。
- 本地回环核对了两个 Codex 版本与公司版的合成音频字段和 WAV 原始字节。能核实客户端发送的内容，无法直接观测公司网关最终转发的内容。默认保护和指纹选项未变。

## 桌面端快速安装

1. 先确认公司允许使用本工具和用户级钩子。使用日常运行 Codex 的 Windows 用户，确保 Codex 已能通过公司网关正常工作。准备 Python 3.11 或更新版，本版在 Windows、Python 3.12 及桌面内核 0.179.0、0.180.0-alpha.5 上进行本地回环测试。
2. 下载私有仓库的 ZIP 并完整解压，或更新本地仓库。双击 **`Install-Desktop.cmd`**。脚本会在用户目录建立独立 Python 环境，使用本机 pip 来源安装依赖，运行离线网关自检，查找桌面内置 codex.exe，登记并核对七个钩子的信任摘要。全程不需要个人 ChatGPT 登录。
3. 安装结果应有七项 `trusted`。`Audio configuration` 可能为 `env`、`inline` 或 `api_file`，仅表示识别到了对应配置形式。`unavailable` 表示独立音频复核没有可安全使用的配置，受保护回合将停止。安装不测试真实密钥，也不发起在线推理。
4. 完全退出 Codex 后重新打开。选择 **GPT-6.3 Astra + Persistent**。在任意本地项目里直接提交需要使用工具的任务。首次可发送「只执行一次 Write-Output 'CHECK_OK' 并报告是否通过本轮保护，不修改项目」。需要正式证据时请参阅下方回合核验方法。

从 1.8.0、1.7.0 或支持的早期版本升级时，完全退出 Codex，再执行同一安装器。安装器保留其他钩子、模型和推理设置，只登记本工具的信任摘要。安装记录位于 %LOCALAPPDATA%\CodexRouteGuard\desktop\install.json。

## 哪些任务会发音频

| 回合 | 默认行为 |
| --- | --- |
| 本地主会话选择 GPT-6.3 Astra + Persistent | 每个新回合自动发送一次合成音频，包括纯文字提问。无需标记 |
| 6.3 Astra 其他档位 | 平时只监测。在任务开头写 `【关键】` 启用音频 |
| 6.3 Astra 任意档位，开头写 `【关键】【指纹】` | 音频通过后，在正式回合收三条数字指纹。本轮音频证据复用一次，不因疑似 6.2 另发相同音频 |
| 派发子任务 | 由主智能体在子任务开头写同样的单标记或双标记。普通子任务不自动发送音频，不继承主回合放行 |
| 其他模型 | 平时不干预。请求关键保护时拦截 |

桌面插件已移除答题。音频会消耗额度，按次计费环境可能产生费用。探测使用本地生成的 1.2 秒、440 Hz、24 kHz 单声道 WAV 和固定回显要求，不读取麦克风，也不把项目文件或业务提示拼入探测消息。显式指纹会增加三次数字提交的生成和工具开销，评分在本地完成。

### 为什么不能用音频证明模型身份

官方规格中，[GPT-6.3 Astra](https://developers.openai.com/api/docs/models/gpt-6.3-astra)接受音频，[GPT-6.2 Astra](https://developers.openai.com/api/docs/models/gpt-6.2-astra)不支持。[官方说明](https://developers.openai.com/api/docs/guides/audio-understanding#formats-and-limits)把目前 Responses API 的音频理解支持限定在 6.3 Astra。其他接口也有支持音频的型号，例如 [GPT-Audio](https://developers.openai.com/api/docs/models/gpt-audio)。[产品说明](https://help.openai.com/en/articles/6825453-chatgpt-release-notes)也说明了音频功能的开放范围会随客户端和账号变化。

一次通过只表明本次路径对携带音频的请求返回了预期结果。网关可能剥离音频后仅按文字回显，也可能把音频和后续文本分流。即使确实处理了音频，也无法为后续任务逐请求担保。拒绝、超时、格式或权限问题也不能单独用来判定降为 6.2。指纹反映当前回合的样本相似度，可能误判。两种方法都不能证明推理预算、账号连续性或开发质量。

### 重连、压缩与停止条件

- 正常在 `UserPromptSubmit` 同步预检，未通过时阻止提交。若提交时没有足够的回合元数据，后续才识别到 Persistent，则在首个受支持工具前补检并拒绝该次操作。未识别到模式或没有触发钩子的场景没有保护保证。
- 音频明确被拒、回显不符、配置无法验证、权限或额度异常时停止。探测本身只在识别到临时传输故障时等待 2 秒，再试 1 次。探测次数按插件尝试计，底层传输重连由客户端控制。
- 在受保护回合的任意阶段，识别到正式采样重试、断流或超时，或收到压缩完成事件时，撤销旧放行。仅网页工具超时或仅开始压缩不会触发。下一次受支持工具操作先暂停，重新进行音频检测。已启用指纹的回合还需重新收集三条样本。过期探测结果不予采用。
- 同一段连续断流合并。120 秒内第 1、2、3 次及以上波动从最近一次起分别等待 2、20、45 秒。网络复核每回合最多 6 组，未恢复到业务工具时最多连续 3 组。压缩不重置总预算。明确改派、模型不一致、取消、权限或额度异常等直接停止。
- 显式指纹模式下，初次检测未通过即停止。重连或压缩后评分不足最多补两组数字，退避 2、5 秒，冲突须连续两组独立命中。评分重试沿用当前有效的音频。恢复时插件拒绝旧工具请求，提示检查工作区和外部回执后继续未完成的步骤。插件不重发业务命令。仍需为外部写入设计幂等保护。
- [Codex 请求钩子](https://learn.chatgpt.com/docs/hooks#premodelrequest-and-postmodelrequest)只提供诊断，无法阻止原生重连或向每条正式请求注入音频。工具拦截限受支持的调用。恢复阶段需要续做时，Stop 或 SubagentStop 最多提示一次。客户端已结束的回合无法由钩子重启。仅在派发事件带有子代理标识和子任务提示时才可验证该子回合。

### 如何读回执

在目标聊天中要求 Codex 运行核验脚本。自动保护用 `--require-persistent --save`，单标记用 `--save`，双标记用 `--require-fp --save`。命令只查本机记录，无额外模型请求。请核对以下字段。

- `scope=live`、`code=0`、`audio.status=accepted`、`guard.passed=2` 表示当前阶段音频已获预期回显，并且检查过后续工具。纯文字请求没有后续工具证据。旧版无音频回执的记录不能用于新版放行。
- `audio.trigger` 区分 persistent、marked 和 child_marked。`audio.stage` 为最新探测发生的钩子，`audio.attempts` 为这次尝试数，`audio.total` 为本轮累计尝试数。重连或压缩复核后 stage 通常为 PreToolUse。
- 默认 `fingerprint=null`。显式指纹需额外核对 `fingerprint.n=3` 和 `fingerprint.verdict=consistent`。指纹子项中的 audio 仅表示分类器是否用到现有音频结果。主检查结果看顶层 audio。
- `network_recovery.rechecks` 和 `merged` 记录网络复核组和合并次数。`post_compact.completed` 记录压缩完成次数。没有对应事件时这些记录可为空。
- `code=22` 表示仅监测，`21` 表示已熔断，其他非零值表示没有满足核验要求。实际后端和池账号仍为 unknown。

## 公司网关的连接和边界

- 预检经当前绑定的 Responses 提供商独立发送，并核对型号字段、请求完成状态和回显。复用主会话的 session-id、thread-id 与 prompt_cache_key。标记的子任务使用父会话提示和自己的线程标识。遇到明确改派、模型字段冲突或无法核对时停止。
- [Sub2API 的故障转移实现](https://github.com/Wei-Shaw/sub2api/blob/54ca3c435980eafc2c1e26ef4753a512b2262b79/backend/internal/handler/openai_gateway_handler.go#L1166-L1268)允许在一定条件下更换上游账号。对于高风险变更，可要求网关对每个开发请求强制限定允许的上游模型，原账号不可用时拒绝自动换号，保留可与请求关联的脱敏调度记录。具体以公司部署为准。
- [Sub2API 的会话调度代码](https://github.com/Wei-Shaw/sub2api/blob/main/backend/internal/service/openai_gateway_scheduling.go#L123-L152)说明了会话提示的来源。不同部署的入口代理、粘性缓存、账号失效、配额或内部故障转移都可能改变分配。若能联系管理员，请让入口保留这些字段，确认同一 API 密钥和组的会话粘性，并在关键操作中按会话对照脱敏后的上游账号标识。更严格的保证需要网关在原账号不可用时返回失败，禁止在内部静默切换。
- 回环服务实测 0.179.0 和 0.180.0-alpha.5 均把 `persistent` 编码成 `reasoning.effort="disabled"`。早期版本的实现见 [Codex 对应版本源码](https://github.com/openai/codex/blob/rust-v0.179.0/codex-rs/protocol/src/openai_models/reasoning_effort.rs#L34-L37)。独立音频复核按当前会话元数据中的 `cli_version` 精确匹配这两个版本。其他版本或版本缺失时，Persistent 音频复核省略该字段，不推测相邻版本的行为。该编码本身不能证明降级或账号分配。

### 支持的公司配置

音频预检需要从 `CODEX_HOME/config.toml` 解析所选的 `model_provider` 和 `model_providers.<id>.base_url`。支持内联 profile、`env_key` 所指的环境变量、已配置的 `experimental_bearer_token`，以及 `requires_openai_auth = true` 配合文件式 API Key 的 `auth.json` 中 `OPENAI_API_KEY`。对内置 openai 提供商支持用户明确设置的 `openai_base_url`。不要为了本工具把系统密钥链里的密钥导出为文件。

安装记录仅绑定用户目录、提供商、网关地址和认证来源的摘要，不另存密钥。密钥可在原来源轮换。更换地址、提供商或认证来源后重新运行安装器。不会执行外部取密命令，不读取系统密钥链中的令牌，不使用个人 ChatGPT 登录回退。非回环明文 HTTP、地址重定向、独立 profile 文件、自定义鉴权头、项目级网关覆盖或无法匹配的会话，可能无法进行额外音频复核。此时受保护回合无法放行。环境变量需要对桌面进程可见。

**覆盖范围**为使用同一个 CODEX_HOME 的本地 Codex 客户端，可能包含共用配置的 CLI。网页版、不同 Windows 用户、远程工作节点与子代理不会自动继承本轮结论。安装会保留其他 hooks.json 条目，拒绝覆盖无法确认来源的安装或不兼容的内联钩子。个人版与公司版不要安装到同一个 CODEX_HOME。默认安装路径中的 Windows 用户名不能含空格或命令行特殊字符。

## 以下是可选的独立 API 预检

日常桌面使用可跳过本节。独立 API 客户端仅发送合成内容，不会接管其他程序。它使用自己的环境变量，不能替已打开的 Codex 会话做认证。

## 1. 独立运行 API 测试

建议 Python 3.12。以下命令在 PowerShell 中执行。私有仓库需要已获授权的 GitHub 账号。先在公司允许的环境中安装依赖。

```powershell
git clone https://github.com/222222222l/Astra-Route-Guard.git
Set-Location Astra-Route-Guard
python -m venv .venv
$py = (Resolve-Path .\.venv\Scripts\python.exe).Path
& $py -m pip install -r requirements.txt
& $py -X utf8 -B api_guard.py --self-test
```

自检使用公开数字样本、真实离线评分器和模拟 HTTP 响应。不会向公司或个人账号发请求。公司如有 Python 镜像或离线安装要求，请使用获准的依赖来源。

配置公司分配的 API 根地址，包含实际前缀，通常以 `/v1` 结尾。不要追加 `/responses` 或 `/chat/completions`。只在当前进程中设置密钥，不把密钥写在命令历史、仓库、报告或聊天里。PowerShell 示例使用密码输入框，客户端仍需在运行时读取进程环境变量。

```powershell
$env:ASTRA_BASE_URL = 'https://gateway.example.invalid/v1'
$env:ASTRA_API = 'responses'
$env:ASTRA_EFFORT = 'persistent'
$env:ASTRA_SESSION_ID = [guid]::NewGuid().ToString()
$env:ASTRA_API_KEY = [System.Net.NetworkCredential]::new('', (Read-Host '公司 API Key' -AsSecureString)).Password
try {
    & $py -X utf8 -B api_guard.py --save
    if ($LASTEXITCODE -ne 0) { throw '本组检查未通过，暂停后续任务' }
} finally {
    Remove-Item Env:ASTRA_API_KEY -ErrorAction SilentlyContinue
}
```

首次使用请替换示例地址。`--save` 只在本机 `receipts/` 写入摘要。默认只发送一次音频。加 --fingerprint 时，音频通过后再发三条指纹请求。出现显式异常会提前结束，不会重放业务请求、循环切换账号或自动向其他服务发送凭据。

| 环境变量 | 用途 |
| --- | --- |
| `ASTRA_BASE_URL` | 必填。只支持 HTTPS，回环地址可用 HTTP。拒绝 URL 中的用户名、密码和查询参数 |
| `ASTRA_API_KEY` | 必填。使用企业分配的 Bearer 密钥。无个人账号兜底 |
| `ASTRA_API` | 默认 `responses`，发送流式 Responses 请求。只有 Chat Completions 时设为 `chat`，使用非流式请求 |
| `ASTRA_EFFORT` | 默认 `persistent`。可选 `default` 省略推理档位，或显式指定 `low`、`medium`、`high`、`xhigh`、`max`。请按网关支持的实际档位选用，工具不自行降档 |
| `ASTRA_SESSION_ID` | 默认每次运行生成新 UUID。设置为自己业务客户端使用的会话标识，可测试相同的调度提示。不要填令牌或别人会话的标识 |
| `ASTRA_MIN_CONFIDENCE` | 可选，0 到 1。默认按首选分类判断。设置后，首选为 6.3 但分数低于门槛也拦截。例如 0.80 仅是可选策略，未按公司环境校准 |
| `ASTRA_CA_FILE` | 可选。受信任的内部 CA 证书包路径。保持 TLS 校验，拒绝重定向。默认不继承 HTTP 代理环境变量 |

## 2. 如何判断结果

- 退出码 0 且 audio=accepted 表示预检通过。默认 verdict=audio_accepted，选择 --fingerprint 后还需 verdict=consistent。
- 非零时暂停。rejected 表示明确拒绝音频，rerouted 表示出现模型冲突，model_field_missing 表示缺少型号字段，unexpected_reply 表示未得到期望回显。conflicting 表示指纹与已通过的音频检查发生冲突。认证、额度、协议和网络问题需分别排查。backend_identity 始终为 unknown。

### Sub2API 账号池

[Sub2API 的调度代码](https://github.com/Wei-Shaw/sub2api/blob/main/backend/internal/service/openai_gateway_scheduling.go)会参考会话提示。独立命令行客户端复用同组的 `session_id` 请求头，Responses 还带相同的 `prompt_cache_key`。网关版本、反向代理是否保留含下划线的请求头、调度配置、额度、故障转移都会影响实际行为。

要区分同一会话的波动与不同会话的差异，前者保持自己的 `ASTRA_SESSION_ID` 不变，后者为每个独立会话新建 UUID。固定网关、推理档位和协议，分别保留回执。若公司有授权的调度记录，可按时间和会话对照真实的账号切换与上游报错。不要根据指纹直接统计实际降级比例。

预检只能决定是否启动下一个步骤。业务客户端需要自己使用相同的会话提示，并在收到非零结果时停止。预检不会接管其他程序正在进行的 HTTP 请求。关键变更仍需单独的回归测试和复核。

## 3. 桌面端核验、维护与手动安装

一般直接用顶部的一键安装。无法自动发现桌面版的环境可以用下面的手动入口。使用已安装项目依赖的 Python，指定桌面核心的绝对路径。用该方式安装后需要保留对应的虚拟环境。`fixture` 只创建临时配置供离线检查，`install` 会安装或升级用户级钩子。`check` 只核对安装及信任。

```powershell
$cli = 'C:\path\to\codex.exe'
& $py -X utf8 -B hook_setup.py fixture $cli
& $py -X utf8 -B hook_setup.py install $cli
& $py -X utf8 -B hook_setup.py check $cli
```

用实际路径替换示例。安装器不会更改 Codex 模型选择、网关地址或推理档位。安装完成后完全退出再重新启动桌面端。音频复核与主回合的关系见顶部说明。

在目标聊天中让 Codex 运行 `python -X utf8 -B <仓库绝对路径>\verify_turn.py --require-persistent --save`。显式标记用法及字段见上方回执说明。

已安装的用户钩子在 `%LOCALAPPDATA%\CodexRouteGuard\desktop` 保存回合摘要和未完成的数字样本。收齐后删除临时数字，长时间未完成的样本在超过一天后的下一次提交清理，超过 14 天的记录也在提交时清理。Codex 本身仍可能保留工具记录。可在设置的 Hooks 页面逐项停用，或用 `hook_switch.py pause` 和 `hook_switch.py resume` 切换本工具专用的原始配置。若用户还安装了其他钩子，请在 Codex 设置中只切换本工具的七项。

回执中的 `pool_account_identity=unknown` 表示客户端没有账号池分配证明。不得把首选型号、会话标识一致或没有重试当作后台账号身份的证明。

## 4. 开发、复测与来源

```powershell
& $py -X utf8 -B -m unittest -q
& $py -X utf8 -B desktop_fixture.py $cli
& $py -X utf8 -B desktop_fixture.py $cli --compact-only
& $py -X utf8 -B desktop_fixture.py $cli --network-only
```

联调使用临时 CODEX_HOME 和模拟回复。第二条覆盖默认音频、手动指纹、会话字段、网关拒绝、临时传输异常与可见改派。第三、第四条分别触发真实内核自动压缩及两次断流，检查旧放行撤销、音频复核、Stop 续做与后续工具。个人版回环测试在临时副本替换音频传输，另以模拟 CLI 验证实际 WAV 和回显判断。离线反例也演示了网关只读文字时仍可返回预期回显。

旧版独立个人 CLI 菜单及 guard.py、managed.py 的传统小测仅用于手工启动这些旧工具，桌面插件和公司 API 预检均不调用传统小测。个人版保持自己的 ChatGPT 登录和本机 CLI。运行 python -B prepare_personal.py <已审核的个人版1.7.0源目录> <不存在的新目录> 生成个人版变更文件。合入个人版备份副本，完成测试后在个人目录执行 python -X utf8 -B hook_setup.py install 并重启。个人版不使用公司安装器。

- [Dubias](https://github.com/Ikaleio/dubias) 的 Python SDK 0.4.0 和 lmfpd-data 0.0.1797940686959 随仓库提供，授权见 [MIT 许可](LICENSE-Dubias.txt)。评分从本地 `v13/engine/offline` 读取，不请求指纹网站。[排名方法](https://lm.ikale.io/docs/principles/ranking/)和[数据说明](https://lm.ikale.io/docs/reference/data/)解释了置信度和留出集。
- `fixtures/` 只有公开留出集里标注为 6.2 Astra 和 6.3 Astra 的 xhigh、group-2、repeat 2 数字序列及要求数量。用于测试程序控制流程，不能据此估算公司网关准确率。
- 随附检测数据 shared_detector.bin 的 SHA-256 为 `3910a6041914fdcee18b55bbd7e210a1d59164087365d81e934023549a8b0a82`。安装脚本和检测引擎使用摘要校验。修改引擎后应重新审核实际变化并更新摘要。
