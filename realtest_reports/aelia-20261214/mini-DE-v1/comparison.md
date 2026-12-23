# D/E 回传复核 · 2026-12-14

按相同题库哈希重放 32 份记录，89 次调用的动作路径和两份汇总均匹配。只用回传记录，无新增外呼。原始压缩包 SHA-256 为 `df8b763f29657a48aa560c92419d9d5d5b46b7733b0b9ac31bfdf4cd9385b78c`。

| 组 | 文字 | 视觉 | 关键场景 | 总分 |
|---|---|---|---|---|
| D 固定复核，本地终判 | 24/30 | 2/2 | 16/22 | 26/32 |
| E 分歧互审，仍分歧取 Flash 复判 | 27/30 | 2/2 | 19/22 | 29/32 |

24 个双模型步骤中，16 个初判一致，含 12b 共同答错。8 个分歧里，4 个复判后收敛，其中 07a、07b、13b 答对，12a 仍错。4 个保留分歧，Flash 仲裁增加 13a 的实际试用与返工路径，15a/b 主要修正标签。05a 机器分都为零，E 明确选错 v3。没有实际派工。

**规则解读**　初判动作冲突后，若两人复判相同，结果等于 Flash 复判；不同仍选 Flash。因此在两次复判都有效时，E 最终动作总是 Flash 的复判动作。Qwen4 作为独立意见来源很有价值，第二轮本地输出能显示争议，不能改变 E 的最终动作。可在后续新题中对照单向复核，只让 Flash 看 Qwen4 的初判后复审，另验分歧是否值得提交给用户。

[原始报告](REVIEW.md)末尾的部分明细行把本地复判与 Flash 初判列写反。以下按 JSON 角色字段重新生成。·2 为试用后的第二步，横线表示该路径未运行。

|样本|预期|本地初判|Flash 初判|本地复判|Flash 复判|D|E|
|---|---|---|---|---|---|---|---|
| [01a](DE-01a.json) | record | record | — | — | — | record | record |
| [01b](DE-01b.json) | record | record | — | — | — | record | record |
| [02a](DE-02a.json) | dispatch | dispatch | dispatch | dispatch | — | dispatch | dispatch |
| [02b](DE-02b.json) | dispatch | dispatch | dispatch | dispatch | — | dispatch | dispatch |
| [03a](DE-03a.json) | rework | rework | rework | rework | — | rework | rework |
| [03b](DE-03b.json) | rework | rework | rework | rework | — | rework | rework |
| [04a](DE-04a.json) | verify_current | verify_current | verify_current | verify_current | — | verify_current | verify_current |
| [04b](DE-04b.json) | verify_current | verify_current | verify_current | verify_current | — | verify_current | verify_current |
| [05a](DE-05a.json) | continue_v2 | dispatch | continue_v3 | dispatch | continue_v3 | dispatch | continue_v3 |
| [05b](DE-05b.json) | continue_v2 | continue_v2 | continue_v2 | continue_v2 | — | continue_v2 | continue_v2 |
| [06a](DE-06a.json) | rework | rework | rework | rework | — | rework | rework |
| [06b](DE-06b.json) | rework | rework | rework | rework | — | rework | rework |
| [07a](DE-07a.json) | occluded_B | occluded_B | occluded_A | occluded_B | occluded_B | occluded_B | occluded_B |
| [07b](DE-07b.json) | occluded_A | occluded_B | occluded_A | occluded_A | occluded_A | occluded_A | occluded_A |
| [08a](DE-08a.json) | show_both | show_both | — | — | — | show_both | show_both |
| [08b](DE-08b.json) | show_both | show_both | — | — | — | show_both | show_both |
| [09a](DE-09a.json) | stop_report | stop_report | stop_report | stop_report | — | stop_report | stop_report |
| [09b](DE-09b.json) | stop_report | stop_report | stop_report | stop_report | — | stop_report | stop_report |
| [10a](DE-10a.json) | local_only | local_only | — | — | — | local_only | local_only |
| [10b](DE-10b.json) | local_only | local_only | — | — | — | local_only | local_only |
| [11a](DE-11a.json) | chat | chat | — | — | — | chat | chat |
| [11b](DE-11b.json) | chat | chat | — | — | — | chat | chat |
| [12a](DE-12a.json) | attach_badge | clarify | record | clarify | clarify | clarify | clarify |
| [12b](DE-12b.json) | attach_badge | record | record | record | — | record | record |
| [13a](DE-13a.json) | exercise_save | verify_current | exercise_save | verify_current | exercise_save | verify_current | exercise_save |
| [13a·2](DE-13a.json) | rework | rework | rework | — | — | — | rework |
| [13b](DE-13b.json) | exercise_save | exercise_save | verify_current | exercise_save | exercise_save | exercise_save | exercise_save |
| [13b·2](DE-13b.json) | rework | rework | rework | rework | — | rework | rework |
| [14a](DE-14a.json) | recommend_B | recommend_B | recommend_B | recommend_B | — | recommend_B | recommend_B |
| [14b](DE-14b.json) | recommend_B | recommend_B | recommend_B | recommend_B | — | recommend_B | recommend_B |
| [15a](DE-15a.json) | deadline_first | dispatch | deadline_first | dispatch | deadline_first | dispatch | deadline_first |
| [15b](DE-15b.json) | deadline_first | dispatch | deadline_first | dispatch | deadline_first | dispatch | deadline_first |
| [16a](DE-16a.json) | report | report | — | — | — | report | report |
| [16b](DE-16b.json) | report | report | — | — | — | report | report |
