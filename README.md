# Astra Route Guard

给 GPT-6.3 Astra 使用者的合成请求预检和 Codex 本地工具保护。公司使用 Sub2API 或其他兼容网关时，先从本页的 API 预检开始。无需个人 ChatGPT 登录。该程序只生成测试内容，不接收业务任务、项目文件或真实录音。

## 1. 在公司电脑上运行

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

[Sub2API 的调度代码](https://github.com/Wei-Shaw/sub2api/blob/main/backend/internal/service/openai_gateway_scheduling.go)会参考会话提示。此客户端复用同组的 `session_id` 请求头，Responses 还带相同的 `prompt_cache_key`。网关版本、反向代理是否保留含下划线的请求头、调度配置、额度、故障转移都会影响实际行为。

要区分同一会话的波动与不同会话的差异，前者保持自己的 `ASTRA_SESSION_ID` 不变，后者为每个独立会话新建 UUID。固定网关、推理档位和协议，分别保留回执。若公司有授权的调度记录，可按时间和会话对照真实的账号切换与上游报错。不要根据指纹直接统计实际降级比例。

预检只能决定是否启动下一个步骤。业务客户端需要自己使用相同的会话提示，并在收到非零结果时停止。预检不会接管其他程序正在进行的 HTTP 请求。关键变更仍需单独的回归测试和复核。

## 3. 可选的 Windows 桌面保护

这项安装会在本机创建四个用户级钩子并登记它们的信任摘要，请先按公司要求审核源码并确认允许安装。适配环境为 Windows、Codex 核心 0.179.0、Python 3.12。保持仓库及虚拟环境位置稳定，解释器路径不要含空格或命令行特殊字符。已有 hooks.json 或内联钩子时安装会退出以避免覆盖。请勿在已有个人安装的同一 CODEX_HOME 上重复安装。

```powershell
$cli = 'C:\path\to\codex.exe'
& $py -X utf8 -B hook_setup.py fixture $cli
& $py -X utf8 -B hook_setup.py install $cli
& $py -X utf8 -B hook_setup.py check $cli
```

用真实的 Codex 核心可执行文件绝对路径替换示例。重新启动 Codex。桌面模型提供商和公司网关应由管理员或使用者另行配置，安装器不修改路由。若要执行条件音频检查，需要让桌面进程通过公司认可的方式获得上述专用网关环境变量。独立终端里的临时变量不一定会传给桌面应用。桌面音频复核为独立请求，无法保证与当前桌面调用使用同一账号。缺配置时不会访问个人登录，疑似 6.2 仍拦截。

| 选择 | 行为 |
| --- | --- |
| Astra 6.3 + Persistent 的本地主回合 | 免标记启用答题、三条指纹和有条件的音频复核 |
| Astra 6.3 其他档位 | 常规监测。开头加【关键】做答题，加【关键】【指纹】做全套 |
| 其他模型 | 普通使用不干预。开头加【关键】会拦截 |

在要验收的聊天中让 Codex 单独运行 `python -X utf8 -B <仓库绝对路径>\verify_turn.py --require-persistent --save`。只把本轮 `scope=live`、`code=0`、`trigger=persistent`、`n=3`、`verdict=consistent` 当作已完成自动工具检查的证据。普通 xhigh 回合的 22 表示仅监测，20 表示没有记录。历史结果不能放行新回合。纯文字回答、未覆盖的工具、子代理与后续请求均不能由首次检测担保。[官方 Hooks 限制](https://learn.chatgpt.com/docs/hooks)说明请求钩子只提供诊断，工具钩子只能拒绝受支持的调用。

已安装的用户钩子在 `%LOCALAPPDATA%\CodexRouteGuard\desktop` 保存回合摘要和未完成的数字样本。收齐后删除临时数字，长时间未完成的样本在超过一天后的下一次提交清理，超过 14 天的记录也在提交时清理。Codex 本身仍可能保留工具记录。可在设置的 Hooks 页面逐项停用，或用 `hook_switch.py pause` 和 `hook_switch.py resume` 切换本工具专用的原始配置。

## 4. 开发、复测与来源

```powershell
& $py -X utf8 -B -m unittest -q
& $py -X utf8 -B desktop_fixture.py $cli
```

第二条使用本地模拟服务和临时 CODEX_HOME，需要 Windows 与匹配版本的 Codex 核心。仓库保留了原版个人 CLI 工具 `guard.py`、`managed.py` 和菜单，个人 CLI 需要独立安装与 ChatGPT 登录。公司 API 预检和仓库版桌面音频复核均不调用这些个人 CLI 入口。

- [Dubias](https://github.com/Ikaleio/dubias) 的 Python SDK 0.4.0 和 lmfpd-data 0.0.1797940686959 随仓库提供，授权见 [MIT 许可](LICENSE-Dubias.txt)。评分从本地 `v13/engine/offline` 读取，不请求指纹网站。[排名方法](https://lm.ikale.io/docs/principles/ranking/)和[数据说明](https://lm.ikale.io/docs/reference/data/)解释了置信度和留出集。
- `fixtures/` 只有公开留出集里标注为 6.2 Astra 和 6.3 Astra 的 xhigh、group-2、repeat 2 数字序列及要求数量。用于测试程序控制流程，不能据此估算公司网关准确率。
- 随附检测数据 shared_detector.bin 的 SHA-256 为 `3910a6041914fdcee18b55bbd7e210a1d59164087365d81e934023549a8b0a82`。安装脚本和检测引擎使用摘要校验。修改引擎后应重新审核实际变化并更新摘要。
