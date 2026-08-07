# PPT OpenAPI Skill Reference

## 1. Skill 边界

本 Skill 只面向以下任务语义：

1. 用户发起完整 PPT 生成。
2. 查询已有 PPT Agent 会话状态。
3. 仅在 `ask_type=select_mode` 时介入服务端追问。
4. 对话完成后异步导出并下载 PPTX。

本 Skill 不向最终用户暴露 Token、问题指纹或本地状态文件。`session_id` 作为
PPT 任务 ID 提供给用户。当前版本使用 Agent Session OpenAPI，不保留旧
`/ppt_jobs` 接口兼容逻辑。

## 2. 最小输入模型

最小必填输入：

```json
{
  "prompt": "string"
}
```

完整输入：

```json
{
  "prompt": "string",
  "title": "string",
  "role": "企业管理者 (CEO/总监/经理)",
  "scene": "工作汇报",
  "audience": "投资人",
  "page_count_desc": "5分钟 (约5-10页)"
}
```

参数策略：

1. 优先从用户需求中提取 `role`、`scene`、`audience` 和页数。
2. 提取不到的字段使用默认值。
3. `role`、`scene`、`audience` 和 `page_count_desc` 直接传中文。
4. 常见别名通过 `normalize_category` 归一为标准中文。
5. 未匹配的自定义 `role`、`scene`、`audience` 原样透传，最多 10 个字符。
6. 枚举 KEY 仅用于对照，不作为请求值。
7. PPT Client 不支持 `outline`，请求中不得包含该字段。

## 3. 内部运行时状态

脚本使用本地 JSON 状态文件维护会话：

```json
{
  "session_id": "string",
  "prompt": "string",
  "status": "running|waiting_user_input|terminating|terminated|paused|idle|error",
  "is_finished": false,
  "generation_state": "session_creating|session_create_failed|session_create_unknown|session_created|submitting|generate_failed|generate_unknown|submitted",
  "client_request_id": "string",
  "generation_error": "string",
  "query_state": "querying|query_failed|query_unknown|submitted",
  "pending_query": "string",
  "query_origin": {},
  "query_error": "string",
  "ppt_status": "success|failed",
  "ppt_last_message": "string",
  "intervention_state": "none|stopping|stop_retryable|stop_unknown|awaiting_answer|resuming|resume_unknown|resume_submitted",
  "resume_origin": {},
  "pending_answers": [],
  "resume_error": "string",
  "pending_ask_user_info": {},
  "pending_question_key": "string",
  "export": {
    "status": "succeeded",
    "generation": 1,
    "local_path": "/absolute/path/result.pptx",
    "file_size": 123456
  },
  "force_export_state": "none|force_export_submitting|force_export_polling|force_export_unknown|force_export_failed",
  "force_export_baseline_generation": 1,
  "force_export_claimed_generation": 2
}
```

说明：

- 默认文件为 `./output/ppt_session_state.json`。
- 多个并行任务应使用不同的 `--state-path`。
- 创建会话 POST 前保存 `session_creating`、`client_request_id` 和必要输入。
  创建结果不确定时进入 `session_create_unknown` 并阻止自动重试。当前接口没有
  幂等键或按客户端请求 ID 查询能力，因此无法自动恢复。
- `create_session` 成功后立即保存 `session_id` 和
  `generation_state=session_created`；不得等到首次轮询完成。
- 调用 `async_chat(ppt_query)` 前保存 `submitting`，成功返回后在首次状态
  轮询前保存 `submitted`。
- `generate_unknown` 表示远端会话已经创建，但生成请求提交结果无法确认；必须
  用 `status` 对账，不得新建会话或盲目重复提交。
- `generate_failed` 表示 4xx 或合法业务错误明确拒绝了首次生成请求；保留
  `generation_error`，修正输入后可以安全地重新执行 `generate`。
- `prompt` 在创建会话前去除首尾空白并校验非空。OpenAPI 未声明额外长度上限，
  Skill 不增加推测性限制。
- `querying` 在追问 HTTP 请求发出前保存，同时保存 `pending_query`。
- 追问 HTTP 返回成功后立即保存 `query_state=submitted`，保留待提交内容和
  `query_origin`，再查询服务端状态；只有状态离开原失败快照后才清除。
- 服务端明确拒绝追问时保存 `query_failed` 和 `query_error`，由用户决定是否
  重试；脚本不自动提交。
- 网络超时、连接中断、写请求收到不可解析或不合法的 2xx envelope，以及写请求
  收到 5xx 时，保存 `query_unknown`、`pending_query` 和 `query_origin`，
  禁止直接重提。
- GET 等只读请求的解析错误仍直接报告，不产生写入结果不确定语义。
- 原 `idle + ppt_status=failed + 同一 ppt_last_message` 不能证明上次请求未被
  接受。只有状态离开原失败快照，或 `ppt_last_message` 发生变化，才能完成对账。
- 再次执行 `query` 前必须查询最新状态；状态已为 `running` 等生成中状态时，
  将本地追问状态对账为 `submitted`，且不再次调用 `async_chat`。
- `pending_ask_user_info` 必须在调用 `stop` 前保存。
- `select_mode` 的 `options` 必须是列表，且每一项均为带非空 `label` 的对象；
  `allow_free_text=true` 时允许空列表。混合类型、空标签或错误类型按无效追问
  放过。
- 问题 ID、问题文本和选项 label 必须是非空字符串，问题 ID 不得重复。
- `allow_free_text` 如出现必须是布尔值。
- 构造答案时再次校验问题快照，协议结构异常统一转换为 `APIError`。
- 四个状态入口统一处理有效 `select_mode`；清理旧回答时保留最新的新问题。
- `ask_user_info` 按最新状态响应处理；最新响应未携带时必须清除旧快照。
- `ppt_status` 仅在最新状态为 `idle` 时有效；离开 `idle` 或最新响应未携带时
  必须清除旧值。
- `ppt_last_message` 仅在 `idle + ppt_status=failed` 且最新响应携带时有效，
  否则必须清除旧值。
- `resume_unknown` 表示答案写入结果不确定；`resume_submitted` 表示 HTTP 已
  成功但状态仍是提交前停止快照。两者都保留 `resume_origin`、问题 key 和
  `pending_answers`，禁止直接重试。
- 只有状态离开 `resume_origin.status_snapshot` 后，才能清理待回答快照。
  与提交前相同的 `idle`、`terminated` 或 `is_finished` 不是接受证据。
- `stop_retryable` 表示停止明确失败且原问题仍有效，`status` 会重新尝试停止。
- `stop_unknown` 表示停止结果无法确认或停止确认超时，必须先通过 `status`
  对账；确认停止前不得向用户提问。
- 内部状态不得直接展示给最终用户；只提取任务 ID、用户问题、失败消息和最终
  本地文件路径。

## 4. 接口定义

请求头统一为：

```text
Authorization: Bearer $RACCOON_API_TOKEN
User-Agent: raccoon-ppt-skill/{version.txt 中的版本}
X-Raccoon-PPT-Skill-Version: {version.txt 中的版本}
```

Skill 版本仅在仓库根目录的 `version.txt` 中维护，采用 SemVer。每次发布只需
bump 该文件；脚本启动时加载并校验该版本。Skill 版本用于识别客户端实现，和
接口路径中的 `/v2` API 协议版本不是同一概念。

接口基地址：

```text
$RACCOON_API_HOST/api/open/office/v2
```

### 4.1 创建会话

```http
POST /api/open/office/v2/agent/pptx/sessions
```

请求体：

```json
{
  "title": "Transformer 介绍",
  "agent_type": "open_chat_ppt_agent"
}
```

响应中的 `session_id` 用于后续所有接口。

字段校验：

- 创建会话响应必须包含非空字符串 `session_id`。
- 状态响应必须包含已知会话 `status`。
- 创建和查询导出任务的响应必须包含合法导出 `status`。
- `succeeded` 必须带非空字符串 `download_url`；`failed` 缺少错误信息时
  规范化为“导出任务失败”。
- 缺字段、错误类型或未知状态统一转换为 `APIError`。

### 4.2 发起异步对话

```http
POST /api/open/office/v2/agent/pptx/sessions/{session_id}/async_chat
```

首次生成：

```json
{
  "input_type": "ppt_query",
  "enable_web_search": true,
  "enable_deep_research": true,
  "payload": {
    "input": "生成一份 Transformer 培训 PPT",
    "ppt_params": {
      "ppt_mode": "html",
      "role": "培训师",
      "scene": "培训教学",
      "audience": "公司内部",
      "page_count_desc": "15分钟 (约10-15页)"
    }
  }
}
```

回答 `select_mode`：

```json
{
  "input_type": "ask_user_answer",
  "enable_web_search": true,
  "enable_deep_research": true,
  "payload": {
    "answers": [
      {
        "question_id": "focus_area",
        "answer": "技术原理",
        "option": "技术原理"
      }
    ]
  }
}
```

PPT 生成失败后的追问：

```json
{
  "input_type": "query",
  "enable_web_search": true,
  "enable_deep_research": true,
  "payload": {
    "input": "请继续生成，并补充制造业落地案例"
  }
}
```

`async_chat` 的两个可选能力参数默认都显式传 `true`：

- `enable_web_search`：是否启用网页搜索。
- `enable_deep_research`：是否启用深度研究模式；接口也接受 `null` 表示使用
  服务端默认值 `true`，但 Skill 固定显式传 `true`。

### 4.3 查询会话状态

```http
GET /api/open/office/v2/agent/pptx/sessions/{session_id}/status
```

`waiting_user_input` 响应包含原始 `ask_user_info`：

```json
{
  "session_id": "session_xxx",
  "is_finished": false,
  "status": "waiting_user_input",
  "ask_user_info": {
    "ask_type": "select_mode",
    "questions": [
      {
        "id": "focus_area",
        "question": "希望重点介绍哪些内容？",
        "allow_free_text": true,
        "options": [
          {
            "label": "技术原理",
            "description": "重点说明核心机制"
          }
        ],
        "multi_select": false
      }
    ]
  }
}
```

`idle` 响应新增 PPT 结果字段：

```json
{
  "session_id": "session_xxx",
  "is_finished": true,
  "status": "idle",
  "ppt_status": "failed",
  "ppt_last_message": "请补充目标行业和案例偏好"
}
```

- `ppt_status` 仅当 `status=idle` 时返回，可取 `success` 或 `failed`。
- `ppt_last_message` 仅当 `ppt_status=failed`，且最新消息满足
  `active_agent=main`、`role=assistant`、`content_type=text` 时返回；内容为
  当前 session 最新一条 Agent 消息。
- `idle + failed + ppt_last_message`：向用户展示消息，取得用户输入后以
  `input_type=query` 继续原会话，再恢复轮询。

追问是否提交成功以 `async_chat` 的 HTTP 返回为准。HTTP 成功后先持久化成功
阶段，再查询状态。服务端明确拒绝时输出错误，由用户决定是否重试；网络异常
进入 `query_unknown`，在观察到状态离开原失败快照前拒绝重复提交。

### 4.4 停止对话

```http
POST /api/open/office/v2/agent/pptx/sessions/{session_id}/stop
```

请求无 body。仅在 Skill 决定介入有效 `select_mode` 时调用。

### 4.5 创建和查询导出任务

```http
POST /api/open/office/v2/agent/pptx/sessions/{session_id}/artifacts/export_task
GET  /api/open/office/v2/agent/pptx/sessions/{session_id}/artifacts/export_task
```

调用 POST 前必须先查询最新会话状态；只有 `status=idle` 且
`ppt_status=success` 时才允许导出。

普通导出使用空请求体，`status` 和 `export` 会复用当前最新 PPT 源版本的最新
服务端任务及有效本地文件。只有用户明确要求“重新导出、重新生成 PPTX、不复用
旧文件”时才使用：

```bash
python3 scripts/main.py export --force
```

其 POST 请求体为：

```json
{
  "force_regenerate": true
}
```

服务端最新任务为 `succeeded` 或 `failed` 时，force 创建新的 `generation`
和独立 OSS 文件；最新任务为 `queued` 或 `running` 时可以复用 active
generation。GET 始终只查询当前源版本的最新任务。

响应的 `generation` 规则：

| 状态/场景 | `generation` |
| --- | --- |
| `not_created` | 必须为 `0` |
| `queued`、`running`、`succeeded`、`failed` | 必须为正整数 |
| 普通 POST 或 GET | 返回服务端最新 generation |
| force 命中 active 任务 | 可返回 baseline generation |
| force 在终态后新建 | 返回大于 baseline 的新 generation |

force POST 结果未知时，CLI 保存 baseline，后续 `status` 或再次执行
`export --force` 只发 GET，绝不自动重发 POST。GET 返回更大 generation，或
返回与 baseline 相同的 `queued/running`，才可认领该 generation；相同的终态、
更小 generation 或认领后的 generation 漂移都保持 unknown，不把结果归因于
本次重导出。并发与重复命令使用同一状态文件锁，并优先恢复 pending force
状态。

新 generation 成功下载后才更新 `export.local_path`，文件名带
`.generation-{generation}`。POST、轮询或下载失败均保留旧本地 PPTX 和旧成功
记录，不得把旧文件报告为本次重导出成功。

## 5. 状态机

```text
collect_prompt
  -> normalize_chinese_params
  -> create_session
  -> persist session_created
  -> persist submitting
  -> async_chat(ppt_query)
  -> persist submitted
  -> poll_status
       -> running -> poll_status
       -> waiting_user_input + valid select_mode
            -> persist ask_user_info
            -> stop
            -> wait stopped
            -> ask user
            -> async_chat(ask_user_answer)
            -> poll_status
       -> waiting_user_input + other/invalid
            -> pass through
            -> poll_status
       -> idle + ppt_status=failed + ppt_last_message
            -> show message
            -> async_chat(query)
            -> poll_status
       -> idle + ppt_status=success -> export_task
       -> idle + ppt_status=failed + empty message -> report failure
       -> terminated/paused/error -> end
```

## 6. 轮询建议

生成和回答后的默认轮询：

- 间隔：10 秒。
- 最大次数：3。
- 检查时点：约第 10、20、30 秒。
- 单次 HTTP 请求超时：180 秒。

完整 PPT 生成通常需要 20 分钟到 1 小时。三轮后仍未完成时正常返回
`session_id`，等待用户稍后主动执行 `status`；前台检查窗口和单次 HTTP 请求
超时是两个独立概念。

停止确认默认每 10 秒轮询一次、最多 24 次。导出默认每 10 秒轮询一次、最多
120 次。

`waiting_user_input` 通常伴随约 30 秒服务端倒计时：

- 有效 `select_mode`：立即保存快照并停止任务。
- 其他或无效类型：继续轮询，等待服务端按随机值自动恢复。

答案提交前保存状态快照、问题 key 和答案。HTTP 成功后记录
`resume_submitted`，结果不确定时记录 `resume_unknown`。两者都主动查询状态，
但只有状态离开提交前快照才能清理待回答信息；旧 `idle/terminated` 不属于答案
已接受的正向证据。

答案校验：

- `--answer` 必须为非空字符串；非自由文本题必须匹配选项 label。
- `--answers-json` 必须解析为非空数组，完整覆盖当前全部问题。
- 每项必须具有当前问题的 `question_id` 和非空 `answer`；问题 ID 不得未知、
  重复或遗漏。
- `option` 如存在必须匹配服务端选项；非自由文本题必须提供可确定的合法选项。

## 7. 对用户的话术约束

- 创建后说明完整生成通常需要 20 分钟到 1 小时。
- `running` 三轮后提供 `session_id` 作为任务 ID，请用户稍后主动查询。
- 仅在有效 `select_mode` 已停止后，把问题和选项改写成自然语言。
- 其他 `ask_type` 不向用户提问。
- `status` 发现成功后自动导出下载，并提供本地绝对路径。
- 失败时不输出堆栈，只给用户可理解的原因。
- 不展示状态文件路径；会话标识仅作为 PPT 任务 ID 展示。

## 8. 命令行入口约定

固定命令：

```bash
python3 scripts/main.py generate --prompt "..."
python3 scripts/main.py resume --answer "..."
python3 scripts/main.py resume --answers-json '[...]'
python3 scripts/main.py status
python3 scripts/main.py query --input "..."
python3 scripts/main.py normalize-category role "老板"
python3 scripts/main.py export
python3 scripts/main.py export --force
```

其中：

- `generate` 创建会话、提交 `ppt_query`、检查三轮并保存状态。
- `generate` 在会话创建和异步提交后分别持久化，确保异常时仍可用 `status`
  恢复。
- `resume` 只处理已经停止且等待回答的 `select_mode`。
- `status` 查询状态文件对应的会话，成功时自动导出和下载。
- `query` 仅在 `idle + ppt_status=failed + ppt_last_message` 时提交用户补充
  输入，并检查三轮。
- `normalize-category` 检查中文分类归一化。
- `export` 复用最新 PPTX 导出任务和有效本地文件，成功后自动下载。
- `export --force` 仅用于用户明确要求不复用旧文件的重导出；结果未知时重复
  命令只执行 GET + `generation` 对账，不重发 POST。

## 9. OpenClaw 响应模板

### 9.1 正在生成

```text
PPT 为长程任务，任务 ID：{session_id}。请稍后主动查询进度。
```

### 9.2 需要模式选择

仅适用于有效 `select_mode` 已停止：

```text
继续生成前需要确认一个选项：{question}
可选项：{options}
```

### 9.3 已完成

```text
PPT 内容已生成完成，正在自动导出并下载 PPTX。
```

### 9.4 导出成功

```text
PPT 已导出并保存到：{local_path}
```

只有新 generation 已成功下载时，才使用这句话报告强制重导出成功；失败时保留
旧本地 PPTX，但不得把旧路径作为本次结果。

### 9.5 失败

```text
这次 PPT 任务未能完成：{error_message}
```
