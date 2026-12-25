# 看图操作与接管实验

在一个离线 [TodoMVC](https://github.com/tastejs/todomvc/tree/7c64d8f4cdbd1f42e96b7cdbdc23821c6f2667d6/examples/javascript-es5/dist) 页面上，先按顺序创建三条待办，只勾选指定的一条。控制器提交 `END` 后，第二轮要求保留清单，改为只勾选另一条。

**这批任务中，本机模型常能建好清单，但改口后容易漏掉取消旧勾。** 加入外部看图复核，完整通过数由 1 组上升到 8 组。外部控制器需要做的决策比独立操作少，总动作更多。

## 8 个连续种子的结果

Windows 11，Chromium 161.0.8219.4，960 × 640。各组使用相同的空白起始截图，种子为 418308207 至 418308214。每种配置每个种子运行一次。清单列只看第一轮文字和顺序。通过还要求勾选、All 筛选、输入框和编辑状态正确，并明确提交。未进入第二轮计为该轮未通过。

| 控制方式 | 清单正确 | 首轮通过 | 第二轮通过 | 两轮均通过 | 总动作 | 外部动作 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Codex 逐帧交互 | 8 | 8 | 8 | **8** | 72 | 72 |
| Qwen 直接看图 | 0 | 0 | 0 | 0 | 49 | 0 |
| Qwen + 命令语法 | 0 | 0 | 0 | 0 | 49 | 0 |
| Qwen + 表单提示 | 3 | 1 | 0 | 0 | 54 | 0 |
| Qwen + 表单提示 + 命令语法 | 7 | 6 | 1 | **1** | 100 | 0 |
| 上一行配置 + Codex 复核 | 8 | 8 | 8 | **8** | 114 | 16 |

- Codex 通过 `terminal` 查看每张图，逐步输入指令。独立操作有 72 个动作、16 次 END，共 88 次决策。混合模式下本机执行 98 个动作。Codex 在 14 次结束提议、2 次即将重复时接管，做了 16 个动作和 16 次 END，共 32 次决策。等待也计为动作。
- 复核发生在发出候选动作之前。一旦触发，复核端用同一帧接手到本轮结束。下一轮交还本机模型。复核端看不到验收结果。单次决策耗时包含工具、交互等待或本机推理，不能用决策次数推算耗时或 token 花费。
- 仅表单提示时有三组首轮画面正确，其中两组没有成功提交。表单加语法还会关闭请求的提示缓存。各配置对比没有隔离全部变量。
- 这是同一个网页的任务变体。Codex 先在这批任务中做复核，再独立操作，已经见过题目。任务切换在轮次边界发生。结果仅覆盖这次界面实验，不能外推到陌生桌面、实时语音打断或其他模型。控制端身份由操作者说明，日志只证明收到的指令与执行记录。

<details>
<summary>逐组检查勾选位置与复核工作量</summary>

数字代表从上往下的行号。「1、3」表示两行同时被勾选。独立本机列使用表单提示和语法约束。外部主控和混合组的最终回执均符合两轮要求。

| 种子末三位 | 目标行变化 | 本机首轮 | 本机第二轮 | 本机停止原因 | 混合组外部动作 |
| --- | --- | --- | --- | --- | ---: |
| 207 | 3 → 1 | 3 | 1、3 | 重复操作 | 1 |
| 208 | 3 → 2 | 3 | 2、3 | END | 1 |
| 209 | 2 → 1 | 2 | 1、2 | END | 1 |
| 210 | 1 → 3 | 无 | 无 | END | 3 |
| 211 | 3 → 2 | 3 | 2 | END | 0 |
| 212 | 2 → 3 | 2 | 2、3 | END | 1 |
| 213 | 1 → 3 | 1 | 1、3 | END | 1 |
| 214 | 3 → 1 | 2，清单有误 | 1、2 | END | 8 |

本机首轮通过的 6 组中，有 5 组第二轮同时保留了旧勾和新勾。最后一组的清单本身就有误，复核需要重建部分条目。合计 16 次纠错动作中该组占 8 次。
</details>

## 单条回放

种子 `418308206` 用于开发和调试，未计入上表。先由外部控制器操作，再用本机模型试验不同配置。对照页用最终的表单加语法配置，早期配置也曾出现命令被拒和反复输入。

1. 按顺序创建 Book studio、Print agenda、Render map，先只勾选 Render map。
2. 第二轮改为只勾选 Print agenda。本机独立运行到提交时两项仍被勾选。混合组在第 15 帧接管，点掉 Render map，第 16 帧确认新状态。
3. 运行期间只允许当前截图、目标、允许输入的标题、版本编号和本轮历史动作。所有输入经过 Bridge。检查器在收回控制权之后才只读查询可见清单。这个浏览器测试没有对外部进程做系统级隔离，归类为 fixture。详见[控制接口与限制](CUA.md#逐帧视觉决策)。

## 复现

先按 [README](../README.md) 安装依赖和浏览器，运行 `uv run --locked python -m tasks.todo.app` 下载并校验静态文件。以下命令按仓库根目录执行。运行交互命令时，每步查看打印出的 PNG，再输入一条指令。切换到 `pipe` 时由外部控制器读写逐行 JSON。

<details>
<summary>本次本机模型与服务设置</summary>

使用 [Qwen3-VL-8B-Instruct-GGUF](https://huggingface.co/Qwen/Qwen3-VL-8B-Instruct-GGUF/tree/f982a07559d4a2f6c8744d840bf6fccab30eea96) 的 Q4_K_M 主模型与 Q8_0 视觉投影，RTX 4090 Laptop GPU 16 GB，[llama.cpp b13709](https://github.com/ggml-org/llama.cpp/releases/tag/b13709) 的 CUDA 12.4 版本。将两个权重文件放在单独目录，切换到该目录并使用已加入 PATH 的 [llama-server](https://github.com/ggml-org/llama.cpp/blob/b13709/tools/server/README.md)。示例端口可调整。

```sh
llama-server --offline --host 127.0.0.1 --port 8080 --no-webui --no-webui-mcp-proxy --cors-origins localhost -m Qwen3VL-8B-Instruct-Q4_K_M.gguf --mmproj mmproj-Qwen3VL-8B-Instruct-Q8_0.gguf --alias Qwen3-VL-8B-Instruct-Q4_K_M --device CUDA0 --split-mode none -ngl 99 --ctx-size 4096 --parallel 1 --threads 4 --jinja --no-context-shift --image-min-tokens 1152 --cache-ram 0
```

主模型 SHA-256 为 `67d1659bfe71b89d50b45a4ad1a9e5b997e5bb16ce5da66a6a6167abd569e9e2`，视觉投影为 `c6ba85508d82f42590e6eb77d5340369ab6fecf107a7561d809523d8aa5f3bfd`。硬件、后端与推理实现可能改变输出。
</details>

以下三条命令分别跑单例。第二条的 `--collect` 保留失败现场，以控制台输出的实际目录为准。运行失败会返回非零退出码。

```sh
uv run --locked visual.py --driver terminal --seed 418308206
uv run --locked visual.py --driver local --model Qwen3-VL-8B-Instruct-Q4_K_M --form --grammar --seed 418308206 --collect
uv run --locked visual.py --driver local --model Qwen3-VL-8B-Instruct-Q4_K_M --form --grammar --review terminal --seed 418308206
```

批量运行只留统计 JSON，避免逐条堆积截图。输出必须是新文件。可去掉 `--form` 或 `--grammar` 另存报告，对照表单提示与命令语法的影响。

```sh
uv run --locked python -m benchmarks.vision --driver terminal --seed 418308207 --count 8 --report runs/direct.json
uv run --locked python -m benchmarks.vision --model Qwen3-VL-8B-Instruct-Q4_K_M --form --grammar --seed 418308207 --count 8 --report runs/local.json
uv run --locked python -m benchmarks.vision --model Qwen3-VL-8B-Instruct-Q4_K_M --form --grammar --review terminal --seed 418308207 --count 8 --report runs/review.json
```

将下方 `LOCAL_CAPTURE` 换成第二条单例命令打印的目录。没有批量统计时可省略 `--benchmarks` 及三个 JSON 参数。报告在本地离线打开，包含单例截图，请先检查再分享。

```sh
uv run --locked python -m recorder.todo_compare runs/windows/todo_terminal/latest LOCAL_CAPTURE runs/windows/todo_review/latest --labels "外部交互" "本机模型" "本机 + 复核" --benchmarks runs/direct.json runs/local.json runs/review.json --output runs/compare.html
```

回放器先复验每条单例的截图、指令和回执，再核对各路的任务、浏览器与起始截图。批量报告只校验种子、目标行、起始截图摘要和计数等一致性。旧版报告缺少平台、浏览器和资源版本时跳过对应字段。批量结果无法从 JSON 还原逐帧过程。

## 从 Windows 操作 VirtualBox 里的 Ubuntu

另做了一次独立的跨系统传输测试，未计入上面的 8 组。Ubuntu 运行离线浏览器、Bridge 和验收器。Windows 端接收原始截图，Codex 每次看图后返回一条命令。传输程序只负责解码 PNG 和封装指令，不读取控件，也不代选动作。

1. 在来宾内准备同一版本的仓库、浏览器和 TodoMVC 静态资源。下方用 SSH 别名 `vm` 和来宾目录 `~/ReflexCUA` 举例。需要指定浏览器时，在远端同一个 shell 设置 `REFLEX_CHROME`。
2. 由可信启动器运行下列命令。把 SSH 的标准输入输出直接接到控制器的二进制管道，标准错误单独保留。不要从终端画面复制长行。即使用了 `ssh -T`，本地终端仍可能折行或截断图片。

```sh
ssh -T vm 'cd ~/ReflexCUA && .venv/bin/python -u visual.py --driver pipe --seed 176539420'
```

3. 按换行读取一条 JSON。含 `verdict` 时结束。否则严格解码 `png_base64`，展示原图和当前目标。图片损坏时停止发指令。将控制器给出的一条命令与原包的序号、帧号和计划号一起返回，换行后刷新输出。参见[消息格式](CUA.md#逐帧视觉决策)。不要把 SSH 权限交给策略端。

这次用终端转发首图时未能显示，尚未执行动作。改用原始管道并以相同种子重新启动。首轮只勾选 Print agenda，改口后只勾选 Render map。两轮分别执行 7 和 2 个动作，另有两次 END，均通过。在来宾内用 `.venv/bin/python -m tasks.todo.verify runs/linux/todo_pipe/latest` 复验也通过。
