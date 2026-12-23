# Astra Route Guard 1.7.0

**使用 Windows Codex 桌面端和公司 Sub2API 时，安装一次即可。** 日常直接在原来的聊天窗口提交工作。无需另开程序、执行预检、复制 API Key 或设置 `ASTRA_*`。默认只在 GPT-6.3 Astra + Persistent 的本地主回合自动做全套检查。

## 桌面端快速安装

1. 先确认公司允许使用本工具和用户级钩子。使用日常运行 Codex 的 Windows 用户，确保 Codex 已能通过公司网关正常工作。准备 Python 3.11 或更新版，本版在 Windows、Python 3.12 及桌面内核 0.179.0、0.180.0-alpha.5 上进行本地回环测试。
2. 下载私有仓库的 ZIP 并完整解压，或更新本地仓库。双击 **`Install-Desktop.cmd`**。脚本会在用户目录建立独立 Python 环境，使用本机 pip 来源安装依赖，运行离线网关自检，查找桌面内置 codex.exe，登记并核对七个钩子的信任摘要。全程不需要个人 ChatGPT 登录。
3. 安装结果应有七项 `trusted`。`Audio configuration` 可能为 `env`、`inline` 或 `api_file`，仅表示识别到了对应配置形式。`unavailable` 表示独立音频复核没有可安全使用的配置。安装不测试真实密钥，也不发起在线推理。
4. 完全退出 Codex 后重新打开。选择 **GPT-6.3 Astra + Persistent**。在任意本地项目里直接提交需要使用工具的任务。首次可发送「只执行一次 Write-Output 'CHECK_OK' 并报告是否通过本轮保护，不修改项目」。需要正式证据时请参阅下方回合核验方法。

### 1.7.0 升级与无人值守续跑

**从 1.6.1、1.6.0 或 1.5 升级**。等当前工作结束后完全退出 Codex，更新本地仓库或解压最新 ZIP，再运行 `Install-Desktop.cmd`。安装器会更新已安装的脚本、引擎和信任摘要。1.6.x 已有的六个钩子原位更新，另加 `SubagentStop`。从 1.5 升级时还会补上 `PostCompact` 和 `Stop`。如手动编辑过用户钩子，先核对现有配置。确认七项均为 `trusted`，且 `%LOCALAPPDATA%\CodexRouteGuard\desktop\install.json` 的 `version` 为 `1.7.0` 后，重新打开 Codex。

### 主智能体按次启用子代理检查

只在要验证的**子任务消息开头**放 `【关键】【指纹】`。由派发的主智能体填写，例如

> 【关键】【指纹】先独立完成本子回合的 Route Guard 核验，在子回合运行 python -X utf8 -B <核验脚本绝对路径> --require-fp --save。确认 scope=live、code=0、trigger=child_marked 后再审查改动。缺少检查或回执就停止，并把结果报告给主智能体。

主回合的 Persistent 和通过记录不会自动赋给子代理。不带标记的普通子任务不自动出题或发音频。显式双标记的子任务独立答题、收三条指纹并按条件复核音频，适用网络等待和压缩重检规则。`SubagentStop` 只在受保护子回合尚待复核时提示续做。单标记 `【关键】` 仍仅触发答题。指定型号不符时拒绝带标记的提交。

依赖客户端把派单作为 [UserPromptSubmit](https://learn.chatgpt.com/docs/hooks#userpromptsubmit) 传入并保留子代理标识。未经过这些钩子的远程、系统或其他派发路径没有保证。父子回合按各自线程和回合标识隔离。不能凭主回合回执、代理自述或仅有请求计数签收子任务。上述命令请使用当前安装目录中核验脚本的绝对路径。

## 1.7 网络中断后的同回合复核

[Codex 客户端](https://github.com/openai/codex/blob/rust-v0.180.0-alpha.5/codex-rs/core/src/client.rs#L399-L424)会在同回合重试时复用已收到的路由状态，认证归属变化会清空状态。重试无法证明后端或模型发生了变化。[Sub2API 故障转移](https://github.com/Wei-Shaw/sub2api/blob/54ca3c435980eafc2c1e26ef4753a512b2262b79/backend/internal/handler/openai_gateway_handler.go#L1166-L1268)在一定条件下允许换号，实际行为取决于部署。客户端复核提供能力与连续性的辅助证据，不能证明服务器选中了哪个物理模型或账号。

- 已受保护的主回合从开始到结束都适用。收到可识别的模型采样超时、断流或重试时，撤销旧放行，清空未完成样本。无需等第一次压缩。原来仅答题的回合仍只答题，普通监测不会升级为指纹检查。仅业务工具自身超时、网页打开失败或后台压缩尝试不会单独触发。
- 重新答题前的同一串重连合并成一组复核。120 秒内第 1、2、3 次及以上网络波动分别设置 2、20、45 秒的等待期，从最近一次异常计时。一次失败和随后对应的重试只安排一组复核。新失败可延长等待。仅使用本地计时，不发额外联网探针。等待不占用数据库写锁。
- [请求钩子](https://learn.chatgpt.com/docs/hooks#premodelrequest-and-postmodelrequest)只提供诊断，无法暂停 Codex 自身的重连。等待作用在受支持的工具调用和可续做的 Stop 上，下一次业务工具会先被拒绝并给出最新题目。通过后先核对进度、磁盘上的改动与外部回执，只续做未完成的部分。插件不会保存并自动重发命令。外部写入仍需幂等控制，无法保证操作恰好一次。
- 全回合网络复核最多 6 组，连续未走到后续业务工具时最多 3 组。达到上限后再次需要新组才熔断，压缩不会刷新总额度。评分和冲突复核另有两组预算。明确改派、账号权限或额度异常、线程错位、取消、音频拒绝和无法识别的失败不按网络故障重试。持续离线导致内核结束回合时，插件无法自行重启任务。
- 在原聊天执行 `verify_turn.py --require-persistent --save`。查看 `network_recovery` 的 `rechecks`（网络复核组数）、`merged`（合并的后续失败）、`pauses`（延长等待次数）和 `consecutive`（还未通过后续工具检查的连续组数）。`guard.retries` 只统计内核请求重试。没有发生过压缩时 `post_compact` 仍为空。以 `scope=live`、`code=0` 和同一回合的最新证据为准。

### 压缩后的复核和重试

**压缩完成后，旧放行立即失效。** 已受保护的本地主回合收到 [PostCompact](https://learn.chatgpt.com/docs/hooks#postcompact) 时换题，清除已收的数字、旧评分和工具放行状态。仅发起压缩请求不会触发重检。自动和手动压缩共用规则。压缩进入新回合时沿用新回合的原始检查。普通监测和子代理不会继承主回合的结论。

- **正常续跑**。压缩后的首个受支持业务工具先被拒绝，原因中包含新题。按最新提示做一次 RGQA 和三条新指纹，保留原来的检查强度。仅启用 RGQA 的任务仍只需答题。检查通过后先核对文件、进度及外部回执，再做未完成的工作。插件不会自己重放命令、重发原任务或切换账号。
- **意外收尾**。复核尚未完成就结束回复时，用 [Stop](https://learn.chatgpt.com/docs/hooks#stop) 在每段尚未通过的核验中最多提示续做一次。正在执行 Stop 续做、用户中断、硬错误和耗尽重试均不会反复唤醒。该机制依赖客户端继续运行并执行钩子，不能从桌面进程退出、断电或已结束的会话中恢复。
- **防止重复消耗**。每轮压缩后最多追加两组检测，冷却 2 秒、5 秒，等待不占用数据库写锁。计时从安排重试开始。重复压缩时丢弃未完成样本，只有完成复核并检查过后续工具后，下一次压缩才重置重试预算。对同一组连续产生 12 次拒绝会停止。单组通常需 4 次模型交卷，另有条件音频复核。每次压缩最多两组额外复核，工具拦截与续做还会产生模型调用。

| 发现的信号 | 自动动作 |
| --- | --- |
| 指纹低置信度、无法评分、评分进程超时，或连续三次答题/数字提交无效 | 丢弃整组，换新题和三条新样本。超过 95 秒仍处于评分中的记录，在下一次工具请求时按超时恢复 |
| 指纹疑似 6.2 但合成音频被接受，或分类不确定且未触发音频 | 要求接下来连续两组独立命中目标，剩余预算不足则直接停止。单次回升不放行 |
| 任一阶段出现采样重试、可识别的临时断连 | 撤销旧放行。相同错误后的多次请求重试在重新答题前只消耗一组复核预算 |
| 可见模型不符、明确改派告警、音频拒绝、线程错位、权限或额度异常、独立复核所需的提供商无法核对 | 保留拦截原因，停止后续受支持工具。先查现场和配置，确认无重复写入后再开始新回合 |

在原聊天执行 `verify_turn.py --require-persistent --save`，查看 `post_compact`。其中 `completed` 为处理的压缩完成次数，`revision` 随换题增加，`retries` 为本段追加评分复核次数，`total_retries` 为本回合累计追加评分复核次数，`last_issue` 为最近一次重试原因。尚无本回合压缩记录时该字段组为 `null`。回执中的 `guard.compactions` 是请求计数，两者可能不同。只有最近一组答题、指纹及后续工具证据齐全才返回成功，旧评分进程迟到不会恢复旧放行。

本地指纹反映样本相似度。即使连续通过，也无法证明网关随后每个请求的物理后端。需要逐请求保证时，应由服务端强制绑定目标模型并提供可审计的路由回执。

### 实际走哪条连接

- 答题与三条数字指纹由正在开发的那个 Codex 主回合交卷。钩子使用本地比较器，拦截未交卷的受支持工具。正式工作继续沿用该回合的客户端、模型提供商和会话提示。这四次交卷会增加时间和用量。**正常放行路径没有额外的预检客户端。**
- 仅在首选为 6.2 Astra 或 6.2 Sol 时，独立发送一条合成音频复核。按安装时绑定的用户级 Responses 配置获取地址和认证方式，对照本次会话元数据。复用本次主会话的 `session-id`、`thread-id` 和 `prompt_cache_key`。不会复制开发任务正文、登录 Cookie 或个人会话令牌。即使音频被接受，仍按证据冲突拦截。
- 首次压缩前后使用相同的网络复核策略。工具不会重放已执行的修改，不能追回已发出或未受钩子覆盖的请求。
- [Sub2API 的会话调度代码](https://github.com/Wei-Shaw/sub2api/blob/main/backend/internal/service/openai_gateway_scheduling.go#L123-L152)说明了会话提示的来源。不同部署的入口代理、粘性缓存、账号失效、配额或内部故障转移都可能改变分配。若能联系管理员，请让入口保留这些字段，确认同一 API 密钥和组的会话粘性，并在关键操作中按会话对照脱敏后的上游账号标识。更严格的保证需要网关在原账号不可用时返回失败，禁止在内部静默切换。
- 回环服务实测 0.179.0 和 0.180.0-alpha.5 均把 `persistent` 编码成 `reasoning.effort="disabled"`。早期版本的实现见 [Codex 对应版本源码](https://github.com/openai/codex/blob/rust-v0.179.0/codex-rs/protocol/src/openai_models/reasoning_effort.rs#L34-L37)。独立音频复核按当前会话元数据中的 `cli_version` 精确匹配这两个版本。其他版本或版本缺失时，Persistent 音频复核省略该字段，不推测相邻版本的行为。该编码本身不能证明降级或账号分配。

### 支持的公司配置

自动检查优先使用 Codex 主回合本身。只有独立音频复核需要从 `CODEX_HOME/config.toml` 解析所选的 `model_provider` 和 `model_providers.<id>.base_url`。支持内联 profile、`env_key` 所指的环境变量、已配置的 `experimental_bearer_token`，以及 `requires_openai_auth = true` 配合文件式 API Key 的 `auth.json` 中 `OPENAI_API_KEY`。对内置 openai 提供商支持用户明确设置的 `openai_base_url`。不要为了本工具把系统密钥链里的密钥导出为文件。

安装记录仅绑定用户目录、提供商、网关地址和认证来源的摘要，不另存密钥。密钥可在原来源轮换。更换地址、提供商或认证来源后重新运行安装器。不会执行外部取密命令，不读取系统密钥链中的令牌，不使用个人 ChatGPT 登录回退。非回环明文 HTTP、地址重定向、独立 profile 文件、自定义鉴权头、项目级网关覆盖或无法匹配的会话，可能无法进行额外音频复核。此时 6.2 疑似结果仍拦截。环境变量需要对桌面进程可见。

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

首次使用请替换示例地址。`--save` 只在本机 `receipts/` 写入摘要。每组正常消耗 4 次模型调用，疑似 6.2 时额外 1 次。出现显式异常会提前结束，不会重放业务请求、循环切换账号或自动向其他服务发送凭据。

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

- 进程退出码 **0** 且 `verdict=consistent` 表示本组测试答题正确、三条数字指纹可评分、首选型号符合要求、已观察的返回型号符合请求。`audio=not_triggered` 是正常状态。
- **非零一律暂停**。`code=2` 表示预检不满足放行条件。`reported_62` 或 `reported_mismatch` 表示看到了不同的返回模型字段。`model_field_missing` 表示缺少可核对字段。接口别名和模型快照后缀也可能触发严格匹配失败。
- `wrong_answer`、`invalid_sample`、`low_confidence` 分别表示能力题失败、数字不合格或分数不足。`incomplete`、`rate_limited`、`authentication_or_access`、`transport_failure` 等先排查链路、额度与权限。
- 分类首选 `gpt-6.2-astra` 或 `gpt-6.2-sol` 时，向同一网关发送一次本地合成的 1.2 秒 WAV。明确不支持音频记为 `audio_rejected`，接受音频记为 `conflicting`，网关格式不兼容或无法确定记为 `uncertain`。这些情况都不会放行。若服务已明确报告改模则直接停止。
- `backend_identity=unknown` 始终保留。分数只衡量参考库内的相似度。代理可以重写模型字段或过滤音频，三条数字也可能来自多个后端。音频和答题都不能证明后台身份。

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

| 选择 | 行为 |
| --- | --- |
| Astra 6.3 + Persistent 的本地主回合 | 免标记启用答题、三条指纹和有条件的音频复核 |
| Astra 6.3 其他档位 | 常规监测。开头加【关键】做答题，加【关键】【指纹】做全套 |
| 其他模型 | 普通使用不干预。开头加【关键】会拦截 |

在要验收的聊天中让 Codex 单独运行 `python -X utf8 -B <仓库绝对路径>\verify_turn.py --require-persistent --save`。只把本轮 `scope=live`、`code=0`、`trigger=persistent`、`n=3`、`verdict=consistent` 当作已完成自动工具检查的证据。普通 xhigh 回合的 22 表示仅监测，20 表示没有记录。历史结果不能放行新回合。纯文字回答、未覆盖的工具、子代理与后续请求均不能由首次检测担保。[官方 Hooks 限制](https://learn.chatgpt.com/docs/hooks)说明请求钩子只提供诊断，工具钩子只能拒绝受支持的调用。

已安装的用户钩子在 `%LOCALAPPDATA%\CodexRouteGuard\desktop` 保存回合摘要和未完成的数字样本。收齐后删除临时数字，长时间未完成的样本在超过一天后的下一次提交清理，超过 14 天的记录也在提交时清理。Codex 本身仍可能保留工具记录。可在设置的 Hooks 页面逐项停用，或用 `hook_switch.py pause` 和 `hook_switch.py resume` 切换本工具专用的原始配置。若用户还安装了其他钩子，请在 Codex 设置中只切换本工具的七项。

回执中的 `pool_account_identity=unknown` 表示客户端没有账号池分配证明。不得把首选型号、会话标识一致或没有重试当作后台账号身份的证明。

## 4. 开发、复测与来源

```powershell
& $py -X utf8 -B -m unittest -q
& $py -X utf8 -B desktop_fixture.py $cli
& $py -X utf8 -B desktop_fixture.py $cli --compact-only
& $py -X utf8 -B desktop_fixture.py $cli --network-only
```

第二条包含两组 Sub2API 模拟网关测试，比较工作请求和探测请求的三个会话字段、凭据及推理参数。核对 `pool62` 输出中任务和音频的 `effort` 是否一致，`pool63` 应没有音频请求。样本均来自公开留出集。该测试使用本地模拟服务和临时 CODEX_HOME，需要 Windows 与匹配版本的 Codex 核心。仓库保留了原版个人 CLI 工具 `guard.py`、`managed.py` 和菜单，个人 CLI 需要独立安装与 ChatGPT 登录。公司 API 预检和仓库版桌面音频复核均不调用这些个人 CLI 入口。

第三条在临时目录用本机 Codex 与回环模拟网关触发一次真正的自动压缩，模拟业务工具先被拦截、模型试图结束、Stop 提示续做、6.2 样本与音频冲突、两组 6.3 样本恢复，最后核对后续工具钩子放行。该用例用显式关键指纹标记和 xhigh，便于在没有 Persistent 的内核上复现。Persistent 自动识别另由单元测试和第二条 Windows 测试覆盖。联调衡量钩子行为，模型回复来自预置样本。

第四条在首次压缩前连续中断两次回环 SSE 响应，核对内核重连、等待、合并复核、旧工具拦截和恢复。仅使用临时配置、固定测试数据和模拟回复。

个人版和公司版共用相同的检测逻辑与回执脚本。个人版升级工具 `python -B prepare_personal.py <个人版1.6.0源码目录> <新的空目录路径>` 仅针对已审核的 1.6.0 个人版安装器，生成变更文件，输出目录必须尚不存在。保留个人版原有的 v16/engine 和登录方式。先将变更文件合入个人版源目录的备份副本，按上面的测试方法验收，通过后在个人版目录执行 `python -B -X utf8 hook_setup.py install` 并重启。个人版不使用公司安装器，公司安装器也不会调用个人版升级工具。

- [Dubias](https://github.com/Ikaleio/dubias) 的 Python SDK 0.4.0 和 lmfpd-data 0.0.1797940686959 随仓库提供，授权见 [MIT 许可](LICENSE-Dubias.txt)。评分从本地 `v13/engine/offline` 读取，不请求指纹网站。[排名方法](https://lm.ikale.io/docs/principles/ranking/)和[数据说明](https://lm.ikale.io/docs/reference/data/)解释了置信度和留出集。
- `fixtures/` 只有公开留出集里标注为 6.2 Astra 和 6.3 Astra 的 xhigh、group-2、repeat 2 数字序列及要求数量。用于测试程序控制流程，不能据此估算公司网关准确率。
- 随附检测数据 shared_detector.bin 的 SHA-256 为 `3910a6041914fdcee18b55bbd7e210a1d59164087365d81e934023549a8b0a82`。安装脚本和检测引擎使用摘要校验。修改引擎后应重新审核实际变化并更新摘要。
