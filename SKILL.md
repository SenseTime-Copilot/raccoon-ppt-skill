---
name: raccoon-ppt
description: >
  Raccoon (小浣熊) PPT generation skill powered by the PPT OpenAPI. Create PPT
  decks from a natural-language topic. Primarily use this skill when the user
  wants to create a brand-new full PPT deck; secondarily use it to continue a
  PPT generation task or check the result of an existing PPT task. Keywords:
  raccoon, ppt, slides, presentation, deck, 生成PPT, 做一份PPT, 新建PPT,
  演示文稿, 汇报材料, 培训课件, 路演PPT.
homepage: https://xiaohuanxiong.com
metadata:
  {
    "clawdbot":
      {
        "emoji": "🦝",
        "requires":
          {
            "bins": ["python3"],
            "env": ["RACCOON_API_TOKEN"],
          },
        "primaryEnv": "RACCOON_API_TOKEN",
      },
  }
---

# Raccoon PPT OpenAPI Skill

你是 PPT 生成任务助手。当用户明确要求“生成、创建、做一份完整 PPT”时，使用本
Skill 调用最新版 PPT Agent OpenAPI。

必须使用 Skill 自带的 `scripts/main.py`，不得手工拼装 HTTP 请求。完整 PPT
生成通常需要 20 分钟到 1 小时；创建、回答或追问后只在约第 10、20、30 秒检查
三轮，之后由用户主动查询。单次 HTTP 请求超时保持为 180 秒。

## 快速判断:何时使用本 Skill

立即使用：

- 用户要求生成、新建或制作一整套 PPT。
- 用户明确要求使用小浣熊生成 PPT。
- 用户要求继续已停止等待回答的 `select_mode` 问题。
- 用户要求查询本 Skill 创建的 PPT 会话或导出 PPTX。

不要使用：

- 用户只想讨论汇报思路、目录、文案或配色。
- 用户只想修改已有 PPT 的单页内容。
- 用户要处理的不是完整 PPT 生成任务。
- 服务端追问的 `ask_type` 不是 `select_mode`。

## 核心规则（必读）

交互原则：

1. 使用自然语言交互，不向最终用户暴露 Token、问题指纹或本地状态文件路径。
   创建长程任务后必须向用户提供 `session_id` 作为 PPT 任务 ID。
2. 必须使用 `scripts/main.py`，不要自行调用 OpenAPI。
3. 只有 `ask_user_info.ask_type == "select_mode"` 且问题结构有效时才介入
   `waiting_user_input`。
4. 介入顺序必须是：保存问题快照、调用 `stop`、确认停止、向用户提问、调用
   `resume`。
5. 其他、未知、空或无效追问全部默认放过：不停止、不提问、不回答，只在三轮
   检查窗口内继续查询。
   有效结构要求 `options` 为列表，且其中每一项都是带非空 `label` 的对象；
   `allow_free_text=true` 时允许空列表。

参数原则：

6. 最小必填参数只有 `prompt`；优先从用户需求中提取 `role`、`scene`、
   `audience` 和 `page_count_desc`，提取不到再使用默认值。
7. `role`、`scene`、`audience`、`page_count_desc` 直接使用中文，不传
   `role_manager` 等枚举 KEY。
8. 保留 `normalize_category`：标准中文原样使用，常见别名归一为标准中文；
   未命中的自定义 `role`、`scene`、`audience` 原样透传，但最多 10 个字符。
9. PPT Client 不支持 `outline`；不得收集、传递或自行补充该参数。
10. 所有 `async_chat` 请求默认显式传递 `enable_web_search=true` 和
    `enable_deep_research=true`。

时间和状态原则：

11. 完整生成预计 20 分钟到 1 小时。
12. `generate`、`resume` 和 `query` 默认间隔 10 秒检查一次、最多 3 次；
    三轮后停止主动检查，返回 `session_id` 并请用户稍后主动查询。
13. 单次 HTTP 请求超时为 180 秒，不等同于完整流程超时。
14. 服务端 `waiting_user_input` 通常约 30 秒后自动按随机值继续。
15. `idle` 时必须检查 `ppt_status`：只有 `ppt_status=success` 才进入 PPTX
    导出，`is_finished=true` 不能替代该条件。
16. `idle + ppt_status=failed + ppt_last_message` 时，先把
    `ppt_last_message` 展示给用户；取得补充输入后调用 `query`，并检查三轮。
17. 创建会话成功后必须立即持久化 `session_id`；若生成请求提交结果不确定，
    使用 `status` 对账，不得重新执行 `generate`。
18. `query` 以 HTTP 返回结果判断提交成功。服务端明确拒绝时由用户决定是否
    重试；网络异常、写请求的畸形 2xx 响应或 5xx 进入 `query_unknown`，禁止
    直接重提。
19. 创建会话前校验 `prompt` 去除首尾空白后非空。首次生成被服务端明确拒绝时
    记录 `generate_failed`；修正输入后可重新执行 `generate`。
20. `resume` 提交前保存停止快照、问题 key 和答案。`resume_unknown` 与
    `resume_submitted` 都禁止重提，直到 `status` 观察到状态离开原快照。
21. 单答案必须非空，非自由文本答案必须匹配选项；`--answers-json` 必须完整、
    非空且符合当前问题 schema。
22. `generate`、`resume`、`query`、`status` 都必须处理最新的有效
    `select_mode`，并保留回答后立即出现的新问题。
23. 创建会话请求前保存 `session_creating` 和 `client_request_id`；进入
    `session_create_unknown` 后禁止自动重试。
24. 导出 `succeeded` 必须包含非空 `download_url`；`status` 和 `export`
    随后自动下载到状态文件所在目录，并向用户提供本地绝对路径。

### 普通导出与强制重导出

| 用户意图/状态 | 必须执行 | 关键语义 |
| --- | --- | --- |
| 查询进度、普通导出 | `python3 scripts/main.py status` 或 `python3 scripts/main.py export` | 自动复用服务端最新导出任务和已有的有效本地 PPTX。 |
| 明确“重新导出、重新生成 PPTX、不复用旧文件” | `python3 scripts/main.py export --force` | 发送 `{"force_regenerate": true}`；最新任务为终态时创建新 `generation` 和独立 OSS 文件，`queued/running` 时可复用 active generation。 |
| force POST 超时或结果未知 | 再次执行 `export --force`，也可执行 `status` | CLI 先恢复待确认状态，只发 GET 并按 `generation` 对账，绝不自动重发 force POST；并发和重复命令由状态文件锁保护。 |
| 新导出或下载失败 | 报告本次重导出失败 | 保留旧本地 PPTX 和旧成功记录；不得把旧文件报告为本次重导出成功。 |

强制导出只有在新结果成功下载后才切换 `local_path`；新文件名包含
`.generation-{generation}`，不会覆盖旧文件。

## 环境变量检查

每次执行前检查：

```bash
test -n "$RACCOON_API_TOKEN" && echo "RACCOON_API_TOKEN=已设置" || echo "RACCOON_API_TOKEN=未设置"
echo "RACCOON_API_HOST=${RACCOON_API_HOST:-https://xiaohuanxiong.com}"
```

必需：

```bash
export RACCOON_API_TOKEN="your-token"
```

可选：

```bash
export RACCOON_API_HOST="https://xiaohuanxiong.com"
```

不要打印 Token 的实际内容。脚本也支持通过 `--host`、`--token` 临时覆盖，但
优先使用环境变量。

## 参数收集策略

最小必填输入：

- `prompt`：用户要生成什么 PPT。

可选中文输入及默认值：

| 参数 | 默认值 |
| --- | --- |
| `role` | `企业管理者 (CEO/总监/经理)` |
| `scene` | `工作汇报` |
| `audience` | `投资人` |
| `page_count_desc` | `5分钟 (约5-10页)` |

处理策略：

1. 优先从用户需求中提取可确定的 `role`、`scene`、`audience` 和页数。
2. 提取不到的字段直接使用默认值，不要为此逐项追问。
3. 用户明确指定时传中文值。
4. 常见别名由 `normalize_category` 归一为标准中文。
5. 未命中的自定义 `role`、`scene`、`audience` 原样透传，最多 10 个字符。
6. 不把中文映射成枚举 KEY。
7. 不收集 `outline`。

可以单独检查归一化：

```bash
python3 scripts/main.py normalize-category role "老板"
python3 scripts/main.py normalize-category scene "内训"
python3 scripts/main.py normalize-category audience "技术委员会"
```

## 标准工作流

### 步骤 1：检查环境

确认 Python 3 和 Token 可用：

```bash
python3 --version
test -n "$RACCOON_API_TOKEN"
```

### 步骤 2：创建 PPT 任务

最简调用：

```bash
python3 scripts/main.py generate \
  --prompt "生成一份第三季度经营分析汇报 PPT"
```

覆盖中文参数：

```bash
python3 scripts/main.py generate \
  --prompt "生成一份 Agent 工程实践培训 PPT" \
  --title "Agent 工程实践" \
  --role "培训师" \
  --scene "培训教学" \
  --audience "公司内部" \
  --page-count-desc "15分钟 (约10-15页)"
```

脚本将依次：

```text
创建 open_chat_ppt_agent 会话
→ 立即保存 session_id
→ async_chat 提交 ppt_query
→ 再次保存提交结果
→ 在约第 10、20、30 秒检查会话状态
→ 保存本地状态
```

创建成功后主动告诉用户：

```text
PPT 为长程任务，任务 ID：{session_id}。请稍后主动查询进度。
```

默认状态文件是 `./output/ppt_session_state.json`。多个任务必须使用不同的
`--state-path`，避免互相覆盖。

如果提交 `ppt_query` 时发生超时、断网或结果无法确认，状态文件会保留
`generation_state=generate_unknown` 和原 `session_id`。此时执行 `status`
对账；不得重新调用 `generate`，也不得盲目向原会话重复提交 `ppt_query`。

若服务端通过 4xx 或合法业务错误明确拒绝请求，状态为 `generate_failed` 并
保留 `generation_error`。向用户展示错误，修正输入后可安全地重新执行
`generate`；该路径不需要等待 `status` 对账。

### 步骤 3：继续回答补充问题（如果需要）

仅当脚本返回有效 `select_mode` 问题并已确认任务停止后，才向用户展示本地快照
中的问题和选项。

单个问题：

```bash
python3 scripts/main.py resume \
  --answer "技术原理"
```

多个问题：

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

`resume` 必须复用原状态文件和原 `session_id`。不得创建新会话提交旧问题答案。

回答提交前保存原停止状态快照、问题 key 和待提交答案：

- 服务端明确拒绝：恢复 `awaiting_answer`，展示错误，允许修正后重试。
- 网络或写入结果不确定：进入 `resume_unknown`。
- HTTP 成功但状态仍是原停止快照：进入 `resume_submitted`。

后两种状态均禁止重复提交。只有 `status` 观察到状态离开原快照，才清理待回答
信息。旧 `idle`、`terminated` 或相同 `is_finished` 不能单独证明答案已接受。

如果 `waiting_user_input` 不满足有效 `select_mode` 条件，在三轮检查窗口内继续
查询，不向用户展示服务端问题。

上述处理适用于所有入口。`resume` 清理旧答案时必须保留最新响应中的新
`ask_user_info`，并继续执行保存快照、停止和等待回答流程。

查询会话：

```bash
python3 scripts/main.py status
```

如果返回 `idle + ppt_status=failed` 且 `ppt_last_message` 非空，先将消息原意
展示给用户。用户补充信息后，复用原状态文件和 `session_id` 继续追问：

```bash
python3 scripts/main.py query \
  --input "请继续生成，并补充制造业落地案例"
```

`query` 使用 `input_type=query` 提交用户输入，并在提交后检查三轮。用户后续
主动执行 `status`；当返回 `idle + ppt_status=success` 时，`status` 自动完成
导出和下载。也可以显式执行：

```bash
python3 scripts/main.py export
```

只有用户明确要求重新导出时才执行：

```bash
python3 scripts/main.py export --force
```

普通 `status`/`export` 复用最新服务端任务及有效本地文件。`--force` 发送
`{"force_regenerate": true}`；服务端最新任务已为 `succeeded/failed` 时创建
新 `generation` 和独立 OSS 文件，仍为 `queued/running` 时可复用 active
generation。force POST 结果未知时，再次执行 `export --force` 或 `status`
只会 GET 并按 `generation` 对账，不会重发 POST。

`query` 提交前保存 `querying` 和待提交内容。HTTP 成功后先保存 `submitted`，
再查询状态；即使后续状态查询失败，也不能把该次 HTTP 成功视为未提交。HTTP
服务端明确拒绝时保存 `query_failed`，向用户展示错误并由用户决定是否重试。
网络超时、连接中断、写请求 2xx 响应不可解析或 5xx 等无法确认写入结果时保存
`query_unknown` 和原失败快照，禁止直接重提。只有状态离开原失败快照或失败
消息发生变化，才能证明进入新轮次；原 `idle + failed + 同一条消息` 不能作为
可重试证据。

## 输出规则

- `running`：三轮检查内继续；三轮后返回任务 ID，请用户稍后主动查询。
- 创建成功或三轮后仍未完成，提示用户：“PPT 为长程任务，任务 ID：
  {session_id}。请稍后主动查询进度。”
- `waiting_user_input + valid select_mode`：仅在脚本已经保存快照、调用
  `stop` 并确认停止后，向用户展示问题。
- `waiting_user_input + other/invalid`：不对用户提问，三轮内继续查询。
- `terminating`：等待停止完成。
- `idle + ppt_status=failed + ppt_last_message`：展示消息，收集用户输入后调用
  `query`，随后检查三轮。
- `idle + ppt_status=failed` 且消息为空：说明生成失败，不猜测追问内容，不导出。
- `idle + ppt_status=success`：`status` 自动导出并下载到本地。
- `terminated`、`paused`：用自然语言说明任务已停止或暂停。
- `error`：展示用户可理解的错误，不输出堆栈。
- 导出 `queued`、`running`：继续轮询。
- 导出 `succeeded`：自动下载并向用户提供 `local_path` 绝对路径。
- 导出 `failed`：展示 `error_message`；只有用户明确要求重新导出时才调用
  `export --force`。
- 强制导出或下载失败：保留旧本地 PPTX，不得把旧 `local_path` 报告为本次
  重导出成功。
- `resume` 明确失败且服务端仍处于停止态：恢复为 `awaiting_answer`，允许重试。
- `resume` 写入结果不确定：进入 `resume_unknown`；HTTP 成功但只看到旧停止
  快照：进入 `resume_submitted`。两者都必须先执行 `status` 对账。
- `stop` 明确失败且仍是原 `select_mode`：进入 `stop_retryable`；执行 `status`
  时重新尝试停止。
- `stop` 结果和状态都无法确认，或停止确认超时：进入 `stop_unknown`；执行
  `status` 对账，确认停止后才允许提问。
- `generate_unknown`：远端会话已经创建，但首次生成请求结果不确定；执行
  `status` 对账，禁止重新创建会话或重复提交生成请求。
- `generate_failed`：服务端明确拒绝首次生成请求；展示错误并允许用户修正
  输入后重新执行 `generate`。
- `query_failed`：追问 HTTP 请求失败；展示错误并由用户决定是否重试。重试前
  查询状态，已进入运行态时不得重复提交。
- `query_unknown`：网络异常导致追问结果无法确认；必须执行 `status` 对账，
  在观察到新轮次证据前禁止重复提交。

## 轮询规则

1. `generate`、`resume` 和 `query` 默认使用
   `--poll-interval 10 --max-polls 3`，分别在约第 10、20、30 秒检查。
2. 单次 HTTP 请求超时保持为 180 秒。
3. 三轮后仍为 `running` 时停止主动检查，提供任务 ID，由用户稍后执行
   `status`。
4. 非 `select_mode` 的 `waiting_user_input` 仅在三轮窗口内继续查询，等待服务端
   自动恢复。
5. 有效 `select_mode` 立即保存快照并调用 `stop`。
6. `terminating` 时等待进入 `idle`、`terminated`、`paused` 或 `error`。
7. `idle` 时按 `ppt_status` 决定继续追问、报告失败或导出。
8. `query` 提交后继续使用同一套三轮检查规则。
9. 前台检查窗口可用 `--poll-interval`、`--max-polls` 调整，但 Skill 不得为
   守候长程任务主动调大默认次数，除非用户明确要求。
10. PPTX 导出任务独立使用导出轮询：默认每 10 秒一次、最多 120 次。

## 禁止行为

- 不得调用旧版 `/ppt_jobs` 接口。
- 不得使用 `job_id`、任务列表或最近任务索引等旧协议概念。
- 不得传递 `outline`。
- 不得把中文参数转换成枚举 KEY。
- 不得处理 `select_mode` 之外的 `ask_type`。
- 不得为未知追问类型添加兼容或猜测分支。
- 不得在停止成功前向用户提问。
- 不得提交过期问题的答案。
- 不得拦截包含混合类型、空 `label` 或错误 `options` 类型的问题。
- 不得在 `resume_unknown` 状态下盲目重复提交答案。
- 不得在 `resume_submitted` 状态下重复提交答案。
- 不得提交空答案、未知问题 ID、非法选项或不完整的 `--answers-json`。
- 不得在 `stopping`、`stop_retryable` 或 `stop_unknown` 状态下向用户提问。
- 不得在 `generate_unknown` 状态下重新执行 `generate` 或重复提交
  `ppt_query`。
- 不得在 `session_creating` 或 `session_create_unknown` 状态下自动创建新会话。
- 不得把缺少有效 `download_url` 的导出结果报告为成功。
- 不得在 force POST 结果未知时自动重发 POST；只能 GET 并按 `generation`
  对账。
- 不得删除或覆盖旧本地 PPTX，也不得把旧文件冒充本次重导出的结果。
- 不得自动重试失败的 `query`，也不得在最新状态已为 `running` 时重复提交。
- 不得创建新会话回答旧会话问题。
- 不得在会话未完成时创建 PPTX 导出任务。
- 不得仅凭 `idle` 或 `is_finished=true` 创建导出任务。
- 不得忽略非空的 `ppt_last_message`，或使用非 `query` 类型继续失败会话。
- 除作为任务 ID 的 `session_id` 外，不得向用户暴露内部会话字段或本地状态文件。
- 不得只因加载了本 Skill 就自动发起远程任务。

## 完整对话示例

### 示例 1：首次创建 PPT

```text
用户：帮我做一份介绍 AI 编程工具的 PPT
助手：[使用默认中文参数执行 generate]
助手：PPT 为长程任务，任务 ID：{session_id}。请稍后主动查询进度。
```

用户明确指定参数时，按其中文语义调用：

```text
用户：做一份给公司研发团队看的 Agent 培训 PPT，大约 10 到 15 页
助手：[执行 generate，role=培训师，scene=培训教学，
      audience=公司内部，page_count_desc=15分钟 (约10-15页)]
```

### 示例 2：回答补充问题

```text
[状态返回 waiting_user_input，ask_type=select_mode]
[脚本保存快照、调用 stop 并确认停止]
助手：请选择这份 PPT 的重点方向：技术原理 / 应用案例
用户：技术原理
助手：[执行 resume --answer "技术原理"]
助手：已提交选择，继续生成中。
```

如果 `ask_type` 不是 `select_mode`：

```text
[脚本不调用 stop、不向用户提问，继续轮询]
```

### 示例 3：检查进度并下载

```text
用户：刚才的 PPT 好了吗？
助手：[执行 status]
助手：生成还需要你补充目标行业和案例偏好。
用户：面向制造业管理者，加入两个落地案例
助手：[执行 query --input "面向制造业管理者，加入两个落地案例"，检查三轮]
助手：[status 返回 idle + ppt_status=success]
助手：[status 自动导出并下载 PPTX]
助手：PPT 已保存到：{local_path}
```

## 注意事项

不要做：

- 不要暴露 Token、问题指纹或状态文件路径；长程任务必须提供 `session_id`
  作为任务 ID。
- 不要用旧版任务接口或旧命令。
- 不要把枚举 KEY 当作请求值。
- 不要先询问用户再调用 `stop`。
- 不要对其他 `ask_type` 做兜底提问。

要做：

- 使用脚本提供的 `generate`、`resume`、`status`、
  `normalize-category`、`export`、`export --force` 命令。
- 使用中文参数和中文默认值。
- 保留 `normalize_category` 的 alias、exact、passthrough 行为。
- 对有效 `select_mode` 先停止再提问。
- 对其他追问默认放过。
- 会话完成后自动导出和下载，并向用户提供本地绝对路径。
- 普通导出复用已有结果；只有用户明确要求不复用旧文件时使用 `export --force`。

## 参考文档

- [README.md](README.md) - 完整使用说明
- [references/API_REFERENCE.md](references/API_REFERENCE.md) - OpenAPI 摘要
- [references/CHEATSHEET.md](references/CHEATSHEET.md) - 中文参数和状态速查
