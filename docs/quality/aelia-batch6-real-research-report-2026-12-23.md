# 协同调研报告：个人 Agent 协调架构、任务派工、独立验收与现有 SKILL.md 开源实现

状态：**部分完成（存在缺口）**（`partial`） · 2 轮 · 云端计费上界 ¥0.0201
公开文档调研标记为「文档写了」，与「我们试过了」严格区分；技能仅供参考，未安装。

## 目标覆盖清单（D5）

| 编号 | 目标 | 状态 | 贡献者 |
|---|---|---|---|
| G1 | 主流个人 Agent 协调架构与任务派工机制 | **缺失** | — |
| G2 | 独立验收与失败返工机制 | **缺失** | — |
| G3 | 可直接参考的开源 SKILL.md 技能实现 | 已覆盖 | deepseek-flash-reviewer-r1 |

## 项目差异对比（C6）

| 项目 | 许可 | 谁派工 | 谁验收 | 失败后怎么办 |
|---|---|---|---|---|
| geekjourneyx/md2wechat-skill | NOASSERTION | 由 Claude Code、Codex、WorkBuddy、OpenClaw 等宿主 Agent 调用该 CLI；仓库 AGENTS.md 规定协作规则（先检查工作树与范围文件、跨文件边界先声明等），但未描述多 Agent 之间的任务派工或调度机制。（[E2](https://github.com/geekjourneyx/md2wechat-skill/blob/f5d29d5b2cd664ab2e08b4b1d7d85ed225215ddf/README.md)） | 发布前用 `inspect --json` 检查标题、摘要、图片、cover 与 draft readiness；创建草稿前先按同一目标检查，再显式执行 `convert --draft`，检查与写入拆成两步。（[E4](https://github.com/geekjourneyx/md2wechat-skill/blob/f5d29d5b2cd664ab2e08b4b1d7d85ed225215ddf/README.md)） | 未知 |

## 事实与建议分栏（D3）

### 左栏 · 已核验证据事实
- **[E1 · 文档写了]** md2wechat 定位为「面向 AI Agent 的微信公众号创作与发布 CLI」。
  - 出处：[geekjourneyx/md2wechat-skill](https://github.com/geekjourneyx/md2wechat-skill/blob/f5d29d5b2cd664ab2e08b4b1d7d85ed225215ddf/README.md)（版本 `f5d29d5b2cd6`，访问 `2026-12-23T14:30:51.430880Z`）
  - 原文摘录：`**面向 AI Agent 的微信公众号创作与发布 CLI**`
- **[E2 · 文档写了]** 该 CLI 可被 Claude Code、Codex、WorkBuddy、OpenClaw 等 Agent 调用，也可在 DeepSeek Harness（DSH）中以 dsh-md2wechat 插件使用。
  - 出处：[geekjourneyx/md2wechat-skill](https://github.com/geekjourneyx/md2wechat-skill/blob/f5d29d5b2cd664ab2e08b4b1d7d85ed225215ddf/README.md)（版本 `f5d29d5b2cd6`，访问 `2026-12-23T14:30:51.430880Z`）
  - 原文摘录：`在 [DeepSeek Harness（DSH）](docs/DSH.md) 中用 dsh-md2wechat 插件边写边预览，或让 Claude Code、Codex、WorkBuddy、OpenClaw 等 Agent 调用 CLI。`
- **[E3 · 文档写了]** md2wechat 把公众号发布流程拆成一组「可验证的 CLI 命令」。
  - 出处：[geekjourneyx/md2wechat-skill](https://github.com/geekjourneyx/md2wechat-skill/blob/f5d29d5b2cd664ab2e08b4b1d7d85ed225215ddf/README.md)（版本 `f5d29d5b2cd6`，访问 `2026-12-23T14:30:51.430880Z`）
  - 原文摘录：`md2wechat 把公众号发布流程拆成一组可验证的 CLI 命令：`
- **[E4 · 文档写了]** `inspect --json` 作为发布前检查，输出标题、摘要、图片、cover 与 draft readiness。
  - 出处：[geekjourneyx/md2wechat-skill](https://github.com/geekjourneyx/md2wechat-skill/blob/f5d29d5b2cd664ab2e08b4b1d7d85ed225215ddf/README.md)（版本 `f5d29d5b2cd6`，访问 `2026-12-23T14:30:51.430880Z`）
  - 原文摘录：`| 发布前检查 | `inspect --json` 输出标题、摘要、图片、cover、draft readiness |`
- **[E5 · 文档写了]** 面向 Agent 自动化提供 `capabilities`、`doctor`、`themes`、`layout`、`providers` 等 discovery 命令。
  - 出处：[geekjourneyx/md2wechat-skill](https://github.com/geekjourneyx/md2wechat-skill/blob/f5d29d5b2cd664ab2e08b4b1d7d85ed225215ddf/README.md)（版本 `f5d29d5b2cd6`，访问 `2026-12-23T14:30:51.430880Z`）
  - 原文摘录：`| Agent 自动化 | `capabilities`、`doctor`、`themes`、`layout`、`providers` 等 discovery 命令 |`
- **[E6 · 文档写了]** 多平台草稿流程为：本地准备正文，宿主复用已登录浏览器，按内置步骤写入知乎、CSDN、头条、腾讯云开发者社区草稿。
  - 出处：[geekjourneyx/md2wechat-skill](https://github.com/geekjourneyx/md2wechat-skill/blob/f5d29d5b2cd664ab2e08b4b1d7d85ed225215ddf/README.md)（版本 `f5d29d5b2cd6`，访问 `2026-12-23T14:30:51.430880Z`）
  - 原文摘录：`| 多平台草稿 | 本地准备正文，宿主复用已登录浏览器，按内置步骤写入知乎、CSDN、头条、腾讯云开发者社区草稿 |`
- **[E7 · 文档写了]** 多账号发布采用命名公众号账号，本地只读发现，不输出 Secret。
  - 出处：[geekjourneyx/md2wechat-skill](https://github.com/geekjourneyx/md2wechat-skill/blob/f5d29d5b2cd664ab2e08b4b1d7d85ed225215ddf/README.md)（版本 `f5d29d5b2cd6`，访问 `2026-12-23T14:30:51.430880Z`）
  - 原文摘录：`| 多账号发布 | 命名公众号账号，本地只读发现，不输出 Secret |`
- **[E8 · 文档写了]** 创建微信草稿需先按同一目标检查，再显式执行副作用（`convert --draft`），即检查与写入被拆成两步。
  - 出处：[geekjourneyx/md2wechat-skill](https://github.com/geekjourneyx/md2wechat-skill/blob/f5d29d5b2cd664ab2e08b4b1d7d85ed225215ddf/README.md)（版本 `f5d29d5b2cd6`，访问 `2026-12-23T14:30:51.430880Z`）
  - 原文摘录：`以上命令不会上传图片或创建草稿。需要创建微信草稿时，先按同一目标检查，再显式执行副作用：`
- **[E9 · 文档写了]** 仓库根目录存在名为「Agent 协作规范」的 AGENTS.md 文件。
  - 出处：[geekjourneyx/md2wechat-skill](https://github.com/geekjourneyx/md2wechat-skill/blob/f5d29d5b2cd664ab2e08b4b1d7d85ed225215ddf/AGENTS.md)（版本 `f5d29d5b2cd6`，访问 `2026-12-23T14:30:51.430880Z`）
  - 原文摘录：`# Agent 协作规范`
- **[E10 · 文档写了]** 该规范声明仓库是处于稳定化阶段的 Go CLI 项目，并把文档与执行规则视为产品的一部分。
  - 出处：[geekjourneyx/md2wechat-skill](https://github.com/geekjourneyx/md2wechat-skill/blob/f5d29d5b2cd664ab2e08b4b1d7d85ed225215ddf/AGENTS.md)（版本 `f5d29d5b2cd6`，访问 `2026-12-23T14:30:51.430880Z`）
  - 原文摘录：`This repository is a Go CLI project in stabilization. Treat documentation and execution rules as part of the product.`
- **[E11 · 文档写了]** 协作规则第 1 条：先检查当前工作树与本次任务范围内的确切文件。
  - 出处：[geekjourneyx/md2wechat-skill](https://github.com/geekjourneyx/md2wechat-skill/blob/f5d29d5b2cd664ab2e08b4b1d7d85ed225215ddf/AGENTS.md)（版本 `f5d29d5b2cd6`，访问 `2026-12-23T14:30:51.430880Z`）
  - 原文摘录：`1. Start by checking the current tree and the exact files that are in scope.`
- **[E12 · 文档写了]** 协作规则第 2 条：除非明确要求，不要回退用户的改动。
  - 出处：[geekjourneyx/md2wechat-skill](https://github.com/geekjourneyx/md2wechat-skill/blob/f5d29d5b2cd664ab2e08b4b1d7d85ed225215ddf/AGENTS.md)（版本 `f5d29d5b2cd6`，访问 `2026-12-23T14:30:51.430880Z`）
  - 原文摘录：`2. Do not revert user changes unless explicitly asked.`
- **[E13 · 文档写了]** 协作规则第 3 条：优先使用 `apply_patch` 编辑，避免破坏性命令。
  - 出处：[geekjourneyx/md2wechat-skill](https://github.com/geekjourneyx/md2wechat-skill/blob/f5d29d5b2cd664ab2e08b4b1d7d85ed225215ddf/AGENTS.md)（版本 `f5d29d5b2cd6`，访问 `2026-12-23T14:30:51.430880Z`）
  - 原文摘录：`3. Prefer `apply_patch` for edits and avoid destructive commands.`
- **[E14 · 文档写了]** 协作规则第 4 条：改动保持限定范围；任务跨文件边界时，须在编辑前声明边界。
  - 出处：[geekjourneyx/md2wechat-skill](https://github.com/geekjourneyx/md2wechat-skill/blob/f5d29d5b2cd664ab2e08b4b1d7d85ed225215ddf/AGENTS.md)（版本 `f5d29d5b2cd6`，访问 `2026-12-23T14:30:51.430880Z`）
  - 原文摘录：`4. Keep changes scoped; if a task crosses file boundaries, state the boundary before editing.`
- **[E15 · 文档写了]** 协作规则第 5 条：除非任务明确要求破坏性变更，保持 CLI 与文档兼容。
  - 出处：[geekjourneyx/md2wechat-skill](https://github.com/geekjourneyx/md2wechat-skill/blob/f5d29d5b2cd664ab2e08b4b1d7d85ed225215ddf/AGENTS.md)（版本 `f5d29d5b2cd6`，访问 `2026-12-23T14:30:51.430880Z`）
  - 原文摘录：`5. Preserve CLI and documentation compatibility unless the task explicitly calls for a breaking change.`
- **[E16 · 文档写了]** 协作规则第 6 条：任务依赖 providers、themes 或 prompt 模板时，优先用 CLI discovery 输出而非猜测或过期文档。
  - 出处：[geekjourneyx/md2wechat-skill](https://github.com/geekjourneyx/md2wechat-skill/blob/f5d29d5b2cd664ab2e08b4b1d7d85ed225215ddf/AGENTS.md)（版本 `f5d29d5b2cd6`，访问 `2026-12-23T14:30:51.430880Z`）
  - 原文摘录：`6. When a task depends on providers, themes, or prompt templates, prefer CLI discovery output over guessing or stale docs.`

### 右栏 · 霄的建议（推断与取舍）
1. **[霄的建议]** 在霄的协调架构中采用「检查与副作用分离」的两步派工模式：先由执行 Agent 运行只读检查（如 inspect --json 类命令）产出结构化 readiness，再由协调者决定是否授权执行写入类副作用。
   - 理由：md2wechat 明确把发布前检查与创建草稿拆成两步，且检查输出结构化字段，便于协调者做门禁判断。
   - 验收方法：在霄的流程中确认存在只读检查命令与显式副作用命令两个独立步骤，并验证检查输出可被程序解析。
   - 依据：[E3](https://github.com/geekjourneyx/md2wechat-skill/blob/f5d29d5b2cd664ab2e08b4b1d7d85ed225215ddf/README.md) [E4](https://github.com/geekjourneyx/md2wechat-skill/blob/f5d29d5b2cd664ab2e08b4b1d7d85ed225215ddf/README.md) [E8](https://github.com/geekjourneyx/md2wechat-skill/blob/f5d29d5b2cd664ab2e08b4b1d7d85ed225215ddf/README.md)
2. **[霄的建议]** 为霄的 Agent 协作规范（AGENTS.md 类文件）纳入范围声明、禁止回退用户改动、优先补丁式编辑、保持兼容、优先 CLI discovery 而非猜测等规则。
   - 理由：md2wechat 的 AGENTS.md 给出了可直接借鉴的六条协作规则，且该仓库把文档与执行规则视为产品的一部分。
   - 验收方法：检查霄的协作规范文件是否包含范围声明、禁止回退、补丁编辑、兼容性、discovery 优先等条目，并确认规则可被 Agent 读取执行。
   - 依据：[E9](https://github.com/geekjourneyx/md2wechat-skill/blob/f5d29d5b2cd664ab2e08b4b1d7d85ed225215ddf/AGENTS.md) [E10](https://github.com/geekjourneyx/md2wechat-skill/blob/f5d29d5b2cd664ab2e08b4b1d7d85ed225215ddf/AGENTS.md) [E11](https://github.com/geekjourneyx/md2wechat-skill/blob/f5d29d5b2cd664ab2e08b4b1d7d85ed225215ddf/AGENTS.md) [E12](https://github.com/geekjourneyx/md2wechat-skill/blob/f5d29d5b2cd664ab2e08b4b1d7d85ed225215ddf/AGENTS.md) [E13](https://github.com/geekjourneyx/md2wechat-skill/blob/f5d29d5b2cd664ab2e08b4b1d7d85ed225215ddf/AGENTS.md) [E14](https://github.com/geekjourneyx/md2wechat-skill/blob/f5d29d5b2cd664ab2e08b4b1d7d85ed225215ddf/AGENTS.md) [E15](https://github.com/geekjourneyx/md2wechat-skill/blob/f5d29d5b2cd664ab2e08b4b1d7d85ed225215ddf/AGENTS.md) [E16](https://github.com/geekjourneyx/md2wechat-skill/blob/f5d29d5b2cd664ab2e08b4b1d7d85ed225215ddf/AGENTS.md)
3. **[霄的建议]** 将 md2wechat 的 SKILL.md 作为「单 Agent 调用 CLI 型技能」的参考模板，而非多 Agent 协调或独立验收的参考实现。
   - 理由：现有材料只显示该技能是 CLI 操作规程，面向宿主 Agent 调用，未包含多 Agent 派工或独立评审角色。
   - 验收方法：在报告中明确标注 md2wechat 仅覆盖单 Agent 与 CLI 交互，不声称其具备多 Agent 协调或独立验收能力。
   - 依据：[E1](https://github.com/geekjourneyx/md2wechat-skill/blob/f5d29d5b2cd664ab2e08b4b1d7d85ed225215ddf/README.md) [E2](https://github.com/geekjourneyx/md2wechat-skill/blob/f5d29d5b2cd664ab2e08b4b1d7d85ed225215ddf/README.md) [E3](https://github.com/geekjourneyx/md2wechat-skill/blob/f5d29d5b2cd664ab2e08b4b1d7d85ed225215ddf/README.md)

## 真实技能清单（SKILL.md）
- **md2wechat**（[geekjourneyx/md2wechat-skill/skills/md2wechat/SKILL.md](https://github.com/geekjourneyx/md2wechat-skill/blob/f5d29d5b2cd664ab2e08b4b1d7d85ed225215ddf/skills/md2wechat/SKILL.md) · commit `f5d29d5b2cd6`）
  - 用途：通过操作 `md2wechat` CLI 完成公众号内容生产链路：Markdown 转公众号 HTML、文章预览、元数据检查、公众号草稿上传；图片类产出（文章封面 generate_cover、信息图 generate_infographic、通用 generate_image、图文/图片贴 create_image_post）；标题候选建议（title suggest）；文章改进建议（advise）；风格化写作与去 AI 味（write / humanize）；以及把草稿推 ｜ 限制：文档未说明 ｜ 所需工具：未明确列出
- **md2wechat**（[geekjourneyx/md2wechat-skill/platforms/openclaw/md2wechat/SKILL.md](https://github.com/geekjourneyx/md2wechat-skill/blob/f5d29d5b2cd664ab2e08b4b1d7d85ed225215ddf/platforms/openclaw/md2wechat/SKILL.md) · commit `f5d29d5b2cd6`）
  - 用途：作为 `md2wechat` CLI 的操作规程：把 Markdown 转换为微信公众号 HTML 并生成文章预览/草稿；查询与选择 provider、theme、prompt、layout 等资源；生成文章配图、封面与信息图（含无 provider 时的图片计划模式）；创建图片类发布（image post / newspic / 多图）；把内容同步为知乎、CSDN、头条、腾讯云开发者社区的未发布草稿；为已有文章生成微信标题候选；给出改进建议（advise）；按创作者风格写作 ｜ 限制：文档未说明 ｜ 所需工具：未明确列出
- **ant**（[bergside/awesome-design-skills/skills/ant/SKILL.md](https://github.com/bergside/awesome-design-skills/blob/f631a09b4fcc0166f2e2c1a8c81906ef680c57e8/skills/ant/SKILL.md) · commit `f631a09b4fcc`）
  - 用途：该技能是一个「Ant 设计系统指南撰写」技能（Ant Design System Skill, Universal）。其定位是让模型扮演 Ant 的设计系统规范作者，产出可直接被工程师与设计师落地使用的、实现就绪（implementation-ready）的设计规范文档。具体用途包括：
- 依据 Ant 的品牌与风格基础（数据密集型、企业级视觉风格；字号阶梯 12/14/16/20/24/32；字体 Plus Jakarta Sans 与 JetBrains Mono；色板与 ｜ 限制：文档未说明 ｜ 所需工具：未明确列出
- **bold**（[bergside/awesome-design-skills/skills/bold/SKILL.md](https://github.com/bergside/awesome-design-skills/blob/f631a09b4fcc0166f2e2c1a8c81906ef680c57e8/skills/bold/SKILL.md) · commit `f631a09b4fcc`）
  - 用途：该技能是一个「Bold 设计系统」的规范撰写助手（design-system guideline author）。其用途是：以 Bold 的视觉风格（厚重排版、高对比配色、强势布局）为基础，产出可直接被工程师与设计师落地使用的设计系统指南。具体包括：先用一句话重述设计意图，再定义设计令牌与基础约束（字体 Archivo Black / JetBrains Mono、字重 100–900、色板 primary=#0077BC、secondary=#009866、success、 ｜ 限制：文档未说明 ｜ 所需工具：未明确列出

## 各执行者交接记录（D1）
- **qwen-researcher-r1**（`researcher` · `partial`）：第 1 轮公开调研「个人 Agent 协调架构、任务派工、独立验收与现有 SKILL.md 开源实现」：执行 16 次检索，读取 15 份原文，核验 16 条事实、4 份技能。
  - 缺口：材料未包含多 Agent 之间的派工/调度机制（如任务队列、子 Agent 分派、并发与依赖编排）的具体实现，md2wechat 与 ratchet 材料只描述单 Agent 与宿主 CLI 的交互。；「独立验收」缺少由独立评审者/第二 Agent 执行的验收流程证据；现有材料只给出确定性检查（inspect readiness、ratchet lint/enforce）与人类可读 QA checklist，未见独立验收角色定义。；awesome-design-skills 只读到 README 前 37 行，67 个 skill 的完整清单、SKILL.md 的通用字段规范（frontmatter 格式）未读到。；ratchet 的规则语法（level/deny/use/say/ok/bad、when: read/tool/finish、check: {command}）只在 README 示例与 AGENTS.md 片段中出现，完整规则参考文档（ARCHITECTURE.md、CONTRIBUTING.md）未读。；Claude-Red 的 SKILL.md 触发与加载机制细节（如 frontmatter 字段、按需加载的判定规则）在所读行中未给出，仅见 README 的概述与安装方式。；md2wechat 的 SKILL.md 与 platforms/openclaw/md2wechat/SKILL.md 内容高度重复，是否为同一文件的平台分发副本、差异何在，材料未说明。
  - 下一步：补查缺口：材料未包含多 Agent 之间的派工/调度机制（如任务队列、子 Agent 分派、并发与依赖编排）的具体实现，md2wechat 与 ratchet 材料只描述单 Agent 与宿主 CLI 的交互。
- **deepseek-flash-reviewer-r1**（`reviewer` · `partial`）：第 1 轮审查：采纳 16/16 条事实，生成 1 项项目对比与 3 条建议。
  - 缺口：缺少多 Agent 之间派工/调度机制（任务队列、子 Agent 分派、并发与依赖编排）的原文证据，无法覆盖 G1；建议下一轮查询："multi-agent orchestration task delegation queue sub-agent dispatch"、"个人 Agent 协调架构 任务派工 调度"。；缺少由独立评审者或第二 Agent 执行验收的流程证据，现有仅为确定性检查与 QA checklist，无法覆盖 G2；建议下一轮查询："independent reviewer agent acceptance criteria rework loop"、"独立验收 失败返工 评审 Agent"。；awesome-design-skills 仅读到 README 前 37 行，67 个 skill 完整清单与 SKILL.md frontmatter 通用字段规范未获取；建议下一轮查询："awesome-design-skills SKILL.md frontmatter fields list"、"SKILL.md 通用字段规范 frontmatter"。；ratchet 的完整规则语法文档（ARCHITECTURE.md、CONTRIBUTING.md）未读，无法评估其失败处理与验收机制；建议下一轮查询："ratchet rules syntax level deny use say ok bad when check command"。；Claude-Red 的 SKILL.md 触发与按需加载机制细节未获取；建议下一轮查询："Claude-Red SKILL.md frontmatter trigger loading mechanism"。；md2wechat 两个 SKILL.md 是否为平台分发副本及差异未说明；建议下一轮查询："md2wechat platforms/openclaw SKILL.md diff"。；目标 G1 尚缺已核验证据：主流个人 Agent 协调架构与任务派工机制；目标 G2 尚缺已核验证据：独立验收与失败返工机制
  - 下一步：定向补查：缺少多 Agent 之间派工/调度机制（任务队列、子 Agent 分派、并发与依赖编排）的原文证据，无法覆盖 G1；建议下一轮查询："multi-agent orchestration task delegation queue sub-agent dispatch"、"个人 Agent 协调架构 任务派工 调度"。
- **qwen-researcher-r2**（`researcher` · `partial`）：第 2 轮公开调研「个人 Agent 协调架构、任务派工、独立验收与现有 SKILL.md 开源实现」：执行 8 次检索，读取 0 份原文，核验 0 条事实、0 份技能。
  - 缺口：未取得可核验的完整原文（仅摘要线索不计入事实清单）；未在本次检索中定位到符合条件的真实 SKILL.md
  - 下一步：补查缺口：未取得可核验的完整原文（仅摘要线索不计入事实清单）

## 未解决缺口
- 缺少多 Agent 之间派工/调度机制（任务队列、子 Agent 分派、并发与依赖编排）的原文证据，无法覆盖 G1；建议下一轮查询："multi-agent orchestration task delegation queue sub-agent dispatch"、"个人 Agent 协调架构 任务派工 调度"。
- 缺少由独立评审者或第二 Agent 执行验收的流程证据，现有仅为确定性检查与 QA checklist，无法覆盖 G2；建议下一轮查询："independent reviewer agent acceptance criteria rework loop"、"独立验收 失败返工 评审 Agent"。
- awesome-design-skills 仅读到 README 前 37 行，67 个 skill 完整清单与 SKILL.md frontmatter 通用字段规范未获取；建议下一轮查询："awesome-design-skills SKILL.md frontmatter fields list"、"SKILL.md 通用字段规范 frontmatter"。
- ratchet 的完整规则语法文档（ARCHITECTURE.md、CONTRIBUTING.md）未读，无法评估其失败处理与验收机制；建议下一轮查询："ratchet rules syntax level deny use say ok bad when check command"。
- Claude-Red 的 SKILL.md 触发与按需加载机制细节未获取；建议下一轮查询："Claude-Red SKILL.md frontmatter trigger loading mechanism"。
- md2wechat 两个 SKILL.md 是否为平台分发副本及差异未说明；建议下一轮查询："md2wechat platforms/openclaw SKILL.md diff"。
- 目标 G1 尚缺已核验证据：主流个人 Agent 协调架构与任务派工机制
- 目标 G2 尚缺已核验证据：独立验收与失败返工机制
- 目标缺失：G1: 主流个人 Agent 协调架构与任务派工机制
- 目标缺失：G2: 独立验收与失败返工机制