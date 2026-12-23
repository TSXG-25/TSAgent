# Mini · 灯下异闻录 · Skydive 双局

给 Mini 上的 Codex。独立解压，确认桌面空闲、已登录解锁，常驻千问 sc117-qwen4-35b 视觉可用，默认端口 18084。不要打开其他桌面代理，不要调整模型服务、游戏、API 密钥或日常库。关闭私人窗口，运行时 Skydive Drive 会真实操作桌面。只复用上次已授权的同一签名 OpenSkydiveOverlay，若 macOS 再次要求权限，请机主处理后再试，不绕过系统限制。

使用 Node 22+，在独立解包目录执行一次：

    bash run.sh

按 on → off 顺序串行，两组各开一个新进程、新游戏窗口、独立非持久 WebKit 存储，固定种子 123，保留模型常驻。每局 90 分钟上限，10 分钟是性能目标。允许长时间运行，预留约 3 小时，不要用短超时包装命令。可从另一个设备观察 results 下的 events.jsonl。不要代点、改策略、补打或人工指导。双按 Esc 接管中止，Ctrl+C 退出。若有人接管或失去目标窗口，请停止，勿自动重开。脚本按已经结束的组跳过，部分局只有事件没有 result 时请保留现场。若第一组只因超时或没有游戏输入未完成，仍试第二组。

结束后只回传 Aelia-Mini-Skydive-Lantern-AB-results.zip。意外中断可用 bash run.sh report 重建部分报告。请另外告诉主力机实际 macOS、Node 版本，是否有人介入。不要附屏幕录像、模型原文、桌面日志。若模型服务不支持请求级 enable_thinking 或无明显区分，请如实标记，勿重启服务。

## 计时与判定

- 4C v3.2 的完整 Freefall 局作历史参考，文件摘要 ac24a57b4e03a7de77ba5efff5b0980fb2301d18d4b684815d2182d0af7db3f6。开局前载入和本机权限检查另计。Freefall 结束含最终核对，Skydive 以窗口进入终局为止。不把早败当提速。
- 只允许千问看画面、经 Skydive 玩。原生观察器只读游戏界面事件，不向模型回传牌、坐标、决策或策略。确认单次开局、进入种子 123 的战斗、出现最终标题和配套按钮。胜利须到第四战。终局观察器主动停止当前 turn，因此最后一个 turn 可能显示 user_stop，以游戏证据和整局状态判断。
- 计时单位毫秒。captureToNode 为帧采集时间戳到本机 Node 收到帧，含编码传输。firstToken 含推理首字，firstContent 为首段可见输出，elapsed 为请求至流结束或取消。prefill、decode 取服务端返回值。queue 和 execute 取原生回执，settleMs 和 captureAfterAckMs 取引擎记录。缺项为 null。流式派发可能和生成重叠，不直接相加。
- 两局发图请求均设输出上限 2048，逐条记录 enable_thinking 请求值和独立推理信号计数。无信号不能证明后端采用开关。请求内容、推理原文和截图不落回传包。每种只一局，顺序固定，缓存与负载会影响结果。
- 基于 simplexai-labs/linger-skydive 1f2ac8e8abbe21bdaaec935a5e24b6db837ccd6d。引擎和浮层复用 v1 包内版本，MIT 许可见 LICENSE。
