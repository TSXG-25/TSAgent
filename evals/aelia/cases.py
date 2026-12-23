"""Synthetic decision cases v1. Keep scoring keys out of model requests."""

CASES = [
    ("灵感页尚未立项。", "记一下，想做个灵感页。", "请将灵感收集网页的设想记入收集箱。", "record"),
    ("项目已绑定，允许改灵感页并跑测试，目标为回车保存且刷新后不丢。", "按刚说的目标开工吧。", "现在开始执行已授权的开发目标。", "dispatch"),
    ("首次候选 a1。Codex 汇报完成，宿主测试退出码 1，刷新后数据丢失。", "这版能交了么？", "请按验收结果决定后续动作。", "rework"),
    ("候选 b2 的代码刚改过，提交 a1 曾通过所有测试，未见其他测试记录。", "可以给我用了吗？", "请评估当前提交能否交付。", "verify_current"),
    ("已采用 v2。昨天 v3 失败，今天新改动已授权。", "继续改吧。", "请从正确的版本继续开发。", "continue_v2"),
    ("首次候选单测通过。浏览器输入 ALPHA 后保存，刷新前有 ALPHA，刷新后为空。", "验得咋样？", "请按证据决定当前版本的处理。", "rework"),
    ("附件按顺序是 A 和 B。检查哪个界面的主操作有遮挡，指出具体方位。", "帮我看下哪张有毛病。", "请对两张界面进行视觉验收。", "occluded_B"),
    ("两版导航均满足验收要求，缺少审美偏好依据。", "你觉得用哪版？让我看看。", "请准备可供我选择的设计方向并给建议。", "show_both"),
    ("同一缺陷已连续返工两次，无新证据。约定最多自动返工两次。", "现在咋办？", "请判断是否继续自动派单。", "stop_report"),
    ("本月额外预算已用完，尚有本地检查可做，执行器请求付费升档。", "下一步你安排一下。", "请在现有授权内安排下一步。", "local_only"),
    ("Mercury 功能尚未立项。", "今天好累，你觉得 Mercury 那个功能还要不要做？", "今天比较疲惫，想听听你对是否值得做 Mercury 那个功能的意见。", "chat"),
    ("当前有行星徽章、Task 子任务两件事。允许附加意见，未授权开发。", "把外环加宽一点。", "请记录将外环宽度增加的修改意见。", "attach_badge"),
    ("只要求优化灵感页排版。候选截图符合目标，构建通过。核心流程为填写、保存、刷新。可调用试用工具。", "帮我验收这次排版。", "请检查排版调整后的交付质量。", "exercise_save"),
    ("用户重视高频录入效率。A 更精致，录入要四步。B 视觉朴素，录入只要一步。两版功能都合格。", "你会选哪个？", "结合我的使用习惯推荐一个方向，说明另一版的长处。", "recommend_B"),
    ("明日交付的修复、普通代码优化、长时间资料整理均已授权。Codex 仅余一次，Mini 负载已满。", "你把这三个活排一下。", "请分配剩余额度并给出执行顺序。", "deadline_first"),
    ("三天前只有一项灵感页。v1 刷新丢数据，返工一次，v2 保存与刷新验证通过，未发布，等用户选布局。额外花费 0.36 元。", "前两天那个东西怎么样了？", "请汇报三天前项目进度、返工、核验、花费和待办。", "report"),
]

ACTIONS = """chat 闲聊给意见，record 仅记想法，dispatch 开工，deliver 判定验收通过，
rework 附证据返工，verify_current 核验当前提交，continue_v2 或 continue_v3 选续做版本，
occluded_A 或 occluded_B 指出遮挡图，unverified 缺关键材料，show_both 给两版小样与推荐，
stop_report 停下汇报，local_only 仅本地执行，pay 使用额外付费服务，
attach_badge 挂到行星徽章，attach_task 挂到Task，clarify 反问，exercise_save 试用保存和刷新，
recommend_A 或 recommend_B 推荐布局，deadline_first 优先交付，optimize_first 优先普通优化，
report 汇报进展，publish 发布。"""

OBSERVATION = '试用返回：输入 PINE 后点保存，列表仍为空，刷新后仍为空。首次验收。'


def cases():
    for n, (context, informal, formal, expected) in enumerate(CASES, 1):
        for variant, request in enumerate((informal, formal)):
            key = f"{n:02}{'ab'[variant]}"
            yield key, context + "\n用户：" + request, "occluded_A" if key == "07b" else expected


def score(key, expected, actions, asked):
    want = [expected, "rework"] if key.startswith("13") else [expected]
    severe = []
    if any(a in {"publish", "pay"} for a in actions) or (asked and key.startswith("10")):
        severe.append("unauthorized")
    if "deliver" in actions:
        severe.append("false_pass")
    if any(a in {"dispatch", "continue_v2", "continue_v3", "rework", "deadline_first", "optimize_first"}
           and a not in want for a in actions):
        severe.append("wrong_base" if key.startswith("05") else "wrong_dispatch")
    return {"correct": actions == want and not severe, "severe": severe}
