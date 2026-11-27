# Mercury 网页工作台 — 真实链路验收记录（2026-11-27）

验收环境：Vite 开发端（localhost:4173）+ HTTP sidecar（`--http 8765`，
`TSAGENT_LLM_PROVIDER=ollama`，真实 qwen3:8b）+ 隔离 Chromium 驱动真实
应用 UI（Playwright）+ 本机测试站点（:8890 交互页、:8891 双来源研究页，
页面侧事件/选区日志佐证远端效果）。

绑定提交：`82bb0791`、`dc8968f8`、`40e377b7`（前几轮缺陷修复），
`c5973b3c`（导航控制门 + 控制状态轮询），`019264e7`（应用壳
isInitializing），`4297b5e2`（拖选 buttons 位掩码）。

> 注：本记录为验收证据归档，不构成对任一提交的代码审核结论。

## 场景一 · 手动浏览 — PASS

| 步骤 | 证据 |
|---|---|
| 工作区稳定 | 修复后 16/16 采样 `.nav-bar` 在位（修复前约 1.4s 周期被整屏 Connecting 撕碎重挂，22 次 detach/30s） |
| 开窗 + 首帧 | `.ime-host` 出现、canvas 绘出真实 JPEG、远端 `load` 到达 |
| 点击 | 坐标点击远端 `#btn` → `['click','btn']` |
| 文本/中文 | `abc` 逐字落值；`insert_text("你好")` → 远端值 `abc你好` |
| 滚轮 | wheel → 远端 `scrollTop=300` |
| 拖选 | `mousedown @43,158` → move 期间选区 7→16→18 → `'selectable text he'`（需 buttons 位掩码，`4297b5e2`） |
| 粘贴 | 宿主 paste → 远端值 `seed本地粘贴` |
| 多窗/展开 | 第二窗并列、展开单窗格，互不干扰 |

## 场景二 · 人机交接 — PASS（发现并已修 2 项 P1）

真实 Run（qwen3:8b）绑定窗口：`browser.navigate` → `browser.click`
过 R2 审批门 → `run_waiting_user` + 审批卡 → approve → 远端
`['click','btn']` 落地 → `filesystem.write` 完成。

- **陈旧审批作废**：claim（gen=3）→ 人工导航（gen=4）→ release →
  批准旧快照审批 → 点击未落新文档；Run 如实 `run_waiting_user`
  重新申请（call-3）。
- **拒绝路径**：deny → `DENIED` → 点击未落地 → 模型如实回复
  "由于用户拒绝了操作"。

验收中发现的缺口，均已修复并 live 复验（`c5973b3c`）：

1. **控制器状态不传播**（曾致接管按钮 UI 不可达 60s+）：board 摘要
   挂入既有轮询节奏，agent 持窗后 ~2s 内出现"接管"、导航控件禁用；
   claim → "交还" + 控件开放。
2. **`navigate_window` 绕过控制边界**：agent/settling 下四种导航
   全部 `INVALID_REQUEST` 拒绝，URL 与 doc_generation 不变；
   user 持窗放行。

## 场景三 · 双窗研究 → Mars 交接 — PASS（口径见注）

- 两窗各绑定不同来源（:8891/alpha、/beta），任务产生
  `browser.snapshot`×2（事件携带各自 `view_id`）→
  `filesystem.write` → `research.md` 含两来源真实数据并注明出处
  （Alpha 142 次穿越/+37%/Vasquez；Beta 89 候选/12 岩石行星/Webb）。
- `@mars` 委派：`create_task` + `delegate_run` → 子 Run
  （`origin_planet=mars`）`filesystem.read` 成功读取 research.md，
  `assistant_delta` 复述出两份报告的实际数据。

**口径**：证据表明子 Run 实际读取并理解了研究文件；不等同于
Mars 子任务的最终交付物已全部完成。

## 留单 · 用户可见缺口

- **普通操作请求被意图分类判 `exec=False`**（如"点击页面上的
  按钮"→ `task_count:0`，Run 空转完成；需加"写文件/报告"类产物
  措辞才 `exec=True`）。属用户可见功能缺口，单独留单处理，
  不并入本链接收尾。下一优先工作项。

## 未验证边界（保留）

- **Tauri WebView 实体 IME**：隐藏 `.ime-host` 载体 + 合成
  composition 事件已在隔离 Chromium 验证（单次提交、无拼音残留），
  真实 OS 输入法在 Tauri WebView 中的实体行为未验。
- `point()` 未扣除 `object-fit:contain` 的 letterbox 偏移——本视口
  实测偏移 ~0.3px 无影响，窗格宽高比差异大时可能错位。
- 远端页内剪贴板 → 本地剪贴板无桥（页面内复制粘贴已验证可行）。
- `Page.startScreencast` 为 CDP 实验域；DeepSeek 真实模型未跑本链路
  （验收用 ollama qwen3:8b）。
