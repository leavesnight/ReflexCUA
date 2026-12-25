# ReflexCUA

ReflexCUA 用截图和受限键鼠动作来执行、记录、回放和验证电脑任务。报价和拖拽使用离线浏览器，Beacon 在独立的原生桌面上运行。默认无需模型，不占用日常桌面的鼠标键盘。

| 任务 | 输入和控制 | 验收依据 |
|---|---|---|
| todo | 交互式 Agent 或本机视觉模型，逐图决定下一步，完成后改口 | 两轮清单的文字、顺序、勾选状态、筛选和草稿，逐步核对输入与截图 |
| quote | 固定策略填写两项报价，提交前改口 | CSV、单次下载回执、旧计划被拒绝 |
| strict_quote | Ubuntu 上将报价策略放在独立进程，按截图逐步提案 | 每步独立审计、输入与截图核对、CSV 和外部文件指纹 |
| rename | 尝试快捷键，误开面板后回退，重新定位并填入“终稿” | 回退前后截图、输入焦点、名称与提交次数 |
| motion | 按住、移动、打断、释放、回放 | 页面收到的原始指针轨迹逐点相同 |
| beacon | 从截图选择带十字的信号，避开颜色干扰 | 进度条、独立进程的最终回执和实际派发数 |
| blender | 在 Ubuntu 独立显示器转动视角，中途停下，恢复后缩放并撤销 | 选中轮廓、缩放字段、平台中键状态和旧动作派发数 |
| blender_color | 在点击红色之前或之后收到“改成蓝色” | 色盘、立方体表面、材质色块、旧计划和实际点击次数 |
| blender_stretch | Windows 独立桌面沿 X 轴拉长立方体，停止第二次拉伸 | 顶视、正视、右视轮廓和取消记录 |
| voice | 离线中文识别，报价页等待定稿 | 部分转写期间拦住导出，零提交，默认不保存音频和原文 |
| bridge | 可信控制器通过标准输入输出操作报价页 | 返回截图、计划版本、执行片数和控制权 |

## 快速运行

在仓库根目录使用 uv 和 Python 3.12。

```sh
uv sync --locked --python 3.12
uv run playwright install --only-shell chromium
uv run --locked verify.py --browser
```

只跑基础测试用 `uv run --locked verify.py`。换成 `--desktop` 同时验证离线浏览器和隔离原生窗口。按需加 `--blender EXE` 和 Linux 专用的 `--audit`。已装好文中语音模型和 Blender 的机器可以直接跑完整验收。

```sh
uv run --locked --extra speech --extra echo verify.py --desktop --asr MODEL --blender EXE --report acceptance.json
```

将 MODEL、EXE 换成实际路径。Linux x86-64 具备审计依赖时再加 `--audit`。执行失败或选中的测试组被跳过时返回非零。报告只写入新文件，可省略 `--report`。测试在临时目录运行，不堆积调试批次。验收命令只按参数选择测试，保留浏览器路径和平台兼容设置。

要保存演示轨迹，选择下面的单项命令。

```sh
uv run demo.py --repeat 5
uv run demo.py --showcase
uv run rename.py --case all
uv run rename.py --showcase --seed 11 --schedule parallel
uv run python -m benchmarks.preplan --repeat 6
uv run python -m benchmarks.adaptive
uv run motion.py
uv run beacon.py --seed 42
```

首次运行需要联网下载依赖和浏览器。Linux 还需满足 Chromium 的系统库依赖。演示的 `--showcase` 在动作之间增加等待以方便观看，不能用来评测速度。报价示例在这一模式下只跑一次文本改价。

已在 Windows 11 主机和 VirtualBox Ubuntu 20.04.6 来宾分别验证了离线浏览器任务。Ubuntu 20.04 不在本版 Playwright 的支持范围内。本次来宾已有 Chrome 131 和中文字体，完成 uv sync 后，在来宾的同一个 shell 中用以下命令替代上面的浏览器安装步骤，再运行测试。该兼容配置仅用于本地离线任务。

```sh
export REFLEX_CHROME=/usr/bin/google-chrome
export PLAYWRIGHT_HOST_PLATFORM_OVERRIDE=ubuntu22.04-x64
uv run playwright install ffmpeg
```

## 让模型自己看图决定下一步

用第三方 [TodoMVC](https://github.com/tastejs/todomvc) 测试。首次准备下载并核验 11 个固定版本的网页资源。之后在断网的 Chromium 上运行。每轮给任务目标、当前截图、可输入文字和本轮动作记录，不提供控件坐标或预设解法。

```sh
uv run --locked python -m tasks.todo.app
uv run --locked verify.py --todo
uv run --locked visual.py --driver terminal --seed 418308206
```

交互模式每步会打印截图路径。查看后输入一行指令，等待新截图。比如 `C 500 500` 是点画面中心，`K enter` 是回车，`END` 是交给验收器。结束第一轮后会收到修改后的目标。截图路径在程序退出后失效，成功批次在 `runs/<平台>/todo_terminal/latest`。

已在本机启动支持图片的 OpenAI 兼容推理服务时，可以在相同种子下换用模型。把 MODEL_ID 和端口换成实际配置。加 `--collect` 会保存失败现场。

```sh
uv run --locked visual.py --driver local --model MODEL_ID --port 8080 --seed 418308206
uv run --locked python -m benchmarks.vision --model MODEL_ID --port 8080 --seed 418308207 --count 8
```

在 Windows 上对照两次成功的调试结果。指定批次也可换成保留下来的失败现场。回放按决策序号对齐，保留每次的原始截图和点击坐标。

```sh
uv run --locked python -m recorder.todo_compare runs/windows/todo_terminal/latest runs/windows/todo_local/latest --output todo-compare.html
```

**Windows 上的 8 组双轮任务**。Codex 逐帧独立操作通过 8 组。Qwen3-VL 8B 用表单提示和语法约束独立通过 1 组，加 Codex 复核后通过 8 组。复核把外部决策从 88 次降到 32 次，总动作从 72 个增到 114 个。三种方式用了同一批清单，Codex 先复核再独立操作。这是单一网页上的非盲对照。

用 `--form --grammar` 开启表单提示和命令语法约束。再加 `--review terminal`，本机模型要结束或第三次重复同一动作时，交给外部控制器看图决定。详见[逐组结果和复现命令](docs/vision.md)及[外部接口与验收边界](docs/CUA.md#逐帧视觉决策)。

## 原生窗口与虚拟机

Beacon 需要 Python 带 Tk。Windows 使用独立 Win32 桌面，校验窗口所属进程并给任务画布发数字键，不切换日常桌面。Linux 需要 PATH 下的 Xvfb 和 xauth。每次创建单独的 X 显示器，限制在该显示器上使用 XTEST 点击。进程退出即清理。本任务只适配自带的 800 × 500 窗口。

集成测试默认跳过。用 `uv run --locked verify.py --desktop` 同时跑 Beacon 和离线 Chromium，包括 8 个改名场景。只跑浏览器集成时使用 `--browser`。

在已有 VirtualBox 来宾内放好同版项目、依赖和 Xvfb。宿主执行 `uv run python vmcheck.py VM名称 --folder ReflexCUA --port 2222`，按需替换名称和目录。脚本只检查运行状态、本机 SSH 转发规则和来宾虚拟化标识，再运行固定测试集。SSH 需预先认证，目录参数为来宾用户主目录的一级子目录。脚本不启动虚拟机，不改快照和转发配置。

跨机采集可单独运行 `uv run vmcheck.py VM名称 --folder ReflexCUA --clock mapping.json --seconds 30`，测量期间在来宾运行任务。用 `uv run python -m benchmarks.align 来宾单轮目录 mapping.json` 导出每条事件的原始时间和宿主单调时钟纳秒值。只在同一次开机及对应测量区间内使用。默认估计误差超过 5 ms 或不在覆盖区间时，aligned 为 false，host_ns 为空。详细口径见实现指南。

### Blender 真实应用示例

Windows 11 已测 Blender 5.2.0、出厂布局、150% 显示缩放，在 PowerShell 中运行。只操作新建的非交互桌面，几何与控件检测不匹配就会停止。关闭后不保留临时场景。

```powershell
$env:REFLEX_BLENDER = 'C:\Program Files\Blender Foundation\Blender 5.2\blender.exe'
uv run blender_stretch.py --blender "$env:REFLEX_BLENDER" --showcase
uv run python -m recorder.stretch_video runs/windows/blender_stretch/latest --font C:/Windows/Fonts/msyh.ttc --output stretch.mp4
```

在有 Xvfb、xauth 和软件 OpenGL 的 Linux 来宾运行。当前实测版本为 [Blender 3.6.23 官方 Linux x64](https://download.blender.org/release/Blender3.6/)。参数传已解压的可信可执行文件路径。启动临时主目录和出厂场景，禁用脚本自动运行，不打开个人工程。

```sh
uv run blender_task.py --blender /path/to/blender --showcase
uv run python -m recorder.blender_video runs/linux/blender/latest --font /path/to/cjk-font.ttc --output orbit.mp4
uv run blender_color.py --blender /path/to/blender --case all --showcase
uv run python -m recorder.material_video runs/linux/blender_color/latest --font /path/to/cjk-font.ttc --output material.mp4
```

测试只在新建的 1280 × 800 Xvfb 显示器操作。检查 PID、焦点和窗口尺寸后，执行器经 XTEST 发送鼠标中键、移动和受限按键。文字停止信号触发松键，虚拟显示器回读确认中键已释放。测试程序显式恢复后再执行新计划。独立检查点在画面稳定后测量，视频旁栏展示最近一次测量。界面版本、默认主题或分辨率变化可能导致验收失败。未使用 bpy、Python 控制台或应用内部数据。设置 `REFLEX_BLENDER=/path/to/blender` 可启用集成测试。

改色案例在材质预览中操作色盘。用 `--case before` 取消等待中的红色点击，用 `--case after` 测红色已生效时能否接手。两条都通过转写事件模拟用户改口，只有重新观察并拒绝旧计划后才允许选择蓝色。用 `--case all --showcase` 录制两种情况，再生成带点击标记的对照视频。改色案例可在回放页检查，暂不导出为单目标训练标签。

### 离线语音打断

选用 [sherpa-onnx 官方中文流式模型](https://k2-fsa.github.io/sherpa/onnx/pretrained_models/online-ctc/zipformer-ctc-models.html)中的 [small int8 2025-04-01 包](https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-streaming-zipformer-small-ctc-zh-int8-2025-04-01.tar.bz2)。解压至本地，下面以 MODEL 表示包含 model.int8.onnx 和 tokens.txt 的目录。模型和测试音频不随仓库分发。

```sh
uv run --extra speech voice.py --model MODEL --wav MODEL/test_wavs/0.wav
uv run --extra speech python -m benchmarks.barge_in --repeat 2 --asr MODEL
```

此命令读取已有单声道 16 kHz PCM16 WAV，不调用麦克风。按每 40 ms 一帧送入 CPU 识别。第一段部分转写到达时试一次导出，必须被拦住。普通讲话无法确认意图时暂停。默认日志只含转写长度、意图和时序。需要保存授权输入时显式加 `--keep-audio`。只在本人确认环境适合录音时使用下面这条可选命令，启用默认麦克风 5 秒。Linux 需要 PortAudio。实测用 WAV，未打开真实设备。

```sh
uv run --extra speech --extra microphone voice.py --model MODEL --mic-seconds 5
```

有授权且已同步的播放参考轨时，可选用 [WebRTC AEC](https://pypi.org/project/pywebrtc-audio/0.2.0/)。第一条命令比较相同片段过滤前后的识别结果，第二条把过滤接到报价页。示例故意用两段不同的讲话测试参考不匹配时能否保留原话。参考轨须覆盖整段输入，`--delay-ms` 可填实测的播放到收音延迟。默认不启用，也不会读取系统回放设备。

```sh
uv run --extra speech --extra echo python -m benchmarks.echo MODEL MODEL/test_wavs/1.wav MODEL/test_wavs/0.wav
uv run --extra speech --extra echo voice.py --model MODEL --wav MODEL/test_wavs/1.wav --reference MODEL/test_wavs/0.wav
```

不带模型也能执行 `uv run python -m benchmarks.barge_in`。测试按住左键和 W、D 拖拽，检查页面实际收到的按键、移动和释放。8 类转写事件覆盖停止、改口、取消、人工接管、来源未知、附和、Agent 和系统回放。

加 `--asr MODEL` 每轮多测一次双轨打断。用模型包里的两段中文 WAV 分别模拟 Agent 播放和用户插话，下一轮对调。用户开口后检查页面是否松键、旧动作是否被取消、Agent 未播部分是否丢弃、用户整段输入是否保留。仅在临时目录核对两轨音频，结束后清理。数字播放不调用扬声器或麦克风。

## 看结果

正式采集的统一入口是 `trajectory.json`。双轨语音打断用 `duplex.py`，离线回放及打包用 `python -m recorder.playback_report`。详见[采集交付](docs/CUA.md#采集交付)。

输出按 `runs/<平台>/<任务>/<批次>/` 存放。两端演示成片可集中存放在 `runs/reports/videos/`，不随 Git 分发。

- 默认调试只保留当前平台和任务最近一次成功的 `latest/`。失败时保留上一次成功结果，临时批次自动清理。不要把其他文件放进 latest。
- 正式采集用 `uv run demo.py --repeat 5 --collect` 或 `uv run motion.py --collect`。每次创建独立的 capture 批次，失败时也保留现场。`--showcase` 自动归档。历史验收和演示素材分别用 acceptance 和 showcase 前缀保存。

- 报价单每轮新建浏览器上下文，模拟点击和输入。正常 A=90、B=180，打断后 A=85、B=180。最后一个 wrong 用例故意提交旧价，只有验证器准确拒绝它，整批才通过。
- `uv run rename.py` 默认走完整回退路径，`--case all` 还会测快捷键、直接定位、界面未确认保存、面板关不掉、回退时停止、入口缺失以及等待时取消已排队的保存。后四项通过条件是暂停且零提交。看 `verdict.json` 中的 `passed` 和 `task_success` 分别判断测试与任务结果。命令行从无历史的串行模式起步，用 `--schedule parallel` 演示并行兜底。L3 默认用视觉规则，`--delay-ms` 只模拟额外延迟。
- 查看 runs 下对应批次的 summary.json。每次运行有 manifest.json、events.jsonl、frames、screen.mp4、artifacts/quote.csv 和 verdict.json。视频只录测试页。stop_ms 是脚本打断送达至停止确认的耗时，不含语音与识别。报价单在两步之间打断。
- 拖拽演示预测 200 ms 共 6 片，约 80 ms 后请求停止。实际片数取决于调度。stop、replay、full 分别保存中断、回放和完整执行的帧与日志。motion.jsonl 来自画布收到的指针事件，时间从首次按下算起。chunks.jsonl 的 mask 只标记派发得到适配器确认的片，清理松键单记。回放结束释放仍持有的按钮，逐点比较画布路径。
- 手动打开 tasks/motion/index.html 可拖动并下载 JSONL。只有画布拖动期间才记录位移、滚轮和 WASD。用 `uv run python -m recorder.windows motion.jsonl --source human` 导出按时间切分的样本。手工导入时由采集人如实指定来源。画布自身时钟与执行器分开，不能直接跨时钟相减。
- Beacon 输出独立的 screen.mp4、frames、manifest.json、events.jsonl、receipt.json 和 verdict.json。用 `uv run python -m benchmarks.report runs/windows/beacon/latest` 复算指标。采集与编码独立运行，视频为固定帧率，精确时间对齐以 video_frame.capture_ms 为准。

## 人工示范和连续动作

- `uv run collect.py --human` 打开专用离线页并录制该页视频。点“开始示范”后，按住鼠标左键在画布内拖动，可配合滚轮和 WASD。先松键，再松鼠标，最后点“结束并导出”。保留在 `runs/<平台>/demonstrations/capture-…/`。不录麦克风、系统桌面或其他应用键盘。
- 声明来源为人时不运行策略。标记 `operator_declared` 表示操作者自报，不能证明操作者是真人。失焦、缺口、松键不完整或未移动的记录不产生正向动作窗。检查通过后有原始 motion.jsonl 和独立的 human-windows.jsonl。页面时钟从第一次按下起算。
- `uv run collect.py --replay 示范目录` 只在全新离线画布回放一条完整拖动，报告顺序、每轴最大像素误差和相对时序 P95。拒绝画布外输入、自动重复按键、非像素滚动和超出当前上限的高频动作。多次拖动可采集，回放暂限 1 次且不超过 30 秒。
- `uv run collect.py --self-test` 运行 10 个事件的无人值守组合键和滚轮测试，来源为 Agent。自测和回放使用临时目录，不会写入人工批次。用 `uv run python -m benchmarks.motion --repeat 4` 比较单步和不同分块长度。

## 纯 GUI 采集与联调数据

只有 `strict_quote.py` 生成 `gui_only` 批次。当前范围是 **Linux x86-64 的离线报价页和仓库内置的固定策略**。在专用来宾中准备 GCC、静态 libc、bubblewrap、strace 以及上面配置好的 Chromium。需要系统允许非特权用户命名空间。缺少依赖或审计失败会终止采集。

```sh
uv run strict_quote.py --repeat 5
uv run python -m recorder.dataset --verify runs/linux/gui_only/latest/labels.zip --require-gui-only --audit-pin PIN
```

PIN 用采集控制台输出的 64 位 SHA-256 值替换。验收人应从可信采集方另行取得该值。仅有同目录里的自报哈希不能证明来源。正式留存加 `--collect`。启用这组集成测试可设置 `REFLEX_AUDIT_TEST=1`。隔离范围、信任前提和负例见 [实现指南](docs/CUA.md#纯-gui-采集的审计范围)。

其余自动示例和旧包均标为 `fixture`，适合调试、回放及训练管线联调。两种模式不能混装，普通导出命令无权把历史数据提升为已审计数据。当前没有开放工具辅助模式。

## 回放和训练导出

对当前版本的报价、改名、拖拽、Blender 和 Beacon 运行结果，指定一个或多个批次目录。下例在 Windows 上使用。虚拟机替换为 `runs/linux`。输出文件必须是新文件。

```sh
uv run python -m recorder.review runs/windows/rename/latest runs/windows/motion/latest --output review.html
uv run python -m recorder.dataset runs/windows/rename/latest runs/windows/motion/latest --output sample.zip
uv run python -m recorder.dataset --verify sample.zip
```

直接打开 HTML 查看每个动作前后的截图、点击位置、鼠标路径、回执和筛选结果。用“定位打断”跳到暂停点。单步播放按固定节奏展示，时间戳取自原日志。文件包含截图，默认只在本地使用。

ZIP 仅含 Agent 正向样本、动作前可用的 PNG 和校验清单。回执与任务证据分别核对，未知来源、序号缺口、帧错位、录像缺失和未释放的按键都会阻止导出。误点、撤销、失败整轮、测试框架导出点击以及重复回放都不会成为正向标签。只有动作掩码为 1 的分片可计损失。没有导出真人示范或录音。旧格式缺少必要字段时请重新运行。批次与模型评测建议按任务和布局分组划分，避免同一画面进入训练和验证。

## 接口与边界

固定策略 → core/executor.py → adapters/browser.py → 本地任务页面。core/action_chunk.py 检查动作白名单、时序和归一化坐标。recorder/input_stream.py 异步写事件，recorder/chunk_export.py 按回执导出动作块。tasks/quote/verify.py 从 CSV 和事件独立验收。

测试框架负责页面初始化、截图、下载和清理。策略侧只提交键鼠动作，浏览器适配器用 Playwright 键鼠接口。联调任务里的同进程策略没有独立的权限边界。浏览器回执只表明调用完成，任务结果还需单独验收。禁止接入真实账号或敏感页面。

详细协议、模型接入和验收范围见 [实现指南](docs/CUA.md)。目前未接入商业游戏、系统回放录制、macOS 原生桌面和自动快照恢复。
