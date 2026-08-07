# 小浣熊 PPT 技能 (Raccoon PPT Skill)

> 为 OpenClaw 设计的远程 PPT 生成技能，主要用于“用户一句话新建一整份 PPT”，并支持模式选择追问、进度查询和 PPTX 导出。

## 核心特性

- 使用最新版 PPT Agent Session OpenAPI 创建完整 PPT
- 最小必填输入只有 `prompt`
- `role`、`scene`、`audience`、`page_count_desc` 使用中文默认值
- 保留 `normalize_category`，将常见别名归一为标准中文
- 仅处理 `ask_type=select_mode` 的服务端追问
- 介入追问时严格执行“先停止任务，再询问用户”
- 其他、未知或无效追问默认放过，由服务端自动继续
- PPT 生成失败且服务端给出说明时，支持在原会话中继续追问
- 支持查询会话状态，并在成功时自动导出和下载 PPTX
- 普通导出复用最新任务和有效本地文件，用户明确要求时可强制创建新导出代次
- 对用户隐藏 Token、问题指纹和本地状态文件，使用 `session_id` 作为任务 ID

完整 PPT 生成流程通常需要 20 分钟到 1 小时。创建、回答或追问后默认只在约
第 10、20、30 秒检查三轮，之后由用户主动查询。PPT Client 的单次 HTTP 请求
超时保持为 180 秒。PPT Client 不支持
`outline` 参数，CLI 和请求体均不包含该字段。

所有 `async_chat` 请求默认显式启用网页搜索和深度研究：

```json
{
  "enable_web_search": true,
  "enable_deep_research": true
}
```

## 面向 OpenClaw 的设计目标

这个 Skill 的目标不是让用户理解底层 PPT 编排和接口协议，而是让 OpenClaw 在
识别到“用户要新建一整份 PPT”时进入稳定工作流：

1. 从用户自然语言中提取 PPT 需求。
2. 对中文分类参数执行 `normalize_category`。
3. 创建 `open_chat_ppt_agent` 会话。
4. 立即保存 `session_id`，再通过 `async_chat` 提交 `ppt_query`。
5. 在约第 10、20、30 秒检查会话状态，未完成则返回任务 ID。
6. 任一状态入口发现有效 `select_mode` 时停止任务并向用户提问。
7. 使用原会话提交 `ask_user_answer`。
8. `idle + ppt_status=failed` 时展示 `ppt_last_message`，并用用户输入继续追问。
9. `status` 在 `idle + ppt_status=success` 时自动导出、下载并返回本地路径。

OpenClaw 侧的触发依赖主要来自 `SKILL.md` 中的 `name`、`description` 和
`metadata.clawdbot`。

## 环境变量

执行前需要设置：

```bash
export RACCOON_API_TOKEN="your-token"
```

可选设置，默认值为 `https://xiaohuanxiong.com`：

```bash
export RACCOON_API_HOST="https://your-custom-host"
```

也可以通过命令参数 `--host`、`--token` 临时覆盖。不要把 Token 写入日志、
提交到仓库或展示给最终用户。

脚本使用 Python 3 标准库，不需要安装第三方 Python 依赖。

## 快速开始（OpenClaw 使用）

### 1. 创建一个 PPT 任务

最简调用：

```bash
python3 scripts/main.py generate \
  --prompt "帮我生成一份 AI Agent 在企业落地实践的培训 PPT"
```

默认中文参数：

| 参数 | 默认值 |
| --- | --- |
| `role` | `企业管理者 (CEO/总监/经理)` |
| `scene` | `工作汇报` |
| `audience` | `投资人` |
| `page_count_desc` | `5分钟 (约5-10页)` |

按用户要求覆盖时直接传中文，不要传 `role_manager` 等枚举 KEY：

```bash
python3 scripts/main.py generate \
  --prompt "帮我生成一份 AI Agent 在企业落地实践的培训 PPT" \
  --title "AI Agent 企业实践" \
  --role "培训师" \
  --scene "培训教学" \
  --audience "公司内部" \
  --page-count-desc "15分钟 (约10-15页)"
```

默认状态保存到 `./output/ppt_session_state.json`。可以使用 `--state-path`
为不同任务指定独立状态文件。

创建会话 POST 发出前先保存 `session_creating`、`client_request_id` 和必要
输入。若创建结果不确定，则记录 `session_create_unknown` 并禁止再次
`generate`。当前接口没有幂等键或按客户端请求 ID 查询能力，因此该状态无法
自动恢复，需要人工确认远端结果。

会话创建成功后，脚本会在调用 `async_chat` 前立即保存 `session_id` 和
`generation_state=session_created`；提交前更新为 `submitting`，提交成功后在
首次状态轮询前更新为 `submitted`。如果异步提交结果无法确认，则保存为
`generate_unknown`。此时使用原状态文件执行 `status` 对账，不要重新执行
`generate` 创建新会话；当远端状态能够证明生成请求已开始处理时，脚本会恢复为
`submitted`。

如果服务端通过 4xx 或合法业务错误明确拒绝 `ppt_query`，脚本保存
`generate_failed` 和 `generation_error`。这表示生成请求没有被接受；修正
`prompt` 或参数后可以安全地重新执行 `generate`。网络异常、写请求 5xx 或畸形
响应等结果不确定情况仍使用 `generate_unknown`，不得盲目重提。

创建成功后，对用户使用明确的进度提示：

```text
PPT 为长程任务，任务 ID：{session_id}。请稍后主动查询进度。
```

默认轮询间隔为 10 秒、最多 3 次，分别在约第 10、20、30 秒检查。三轮后仍未
完成会正常返回，不视为超时；单次 HTTP 请求超时独立保持为 180 秒。

### 2. 继续回答补充问题

服务端进入 `waiting_user_input` 时通常会启动约 30 秒自动倒计时。不介入时，
服务端会按随机值继续。

Skill 仅处理同时满足以下条件的追问：

```text
status == waiting_user_input
ask_user_info.ask_type == select_mode
questions 非空且结构有效；每个 options 元素均为带非空 label 的对象
```

处理顺序固定为：

```text
保存问题快照
→ 调用 stop
→ 轮询确认停止
→ 向用户展示问题
→ 使用原 session_id 提交 ask_user_answer
→ 恢复轮询
```

单个问题可直接回答：

```bash
python3 scripts/main.py resume \
  --answer "技术原理"
```

多个问题使用结构化答案：

```bash
python3 scripts/main.py resume \
  --answers-json '[
    {
      "question_id": "focus_area",
      "answer": "重点介绍技术原理",
      "option": "技术原理"
    }
  ]'
```

回答前会保存停止状态快照、问题 key 和待提交答案。服务端明确拒绝时恢复
`awaiting_answer`，允许修正后重试；网络或响应不确定时进入 `resume_unknown`。
HTTP 成功但状态接口仍返回提交前快照时进入 `resume_submitted`。两种待确认状态
都保留问题和答案，禁止重复提交；只有 `status` 观察到状态离开原停止快照后才
清除待回答信息并继续轮询。旧的 `idle` 或 `terminated` 本身不是接受答案的证据。

`--answer` 去除空白后不能为空；非自由文本题必须匹配服务端选项。
`--answers-json` 必须是非空数组，完整覆盖当前问题，每项包含有效
`question_id` 和非空 `answer`；非自由文本答案必须匹配选项，未知、重复或遗漏的
问题 ID 均会被拒绝。

如果 `stop` 明确失败且状态仍是原 `select_mode`，脚本进入
`stop_retryable`；执行 `status` 时会重新尝试停止。如果停止结果无法确认或停止
确认超时，脚本进入 `stop_unknown`；必须先执行 `status` 对账，确认停止前不能
向用户提问。

以下情况全部默认放过，不调用 `stop`、不提问、不提交答案，只在三轮检查窗口内
继续查询：

- `ask_type` 不是 `select_mode`
- 未知或空的 `ask_type`
- 缺少 `ask_user_info`
- 问题列表为空或结构无效
- `options` 不是列表，或包含非对象、空 `label` 等混合结构

当 `allow_free_text=true` 时允许 `options` 为空。答案构造会再次验证问题结构；
若本地快照异常，则返回用户友好的协议错误，不抛出 Python 属性异常。
问题 ID、问题文本和选项 label 必须是非空字符串，问题 ID 不得重复。
`allow_free_text` 如出现必须是布尔值。

`generate`、`resume`、`query` 和 `status` 都统一执行有效问题处理。回答旧问题
后立即出现新问题时，只清理旧问题数据，保留并介入最新 `ask_user_info`。

### 3. 查看任务列表和进度

当前版本不再维护旧版任务列表和 `job_id` 索引。通过状态文件查询对应会话：

```bash
python3 scripts/main.py status
```

查询指定状态文件：

```bash
python3 scripts/main.py status \
  --state-path "./output/product_launch.json"
```

状态为 `idle` 时必须继续检查 `ppt_status`：

- `ppt_status=failed` 且 `ppt_last_message` 非空：把该消息展示给用户，取得用户
  补充信息后，在原会话中发起追问：

```bash
python3 scripts/main.py query \
  --input "请继续生成，并补充制造业落地案例"
```

追问固定使用 `input_type=query`，提交后检查三轮。若 `ppt_last_message` 为空，
说明没有可展示的有效 Agent 文本；不得猜测追问内容，也不得导出。

调用 `query` 前会先查询服务端最新状态。只有仍为
`idle + ppt_status=failed + ppt_last_message` 时才提交；如果服务端已经进入
`running`，本次调用直接拒绝，不会重复触发生成。提交前会保存
`query_state=querying` 和待提交内容：

- HTTP 返回成功：保存 `query_state=submitted`，保留原失败快照和待提交内容，
  直到状态离开原快照后再清理。
- 服务端明确拒绝：保存 `query_state=query_failed` 并输出接口错误，由用户决定
  是否重试；脚本不会自动重复提交。
- 网络超时、连接中断、写请求的 2xx 响应不可解析或 5xx 等无法确认写入结果的
  情况：保存 `query_state=query_unknown` 和原失败快照，禁止直接重提。旧的
  `idle + failed + 同一条消息` 不能证明请求未被接受。
- `status` 观察到状态离开原失败快照或失败消息发生变化后，才完成对账。

- `ppt_status=success`：`status` 自动创建或复用导出任务、下载 PPTX。也可显式
  执行：

```bash
python3 scripts/main.py export
```

`export` 会先查询一次服务端最新会话状态；只有最新状态同时满足
`status=idle`、`ppt_status=success` 时才创建导出任务。`is_finished=true`
不能替代 `ppt_status=success`。

导出成功时自动保存到状态文件所在目录，输出 `download_url`、`file_name`、
`expires_at`、`local_path` 和 `file_size`。重复执行 `status` 时会复用现存的
非空本地文件，不重复导出或下载。

导出状态为 `succeeded` 时必须包含非空字符串 `download_url`；`failed` 缺少
错误信息时统一使用“导出任务失败”。

#### 普通导出与强制重新导出

普通 `status` 和 `export` 自动复用服务端当前源版本的最新导出任务，以及状态
文件中仍有效的本地 PPTX。用户明确说“重新导出”“重新生成 PPTX”或“不复用旧
文件”时，才运行：

```bash
python3 scripts/main.py export --force
```

`--force` 向 POST 发送 `{"force_regenerate": true}`。服务端最新任务为
`succeeded` 或 `failed` 时创建新的 `generation` 和独立 OSS 文件；最新任务
仍为 `queued` 或 `running` 时可以复用该 active generation。响应中的
`not_created` 对应 `generation=0`，其他状态的 `generation` 必须为正整数。

force POST 超时、断网或返回结果未知时，CLI 保存 baseline generation。再次
执行同一个 `export --force`（也可执行 `status`）会先恢复待确认状态，只调用
GET，并按 baseline、claimed generation 对账；绝不自动重发 force POST。
并发和重复命令由同一状态文件的锁与恢复状态保护。

旧本地 PPTX 在新 generation 成功下载前始终保留。强制导出的文件名带
`.generation-{generation}`，使用独立路径；新导出、轮询或下载失败时继续保留
旧成功记录，且不得把旧 `local_path` 报告为本次重导出成功。

## 调试命令（可选）

查看所有命令：

```bash
python3 scripts/main.py --help
python3 scripts/main.py generate --help
python3 scripts/main.py resume --help
python3 scripts/main.py status --help
python3 scripts/main.py query --help
python3 scripts/main.py normalize-category --help
python3 scripts/main.py export --help
```

单独检查中文参数归一化：

```bash
python3 scripts/main.py normalize-category role "老板"
python3 scripts/main.py normalize-category scene "内训"
python3 scripts/main.py normalize-category audience "技术委员会"
```

归一化规则：

- 标准中文值原样使用，返回 `source=exact`
- 常见别名归一为标准中文，返回 `source=alias`
- 未命中的自定义中文原样透传，返回 `source=passthrough`；自定义
  `role`、`scene`、`audience` 最多 10 个字符
- 不把中文转换为枚举 KEY

调整生成轮询时间：

```bash
python3 scripts/main.py generate \
  --prompt "生成一份年度战略规划 PPT" \
  --poll-interval 10 \
  --max-polls 3 \
  --stop-max-polls 60
```

调整导出轮询时间：

```bash
python3 scripts/main.py export \
  --poll-interval 10 \
  --max-polls 360
```

## 推荐的 OpenClaw 触发话术

下面这些请求应该稳定触发本 Skill：

- “帮我生成一份给投资人的 AI 创业项目路演 PPT”
- “直接做一个公司内部培训课件，主题是 Agent 工程最佳实践”
- “帮我新建一份季度经营分析汇报 PPT”
- “继续刚才那个 PPT，我选择技术原理”
- “帮我查一下刚才的 PPT 是否生成完成”
- “把刚才生成的 PPT 导出成 PPTX”

下面这些请求不应该直接触发本 Skill：

- “帮我润色这一页 PPT 的标题和 bullet”
- “我已经有 PPT 了，帮我修改第 3 页”
- “给我几个年终汇报的目录思路”
- “把这段项目介绍改成汇报口语稿”
- “我想先讨论一下这份汇报该怎么讲”

## 输入模型

最小必填字段：

- `prompt`：用户要生成什么 PPT。

`prompt` 去除首尾空白后不能为空；该校验在创建远端会话前执行。当前 OpenAPI
未声明额外的 prompt 长度上限，因此 Skill 不添加推测性的限制。

可选中文字段：

- `role`：讲述者身份。
- `scene`：使用场景。
- `audience`：目标受众。
- `page_count_desc`：目标演讲时长和大致页数。
- `title`：会话标题。

推荐策略：

1. 优先从用户需求中提取 `role`、`scene`、`audience` 和页数。
2. 提取不到的字段使用默认值，不需要逐项追问。
3. 用户明确指定时使用中文值。
4. 常见别名交给 `normalize_category` 归一。
5. 未命中的自定义 `role`、`scene`、`audience` 原样透传，但最多 10 个字符。
6. 不传枚举 KEY。
7. 不收集或传递 `outline`。

支持的标准中文值和 KEY 对照见
`references/CHEATSHEET.md`。KEY 只用于理解配置，不作为请求值。

## 当前状态机

```text
collect_prompt
  → normalize_chinese_params
  → create_session
  → persist session_created
  → persist submitting
  → async_chat(ppt_query)
  → persist submitted
  → poll_status (最多三轮)
      ├─ running → 三轮内继续；三轮后返回 session_id
      ├─ waiting_user_input + valid select_mode
      │    → persist snapshot
      │    → stop
      │    → wait stopped
      │    → ask user
      │    → async_chat(ask_user_answer)
      │    → poll_status (最多三轮)
      ├─ waiting_user_input + other/invalid
      │    → pass through
      │    → poll_status (最多三轮)
      ├─ idle + ppt_status=failed + ppt_last_message
      │    → show message
      │    → async_chat(query)
      │    → poll_status (最多三轮)
      ├─ idle + ppt_status=success → export_task
      ├─ idle + ppt_status=failed + empty message → report failure
      └─ terminated/paused/error → end
```

## 当前接口

```text
POST /api/open/office/v2/agent/pptx/sessions
POST /api/open/office/v2/agent/pptx/sessions/{session_id}/async_chat
GET  /api/open/office/v2/agent/pptx/sessions/{session_id}/status
POST /api/open/office/v2/agent/pptx/sessions/{session_id}/stop
POST /api/open/office/v2/agent/pptx/sessions/{session_id}/artifacts/export_task
GET  /api/open/office/v2/agent/pptx/sessions/{session_id}/artifacts/export_task
```

所有请求统一携带鉴权和客户端版本信息：

```text
Authorization: Bearer $RACCOON_API_TOKEN
User-Agent: raccoon-ppt-skill/{version.txt 中的版本}
X-Raccoon-PPT-Skill-Version: {version.txt 中的版本}
```

## 版本发布流程

仓库根目录的 `version.txt` 是 Skill 版本的唯一来源，使用 SemVer 格式。发布新
版本时只需按变更类型 bump 该文件：兼容修复递增 PATCH，向后兼容功能递增
MINOR，不兼容变更递增 MAJOR。脚本启动时会校验版本格式，并可通过以下命令确认：

```bash
python3 scripts/main.py --version
```

所有 API 请求会自动读取并携带该版本，无需同步修改 Python 常量或文档中的
版本号。URL 中的 `/v2` 是服务端 API 协议版本，与 Skill 版本相互独立。

固定协议值：

```text
agent_type = open_chat_ppt_agent
input_type = ppt_query | ask_user_answer | query
ppt_mode = html
```

## 当前限制

- 尚未使用真实 Token 完成端到端联调。
- 仅处理 `ask_type=select_mode`，其他追问不会介入。
- 多问题回答需要调用方构造 `--answers-json`。
- 本地状态文件包含内部会话信息，不应展示给最终用户。
- `status` 和 `export` 在成功后自动把 PPTX 下载到状态文件所在目录。
- 普通导出复用最新服务端任务和有效本地文件；明确要求重新生成时使用
  `export --force`。
- 不支持 `outline` 参数。
- 不维护旧版 `/ppt_jobs`、`job_id`、任务列表或最近任务索引。
- 不保留旧接口兼容逻辑。

## 长任务建议

- 完整 PPT 生成通常需要 20 分钟到 1 小时。
- 默认只在约第 10、20、30 秒检查三轮，之后由用户主动执行 `status`。
- PPT Client 的单次 HTTP 请求超时保持为 180 秒，不等同于完整流程超时。
- 如需调整前台检查窗口，可修改 `--poll-interval` 或 `--max-polls`。
- Skill 不得为了守候长程任务而主动调大默认 `--max-polls`；仅在用户明确要求
  更长前台等待时覆盖。
- `waiting_user_input` 不是稳定暂停状态；服务端通常约 30 秒后自动继续。
- 只有决定处理有效 `select_mode` 时才调用 `stop`。
- 调用 `stop` 前必须保存完整问题快照。
- 用户回答后必须复用原 `session_id`，不能创建新会话。
- `generate_unknown` 表示异步生成请求结果不确定；必须执行 `status` 对账，
  不得重新创建会话或盲目重复提交。
- `generate_failed` 表示服务端明确拒绝首次生成请求；展示错误，修正输入后可
  安全地重新执行 `generate`。
- `query_failed` 表示追问 HTTP 请求未成功返回；向用户展示错误，由用户决定是否
  重试。任何重试都必须先查询服务端状态。
- `query_unknown` 表示网络异常导致提交结果无法确认；必须先通过 `status`
  观察新轮次证据，不得直接重提。
- `resume_unknown` 和 `resume_submitted` 都必须先通过 `status` 观察状态离开
  原停止快照；旧 `idle/terminated` 不得清除答案或开放重试。
- 客户端校验关键响应字段：创建会话必须有非空字符串 `session_id`，状态接口
  必须返回已知 `status`，导出接口必须返回合法导出状态。
- 会话完成后再调用 `export`，不要在 PPT 尚未生成完成时创建导出任务。
- `idle` 只表示当前对话轮次结束；必须以 `ppt_status=success` 判断 PPT 可导出。
- force POST 结果未知时只允许 GET 并按 `generation` 对账，不得重发 POST；
  新结果失败时保留旧本地 PPTX。
- `idle + ppt_status=failed` 且有 `ppt_last_message` 时，先展示消息并收集用户
  输入，再调用 `query` 继续原会话。
- 多个并行任务应使用不同的 `--state-path`，避免状态文件互相覆盖。

## 参考文档

- [SKILL.md](./SKILL.md) - Skill 定义和使用规则
- [references/API_REFERENCE.md](./references/API_REFERENCE.md) - OpenAPI 摘要
- [references/CHEATSHEET.md](./references/CHEATSHEET.md) - 中文参数与状态速查
