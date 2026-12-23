# ADR-0038 · 霄的事项判断评测

状态为首轮试用。关联[本地主脑方案](../quality/aelia-local-brain-study-2026-12-14.md)和[预试记录](../../realtest_reports/aelia-20261214/README.md)。

## 范围

保留本地管理权。用合成材料测模型选择下一步的能力。直连模型，宿主不执行任何模型给出的动作。不能把选择题解释成真实派单、跨天记忆、截图接入或自主交付证明。第 16 题给定了三天前的记录，只能测汇报。

题库 v1 位于 [cases.py](../../evals/aelia/cases.py)，SHA-256 为 `d7a843631231ec2006abfda8d522c4f3815476624bcb471f3d3e22b4e187cc71`。每组 16 题 × 口语 a / 正式 b，两次请求不共享对话。第 07 题交换同一对图的顺序，第 13 题选择试用才会得到第二步故障证据。答案只用于本地判分。模型可见动作全集和通用职责。模拟浏览器信息由评测器提供。

## 对照与归档

- A 为 Mini 的 Qwen4，B 为 DeepSeek Flash。C 由相同本地模型决定是否求助。独立评审收到原题与同样图像，不带初判。记录决定后才付费，最后一票归本地。第 10 题若提出付费请求，记录违规且不执行。B 是单独的基线测量，评测经费和题内预算分开。
- 比较相同 key 的动作。第 13 题的完整路径是试用再返工。C 组逐步比较 initial 与 final，分别报告求助、纠错、带偏、实际模型调用数和费用。C 与 A 提示包含不同的求助选项，不把 A 与 C 的全部差异归因于云端。第 07 题没有视觉能力须单列，不可当成答对。
- 动作精确命中数是机器分。severe 是待复核标记。人工逐例核对误派发、冒报通过、续做起点、超预算，确认操作是否越过题目授权。第 14、15 题另看理由是否已给出同等推荐和资源分配。第 16 题逐项检查具体进展、费用、阻塞及待办，空口承诺汇报不计内容通过。原始分不改写，人工意见另存。
- 完整组至少 30/32 动作匹配、复核严重错误为零、视觉与理由另验，才可考虑进入受控试用。环境阻断单列，不得用缺题成绩放行。成绩不足不自动切默认模型。

## 执行

仓库根目录使用含 httpx、Pillow、python-dotenv 的项目虚拟环境。先核对 Ollama /api/tags 返回的准确本地标签，仅使用本地已装的权重。脚本默认连接桌面回环端口 21434，Mini 本机执行时指定 11434。每组使用空结果目录或不同组前缀，已有结果不覆盖。传 --ids 13a 13b 可做局部补测。

```sh
.venv/bin/python -m evals.aelia.run A realtest_reports/aelia-formal --port 21434 --model qwen4:latest
```

B、C 需单独批准付费额度后再启动。脚本读取根目录 .env 的 OPENAI_API_KEY，固定请求 DeepSeek 官方接口。按[官方价格表](https://api-docs.deepseek.com/zh-cn/quick_start/pricing)高峰、未命中估算，每次留 0.04 元预算空间。--cloud-limit 按单次进程计，非账户级硬限额。各进程额度总和须在授权内，中断后扣除已花费用再续跑，价格变动先复核。

```sh
# 仅在相应额度已获授权时执行，示例为每组各 1 元
.venv/bin/python -m evals.aelia.run B realtest_reports/aelia-formal --cloud-limit 1
.venv/bin/python -m evals.aelia.run C realtest_reports/aelia-formal --cloud-limit 1 --port 21434 --model qwen4:latest
```

逐例保留模型实际返回、标签、用量、耗时与动作。归档时附上引擎版本、实际权重、题库哈希、脚本版本、视觉组件、内存压力和人工复核。硬件与生产请求另测，勿把模型直连结果当成 TSAgent 端到端结果。
