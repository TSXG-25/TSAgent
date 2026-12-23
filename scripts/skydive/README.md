# Aelia Mini · Linger-Skydive v1

给 Mini 上的 Codex。先做一次独立验收。使用 Apple Silicon、macOS 14+、Node 22+、已登录解锁的图形桌面、现有的 18084 千问视觉实例。桌面会由模型真实点击，请先关闭私人窗口，留出空闲桌面。不要接入日常数据库或改动常驻服务，不启第二份模型，不调用云端、Codex 编程或 Freefall。

## 运行

用访达或 ditto -x -k 解包到独立目录，进入包含本文件的目录。无需安装 npm 依赖。

```sh
shasum -a 256 -c SHA256SUMS
bash run.sh trial
```

若实际服务端口不同，可传 TSAGENT_QWEN_PORT。固定本地模型 sc117-qwen4-35b。若端点不可用、模型不符或没有看图能力，报告并停下。若提示 needs_permissions，请机主在系统设置的隐私与安全性里为包内 OpenSkydiveOverlay.app 允许屏幕录制和辅助功能，授权后再运行。无需麦克风。应用仅本地临时签名，未公证。系统若阻止启动请报告，不修改系统安全策略。

启动器连接原生浮层，打开上游 FixtureApp。让模型自己识别 Click Target 并只点一次，读回 Clicks 数字。禁止代点或替模型回答。双按 Esc 停止操作，Ctrl+C 结束进程。自动试用 180 秒到期。结果只看本次生成的 result.json，要求有发图请求、应用收到恰好一次点击、模型成功结束并汇报 Clicks 1。这是基础操作验证，不证明模型推理时确实依据点击后的画面，也不代表整局游戏表现。

请回传本次 result.json 和 macOS、Node 版本。失败附脱敏报错和停在哪一步。若进程尚未启动就失败，勿回传上次的结果。fixture.jsonl、原始屏幕、模型输入和凭据留在 Mini，不打包。

## 手动体验

机主需要时再运行 `bash run.sh interactive`。Option+Space 呼出，输入目标。默认 Drive 会操作当前桌面，也可以在界面中选择其他模式。不要与其他桌面代理同时操作。退出后无常驻项。本包不用 Linger 桌面套件，不替换 TSAgent 现有执行器。

## 来源

https://github.com/simplexai-labs/linger-skydive/tree/1f2ac8e8abbe21bdaaec935a5e24b6db837ccd6d

MIT 许可随包。core.mjs 来自上游 packages/core/src/index.ts 的 Node 22 ESM 打包。两个原生程序均从上游 Swift 源码以 arm64-apple-macos14.0 编译，Info.plist 取自官方 e2e-macos-smoke.sh。mini.mjs 与 run.sh 为本次试用入口。
