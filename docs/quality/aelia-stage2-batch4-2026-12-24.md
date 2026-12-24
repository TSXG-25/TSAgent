# 第二阶段 · 第 4 批实施与验收 · I1、I2、J1、J6 每日简报、去噪提醒与可信跨模型记忆

2026-12-24 · 分支 `perf-refactor/2026-12-23`

本批落地第二阶段最后 4 项「接着做」能力（`I1 / I2 / J1 / J6`），全部直接复用现有 SQLite 事项/运行/人格/事实表，不新增冗余数据表。

---

## 一、本批完成内容

1. **I1 早上一张纸（`AgentService.build_morning_brief`）**：
   - 汇总近 24 小时已完成事项、进行中/等待中事项与需要用户点头的待处理项，每条附可点回原项目的 `#/w/sun?item={task_id}` 链接。
   - 当无任何完成、进行中或待点头事项时返回 `should_notify=False`（空闲日不打扰）。
2. **I2 只在关键时刻找你（`AgentService.collect_key_notifications`）**：
   - 仅在完成待查看、失败/卡住、等待确认时生成提醒，静默未开工想法不打扰。
   - 同一失败签名连续重试多次（例如 3 次）合并为 1 条提醒并标注 `retry_count=3`。
3. **J1 标出是谁说的（`long_term.record_provenanced_fact`）**：
   - 强制标记来源枚举：`user_stated` / `verified_run` / `document` / `model_inference`。
   - 机械阻断 `model_inference` 自动写入用户个人偏好（例如模型猜「你喜欢蓝色」直接报错拒绝入库）。
4. **J6 换模型也认得你（`AgentService.build_cross_model_identity_context`）**：
   - 从 TSAgent 耐久 SQLite 加载已发布人格、经确认的用户偏好（过滤掉 `model_inference`）、事项目标与已采用提交。
   - 重启服务并切换协调模型（`deepseek-flash` / `kimi-k3` / `sc117-qwen4-35b`），称呼、目标、偏好与采用版保持完全一致。

---

## 二、验证结果

- `pytest -q tests/test_stage2_batch4_duty_memory.py`：**4 passed, 0 failed**（2.67s，零云端花费）。
- `mypy agent/memory/long_term.py agent/service/service.py`：**0 error**。
