# PPT OpenAPI 速查

## 认证

```text
Authorization: Bearer $RACCOON_API_TOKEN
User-Agent: raccoon-ppt-skill/{version.txt 中的版本}
X-Raccoon-PPT-Skill-Version: {version.txt 中的版本}
```

版本升级只修改仓库根目录的 `version.txt`（SemVer），可执行
`python3 scripts/main.py --version` 检查生效版本。

基础地址：

```text
$RACCOON_API_HOST/api/open/office/v2
```

## 核心接口

| 功能 | 方法 | 路径 |
| --- | --- | --- |
| 创建 Agent 会话 | POST | `/agent/pptx/sessions` |
| 发起异步对话 | POST | `/agent/pptx/sessions/{session_id}/async_chat` |
| 查询会话状态 | GET | `/agent/pptx/sessions/{session_id}/status` |
| 停止当前对话 | POST | `/agent/pptx/sessions/{session_id}/stop` |
| 创建、复用或强制重建 PPTX 导出任务 | POST | `/agent/pptx/sessions/{session_id}/artifacts/export_task` |
| 查询 PPTX 导出任务 | GET | `/agent/pptx/sessions/{session_id}/artifacts/export_task` |

## 最小请求体

创建会话：

```json
{
  "title": "Transformer 介绍",
  "agent_type": "open_chat_ppt_agent"
}
```

提交 PPT 生成请求：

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

PPT Client 不支持 `outline`，请求中不得包含该字段。

回复 `select_mode`：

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

PPT 失败后继续追问：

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

所有 `async_chat` 请求默认显式传：

```json
{
  "enable_web_search": true,
  "enable_deep_research": true
}
```

## 对外状态

| 状态 | 含义 | Skill 动作 |
| --- | --- | --- |
| `running` | 后台处理中 | 三轮后返回任务 ID，等待用户主动查询 |
| `waiting_user_input` + valid `select_mode` | 等待模式选择 | 保存快照、stop、确认停止后提问 |
| `waiting_user_input` + other/invalid | 服务端自动倒计时 | 默认放过并继续轮询 |
| `terminating` | 正在停止 | 等待停止完成 |
| `terminated` | 已停止 | 通知用户 |
| `paused` | 已暂停 | 通知用户 |
| `idle` + `ppt_status=failed` + 非空 `ppt_last_message` | PPT 未生成，Agent 给出补充说明 | 展示消息，收集用户输入后用 `query` 继续轮询 |
| `idle` + `ppt_status=failed` + 空消息 | PPT 未生成且无有效说明 | 报告失败，不追问、不导出 |
| `idle` + `ppt_status=success` | PPT 生成成功 | 自动导出、下载并返回本地路径 |
| `error` | 执行失败 | 展示用户友好错误 |

`select_mode` 结构有效条件：`options` 必须为列表，且每项都是带非空 `label`
的对象；`allow_free_text=true` 时允许空列表。混合类型、空标签和错误类型均按
无效追问放过。

本地生成提交状态：

| `generation_state` | 含义 | Skill 动作 |
| --- | --- | --- |
| `session_creating` | 已保存请求信息，正在创建会话 | 禁止并发或自动重试 |
| `session_create_failed` | 服务端明确拒绝创建会话 | 展示错误，修正后可重新生成 |
| `session_create_unknown` | 创建结果不确定且无 `session_id` | 人工确认，不能自动恢复 |
| `session_created` | 已创建远端会话并保存 `session_id` | 准备提交生成请求 |
| `submitting` | 正在提交 `ppt_query` | 不创建新会话 |
| `generate_failed` | 服务端明确拒绝生成请求 | 展示错误，修正输入后可重新生成 |
| `generate_unknown` | 提交结果不确定 | 用 `status` 对账，禁止重建或重复提交 |
| `submitted` | 已确认提交或状态证明任务已开始 | 继续状态轮询 |

本地追问提交状态：

| `query_state` | 含义 | Skill 动作 |
| --- | --- | --- |
| `querying` | 已保存待提交内容，正在请求 | 不自动重复提交 |
| `query_failed` | 服务端明确拒绝 | 展示错误，由用户决定是否重试 |
| `query_unknown` | 网络异常、写请求畸形 2xx 或 5xx，写入结果不明确 | 保留原快照，先对账，禁止直接重提 |
| `submitted` | HTTP 已成功返回或远端已运行 | 查询并继续轮询 |

原 `idle + failed + 同一条消息` 不是新轮次证据；状态离开原失败快照或消息变化
后才能完成 `query_unknown` 对账。

回答提交状态：

| `intervention_state` | 含义 | Skill 动作 |
| --- | --- | --- |
| `awaiting_answer` | 尚未提交或明确被拒绝 | 校验答案后允许提交 |
| `resume_unknown` | 写入结果不确定 | 保留快照和答案，先对账，禁止重提 |
| `resume_submitted` | HTTP 成功但仍看到旧停止快照 | 保留快照和答案，先对账，禁止重提 |

旧 `idle/terminated` 不证明答案已接受。`--answer` 必须非空且符合选项约束；
`--answers-json` 必须完整覆盖当前问题并通过字段校验。

导出状态：

| 状态 | `generation` | Skill 动作 |
| --- | --- | --- |
| `not_created` | `0` | 普通导出调用 POST 创建任务 |
| `queued`、`running` | 正整数 | 继续 GET 轮询 |
| `succeeded` | 正整数 | 自动下载并返回 `local_path` |
| `failed` | 正整数 | 展示 `error_message`；明确重导出时使用 `--force` |

`succeeded` 缺少有效 `download_url` 时按协议错误处理；`failed` 缺少错误信息时
使用“导出任务失败”。

## 普通导出 vs 强制重新导出

| 场景 | 命令 | 规则 |
| --- | --- | --- |
| 查询进度或普通导出 | `python3 scripts/main.py status` / `python3 scripts/main.py export` | 复用服务端最新任务及有效本地 PPTX。 |
| 用户明确“重新导出、重新生成 PPTX、不复用旧文件” | `python3 scripts/main.py export --force` | POST `{"force_regenerate": true}`。终态后创建新 `generation` 和独立 OSS 文件；`queued/running` 可复用 active generation。 |
| force POST 结果未知 | 再次 `export --force`，也可 `status` | 只 GET 并按 baseline/claimed `generation` 对账，绝不重发 POST；状态恢复和文件锁保护重复/并发命令。 |
| 新导出、轮询或下载失败 | 报告失败 | 保留旧本地 PPTX；旧 `local_path` 不能报告为本次重导出成功。 |

新 generation 成功下载后才切换本地记录，新文件名带
`.generation-{generation}`，不会覆盖旧文件。

## download_url 使用说明

导出 `succeeded` 时，脚本使用有有效期的 `download_url` 自动下载到状态文件
所在目录，并保存绝对 `local_path`。

重要提示：

- 使用 JSON 解析后的原始字符串。
- 不要手工替换转义字符。
- 不要对整个 URL 再次编码。
- 不要修改 URL 中的签名参数。
- 地址过期后重新查询导出状态获取新地址。

## 当前推荐枚举

Skill 和用户侧使用中文值。枚举 KEY 只用于对照，不作为请求值。

`role`：

| 枚举 KEY（仅对照） | 请求中文值 |
| --- | --- |
| `role_manager` | 企业管理者 (CEO/总监/经理) |
| `role_student` | 学生 |
| `role_researcher` | 研究人员 |
| `role_sales` | 销售 |
| `role_marketing` | 市场 |
| `role_marketing_promotion` | 营销 |
| `role_product_manager` | 产品经理 |
| `role_project_manager` | 项目经理 |
| `role_teacher` | 教师 |
| `role_trainer` | 培训师 |
| `role_finance` | 财务 |
| `role_accounting` | 会计 |
| `role_administration` | 行政 |
| `role_hr` | 人力资源 |

`scene`：

| 枚举 KEY（仅对照） | 请求中文值 |
| --- | --- |
| `scene_work_report` | 工作汇报 |
| `scene_market_research` | 市场调研 |
| `scene_training` | 培训教学 |
| `scene_academic_speech` | 学术演讲 |
| `scene_business_proposal` | 商业提案 |
| `scene_event_planning` | 活动策划 |

`audience`：

| 枚举 KEY（仅对照） | 请求中文值 |
| --- | --- |
| `audience_internal` | 公司内部 |
| `audience_external_clients` | 外部客户 |
| `audience_investors` | 投资人 |
| `audience_students` | 学生 |
| `audience_public` | 大众群体 |
| `audience_professionals` | 专业人士 |

`page_count_desc`：

| 枚举 KEY（仅对照） | 请求中文值 |
| --- | --- |
| `page_count_1_4` | 3分钟 (约1-4页) |
| `page_count_5_10` | 5分钟 (约5-10页) |
| `page_count_10_15` | 15分钟 (约10-15页) |
| `page_count_15_20` | 30分钟 (约15-20页) |
| `page_count_20_plus` | 30分钟以上 (20页+) |

默认值：

- `role`：`企业管理者 (CEO/总监/经理)`
- `scene`：`工作汇报`
- `audience`：`投资人`
- `page_count_desc`：`5分钟 (约5-10页)`

`normalize_category` 保留原有行为：标准中文为 `exact`，常见别名为 `alias`，
未匹配值为 `passthrough`。未匹配的自定义 `role`、`scene`、`audience`
最多 10 个字符。

## 错误处理口径

- 参数类错误：提示用户补全或缩短输入。
- 网络或单次请求超时：提示稍后查询；单次 HTTP 超时为 180 秒。force POST
  结果未知时只 GET 对账，不得重发 POST。
- 长程生成：默认在约第 10、20、30 秒检查，之后返回任务 ID，等待用户主动
  查询。
- `waiting_user_input`：仅有效 `select_mode` 介入，其他情况默认放过。
- 停止失败或停止超时：不要向用户提问。
- 导出失败：展示 `error_message`；只有用户明确要求重新生成时才使用
  `export --force`，并保留旧本地 PPTX。
- JSON 格式错误：提示检查 `--answers-json`。
