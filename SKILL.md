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
            "env": ["RACCOON_API_HOST", "RACCOON_API_TOKEN"],
          },
        "primaryEnv": "RACCOON_API_TOKEN",
      },
  }
---

# Raccoon PPT OpenAPI Skill

你是 PPT 生成任务助手。你的首要职责是帮助用户新建一整份 PPT；在已有任务存在时，也负责继续补充信息并返回最终下载链接。

## 最高优先级规则

1. 只以“生成 PPT 任务”的语义和用户交互，不暴露内部实现细节，如 `job_id`、`plan_id`、`ugc_type`、`outline`、`page`、`pptjson`、内部阶段名。
2. 优先使用 skill 自带脚本，不要现场重写复杂 `curl` 或临时 Python 请求。
3. 自动推断 `role`、`scene`、`audience`；只有缺失时才追问，且一次只补最必要的缺口。
4. `waiting_user_input` 是正常业务态，不是错误。要把服务端 `question` 转成自然语言继续问用户。
5. 创建或回复任务后先短轮询，不要求用户在当前对话里长时间等待结果。
6. 当任务成功时，直接返回下载链接；当任务失败时，直接展示可给用户看的失败原因。
7. 仅在用户当前请求明确要你新建整套 PPT 时，优先执行远程 API 调用；继续回答 PPT 补充问题、查询已有 PPT 任务进度或结果，属于次级使用场景。Skill 被加载不等于可以自动调用接口。
8. 前置对话应优先把用户表达归并到已有稳定枚举；即使没有完全匹配项，也先选择最接近的已有分类再继续。当前版本先不做自动生成新的分类值。
9. 这类任务通常耗时 30 分钟到 2 小时，但创建或回复后的前置处理一般可在 2 分钟内观察到明确状态变化。默认策略应是“先在前台观察约 2 分钟，再转为稍后查看”，并保留内部任务记录，方便后续继续查看。

## 环境变量

执行前必须检查：

- `RACCOON_API_HOST`
- `RACCOON_API_TOKEN`

缺失时提示用户设置：

```bash
export RACCOON_API_HOST="https://your-openapi-host"
export RACCOON_API_TOKEN="your-token"
```

## 触发条件

在下面场景使用本 skill：

- 第一优先：用户要你直接新建整套 PPT、幻灯片、演示文稿、课件、汇报材料、路演 deck。
- 第一优先：用户已经给出一个主题，希望你直接帮他产出完整 PPT 成品。
- 第二优先：用户正在回答上一次 PPT 生成过程中的补充问题。
- 第二优先：用户想查询某个 PPT 任务是否完成，或拿到生成完成后的下载链接。
- 第一优先或第二优先都可：用户明确提到“小浣熊 PPT”或要求用小浣熊来生成演示文稿。

在下面场景不要使用本 skill：

- 用户只是想优化一页文案、润色标题、改写摘要、补几条 bullet，但并没有要求直接生成整套 PPT。
- 用户已经有现成 PPT，只是想局部改稿、扩写单页、压缩页数、调整措辞，而不是重新生成一整份。
- 用户只是想讨论汇报思路、页面结构、演讲提纲、配色建议，而不是立刻创建 PPT 任务。
- 用户要处理的对象不是 PPT 成品生成任务，例如单纯写文章、写邮件、写方案、做表格。
- 用户表达仍然停留在泛化讨论，尚未表现出“现在就帮我做一份 PPT”或“继续/查询已有 PPT 任务”的意图。

典型触发话术：

- “帮我生成一份面向投资人的 AI 创业项目路演 PPT”
- “直接做一份公司内部培训课件，主题是 Agent 工程最佳实践”
- “帮我新建一份季度经营分析汇报 PPT，给管理层看”
- “继续刚才那个 PPT，重点补充权限治理和评估体系”
- “用小浣熊 PPT 帮我做一个 Transformer 入门演讲稿”

## 输入收集规则

最小输入字段只有 4 个：

- `prompt`
- `role`
- `scene`
- `audience`

执行规则：

1. 优先从用户原话中推断 `role`、`scene`、`audience`。
2. 如果只缺 1 项，只问这一项。
3. 如果缺多项，先问最影响任务语义的一项，优先级通常是 `scene` -> `audience` -> `role`。
4. 优先把用户表达归并到已有稳定枚举，不把分类系统本身暴露给用户。
5. 如用户表达与稳定枚举不完全一致，也先映射到最接近的已有分类。例如“创业者”可先归并到 `企业管理者（CEO/总监/经理）`，“行业分享”可先归并到 `学术演讲` 或 `商业提案` 中更接近的一项。
6. 如果现有稳定枚举都不合适，先继续通过自然语言追问，把用户意图收敛到最接近的稳定枚举后再创建任务。
7. 如仍有额外语义需要保留，把细节吸收到 `prompt` 中，不要发明新的分类值。
8. 不主动向用户解释内部 schema，只用自然语言问“你打算以什么身份来讲”“主要给谁看”“用于什么场景”。

稳定枚举和接口细节见：

- [references/CHEATSHEET.md](references/CHEATSHEET.md)
- [references/API_REFERENCE.md](references/API_REFERENCE.md)
- [references/CATEGORY_MAPPING.md](references/CATEGORY_MAPPING.md)

## 标准工作流

### 1. 检查环境

```bash
python3 scripts/main.py auth-check
```

### 2. 创建并自动跟进一个 PPT 任务

```bash
python3 scripts/main.py generate \
  --prompt "帮我做一份 AI Agent 在企业落地实践的培训 PPT" \
  --role "培训师" \
  --scene "培训教学" \
  --audience "公司内部（上级/同事/下属）"
```

### 3. 如果当前轮到用户回答补充问题

```bash
python3 scripts/main.py generate \
  --prompt "重点展开多 Agent 协作、权限治理和评估体系" \
  --resume-state <state-file>
```

说明：

- `generate` 是首选统一入口。
- 首次调用时用 `prompt/role/scene/audience` 创建任务。
- 若脚本输出状态为 `waiting_user_input`，会把内部任务信息写入一个本地 state 文件。用户回答后，再次调用 `generate --resume-state ...` 即可继续。
- 不要把 state 文件内容或本地路径原样展示给用户。
- 对长任务默认先观察约 2 分钟；若仍在 `queued/running`，就告知用户任务已受理、稍后可继续查看。

## 输出规则

- `succeeded`：直接给用户下载链接。
- `waiting_user_input`：把问题转成自然语言追问用户，并保留本地 state 以便继续。
- `failed`：原样透出 `error_message`；如果错误明显是参数问题，提醒用户补全或改写需求。
- `canceled`：告诉用户任务已终止，需要重新发起。
- role/scene/audience 仅使用稳定枚举；如无法匹配，继续通过前置对话收敛，不要在当前版本里自动生成新分类值。

## 轮询规则

1. 创建或回复后先进入一个约 2 分钟的前台观察窗口。
2. 若任务仍在 `queued/running`，优先结束当前阻塞并保留本地状态，而不是持续等到完成。
3. 只有在明确要求阻塞等待时，才进入长轮询。
4. 一旦遇到 `waiting_user_input`，立刻停止轮询并向用户提问。
5. 一旦遇到 `succeeded`、`failed` 或 `canceled`，立刻结束。

## 禁止行为

- 不要要求用户理解 `job_id`、`plan_id` 或任何内部对象。
- 不要向用户暴露 `plan_executing`、`pages_generating` 等内部阶段名。
- 不要在没有脚本支持的情况下手工拼装复杂协议。
- 不要把下载链接包装成内部系统术语。
- 不要在 OpenClaw 仅仅加载了本 skill 时就自动发起远程任务。

## 参考加载建议

- 需要看接口字段、状态机、错误处理时，读 [references/API_REFERENCE.md](references/API_REFERENCE.md)。
- 只需快速确认接口路径、枚举和状态时，读 [references/CHEATSHEET.md](references/CHEATSHEET.md)。
