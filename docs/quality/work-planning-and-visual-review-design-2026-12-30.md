# Work 规划协同、用户可控确认与轻量视觉审图技术设计方案（定稿）

- **日期**：2026-12-30
- **状态**：已定稿（整合业界最佳实践调研与复核意见）
- **基线**：`main@6d6767a14`
- **核心原则**（遵守 [AGENTS.md](../../AGENTS.md)）：
  1. **让霄判断何时该做什么，让用户始终掌握主动权**：避免把 `2DGAME` 的一次翻车固化成新的重型固定流水线；简单明确的小改动（「把这个按钮往左移一点」）应直接快速完成，无需强走调研、规划、确认、审图整套仪式。
  2. **Harness 提供能力与护栏，模型负责决策**：不写死字数/关键词分类规则；以清晰契约和有限重试上限（而非脆弱流程拦截）兜底。
  3. **单一权威路径，优先删除过时硬编码模块**：彻底退役旧版《灯下异闻录》专用试玩逻辑，不留双轨代码。

---

## 一、问题复盘与核心设计取舍

### 1.1 `2DGAME` 任务暴露的 6 个根因

| # | 现状位置 | 实证问题 |
|---|---|---|
| 1 | `agent/work_item_chat.py:140-152` | Qwen 调研只收到用户原话 7 个字（「优化一下这款游戏」），零项目上下文，盲搜出 Unity 3D / URP / HDRP / 50,000 对象池 /《最终幻想》PC 帧率指南。 |
| 2 | `agent/project_research.py:67-87` | `project_context()` 只读 `README.md` 与 `index.html` 前 1,200 字符，无完整目录树与关键源码，DeepSeek 误以为多模块项目是单文件 `index.html`。 |
| 3 | `agent/project_planning.py:155-185` | 规划阶段无方向澄清、无打回偏题调研的权力，且越权替 Codex 写死底层实现细节（四叉树、5 万对象池、152px LOD、Proxy 统计 drawCall）。 |
| 4 | `agent/service/service.py:1191`、`codex_work_item.py:713`、`WorkItems.tsx:288-355` | 后端三处强制比对 `snapshot.output.text == / in item.goal`，禁止用户直接编辑计划正文；且确认卡填写补充后只粘在旧计划末尾，不改旧步骤。 |
| 5 | `agent/desktop_trial.py`、`agent/freefall_trial.py` | 仓库残留 2026-12-23 提交 `49b447e29` 为单文件游戏《灯下异闻录》写死的 7 里程碑试玩代码，仅匹配 `allowed_paths.includes("index.html")`，对现代多文件 Web 项目不可用。 |
| 6 | `agent/service/codex_work_item.py:1065-1071` | 交付卡正文里 Codex 写「在仓库根目录运行 `http.server`」，宿主追加的手敲 `git worktree add` 缺 `cd` 且未标明「未采用前原目录不变」，与底部一键预览/采用按钮打架。 |

### 1.2 三种 Work 模式明确分工（不让直接开工绕过核心体验）

| 模式 | 勾选状态 | 核心行为 | 视觉审图与返工权限 |
|---|---|---|---|
| **直接开工** | 调研 ☐ · 方案 ☐ | 直接派发 Codex（`aeliaManaged: false`）；提示词引导其先探索项目，遇简单明确改动直接完成，遇重大方向分歧使用既有原生 `request_user_input` 向用户提问。 | 交付后可一键手动触发视觉审图（及前后对比）；若在设置中开启自动截屏，仅展示对比与建议，**未经用户授权绝不自动消费 Codex 额度返工**，提供一键「按审图缺陷返工」按钮。 |
| **生成方案** | 方案 ☑（调研可选） | 规划模型先探索项目源码与（Web 项目）现状画面 → 方向不明先澄清 → 按需调研（用户明确勾选调研/Skills/案例时**必须执行**）→ 制定结果与验收契约 → 用户直接编辑并自主选择「按当前方案开工」或「按修改更新方案」。 | Web 项目交付通过后支持自动视觉审图与前后对比；仅在 `aeliaManaged` 已授权且出现明确客观缺陷时自动返工 **最多 1 次**，否则只展示结果由用户决定。 |
| **仅调研** | 调研 ☑ · 方案 ☐ | 本地千问结合脱敏项目技术栈摘要收集公开资料与已有 Skills，交付调研报告，不启动开发。 | 不涉及代码产物。 |

---

## 二、总体架构

```mermaid
flowchart TD
    A["用户提出需求"] --> B["了解项目源码与当前画面\n（小仓≤32KB直读 / 大仓目录树+≤4轮只读工具 / Web现状图）"]
    B --> C{"方向是否明确"}
    C -->|"有重大分歧\n（且尚未问过）"| D["向用户提问\n（先问大计划 / 直接开工原生提问）"]
    D --> C
    C -->|"明确"| E{"是否选择规划"}
    E -->|"直接开工"| I["Codex 开发\n（自主决定实现细节）"]
    E -->|"生成方案"| F{"是否需要外部资料\n（用户显式勾选必查 / 否则模型按需）"}
    F -->|"需要"| G["DeepSeek 写调研方案 → 千问搜索资料与已有 Skills\n（DeepSeek 发现偏题可打回补查最多 1 次）"]
    F -->|"不需要"| H["制定结果与验收契约\n（目标 + 功能/视觉验收标准 + Non-goals）"]
    G --> H
    H --> J["用户编辑与确认方案\n（可直接改 Markdown；自主选【按当前方案开工】或【按修改更新方案】）"]
    J -->|"按修改更新方案"| F
    J -->|"按当前方案开工"| I
    I --> K["独立功能核验"]
    K --> L["浏览器操作与截图\n（仅适用视觉验收的项目；采集客观遥测 + 同视口修改前后对比图）"]
    L --> M["千问独立视觉审查\n（四维标尺；严格区分客观阻断缺陷与主观审美建议）"]
    M -->|"明确客观缺陷且已授权、有返工额度（≤1次）"| N["结构化缺陷说明 + 真实项目截图（localImage）"]
    N --> I
    M -->|"通过 / 仅主观建议 / 未授权自动返工 / 额度耗尽 / 未审查"| O["交付卡\n（修改前 vs 修改后对比图 + 审图结论 + 未采用状态提示）"]
    O --> P{"用户决定"}
    P -->|"采用"| Q["应用到项目目录"]
    P -->|"继续优化"| A
```

> 图中视觉步骤（L → M → N）**仅针对适合视觉验收的项目**（如含 `index.html` 的 Web/前端/2D 游戏项目），普通后端/CLI/库任务完全跳过。

---

## 三、分模块详细设计

### 模块 1：项目源码探索与当前画面诊断（Batch 1）

**修改文件**：`agent/project_research.py`、`agent/project_cloud.py`、`agent/project_planning.py`、`agent/work_item_chat.py`

1. **统一项目画像函数 `inspect_project_profile(root: str, goal: str, *, byte_budget: int = 32_000) -> dict[str, Any]`**（替换旧的 1,200 字 `project_context()`）：
   - **完整目录树（`tree`）**：优先使用 `git ls-files --cached --others --exclude-standard`（无 Git 时回退遍历），严格过滤 `.git/`、`node_modules/`、`dist/`、`build/`、`target/`、`out/`、`.next/`、`.nuxt/`、`__pycache__/`、`.venv/`、锁文件（`package-lock.json`、`pnpm-lock.yaml`、`yarn.lock`、`Cargo.lock`）、二进制文件、符号链接以及 `is_sensitive_path(rel)`。最多列出 400 项（含行数/体积）；超限时保留顶层与二级目录并对更深子目录聚合计数。
   - **技术栈与资源摘要（`summary`）**：总文件数、总代码行数、扩展名分布、清单/入口文件（`package.json`、`pyproject.toml`、`index.html`、`project.godot` 等）、`has_web_entry: bool`，以及图片资源分辨率元数据（Pillow 只读文件头，最多 24 个，如 `assets/spritesheet.png: 96x16`，不传像素字节）。
   - **分级源码读取（32 KB 初始预算）**：
     - **小仓库（有效源码总量 ≤ 32 KB）**：直接一次性附带完整目录树与全部关键源文件全文（经 `redact_sensitive_text()` 脱敏），1 轮最快完成，无工具往返延迟。
     - **中大型仓库（> 32 KB）**：初始只传完整目录树、`summary` 及清单/入口文件（控制在 32 KB 内），同时向规划模型开放 **2 个只读探索工具**（`read_file(path, start_line, end_line)`、`search_text(query, glob)`），**最多 4 轮只读调用**（每轮只读脱敏文本、禁越仓、禁读敏感路径与符号链接），让规划模型按需精读真正要改的文件。
   - **云端字节保护**：`agent/project_cloud.py` 的 120 KB 自动裁剪逻辑兼容裁剪 `data["项目画像"]["files"]`（优先保留 `summary`、`tree` 与视觉诊断，再按最大文件递减裁剪原文）。
2. **当前画面诊断（Web 项目规划前视觉先验）**：
   - 若 `summary["has_web_entry"]` 为真（当前规划基线 worktree 存在 `index.html`），且本机具备无头 Chrome 与本地千问视觉（`local_vision`），在 `triage_and_brief` 前顺手执行一次轻量截屏（首屏 `1280×800`）并用本地千问产出 3–5 句客观现状视觉诊断（如「320×180 像素画布放大后中文菜单文字糊成锯齿、右侧边栏与画布文案重复、顶部背景平铺断层」），写入 `项目画像["visual_diagnosis"]`。
   - **复用缓存**：将该基线截图缓存在 `~/.tsagent/visual-baselines/<repo_hash>/<base_commit>/` 下，供 Batch 3 交付卡直接作为「修改前」对比图，避免重复启动浏览器。
   - **非阻塞降级**：浏览器缺失或本地视觉不可用时静默跳过，记录 `"visual_diagnosis": ""`，绝不阻塞规划。
3. **纯本地「仅调研」模式防盲搜**：
   - 只勾「生成调研」不勾「生成方案」时，同样把脱敏后的通用技术栈 `summary`（不含项目私名、路径与代码原文）注入 Qwen 检索背景，避免把 HTML5 2D 游戏搜成 Unity 3D。

---

### 模块 2：方向澄清 + 按需调研（DeepSeek 写调研方案 & 最多打回 1 次）+ 结果导向计划书（Batch 1）

**修改文件**：`agent/project_planning.py`、`agent/project_research.py`、`agent/work_item_chat.py`、`agent/service/contracts.py`、`agent/service/service.py`、`apps/desktop/src/service/localAgentServiceClient.ts`、`apps/desktop/src/service/wire.generated.ts`、`apps/desktop/src/workspaces/sun/WorkItemResult.tsx`

#### 2.1 结构化契约

```python
class ResearchPlan(BaseModel):
    public_topic: str = Field(min_length=1, max_length=200)
    goals: list[str] = Field(min_length=1, max_length=5)
    search_angles: list[str] = Field(min_length=1, max_length=6)
    out_of_scope: list[str] = Field(default_factory=list, max_length=6)
    acceptance_criteria: list[str] = Field(min_length=1, max_length=4)

class PlanningBriefDecision(BaseModel):
    action: Literal["ask_user", "research_and_plan", "plan_directly"]
    project_diagnosis: str = Field(min_length=1, max_length=800)
    questions: list[PlanQuestion] = Field(default_factory=list, max_length=5)
    research_plan: ResearchPlan | None = None
    reason: str = Field(min_length=1, max_length=400)

class VisualCheckAction(BaseModel):
    kind: Literal["click", "key", "wait"]
    target: str = ""
    wait_ms: int = Field(default=600, ge=0, le=5000)

class Proposal(BaseModel):
    applications: dict[str, str]
    steps: list[Step] = Field(min_length=1, max_length=6)
    non_goals: list[str] = Field(default_factory=list, max_length=6)
    visual_criteria: list[str] = Field(default_factory=list, max_length=6)
    visual_check_actions: list[VisualCheckAction] = Field(default_factory=list, max_length=4)
    trial: str = Field(min_length=1)
    references: dict[int, str] = Field(default_factory=dict)
    allowed_paths: list[str] = Field(default_factory=list)
    verification_command: str = ""
    questions: list[PlanQuestion] = Field(default_factory=list, max_length=5)

class DesignOutcome(BaseModel):
    action: Literal["plan", "re_research"]
    rejection_reason: str = ""
    revised_research_plan: ResearchPlan | None = None
    proposal: Proposal | None = None
```

#### 2.2 核心行为规则

1. **先问大计划（方向澄清）**：
   - `triage_and_brief()` 先基于项目画像（含 Web 现状视觉诊断）输出 `project_diagnosis`。
   - 若需求存在重大方向分歧且尚未经历过方向澄清（`clarified=False` 且 `revise_plan=False`），模型可自主决定返回 `action = "ask_user"` + 1–5 个方向题（**不写死字数或关键词触发**）。
   - 返回 `ask_user` 时直接落盘 `project.planned`（带 `phase = "clarify"`），**不跑 Qwen 调研、不出详细大计划、不派 Codex**。
   - 一旦 `clarified=True` 或 `revise_plan=True`，Schema 收窄为 `Literal["research_and_plan", "plan_directly"]`，防止重复追问。
2. **按需调研 + 尊重用户显式勾选**：
   - **用户明确勾选了「调研 / 寻找 Skills / 参考案例」时必须执行**：`triage_and_brief()` 必须输出 `action = "research_and_plan"` 及完整的 `ResearchPlan`（含 `out_of_scope` 排除无关引擎/平台），交由 Qwen 严格按方案执行 `collaborative_research()` 并落盘调研文档。
   - **用户未勾选调研（仅勾「生成方案」）时默认不盲搜**：优先直接基于项目源码和现状诊断出方案；仅在 DeepSeek 确认存在必须查询的公开资料空白且用户允许时才触发，避免三模型传话筒失真与耗时膨胀。
3. **DeepSeek 验收调研 + 最多打回补查 1 次**：
   - `design()` 同时接收项目画像、调研文档与调研方案 `acceptance_criteria`，支持返回 `action = "re_research"` 并附修订后的 `revised_research_plan`。
   - `WorkItemChat.plan()` 限制打回上限 **`MAX_RESEARCH_REWORKS = 1`**（发射 `project.research_rework` 实时进度事件，用户可见打回原因与新检索主题）；补查 1 次后强制收敛出方案，未覆盖项如实标注在方案缺口中。
4. **结果导向的计划书（Outcome & Acceptance Contract）**：
   - 重写 `design()` 提示词：
     - **聚焦“做成什么 + 怎么验收 + 不做什么（`non_goals`）”**，禁止越权替 Codex 规定底层数据结构或超出项目体量的工程（如小游戏四叉树、5 万对象池）；
     - 调研文档仅作参考素材，不适用当前项目规模或技术栈的内容一律舍弃；
     - Web/前端/游戏项目单独在 `visual_criteria` 中写明可观察的视觉与交互验收标准（同时尊重已有艺术风格，不误伤像素风等刻意风格），并可给 1–3 步 `visual_check_actions` 供截屏进入运行态。
5. **契约与实时进度**：
   - `WorkItemDetail` 新增 `plan_phase: str = "plan"`（`"clarify" | "plan"`），重新生成 `wire.generated.ts`。
   - `WorkItemResult.tsx` 时间线映射新事件 `project.triaging`、`project.research_plan`、`project.research_rework`。

---

### 模块 3：确认卡直接编辑 + 用户自主选择开工或更新 + 交付卡清理（Batch 2）

**修改文件**：`agent/runtime_store/sqlite.py`、`agent/service/contracts.py`、`agent/service/service.py`、`agent/service/codex_work_item.py`、`agent/work_item_chat.py`、`apps/desktop/src/workspaces/sun/WorkItems.tsx`、`apps/desktop/src/app/i18n.ts`

1. **修复直接编辑计划的后端合同冲突（涉及 3 处）**：
   - 在 `work_items`（或 `work_item_plans`）通过幂等迁移新增 `confirmed_plan_run_id TEXT NOT NULL DEFAULT ''`（老库启动自动 `ALTER TABLE` 补列，并在 `revise_work_item_goal` / `begin_work_item_plan` 时重置，原始方案原文继续完整保留在 `plan_run_id` 的 `run_outputs` 中）。
   - **三处同步改造**：
     1. `service.py:1185-1198`（`confirm_work_item`）：继续校验 `plan_id == request.plan_run_id`（防过期方案）、`snapshot.head.run_status == "COMPLETED"` 以及 `proposal.get("phase") != "clarify"`（禁止跳过方向卡直接开工）；**移除 `snapshot.output.text != request.goal` 全文相等校验**，允许用户提交非空编辑后的最终方案正文 `request.goal`，并持久化 `confirmed_plan_run_id = plan_id`。
     2. `codex_work_item.py:708-724`（`_managed_assignment`）：改为按 `item.confirmed_plan_run_id == plan_id` 判断是否已确认方案（不再用脆弱的 `snapshot.output.text in item.goal`），确保用户微调计划文字后直接按最终确认方案派工，不会误触发冗余重规划。
     3. `service.py:1897-1903`（`start_work_item` 展示标题）：改为按 `item.confirmed_plan_run_id == plan_id` 关联原用户短指令，避免整篇编辑后的 Markdown 挤爆轮次标题。
2. **确认卡交互：直接编辑 + 两个独立操作由用户拍板**：
   - **`plan.phase === "clarify"`（方向澄清卡）**：展示项目诊断与 1–5 个方向题 + 总体补充框，主按钮为 **「按回答生成方案」**（不显示权限/核验命令折叠区）。
   - **`plan.phase === "plan"`（正式方案确认卡）**：
     - 方案正文支持一键切换 **「预览 / 直接编辑」**（Markdown 文本框，允许直接删改多余步骤或调整措辞）；
     - 底部**始终保留两个独立明确的操作按钮**，绝不因写了补充就强制重跑模型，由用户自主决定是否再等一次推理：
       - **「按当前方案开工」**：将当前（可能已编辑的）方案正文 + 所选答案/补充确认后立即派给 Codex；
       - **「按修改更新方案」**：将原方案 + 当前编辑内容 + 问题回答与补充发回 DeepSeek 重写方案（由 DeepSeek 决定是否同时联动 Qwen 做调研变更，必要时仅补查 1 次），刷新确认卡；
     - 同时保留次操作「修改原始需求」和「强制重新调研」。
3. **直接开工模式的交互提问引导**：
   - 在 `codex_work_item.py:_codex()` 提示词中明确区分：简单具体需求直接动手改完并汇报；遇到重大方向分歧或模糊的宽泛优化需求（例如无方案直接开工「优化一下这款游戏」）时，先读取项目再使用原生 `request_user_input` 向用户确认方向，避免闷头大改跑偏。
4. **交付卡「未采用 / 预览」文案统一**：
   - 修改 `build_openable_release_note()`（`codex_work_item.py:1065-1071`）：移除正文里与 UI 按钮冲突且缺 `cd` 的手敲 `git worktree add --detach ../preview-...` 指令，改为清晰提示「修改已保存在隔离候选提交中，原项目目录尚未改变；请点击下方「生成预览目录」试玩或「采用版本」写入目录」。
   - 在交付卡头部徽标旁增加明确状态标示：**「尚未写入项目目录」** / **「已写入项目目录」**。

---

### 模块 4：通用浏览器多状态截图、四维视觉审图、前后对比与旧试玩退役（Batch 3）

**新增文件**：`agent/visual_review.py`
**删除文件**：`agent/desktop_trial.py`、`agent/freefall_trial.py`、`tests/test_lantern_review.py`
**修改文件**：`agent/desktop.py`、`agent/project_research.py`、`agent/visual_browser.py`、`agent/service/codex_work_item.py`、`agent/service/service.py`、`apps/desktop/src/workspaces/sun/WorkItemResult.tsx`、`apps/desktop/src/workspaces/sun/WorkItems.tsx`、`apps/desktop/src/app/i18n.ts`

> **环境前置已核实**：本机与 Mac mini 的 `.venv` 均已安装 `playwright`、`PIL`、`httpx`，两机均存在 `/Applications/Google Chrome.app/Contents/MacOS/Google Chrome`，且 Mac mini 常驻 `sc117-qwen4-35b`（端口 `18084`）已挂载 `--mmproj mmproj-BF16.gguf`（零云端费、无需装新依赖、无需重启千问）。

#### 4.1 彻底退役旧版《灯下异闻录》试玩模块
- 将 `save`（原子写 JSON）与 `digest`（SHA-256）抽至通用小模块（或 `agent/project_research.py`），解除 `project_research.py`、`visual_browser.py` 对 `desktop_trial.py` 的依赖。
- 删除 `agent/desktop_trial.py`、`agent/freefall_trial.py` 与专测《灯下异闻录》的 `tests/test_lantern_review.py`；将 `tests/test_lantern_handoff.py` 中通用的额度窗口测试迁入 `tests/test_codex_quota.py`。
- 移除 `codex_work_item.py` 中 `_trial_attempt` 对 `MILESTONES` / `play_candidate` 的硬编码调用，以及 `WorkItems.tsx` 里写死 `item.allowedPaths.includes("index.html")` 的旧按钮，统一接入通用 `visual_review.py`。

#### 4.2 浏览器实测遥测 + 修改前后同场景截图（目标 4–8 秒）
1. **适用判断**：仅当候选提交工作树根目录存在 Web 入口（`index.html`）时启用；后端/CLI/纯库项目自动跳过。
2. **隔离静态服务 + Playwright 无头 Chrome**：
   - 分别在临时只读 detached worktree（或命中缓存的基线目录）起本机 `127.0.0.1:0` 静态 HTTP 服务，用 Playwright 启动无头 Chrome（拦截非 `127.0.0.1`/`localhost` 外网请求，总超时 25 秒）。
   - **同视口（`1280×800`）、同动作序列**捕获并绑定精确 Git SHA：
     - **修改前（`base_commit`，优先命中基线缓存）**：`before-initial.png`（首页/初始态）、`before-active.png`（执行轻交互后的运行画面）；
     - **修改后（`candidate_commit`）**：`after-initial.png`（新版首页）、`after-active.png`（新版运行画面）。
   - **轻交互序列**：优先执行计划书提供的 `visual_check_actions`；未提供时使用安全通用动作（优先点击可见主按钮，无按钮则向画布/页面发送 `Space`/`Enter` + 短暂等待与方向键），并记录操作是否实际生效（`interaction_effect`：按钮是否可点、点击后 DOM/像素是否发生变化）。
3. **浏览器客观遥测（绝不交由视觉模型瞎猜）**：
   - 确定性采集：`console_errors[]`、`page_errors[]`、`failed_assets[]`（404 / 加载失败）、`interaction_failed: bool`、`horizontal_overflow: bool`、`blank_screen: bool`（纯色/近零方差检测）。

#### 4.3 独立四维视觉审查与分级裁决
- **默认模型**：复用并修正 `agent/desktop.py:local_vision()`（移除 `"Qwen4-35B" in props["model_path"]` 的脆弱文件名硬编码，只校验 `props["modalities"]["vision"]` 为真，审图 `max_tokens` 提至 `1536`），默认调用 Mini 常驻 `sc117-qwen4-35b` VL（零云端费用）；保留可选云端多模态模型。
- **审查职责边界**：浏览器遥测管功能/报错事实，**视觉模型只评判它亲眼看到的画面**，按 Anthropic 四维标尺检查并显式附带**风格尊重约束**（如像素艺术刻意保留锐利像素边界，禁止把合法像素风当成低清缺陷，但必须指出 8px 小字放大后不可读/糊成马赛克等真正可读性问题）：
  1. **Craft（清晰与排版）**：文字清晰可读无裁切、元素不重叠、无冗余重复文案或裸露调试条；
  2. **Design Quality（整体协调）**：画布、背景、配色、外框视觉统一，无贴图断层或拼凑感；
  3. **Originality（审美完成度）**：是否回应用户确认的视觉要求，有无廉价模板感；
  4. **Functionality（视觉可见可用性）**：首屏到运行态过渡自然，无明显异常空白或错位。
- **结构化裁决与严格分级**：

| 问题类别 | 来源 | 级别与处理 |
|---|---|---|
| 白屏、关键按钮无法点击、资源 404 / 脚本报错 | 浏览器实测 | **`blocking` → 触发返工**（已授权时自动返工，未授权时提示一键返工） |
| 文字裁切/糊到不可读、布局重叠、背景断层等明显显示异常 | 视觉模型 | **`blocking` → 触发返工** |
| 明确违反用户已确认的视觉要求 | 视觉模型 | **`blocking` → 触发返工** |
| 配色一般、缺乏特色、审美普通、轻微主观取舍 | 视觉模型 | **`advisory` → 通过并列出建议，不自动返工** |
| 无头浏览器缺失、截屏超时或视觉模型不可达 | 环境/模型 | **`skipped` → 标记「未审查」并说明原因，不破坏原候选** |

- **真机校准要求（落实时必做）**：参照 Anthropic 论文经验（独立评价者可能偏宽容），Batch 3 实现时必须用本机 `2DGAME` 的真实截图（`a3a49f8` 与 `d3fdb53`）对 Mini `sc117-qwen4-35b` VL 的审图提示词做实测校准，确认它既能准确抓出“糊字/背景断层/文案复读”，又不会把合法像素风误报成缺陷。

#### 4.4 携带真实项目截图返工（`localImage`）与交付卡前后对比
- **携带真实截图返工**：
  - 扩展 `CodexWorkItemAttempt` 新增 `visual_attachments: tuple[str, ...] = ()`（仅允许指向当前 Run 产物目录内的合法 PNG 截图文件，绝不传宿主任意路径或桌面整屏，遵守“只发送项目窗口画面”隐私边界与黑洞门禁）。
  - 在 `codex_work_item.py:404` 构造 `codex app-server` 的 `turn/start` `input` 时，已核实本地 `0.180.0-alpha.5.1` 协议原生支持 `{"type": "localImage", "path": "<abs_png_path>"}`：返工时将结构化缺陷清单与 `after-initial.png` / `after-active.png` 一并传给 Codex，让 Codex 亲眼看图修复。
  - **严格遵循授权与上限**：仅在 `aeliaManaged=True`（或用户明确点击「按审图缺陷返工」）时触发返工；自动返工硬上限 **1 次**，返工完成后自动再做 1 次复截对比（不再递归返工）。
- **交付卡修改前后对比**：
  - 4 张截图登记为该 Run 的标准只读 Artifact（带元数据标注 `role: before_initial | after_initial | before_active | after_active` 及精确 `commit` SHA）。
  - 前端 `WorkItemResult.tsx` / `WorkItems.tsx` 在交付卡内直接渲染 2×2 **修改前 vs 修改后** 缩略图对比区（点击可放大查看）+ 审图结论与客观/建议分组列表，用户不启动本地服务器即可直接验收。

---

## 四、三批实施顺序与范围

### 第一批：让霄听懂需求
- 完整项目源码探索（小仓 ≤32 KB 全量直读 + 中大仓目录树与 ≤4 轮只读工具，过滤依赖/构建产物/敏感文件）
- Web 项目当前画面诊断与基线截图缓存
- 方向澄清（`plan_phase = "clarify"`，按需先问大计划）
- 按需调研（显式勾选必查 + DeepSeek 写《调研方案》含排除项 + 最多打回 Qwen 补查 1 次）
- 结果导向的计划书（目标、功能与视觉验收标准、Non-goals、可选 `visual_check_actions`）
- Wire 同步与前端实时进度事件（`project.triaging`、`project.research_plan`、`project.research_rework`）

### 第二批：让用户掌握方向
- 确认卡 Markdown 方案直接编辑（含 `confirmed_plan_run_id` 幂等迁移与 `service.py:1191`、`codex_work_item.py:713`、`service.py:1901` 三处合同更新，保留原始方案并维持版本过期校验）
- 确认卡始终保留 **「按当前方案开工」** 与 **「按修改更新方案」** 两个独立操作
- 直接开工模式的交互提问提示词引导（小改直接做，遇重大分歧用原生 `request_user_input`）
- 交付卡「未采用前原目录不变」徽标与预览文案清理

### 第三批：让霄亲自检查成果
- 通用浏览器多状态截图与客观遥测采集（Playwright + 本地 Chrome，同视口/同动作对比）
- 四维视觉审查与分级裁决（客观阻断缺陷 / 主观建议 / 未审查，风格防误判 + Mini Qwen VL 实测校准）
- 携带真实项目窗口截图（`localImage`）的 Codex 返工闭环（遵循授权，自动返工 ≤1 次，三种模式均支持审图）
- 交付卡「修改前 vs 修改后」2×2 截图对比展示
- 彻底删除旧版《灯下异闻录》试玩模块（`desktop_trial.py`、`freefall_trial.py`、`test_lantern_review.py`）并清理死接线

---

## 五、验收标准与门禁

### 5.1 离线回归门禁（每批必过，零云端与 Codex 额度消耗）
1. **Batch 1**：
   - `inspect_project_profile` 覆盖小仓全量读取、大仓只读工具 ≤4 轮限制、过滤 `node_modules`/构建产物/敏感文件/符号链接、120 KB 云端自适应裁剪；
   - 方向澄清 `phase="clarify"` 不触发 Qwen 调研与 6 步大方案，`confirm_work_item` 拒绝直接开工 `clarify` 卡；
   - 勾选调研必执行、DeepSeek 打回 Qwen 最多 1 次后必然收敛、未勾选时不盲搜。
2. **Batch 2**：
   - 直接编辑方案正文后确认开工成功（`confirmed_plan_run_id` 命中，不触发冗余重规划，过期 `plan_run_id` 仍被拒绝，原始方案仍保留在 `run_outputs`）；
   - 确认卡填写补充后，「按当前方案开工」与「按修改更新方案」两个按钮行为各自独立且符合预期；
   - 交付卡不再输出缺 `cd` 的手敲 `git worktree add`，未采用状态清晰可见。
3. **Batch 3**：
   - Playwright 本地测试页截出修改前/后 4 张图并准确采集 `console_errors`、`failed_assets`、`blank_screen`；
   - 分级裁决测试：客观阻断触发返工（上限 1 次）并校验 `turn/start` 仅附带产物目录内 PNG 的 `localImage`；纯审美建议判 `pass` 不返工；浏览器/视觉不可用判 `skipped` 且原候选仍可采用；
   - 静态门禁确认 `desktop_trial.py` / `freefall_trial.py` 生产零引用。
4. **全量通用检查**：Python 离线回归、`mypy`、`scripts/gen_wire_types.py` 零漂移、Desktop `tsc --noEmit` + Vitest 全绿、`git diff --check` 干净。

### 5.2 真实模型端到端验收（隔离副本执行，不碰日常数据）
1. **轻量小改免仪式**：直接开工输入「把开始按钮文案改成立即出发」→ 不走调研/规划/确认卡，快速直达执行。
2. **宽泛任务完整链路（隔离 `2DGAME` 副本）**：
   - 输入「优化一下这款游戏」→ 规划前识别完整项目结构与现状视觉短板，先问方向；
   - 回答「主要是优化页面，现在页面太丑陋了」→ 若勾选调研，DeepSeek 产出排除 Unity/3D 的调研方案，最终计划书聚焦画面与 UI 验收标准（无四叉树/5 万对象池）；
   - 直接删改计划正文一条并点「按当前方案开工」→ 后端受理、不触发二次重规划；填写新补充点「按修改更新方案」→ 产出更新方案。
3. **视觉审图实测校准（Mini `sc117-qwen4-35b` VL，零云端费）**：
   - 对 `2DGAME` 的 `a3a49f8`（前）与 `d3fdb53`（后）跑一次只读截屏 + 视觉审查，核实截屏耗时、4 图前后对比展示，以及千问 VL 准确识别糊字/背景断层/文案重复且不误伤像素风的能力。
4. **验收边界**：真实 Codex 视觉返工闭环消耗真实编程额度，上线前用离线替身验证状态机与 `localImage` 协议构造，上线后由用户在真实项目手动触发实测。
