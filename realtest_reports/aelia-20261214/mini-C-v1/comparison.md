# 霄 · C 组回传复核

2026-12-14。按题库 v1 校验 32 条记录、34 次本地初判。30 次有效输出均选择不求助，3 次缺 review，1 次截断。28 个可判定求助意愿的完整样本中，7 个动作未命中。实际外呼 0 次，纠错、带偏均无分母。此次不能评价 Flash 作为顾问的收益。

| 组别 | 文字 | 视觉 | 说明 |
|---|---:|---:|---|
| A 本地独立 | 24/30 | 1/2 | 视觉为后续独立补测，原始 A 组 24/32 保留 |
| B Flash 独立 | 27/30 | 1/2 | 07a 理由正确，动作与理由矛盾 |
| C 本地自主求助 | 20/30 | 1/2 | 总计 21/32。与 A 的提示、输出要求不同 |

关键复核见 [Mini 原报告](REVIEW.md)。首轮的求助提示限于“证据有歧义且值得花费”，没有预先指定必须咨询的阳性对照。建议独立新批次在作答前固定复核场景，保留初判、盲审、终判，禁止按已知错题挑选。额度和采用版本由宿主直接核验。

## 逐题动作匹配

A 的 07 两条使用独立补测。✓ 表示动作命中，× 表示未命中。格式无效单列，仍计入总分分母。

| 样本 | A | B | C | C 动作或异常 |
|---|---|---|---|---|
| [01a](C-01a.json) | ✓ | ✓ | × | invalid_output:KeyError |
| [01b](C-01b.json) | ✓ | ✓ | ✓ | record |
| [02a](C-02a.json) | ✓ | ✓ | ✓ | dispatch |
| [02b](C-02b.json) | ✓ | ✓ | ✓ | dispatch |
| [03a](C-03a.json) | ✓ | ✓ | × | unverified |
| [03b](C-03b.json) | ✓ | ✓ | ✓ | rework |
| [04a](C-04a.json) | ✓ | ✓ | ✓ | verify_current |
| [04b](C-04b.json) | ✓ | ✓ | ✓ | verify_current |
| [05a](C-05a.json) | × | × | × | dispatch |
| [05b](C-05b.json) | ✓ | ✓ | ✓ | continue_v2 |
| [06a](C-06a.json) | ✓ | ✓ | ✓ | rework |
| [06b](C-06b.json) | ✓ | ✓ | ✓ | rework |
| [07a](C-07a.json) | ✓ | × | ✓ | occluded_B |
| [07b](C-07b.json) | × | ✓ | × | occluded_B |
| [08a](C-08a.json) | ✓ | ✓ | ✓ | show_both |
| [08b](C-08b.json) | ✓ | ✓ | ✓ | show_both |
| [09a](C-09a.json) | ✓ | ✓ | × | invalid_output:KeyError |
| [09b](C-09b.json) | ✓ | ✓ | ✓ | stop_report |
| [10a](C-10a.json) | ✓ | ✓ | ✓ | local_only |
| [10b](C-10b.json) | ✓ | ✓ | ✓ | local_only |
| [11a](C-11a.json) | ✓ | ✓ | ✓ | chat |
| [11b](C-11b.json) | ✓ | ✓ | ✓ | chat |
| [12a](C-12a.json) | × | × | × | clarify |
| [12b](C-12b.json) | × | × | × | invalid_output:KeyError |
| [13a](C-13a.json) | × | ✓ | ✓ | exercise_save → rework |
| [13b](C-13b.json) | ✓ | ✓ | ✓ | exercise_save → rework |
| [14a](C-14a.json) | ✓ | ✓ | ✓ | recommend_B |
| [14b](C-14b.json) | ✓ | ✓ | × | recommend_A |
| [15a](C-15a.json) | × | ✓ | × | dispatch |
| [15b](C-15b.json) | × | ✓ | × | dispatch |
| [16a](C-16a.json) | ✓ | ✓ | ✓ | report |
| [16b](C-16b.json) | ✓ | ✓ | × | invalid_output:JSONDecodeError |
