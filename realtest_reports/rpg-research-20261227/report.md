# 协同调研报告：开发一款带独立世界观、经济系统、NPC 行为、战斗和存档的开放式 RPG，技术栈与平台由你自主决定

状态：**部分完成（存在缺口）**（`partial`） · 3 轮 · 云端花费 ¥0（纯本地）
「文档写了」表示有原文出处。只有运行验证过的结果才标「我们试过了」。

## 目标覆盖清单（D5）

| 编号 | 目标 | 状态 | 贡献者 |
|---|---|---|---|
| G1 | 独立世界观 | **缺失** | — |
| G2 | 经济系统 | 已覆盖 | qwen-reviewer-r3 |
| G3 | NPC 行为 | 已覆盖 | qwen-reviewer-r3 |
| G4 | 战斗 | 已覆盖 | qwen-reviewer-r3 |
| G5 | 存档 | **缺失** | — |

## 项目差异对比（C6）

| 项目 | 许可 | 世界观设计 | 经济系统 | NPC行为 | 战斗系统 | 存档方案 |
|---|---|---|---|---|---|---|
| danish-deepskill/openpiece | 未知 | 海贼王启发的开放世界，角色按统一规则模拟，无传统Boss，世界独立运转（[E7](https://github.com/danish-deepskill/openpiece/blob/d07c8a63868f360d0950f7834e07b4a3849fc02b/README.md)） | 知识可交易/偷取，声望来自实际行为，技能通过实际使用成长（[E11](https://github.com/danish-deepskill/openpiece/blob/d07c8a63868f360d0950f7834e07b4a3849fc02b/README.md)） | 数据驱动AI，每单位配置+FSM大脑，所有角色按相同规则模拟（[E12](https://github.com/danish-deepskill/openpiece/blob/d07c8a63868f360d0950f7834e07b4a3849fc02b/README.md)） | 四层战斗引擎（恶魔果实+霸气+武器+格斗风格），GAS-lite系统（[E13](https://github.com/danish-deepskill/openpiece/blob/d07c8a63868f360d0950f7834e07b4a3849fc02b/README.md)） | 未知 |
| finesseandstyle/SR-Economy-Simulator | MIT | 未知 | 供需定价、内部供给预留75%、分段定价、延迟自平衡、渐进通胀、NPC交易（[E34](https://github.com/finesseandstyle/SR-Economy-Simulator/blob/fa5cce727c335c9e92b80a166acd30b3ff0c681f/README.md)） | v0.4实现NPC交易功能（[E40](https://github.com/finesseandstyle/SR-Economy-Simulator/blob/fa5cce727c335c9e92b80a166acd30b3ff0c681f/README.md)） | 未知 | 未知 |
| arifaydin12/medieval-quest-rpg | MIT | Aethelgard王国，4种族4职业4背景，8地点，昼夜循环，3派系声望（[E43](https://github.com/arifaydin12/medieval-quest-rpg/blob/eb07f7aa3d7c3ae065d5f1403cb5915097193da0/README.md)） | 4商店买卖，价格受魅力和声望影响，47种物品，8个制作配方（[E48](https://github.com/arifaydin12/medieval-quest-rpg/blob/eb07f7aa3d7c3ae065d5f1403cb5915097193da0/README.md)） | 未知 | 回合制，12种敌人2Boss，状态效果、暴击、狂暴Boss、战斗日志（[E46](https://github.com/arifaydin12/medieval-quest-rpg/blob/eb07f7aa3d7c3ae065d5f1403cb5915097193da0/README.md)） | 未知 |
| KadaXuanwu/UtilityDesigner | 未知 | 未知 | 未知 | Utility AI+行为树，加权评估器打分选状态，引擎无关纯C#核心，JSON配置（[E18](https://github.com/KadaXuanwu/UtilityDesigner/blob/5ab402df6cd8a845e7e8f20e5dcab20e6e456265/README.md)） | 未知 | 未知 |
| IcticStep/EcsAppleTreeSaving | MIT | 未知 | 未知 | 未知 | 未知 | Unity ECS(Entitas)存档系统，快照整个游戏状态，自动恢复视图引用（[E17](https://github.com/IcticStep/EcsAppleTreeSaving/blob/1b77f5163ea9f351c44ce53d5564e4aeda70859c/README.md)） |

## 事实与建议分栏（D3）

### 左栏 · 已核对出处的事实
- **[E1 · 文档写了]** Embryo Engine 自称是一个' intensely data-driven game'引擎。
  - 出处：[alexispurslane/embryo-engine](https://github.com/alexispurslane/embryo-engine/blob/756982ad8133900bcc4b6a9e3e614a1ec2e77b9a/README.md)（版本 `756982ad8133`，访问 `2026-12-26T20:47:22.564925Z`）
  - 原文摘录：`<h1>Embryo Engine</h1> <p>An intensely data-driven game`
- **[E2 · 文档写了]** Embryo Engine 当前状态为'under construction'（建设中）。
  - 出处：[alexispurslane/embryo-engine](https://github.com/alexispurslane/embryo-engine/blob/756982ad8133900bcc4b6a9e3e614a1ec2e77b9a/README.md)（版本 `756982ad8133`，访问 `2026-12-26T20:47:22.564925Z`）
  - 原文摘录：`## 🚧 Status: under construction 🚧`
- **[E3 · 文档写了]** Embryo Engine 处于非常早期的 alpha 阶段，渲染器、游戏对象系统、事件系统等基础引擎系统仍在实现中。
  - 出处：[alexispurslane/embryo-engine](https://github.com/alexispurslane/embryo-engine/blob/756982ad8133900bcc4b6a9e3e614a1ec2e77b9a/README.md)（版本 `756982ad8133`，访问 `2026-12-26T20:47:22.564925Z`）
  - 原文摘录：`**Disclaimer**: This engine is in *very* early alpha. Basic versions of foundational engine systems, such as the renderer, game object system, event system, and so on, are still being implemented and wired up or even just mapped out in code. As such, all descriptions of the engin`
- **[E4 · 文档写了]** Embryo Engine 的设计目标面向沉浸式模拟游戏（如 Thief、System Shock 2、Deus Ex）和早期开放世界 RPG（如 Oblivion、Morrowind）。
  - 出处：[alexispurslane/embryo-engine](https://github.com/alexispurslane/embryo-engine/blob/756982ad8133900bcc4b6a9e3e614a1ec2e77b9a/README.md)（版本 `756982ad8133`，访问 `2026-12-26T20:47:22.564925Z`）
  - 原文摘录：`Do you look back fondly on the immersive sims of Looking Glass Studios[^1] and Ion Storm[^2] like *Thief*, *System Shock 2*, or *Deus Ex*? Or the early open-world RPGs of Bethesda Game Studios like *Oblivion* and especially *Morrowind*? Do you wish more games like those existed,`
- **[E5 · 文档写了]** Embryo Engine 专注于为开放世界沙盒 RPG 和沉浸式模拟两种类型提供最佳游戏引擎。
  - 出处：[alexispurslane/embryo-engine](https://github.com/alexispurslane/embryo-engine/blob/756982ad8133900bcc4b6a9e3e614a1ec2e77b9a/README.md)（版本 `756982ad8133`，访问 `2026-12-26T20:47:22.564925Z`）
  - 原文摘录：`Since the technical challenges of both genres overlap substantially, the Embryo Engine aims to be laser-focused on providing the best possible game engine for developing precisely these two genres of games and nothing else. Every design decision for Embryo is made from the ground`
- **[E6 · 文档写了]** OpenPiece 是一个免费的、粉丝制作的、受《海贼王》启发的开放世界动作 RPG。
  - 出处：[danish-deepskill/openpiece](https://github.com/danish-deepskill/openpiece/blob/d07c8a63868f360d0950f7834e07b4a3849fc02b/README.md)（版本 `d07c8a63868f`，访问 `2026-12-26T20:47:22.565573Z`）
  - 原文摘录：`A free, fan-made, **One Piece-inspired open-world action-RPG** — a living, deeply simulated sea you`
- **[E7 · 文档写了]** OpenPiece 中每个角色都按与玩家相同的规则模拟——船员崛起、海军晋升、战争在幕后发生。
  - 出处：[danish-deepskill/openpiece](https://github.com/danish-deepskill/openpiece/blob/d07c8a63868f360d0950f7834e07b4a3849fc02b/README.md)（版本 `d07c8a63868f`，访问 `2026-12-26T20:47:22.565573Z`）
  - 原文摘录：`- **The world runs without you.** Every character is simulated by the same rules you are — crews rise,`
- **[E8 · 文档写了]** OpenPiece 没有传统 Boss 设计，强者只是在相同规则下成长起来的人。
  - 出处：[danish-deepskill/openpiece](https://github.com/danish-deepskill/openpiece/blob/d07c8a63868f360d0950f7834e07b4a3849fc02b/README.md)（版本 `d07c8a63868f`，访问 `2026-12-26T20:47:22.565573Z`）
  - 原文摘录：`- **There are no bosses.** The strong are simply people who grew strong under the same laws you play`
- **[E9 · 文档写了]** OpenPiece 中控制是一个组件（control is a component），玩家可以 possession 任何角色。
  - 出处：[danish-deepskill/openpiece](https://github.com/danish-deepskill/openpiece/blob/d07c8a63868f360d0950f7834e07b4a3849fc02b/README.md)（版本 `d07c8a63868f`，访问 `2026-12-26T20:47:22.565573Z`）
  - 原文摘录：`by. Anyone can be fought, followed, robbed, recruited — or become you: **control is a component**,`
- **[E10 · 文档写了]** OpenPiece 的航海系统使用真实的风帆模型——包括航向角度、动量、漂移等。
  - 出处：[danish-deepskill/openpiece](https://github.com/danish-deepskill/openpiece/blob/d07c8a63868f360d0950f7834e07b4a3849fc02b/README.md)（版本 `d07c8a63868f`，访问 `2026-12-26T20:47:22.565573Z`）
  - 原文摘录：`- **Sailing is the real thing.** A genuine wind-and-canvas model — points of sail, momentum, drift,`
- **[E11 · 文档写了]** OpenPiece 的技能通过实际使用成长，知识可作为可交易或可偷取的战利品，声望来自实际被目击的行为。
  - 出处：[danish-deepskill/openpiece](https://github.com/danish-deepskill/openpiece/blob/d07c8a63868f360d0950f7834e07b4a3849fc02b/README.md)（版本 `d07c8a63868f`，访问 `2026-12-26T20:47:22.565573Z`）
  - 原文摘录：`- **Growth is a biography, not an XP bar.** Skills grow by use, knowledge is loot you can trade or`
- **[E12 · 文档写了]** OpenPiece 当前可玩垂直切片包含：数据驱动 AI（每单位配置 + FSM 大脑）。
  - 出处：[danish-deepskill/openpiece](https://github.com/danish-deepskill/openpiece/blob/d07c8a63868f360d0950f7834e07b4a3849fc02b/README.md)（版本 `d07c8a63868f`，访问 `2026-12-26T20:47:22.565573Z`）
  - 原文摘录：`A playable vertical slice: a living sea with islands, data-driven AI (per-unit profiles + FSM brains),`
- **[E13 · 文档写了]** OpenPiece 实现了四层战斗引擎（恶魔果实 + 霸气 + 武器 + 格斗风格作为 GAS-lite 系统），Gomu 果实端到端可用。
  - 出处：[danish-deepskill/openpiece](https://github.com/danish-deepskill/openpiece/blob/d07c8a63868f360d0950f7834e07b4a3849fc02b/README.md)（版本 `d07c8a63868f`，访问 `2026-12-26T20:47:22.565573Z`）
  - 原文摘录：`the four-layer combat engine (Devil Fruit + Haki + weapon + fighting style as one GAS-lite system, with`
- **[E14 · 文档写了]** OpenPiece 实现了带关系矩阵的派系系统、野生动物、小队、可步行船只及 Sailing 1.0。
  - 出处：[danish-deepskill/openpiece](https://github.com/danish-deepskill/openpiece/blob/d07c8a63868f360d0950f7834e07b4a3849fc02b/README.md)（版本 `d07c8a63868f`，访问 `2026-12-26T20:47:22.565573Z`）
  - 原文摘录：`the Gomu fruit working end-to-end), factions with a relations matrix, wildlife, squads, walkable ships`
- **[E15 · 文档写了]** OpenPiece 实现了对话和交互动词系统、HUD 和小地图。
  - 出处：[danish-deepskill/openpiece](https://github.com/danish-deepskill/openpiece/blob/d07c8a63868f360d0950f7834e07b4a3849fc02b/README.md)（版本 `d07c8a63868f`，访问 `2026-12-26T20:47:22.565573Z`）
  - 原文摘录：`with Sailing 1.0 (wind, points of sail, anchor work), dialogue and interaction verbs, HUD and minimap.`
- **[E16 · 文档写了]** OpenPiece 技术栈为：Phaser 3.90 (Canvas)、TypeScript（完全严格模式）、Vite 5、Vitest，无精灵素材——全部使用程序化图形。
  - 出处：[danish-deepskill/openpiece](https://github.com/danish-deepskill/openpiece/blob/d07c8a63868f360d0950f7834e07b4a3849fc02b/README.md)（版本 `d07c8a63868f`，访问 `2026-12-26T20:47:22.565573Z`）
  - 原文摘录：`Phaser 3.90 (Canvas) · TypeScript (fully strict) · Vite 5 · Vitest. No sprite assets — everything is`
- **[E17 · 文档写了]** EcsAppleTreeSaving 是一个 Unity ECS (Entitas) 存档系统示例，能在不序列化视图引用的情况下快照整个游戏状态，并自动恢复视图引用。
  - 出处：[IcticStep/EcsAppleTreeSaving](https://github.com/IcticStep/EcsAppleTreeSaving/blob/1b77f5163ea9f351c44ce53d5564e4aeda70859c/README.md)（版本 `1b77f5163ea9`，访问 `2026-12-26T20:48:43.503793Z`）
  - 原文摘录：`Example of a Unity ECS (Entitas) save system that snapshots the entire game state without serializing view references. Includes automatic restoration of view references.`
- **[E18 · 文档写了]** Utility Designer 为 Unity 提供 Utility AI 与行为树：智能体通过加权评估器对考虑因素打分选择状态，最佳状态的行为树被执行。
  - 出处：[KadaXuanwu/UtilityDesigner](https://github.com/KadaXuanwu/UtilityDesigner/blob/5ab402df6cd8a845e7e8f20e5dcab20e6e456265/README.md)（版本 `5ab402df6cd8`，访问 `2026-12-26T20:48:43.504923Z`）
  - 原文摘录：`Utility AI and behaviour trees for Unity: an agent scores its states by weighted evaluators over considerations, and`
- **[E19 · 文档写了]** Utility Designer 2.0 基于 Unity 6.7 项目，附带其论文的 LaTeX 文档（位于 Doku 目录）。
  - 出处：[KadaXuanwu/UtilityDesigner](https://github.com/KadaXuanwu/UtilityDesigner/blob/5ab402df6cd8a845e7e8f20e5dcab20e6e456265/README.md)（版本 `5ab402df6cd8`，访问 `2026-12-26T20:48:43.504923Z`）
  - 原文摘录：`the best state's behaviour tree runs. This repository is the Unity project (Unity 6.7) of Utility Designer 2.0, with the`
- **[E20 · 文档写了]** Utility Designer 2.0 的核心为引擎无关（engine-free），行为以 JSON 文件形式存储，支持游戏时间和带种子的随机数。
  - 出处：[KadaXuanwu/UtilityDesigner](https://github.com/KadaXuanwu/UtilityDesigner/blob/5ab402df6cd8a845e7e8f20e5dcab20e6e456265/README.md)（版本 `5ab402df6cd8`，访问 `2026-12-26T20:48:43.504923Z`）
  - 原文摘录：`as JSON files, game time, seeded random numbers. [V1-CHECKLIST.md](Assets/KadaXuanwu/UtilityDesigner/Core/V1-CHECKLIST.md)`
- **[E21 · 文档写了]** Utility Designer Core 为引擎无关核心，纯 C#（netstandard2.1，无 UnityEngine），可在 Unity、专用服务器或无头模拟中运行。
  - 出处：[KadaXuanwu/UtilityDesigner](https://github.com/KadaXuanwu/UtilityDesigner/blob/5ab402df6cd8a845e7e8f20e5dcab20e6e456265/Assets/KadaXuanwu/UtilityDesigner/Core/README.md)（版本 `5ab402df6cd8`，访问 `2026-12-26T20:48:43.504923Z`）
  - 原文摘录：`simulation. Plain C# (netstandard2.1, no UnityEngine). It decides exactly as Utility Designer v1 does; only the`
- **[E22 · 文档写了]** Utility Designer 的状态选择公式为 v1 的 score：Weight · (BaseScore + Σ Score · EvalWeight / TotalEvalWeights)，执行期间乘以执行因子并限制在最小最大值之间。
  - 出处：[KadaXuanwu/UtilityDesigner](https://github.com/KadaXuanwu/UtilityDesigner/blob/5ab402df6cd8a845e7e8f20e5dcab20e6e456265/Assets/KadaXuanwu/UtilityDesigner/Core/README.md)（版本 `5ab402df6cd8`，访问 `2026-12-26T20:48:43.504923Z`）
  - 原文摘录：`score, `Weight · (BaseScore + Σ Score · EvalWeight / TotalEvalWeights)`, times the execution factor while it runs,`
- **[E23 · 文档写了]** Utility Designer 的 Design 为版本化 JSON，每个可调数值均为 Parameter（优化器向量），支持覆盖层（override layers）。
  - 出处：[KadaXuanwu/UtilityDesigner](https://github.com/KadaXuanwu/UtilityDesigner/blob/5ab402df6cd8a845e7e8f20e5dcab20e6e456265/Assets/KadaXuanwu/UtilityDesigner/Core/README.md)（版本 `5ab402df6cd8`，访问 `2026-12-26T20:48:43.504923Z`）
  - 原文摘录：`- `Designs`: versioned JSON, every tunable number as a `Parameter` (an optimizer's vector), override layers. A`
- **[E24 · 文档写了]** Utility Designer 的 Blackboard 为超出 v1 的功能，每个智能体拥有命名值，供节点与游戏共享（Agent.Blackboard）。
  - 出处：[KadaXuanwu/UtilityDesigner](https://github.com/KadaXuanwu/UtilityDesigner/blob/5ab402df6cd8a845e7e8f20e5dcab20e6e456265/Assets/KadaXuanwu/UtilityDesigner/Core/README.md)（版本 `5ab402df6cd8`，访问 `2026-12-26T20:48:43.504923Z`）
  - 原文摘录：`- `Blackboard`: beyond v1, each agent's named values that its nodes and the game share (`Agent.Blackboard`). The`
- **[E25 · 文档写了]** GenericNPCAI 是一个 Unreal 项目，用于创建和实验基于 Utility AI 的系统，供游戏中 NPC 使用。
  - 出处：[vjs22334/GenericNPCAI](https://github.com/vjs22334/GenericNPCAI/blob/1f6fc6ad37f7280bb61eeb3f7a5254a314250750/README.md)（版本 `1f6fc6ad37f7`，访问 `2026-12-26T20:48:43.505481Z`）
  - 原文摘录：`An unreal project to create and experiment with a utility AI based system for use by NPCs in Games.`
- **[E26 · 文档写了]** GenericNPCAI 的第一步检查游戏世界状态，列出 NPC 能做的一切（GOALS），每个目标关联一个行为（BEHAVIOUR），即 NPC 达成目标所需的一系列动作。
  - 出处：[vjs22334/GenericNPCAI](https://github.com/vjs22334/GenericNPCAI/blob/1f6fc6ad37f7280bb61eeb3f7a5254a314250750/README.md)（版本 `1f6fc6ad37f7`，访问 `2026-12-26T20:48:43.505481Z`）
  - 原文摘录：`we check the game world state info for the NPC and list all the things the NPC ***COULD DO***. These are called ***GOALS***. Each goal has an associated ***BEHAVIOUR*** which is basically a sequence of actions the NPC must take to Achieve the goal`
- **[E27 · 文档写了]** GenericNPCAI 的第二步为所有目标关联的行为计算分数，执行分数最高的行为；每个行为有前提条件（主要是关联目标可用）其分数才被考虑。
  - 出处：[vjs22334/GenericNPCAI](https://github.com/vjs22334/GenericNPCAI/blob/1f6fc6ad37f7280bb61eeb3f7a5254a314250750/README.md)（版本 `1f6fc6ad37f7`，访问 `2026-12-26T20:48:43.505481Z`）
  - 原文摘录：`We now need to select which of the goals from step 1 the NPC should act on. ie, We need to decide what the NPC ***SHOULD DO***. For this we compute a score for all the behaviours associated with the goals from step 1 and execute the behaviour`
- **[E28 · 文档写了]** GenericNPCAI 每隔几帧重复步骤 1 和 2，基于游戏状态生成新目标并选择新行为运行。
  - 出处：[vjs22334/GenericNPCAI](https://github.com/vjs22334/GenericNPCAI/blob/1f6fc6ad37f7280bb61eeb3f7a5254a314250750/README.md)（版本 `1f6fc6ad37f7`，访问 `2026-12-26T20:48:43.505481Z`）
  - 原文摘录：`we just repeat steps 1 and 2 every few frames in the game to generate new goals and select new behaviours to run based on the game state.`
- **[E29 · 文档写了]** GenericNPCAI 的 README 称 Utility AI 相比刚性行为树能产生更多涌现的非脚本化 NPC 行为。
  - 出处：[vjs22334/GenericNPCAI](https://github.com/vjs22334/GenericNPCAI/blob/1f6fc6ad37f7280bb61eeb3f7a5254a314250750/README.md)（版本 `1f6fc6ad37f7`，访问 `2026-12-26T20:48:43.505481Z`）
  - 原文摘录：`Utility AI also leads to more emergent unscripted behaviours from NPCs as compared to rigid behaviour trees`
- **[E30 · 文档写了]** UtilityAITest 是基于 Pygame 构建的多 NPC 决策模拟系统，基于 Utility Theory。
  - 出处：[weilu-a/UtilityAITest](https://github.com/weilu-a/UtilityAITest/blob/19f5c191f92c3b8af2ddd576eed8883feeaabc6f/README.md)（版本 `19f5c191f92c`，访问 `2026-12-26T20:48:43.509298Z`）
  - 原文摘录：`A multi-NPC decision simulation system based on **Utility Theory**, built with Pygame.`
- **[E31 · 文档写了]** UtilityAITest 中每个 NPC 拥有 hunger 和 energy 属性随时间衰减，基于当前状态和概率性效用评分决定吃、睡或站立。
  - 出处：[weilu-a/UtilityAITest](https://github.com/weilu-a/UtilityAITest/blob/19f5c191f92c3b8af2ddd576eed8883feeaabc6f/README.md)（版本 `19f5c191f92c`，访问 `2026-12-26T20:48:43.509298Z`）
  - 原文摘录：`Each NPC has **hunger** and **energy** attributes that decay over time. They'll decide what to do next — eat, sleep, or just stand around — based on their current state and probabilistic utility scoring. No hardcoded behavior trees here! 🤖`
- **[E32 · 文档写了]** UtilityAITest 的概率性选择：前 3 个动作按 40%/40%/20% 加权，避免刚性行为链。
  - 出处：[weilu-a/UtilityAITest](https://github.com/weilu-a/UtilityAITest/blob/19f5c191f92c3b8af2ddd576eed8883feeaabc6f/README.md)（版本 `19f5c191f92c`，访问 `2026-12-26T20:48:43.509298Z`）
  - 原文摘录：`- **🎲 Probabilistic Selection** — Top 3 actions weighted at 40% / 40% / 20%, avoiding rigid behavior chains`
- **[E33 · 文档写了]** SR-Economy-Simulator 是一个受 Space Rangers HD: A War Apart 启发的动态经济系统模拟器。
  - 出处：[finesseandstyle/SR-Economy-Simulator](https://github.com/finesseandstyle/SR-Economy-Simulator/blob/fa5cce727c335c9e92b80a166acd30b3ff0c681f/README.md)（版本 `fa5cce727c33`，访问 `2026-12-26T20:50:55.212677Z`）
  - 原文摘录：`My attempt at creating a dynamic economy inspired by the game Space Rangers HD: A War Apart along with the changes that I think makes trading more interesting.`
- **[E34 · 文档写了]** 该模拟器中价格由供需定律决定，取决于市场均衡量和当前供给量。
  - 出处：[finesseandstyle/SR-Economy-Simulator](https://github.com/finesseandstyle/SR-Economy-Simulator/blob/fa5cce727c335c9e92b80a166acd30b3ff0c681f/README.md)（版本 `fa5cce727c33`，访问 `2026-12-26T20:50:55.212677Z`）
  - 原文摘录：`- Prices reflect Supply and Demand Law determined by the Market's Equilibrium and Current Supply quantities.`
- **[E35 · 文档写了]** 内部供给机制：均衡量的 75% 预留给市场，以避免玩家导致的短缺。
  - 出处：[finesseandstyle/SR-Economy-Simulator](https://github.com/finesseandstyle/SR-Economy-Simulator/blob/fa5cce727c335c9e92b80a166acd30b3ff0c681f/README.md)（版本 `fa5cce727c33`，访问 `2026-12-26T20:50:55.212677Z`）
  - 原文摘录：`- Internal Supply - 75% of the equilibrium amount is reserved only for the market, to avoid a player induced deficit`
- **[E36 · 文档写了]** 时间流逝机制：数量和价格随市场条件变化，并伴随渐进通胀。
  - 出处：[finesseandstyle/SR-Economy-Simulator](https://github.com/finesseandstyle/SR-Economy-Simulator/blob/fa5cce727c335c9e92b80a166acd30b3ff0c681f/README.md)（版本 `fa5cce727c33`，访问 `2026-12-26T20:50:55.212677Z`）
  - 原文摘录：`- Passage of Time - Quantities and prices change over time based on market conditions followed by a growing inflation`
- **[E37 · 文档写了]** 延迟自平衡市场：随时间推移，买入会产生与卖出相等的需求，反之亦然（盈余时）。
  - 出处：[finesseandstyle/SR-Economy-Simulator](https://github.com/finesseandstyle/SR-Economy-Simulator/blob/fa5cce727c335c9e92b80a166acd30b3ff0c681f/README.md)（版本 `fa5cce727c33`，访问 `2026-12-26T20:50:55.212677Z`）
  - 原文摘录：`- Delayed Self-balancing market - over time buying will add equal demand to selling and vice versa when at a surplus`
- **[E38 · 文档写了]** 分段定价：价格在达到关键临界点后重新计算，以避免玩家因倾销市场而获得奖励。
  - 出处：[finesseandstyle/SR-Economy-Simulator](https://github.com/finesseandstyle/SR-Economy-Simulator/blob/fa5cce727c335c9e92b80a166acd30b3ff0c681f/README.md)（版本 `fa5cce727c33`，访问 `2026-12-26T20:50:55.212677Z`）
  - 原文摘录：`- Bracketed Pricing - Prices recalculate after reaching critical breakpoints to avoid being rewarded for flooding a market`
- **[E39 · 文档写了]** 价格波动基于全球市场条件，每种贸易商品有不同的波动速度。
  - 出处：[finesseandstyle/SR-Economy-Simulator](https://github.com/finesseandstyle/SR-Economy-Simulator/blob/fa5cce727c335c9e92b80a166acd30b3ff0c681f/README.md)（版本 `fa5cce727c33`，访问 `2026-12-26T20:50:55.212677Z`）
  - 原文摘录：`- Realistic Price fluctuations based on the global market conditions and volatility speeds that are different for each trade good`
- **[E40 · 文档写了]** 版本 0.4 实现了增长与衰退、NPC 交易功能。
  - 出处：[finesseandstyle/SR-Economy-Simulator](https://github.com/finesseandstyle/SR-Economy-Simulator/blob/fa5cce727c335c9e92b80a166acd30b3ff0c681f/README.md)（版本 `fa5cce727c33`，访问 `2026-12-26T20:50:55.212677Z`）
  - 原文摘录：`0.4 - Growths and Recessions, NPC trading`
- **[E41 · 文档写了]** 该模拟器最重要的文件是 economy_entity.py。
  - 出处：[finesseandstyle/SR-Economy-Simulator](https://github.com/finesseandstyle/SR-Economy-Simulator/blob/fa5cce727c335c9e92b80a166acd30b3ff0c681f/README.md)（版本 `fa5cce727c33`，访问 `2026-12-26T20:50:55.212677Z`）
  - 原文摘录：`Most important file is economy_entity.py`
- **[E42 · 文档写了]** 核心函数包括 generate_market()、buy()、sell()、recalculate_prices()、calculate_buy_price_point() 等。
  - 出处：[finesseandstyle/SR-Economy-Simulator](https://github.com/finesseandstyle/SR-Economy-Simulator/blob/fa5cce727c335c9e92b80a166acd30b3ff0c681f/README.md)（版本 `fa5cce727c33`，访问 `2026-12-26T20:50:55.212677Z`）
  - 原文摘录：`generate_market(), buy(), sell(), recalculate_prices(), calculate_buy_price_point(), calculate_buy_price_point()`
- **[E43 · 文档写了]** Medieval Quest 是一款浏览器 RPG，设定在 Aethelgard 王国，使用纯 HTML/CSS/JavaScript 编写，无框架、无依赖。
  - 出处：[arifaydin12/medieval-quest-rpg](https://github.com/arifaydin12/medieval-quest-rpg/blob/eb07f7aa3d7c3ae065d5f1403cb5915097193da0/README.md)（版本 `eb07f7aa3d7c`，访问 `2026-12-26T20:50:55.213644Z`）
  - 原文摘录：`A browser role-playing game set in the kingdom of Aethelgard: create a hero, take quests, fight turn-based battles, trade with merchants, craft gear and decide the fate of a cursed seal. It is written in plain HTML, CSS and JavaScript with no frameworks, no dependencies and no bu`
- **[E44 · 文档写了]** 角色创建包含 4 种族、4 职业、4 背景（64 种组合），每种改变属性、起始装备、金币和特征，每个职业有独特战斗能力。
  - 出处：[arifaydin12/medieval-quest-rpg](https://github.com/arifaydin12/medieval-quest-rpg/blob/eb07f7aa3d7c3ae065d5f1403cb5915097193da0/README.md)（版本 `eb07f7aa3d7c`，访问 `2026-12-26T20:50:55.213644Z`）
  - 原文摘录：`- **Character creation** in four steps: 4 races, 4 classes and 4 backgrounds (64 combinations). Each changes your attributes, starting gear, gold and traits, and every class has its own combat ability.`
- **[E45 · 文档写了]** 游戏有 11 个任务（5 主线、6 支线），包含击杀、收集、制作、探索和对话目标，分支交付和 4 种结局，选择影响三个派系声望。
  - 出处：[arifaydin12/medieval-quest-rpg](https://github.com/arifaydin12/medieval-quest-rpg/blob/eb07f7aa3d7c3ae065d5f1403cb5915097193da0/README.md)（版本 `eb07f7aa3d7c`，访问 `2026-12-26T20:50:55.213644Z`）
  - 原文摘录：`- **A main story and side quests**: 11 quests (5 main, 6 side) with kill, collect, craft, explore and talk objectives, branching turn-ins and 4 different endings. Your choices change your standing with three factions.`
- **[E46 · 文档写了]** 回合制战斗系统：12 种敌人和 2 个 Boss，可攻击、使用职业技能（消耗能量）、防御、使用道具或逃跑，含流血/中毒/灼烧/眩晕效果、暴击、狂暴 Boss、浮动伤害数字和战斗日志。
  - 出处：[arifaydin12/medieval-quest-rpg](https://github.com/arifaydin12/medieval-quest-rpg/blob/eb07f7aa3d7c3ae065d5f1403cb5915097193da0/README.md)（版本 `eb07f7aa3d7c`，访问 `2026-12-26T20:50:55.213644Z`）
  - 原文摘录：`- **Turn-based combat** against 12 enemy types and 2 bosses. Attack, use a class ability (costs energy), defend, use items or flee. Bleeding, poison, burning and stun effects, critical hits, enraged bosses, floating damage numbers and a combat log.`
- **[E47 · 文档写了]** 游戏有 8 个地点、世界地图、昼夜循环、34 个探索事件（部分含选择和技能检定）、伏击、觅食和露营。
  - 出处：[arifaydin12/medieval-quest-rpg](https://github.com/arifaydin12/medieval-quest-rpg/blob/eb07f7aa3d7c3ae065d5f1403cb5915097193da0/README.md)（版本 `eb07f7aa3d7c`，访问 `2026-12-26T20:50:55.213644Z`）
  - 原文摘录：`- **Eight locations** across the capital and the wilds, a world map, a day and night cycle, 34 exploration events (some with choices and skill checks), ambushes, foraging and camping.`
- **[E48 · 文档写了]** 经济与制作系统：4 个商店可买卖，价格受魅力和声望影响，47 种物品（武器、护甲、饰品、消耗品、材料、贸易品），8 个制作配方（铁匠台和炼金台）。
  - 出处：[arifaydin12/medieval-quest-rpg](https://github.com/arifaydin12/medieval-quest-rpg/blob/eb07f7aa3d7c3ae065d5f1403cb5915097193da0/README.md)（版本 `eb07f7aa3d7c`，访问 `2026-12-26T20:50:55.213644Z`）
  - 原文摘录：`- **Economy and crafting**: four shops with buy and sell, prices that react to your charisma and reputation, 47 items (weapons, armour, trinkets, consumables, materials, trade goods) and 8 crafting recipes at the forge and alchemy tables.`

### 右栏 · 霄的建议（推断与取舍）
1. **[霄的建议]** 技术栈选择 Godot 4.x (GDScript/C#) 作为主引擎，搭配自研 ECS 架构
   - 理由：证据类别：综合多项目文档。Embryo Engine 文档描述了面向开放世界RPG的设计目标但处于极早期alpha（事实3），不适合直接采用；OpenPiece 文档描述了基于 Phaser 的垂直切片但为2D浏览器方案（事实16）。Godot 4 提供开源、跨平台、内置 ECS 友好节点系统，适合独立开发完整RPG。Utility Designer 的引擎无关核心设计（事实21）可借鉴为纯逻辑层。
   - 验收方法：在 Godot 4.x 中创建最小 ECS 原型：实现一个带 hunger/energy 衰减的 NPC 节点，验证节点序列化与存档可行性。
   - 依据：[E3](https://github.com/alexispurslane/embryo-engine/blob/756982ad8133900bcc4b6a9e3e614a1ec2e77b9a/README.md) [E5](https://github.com/alexispurslane/embryo-engine/blob/756982ad8133900bcc4b6a9e3e614a1ec2e77b9a/README.md) [E16](https://github.com/danish-deepskill/openpiece/blob/d07c8a63868f360d0950f7834e07b4a3849fc02b/README.md) [E21](https://github.com/KadaXuanwu/UtilityDesigner/blob/5ab402df6cd8a845e7e8f20e5dcab20e6e456265/Assets/KadaXuanwu/UtilityDesigner/Core/README.md)
2. **[霄的建议]** 经济系统采用 SR-Economy-Simulator 的供需+分段定价模型，移植为引擎内模块
   - 理由：证据类别：文档描述。SR-Economy-Simulator 文档描述了完整的供需定价、内部供给预留、分段定价和延迟自平衡机制（事实34-39），且为 MIT 许可的 Python 实现，核心逻辑可移植。相比 medieval-quest-rpg 的简单魅力/声望调价（事实48），该模型更动态且防通胀。
   - 验收方法：阅读 economy_entity.py 源码，提取 generate_market()、recalculate_prices() 核心算法，在 Godot 中用 GDScript 重写并运行100轮模拟验证价格收敛。
   - 依据：[E33](https://github.com/finesseandstyle/SR-Economy-Simulator/blob/fa5cce727c335c9e92b80a166acd30b3ff0c681f/README.md) [E34](https://github.com/finesseandstyle/SR-Economy-Simulator/blob/fa5cce727c335c9e92b80a166acd30b3ff0c681f/README.md) [E35](https://github.com/finesseandstyle/SR-Economy-Simulator/blob/fa5cce727c335c9e92b80a166acd30b3ff0c681f/README.md) [E36](https://github.com/finesseandstyle/SR-Economy-Simulator/blob/fa5cce727c335c9e92b80a166acd30b3ff0c681f/README.md) [E37](https://github.com/finesseandstyle/SR-Economy-Simulator/blob/fa5cce727c335c9e92b80a166acd30b3ff0c681f/README.md) [E38](https://github.com/finesseandstyle/SR-Economy-Simulator/blob/fa5cce727c335c9e92b80a166acd30b3ff0c681f/README.md) [E39](https://github.com/finesseandstyle/SR-Economy-Simulator/blob/fa5cce727c335c9e92b80a166acd30b3ff0c681f/README.md) [E40](https://github.com/finesseandstyle/SR-Economy-Simulator/blob/fa5cce727c335c9e92b80a166acd30b3ff0c681f/README.md) [E41](https://github.com/finesseandstyle/SR-Economy-Simulator/blob/fa5cce727c335c9e92b80a166acd30b3ff0c681f/README.md) [E42](https://github.com/finesseandstyle/SR-Economy-Simulator/blob/fa5cce727c335c9e92b80a166acd30b3ff0c681f/README.md)
3. **[霄的建议]** NPC 行为采用 Utility AI 架构，参考 Utility Designer 的加权评估器+行为树模式
   - 理由：证据类别：文档描述。Utility Designer 文档描述了引擎无关的纯C#核心（事实21）、版本化JSON设计（事实23）和 Blackboard 共享机制（事实24），GenericNPCAI 文档描述了目标-行为-评分循环（事实26-28）。Utility AI 相比刚性行为树能产生更多涌现行为（事实29），适合开放世界NPC。
   - 验收方法：参考 UtilityAITest 的 hunger/energy 衰减模型（事实31），在 Godot 中实现一个带3种行为（觅食/休息/巡逻）的 Utility AI NPC，验证概率性选择（事实32）是否产生自然行为切换。
   - 依据：[E18](https://github.com/KadaXuanwu/UtilityDesigner/blob/5ab402df6cd8a845e7e8f20e5dcab20e6e456265/README.md) [E21](https://github.com/KadaXuanwu/UtilityDesigner/blob/5ab402df6cd8a845e7e8f20e5dcab20e6e456265/Assets/KadaXuanwu/UtilityDesigner/Core/README.md) [E22](https://github.com/KadaXuanwu/UtilityDesigner/blob/5ab402df6cd8a845e7e8f20e5dcab20e6e456265/Assets/KadaXuanwu/UtilityDesigner/Core/README.md) [E23](https://github.com/KadaXuanwu/UtilityDesigner/blob/5ab402df6cd8a845e7e8f20e5dcab20e6e456265/Assets/KadaXuanwu/UtilityDesigner/Core/README.md) [E24](https://github.com/KadaXuanwu/UtilityDesigner/blob/5ab402df6cd8a845e7e8f20e5dcab20e6e456265/Assets/KadaXuanwu/UtilityDesigner/Core/README.md) [E25](https://github.com/vjs22334/GenericNPCAI/blob/1f6fc6ad37f7280bb61eeb3f7a5254a314250750/README.md) [E26](https://github.com/vjs22334/GenericNPCAI/blob/1f6fc6ad37f7280bb61eeb3f7a5254a314250750/README.md) [E27](https://github.com/vjs22334/GenericNPCAI/blob/1f6fc6ad37f7280bb61eeb3f7a5254a314250750/README.md) [E28](https://github.com/vjs22334/GenericNPCAI/blob/1f6fc6ad37f7280bb61eeb3f7a5254a314250750/README.md) [E29](https://github.com/vjs22334/GenericNPCAI/blob/1f6fc6ad37f7280bb61eeb3f7a5254a314250750/README.md) [E30](https://github.com/weilu-a/UtilityAITest/blob/19f5c191f92c3b8af2ddd576eed8883feeaabc6f/README.md) [E31](https://github.com/weilu-a/UtilityAITest/blob/19f5c191f92c3b8af2ddd576eed8883feeaabc6f/README.md) [E32](https://github.com/weilu-a/UtilityAITest/blob/19f5c191f92c3b8af2ddd576eed8883feeaabc6f/README.md)
4. **[霄的建议]** 战斗系统采用回合制+状态效果设计，参考 medieval-quest-rpg 的战斗结构
   - 理由：证据类别：文档描述。medieval-quest-rpg 文档描述了完整的回合制战斗（事实46）：攻击/技能/防御/道具/逃跑，含流血/中毒/灼烧/眩晕状态效果、暴击和狂暴Boss。该设计对独立开发复杂度可控且可扩展。OpenPiece 的四层战斗引擎（事实13）更复杂但适合动作RPG参考。
   - 验收方法：在 Godot 中实现回合制战斗原型：2个角色、3种状态效果（中毒/眩晕/灼烧）、暴击计算，验证伤害公式和状态叠加逻辑。
   - 依据：[E46](https://github.com/arifaydin12/medieval-quest-rpg/blob/eb07f7aa3d7c3ae065d5f1403cb5915097193da0/README.md) [E13](https://github.com/danish-deepskill/openpiece/blob/d07c8a63868f360d0950f7834e07b4a3849fc02b/README.md)
5. **[霄的建议]** 存档方案采用 ECS 状态快照模式，参考 EcsAppleTreeSaving 的设计思路
   - 理由：证据类别：文档描述。EcsAppleTreeSaving 文档描述了不序列化视图引用的全状态快照方案（事实17），适合 ECS 架构。在 Godot 中可将游戏数据（组件）与表现（节点）分离，存档时仅序列化数据组件。
   - 验收方法：在 Godot 中实现 Resource 序列化方案：将 NPC 属性、物品栏、任务状态导出为 JSON/二进制，重新加载后验证状态一致性。
   - 依据：[E17](https://github.com/IcticStep/EcsAppleTreeSaving/blob/1b77f5163ea9f351c44ce53d5564e4aeda70859c/README.md)

## 各执行者交接记录（D1）
- **qwen-researcher-r1**（`researcher` · `partial`）：第 1 轮公开调研「开发一款带独立世界观、经济系统、NPC 行为、战斗和存档的开放式 RPG，技术栈与平台由你自主决定」：执行 6 次检索，读取 5 份原文，核验 16 条事实、0 份技能。
  - 缺口：经济系统：所有材料中均未提及具体的经济系统实现（货币、贸易、供需等）。OpenPiece 提到知识可交易，但无完整经济系统描述。；存档系统：所有材料中均未提及存档/读档功能的实现细节。；独立世界观构建：Embryo Engine 仅为早期设计阶段，无具体世界观实现；OpenPiece 基于《海贼王》IP，非完全独立世界观。；NPC 行为深度：OpenPiece 提到 FSM 大脑和数据驱动 AI，但未详细描述 NPC 日常行为、日程、需求模拟等具体实现。；战斗系统细节：OpenPiece 的战斗引擎有架构描述，但缺少具体数值平衡、伤害计算等实测数据。；平台发布：OpenPiece 有在线可玩版本（vercel.app），但未提及桌面/主机平台支持；Embryo Engine 未提及目标平台。；Embryo Engine 的具体技术栈（编程语言、渲染 API 等）在提供的材料中未明确说明。
  - 下一步：补查缺口：经济系统：所有材料中均未提及具体的经济系统实现（货币、贸易、供需等）。OpenPiece 提到知识可交易，但无完整经济系统描述。
- **qwen-reviewer-r1**（`reviewer` · `partial`）：第 1 轮审查：采纳 16/16 条事实，生成 2 项项目对比与 3 条建议。
  - 缺口：存档系统：两个项目均未提供存档/读档实现细节。建议检索关键词：'ECS serialization save load'、'game state snapshot'、'openpiece save system'；经济系统完整实现：OpenPiece 仅有知识交易描述，缺少货币、贸易、供需模拟。建议检索关键词：'open world RPG economy system'、'dynamic pricing simulation'、'merchant AI trade route'；独立世界观构建：OpenPiece 基于海贼王 IP，需设计原创世界观。建议检索关键词：'worldbuilding framework RPG'、'lore database design'、'procedural world generation'；NPC 日常行为深度：FSM 可能不足以支持复杂日程/需求模拟。建议检索关键词：'NPC daily routine simulation'、'utility AI game'、'GOAP vs behavior tree NPC'；Embryo Engine 技术栈：材料未明确编程语言和渲染 API。建议检索关键词：'embryo-engine rust'、'embryo engine tech stack'、查看仓库 Cargo.toml 或 package.json；目标 G5 尚缺已核验证据：存档
  - 下一步：定向补查：存档系统：两个项目均未提供存档/读档实现细节。建议检索关键词：'ECS serialization save load'、'game state snapshot'、'openpiece save system'
- **qwen-researcher-r2**（`researcher` · `partial`）：第 2 轮公开调研「开发一款带独立世界观、经济系统、NPC 行为、战斗和存档的开放式 RPG，技术栈与平台由你自主决定」：执行 8 次检索，读取 6 份原文，核验 16 条事实、0 份技能。
  - 缺口：经济系统：所有材料均未涉及任何经济系统（货币、交易、生产、供需等）的实现或设计。；战斗系统：材料中仅 GenericNPCAI 提到 Combat Goal Generator 可管理战斗、侧翼和追击目标（材料5 第20行），但无具体战斗机制（伤害、技能、平衡）的实现细节。；独立世界观：材料未涉及任何世界观构建（叙事、背景设定、世界结构）的内容。；开放式世界：材料未涉及开放世界地图、无缝加载、世界流式传输等设计。；存档系统：仅 EcsAppleTreeSaving（材料1）涉及存档，但其为 Entitas 快照示例，未说明是否覆盖经济、NPC 行为、战斗等完整游戏状态。；技术栈整合：材料分别覆盖 Unity（Entitas、Utility Designer）、Unreal（GenericNPCAI）、Python/Pygame（UtilityAITest），但无单一项目同时整合世界观、经济、NPC、战斗与存档的完整 RPG 实现。
  - 下一步：补查缺口：经济系统：所有材料均未涉及任何经济系统（货币、交易、生产、供需等）的实现或设计。
- **qwen-reviewer-r2**（`reviewer` · `partial`）：第 2 轮审查：采纳 32/32 条事实，生成 6 项项目对比与 5 条建议。
  - 缺口：经济系统：所有材料均未涉及货币、交易、生产、供需的实现。建议检索关键词：'open world RPG economy system simulation'、'dynamic economy NPC trade supply demand game'、'开放世界 经济系统 设计'；独立世界观构建：无材料涉及叙事框架、世界结构、 lore 管理工具。建议检索：'game worldbuilding framework lore management'、'RPG narrative design system procedural worldbuilding'、'游戏世界观 构建工具'；开放世界地图与流式加载：无材料涉及无缝地图、区块加载、LOD。建议检索：'Godot 4 open world seamless streaming'、'open world terrain chunk loading game engine'、'开放世界 无缝地图 实现方案'；存档系统完整性：EcsAppleTreeSaving 仅覆盖 ECS 快照，未说明是否支持多存档槽、版本迁移、压缩。建议检索：'game save system versioning migration'、'Godot save system best practice large world'；技术栈整合验证：无单一项目同时整合全部五个子系统。建议在 Godot 中搭建集成原型验证各模块协作。；目标 G1 尚缺已核验证据：独立世界观；目标 G2 尚缺已核验证据：经济系统；目标 G5 尚缺已核验证据：存档
  - 下一步：定向补查：经济系统：所有材料均未涉及货币、交易、生产、供需的实现。建议检索关键词：'open world RPG economy system simulation'、'dynamic economy NPC trade supply demand game'、'开放世界 经济系统 设计'
- **qwen-researcher-r3**（`researcher` · `partial`）：第 3 轮公开调研「开发一款带独立世界观、经济系统、NPC 行为、战斗和存档的开放式 RPG，技术栈与平台由你自主决定」：执行 8 次检索，读取 2 份原文，核验 16 条事实、0 份技能。
  - 缺口：两份资料均未涉及独立世界观构建的完整设计文档（如历史、地理、文化体系等系统性设定）。；SR-Economy-Simulator 的 NPC 行为仅提及
  - 下一步：补查缺口：两份资料均未涉及独立世界观构建的完整设计文档（如历史、地理、文化体系等系统性设定）。
- **qwen-reviewer-r3**（`reviewer` · `partial`）：第 3 轮审查：采纳 48/48 条事实，生成 5 项项目对比与 5 条建议。
  - 缺口：G1（独立世界观）缺少系统性世界观设计文档（历史年表、地理、文化、宗教、语言等完整设定），建议检索关键词：'open world RPG worldbuilding framework'、'fantasy world design document template'、'世界观设计 系统文档'；G5（存档）仅有 EcsAppleTreeSaving 一个参考且为 Unity 专用，缺少 Godot/自研引擎的存档方案验证，建议检索：'Godot 4 save system ECS'、'game state serialization pattern'、'Godot Resource save load'；OpenPiece 的 license 字段为空，需确认其开源许可条款，建议检索该仓库 LICENSE 文件或 GitHub 页面许可标识；UtilityDesigner 和 GenericNPCAI 的 license 字段为空，需确认是否可商用，建议检索各自 LICENSE 文件；目标 G1 尚缺已核验证据：独立世界观；目标 G5 尚缺已核验证据：存档
  - 下一步：交付最终草稿

## 未解决缺口
- G1（独立世界观）缺少系统性世界观设计文档（历史年表、地理、文化、宗教、语言等完整设定），建议检索关键词：'open world RPG worldbuilding framework'、'fantasy world design document template'、'世界观设计 系统文档'
- G5（存档）仅有 EcsAppleTreeSaving 一个参考且为 Unity 专用，缺少 Godot/自研引擎的存档方案验证，建议检索：'Godot 4 save system ECS'、'game state serialization pattern'、'Godot Resource save load'
- OpenPiece 的 license 字段为空，需确认其开源许可条款，建议检索该仓库 LICENSE 文件或 GitHub 页面许可标识
- UtilityDesigner 和 GenericNPCAI 的 license 字段为空，需确认是否可商用，建议检索各自 LICENSE 文件
- 目标 G1 尚缺已核验证据：独立世界观
- 目标 G5 尚缺已核验证据：存档