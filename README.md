# ReflexCUA

首轮本地联调，验证报价单改价、连续拖拽和打断。用固定测试策略代替模型，运行在独立的离线 Chromium 页面。只处理测试页面，不接管系统键鼠。

## 快速运行

在仓库根目录使用 uv 和 Python 3.12。

```sh
uv sync --locked --python 3.12
uv run playwright install --only-shell chromium
uv run python -m unittest discover -s tests/contract -v
uv run demo.py --repeat 5
uv run demo.py --showcase
uv run motion.py
```

首次运行需要联网下载依赖和浏览器。Linux 还需满足 Chromium 的系统库依赖。--showcase 只运行一次文本改价，在动作之间增加等待以方便观看，不能用来评测速度。

已在 Windows 11 主机和 VirtualBox Ubuntu 20.04.6 来宾分别验证了离线浏览器任务。Ubuntu 20.04 不在本版 Playwright 的支持范围内。本次来宾已有 Chrome 131 和中文字体，完成 uv sync 后，在来宾的同一个 shell 中用以下命令替代上面的浏览器安装步骤，再运行测试。该兼容配置仅用于本地离线任务。

```sh
export REFLEX_CHROME=/usr/bin/google-chrome
export PLAYWRIGHT_HOST_PLATFORM_OVERRIDE=ubuntu22.04-x64
uv run playwright install ffmpeg
```

## 看结果

输出按 `runs/<平台>/<任务>/<批次>/` 存放。平台为 windows、linux 或 macos，任务为 quote 或 motion。两端演示成片统一存放在 `runs/reports/videos/`。

- 默认调试只保留当前平台和任务最近一次成功的 `latest/`。失败时保留上一次成功结果，临时批次自动清理。不要把其他文件放进 latest。
- 正式采集用 `uv run demo.py --repeat 5 --collect` 或 `uv run motion.py --collect`。每次创建独立的 capture 批次，失败时也保留现场。`--showcase` 自动归档。历史验收和演示素材分别用 acceptance 和 showcase 前缀保存。

- 报价单每轮新建浏览器上下文，模拟点击和输入。正常 A=90、B=180，打断后 A=85、B=180。最后一个 wrong 用例故意提交旧价，只有验证器准确拒绝它，整批才通过。
- 查看 runs 下对应批次的 summary.json。每次运行有 manifest.json、events.jsonl、frames、screen.mp4、artifacts/quote.csv 和 verdict.json。视频只录测试页。stop_ms 是脚本打断送达至停止确认的耗时，不含语音与识别。报价单在两步之间打断。
- 拖拽演示预测 200 ms 共 6 片，约 80 ms 后请求停止。实际片数取决于调度。stop、replay、full 分别保存中断、回放和完整执行的帧与日志。motion.jsonl 来自画布收到的指针事件，时间从首次按下算起。chunks.jsonl 的 mask 只标记派发得到适配器确认的片，清理松键单记。回放结束释放仍持有的按钮，逐点比较画布路径。
- 手动打开 tasks/motion/index.html 可拖动并下载 JSONL。只采集画布拖动，不采集全局输入。与执行日志使用独立时钟，尚未对齐音视频。运行产物默认不提交。

## 接口与边界

固定策略 → core/executor.py → adapters/browser.py → 本地任务页面。core/action_chunk.py 检查动作白名单、时序和归一化坐标。recorder/input_stream.py 异步写事件，recorder/chunk_export.py 按回执导出动作块。tasks/quote/verify.py 从 CSV 和事件独立验收。

测试框架负责页面初始化、截图、下载和清理。策略侧只提交键鼠动作，浏览器适配器用 Playwright 键鼠接口。当前是同进程测试夹具，不能隔离不可信 Agent。浏览器回执只表明调用完成，任务结果还需单独验收。禁止接入真实账号或敏感页面。

下一步接 Windows 原生桌面和 VirtualBox Ubuntu 来宾适配器，复用同一测试集。进程隔离、系统级连续键鼠采集、语音、模型路由和 DeepSeek 尚未实现。
