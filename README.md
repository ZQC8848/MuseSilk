# MuseSilk

用 Muse 2 头环的脑电信号驱动 TouchDesigner 粒子丝绸动画。

- 许可：Educational
- 用途：脑电驱动的音画互动实验
- 输出：2560×1440，Perform 窗口全屏输出 `null1`

## 现状

- `toe/MuseSilk.toe` 是最新的工程。TD 开着递增保存，每次保存还会写一份 `MuseSilk.N.toe`，编号副本和 `toe/Backup/` 都不进 git。原始的「音画互动粒子丝绸」工程在 git 的第一个提交里。
- 数据链路：`muselsl stream` → `py/muse_bridge.py`（算平静分数，发 OSC 到本机 9000 端口）→ TD 的 `oscin_muse` → `null_eeg` → `constant_rate`（指数映射成速度倍率，分数 0.5 时为 1 倍，范围 0.08–3 倍）→ `speed_time` 积分成"平静时钟" `null_time`。五个噪声的平移都引用这个时钟，所以越平静，整个画面流得越慢。
- 平静分数是代理指标，由四项合成：耳后电极的脑电 alpha ÷ beta、原始波形幅度、眨眼、头部静止。每次启动先做两步校准（语音提示）：15 秒活跃、20 秒平静，分数 0 和 1 分别对应这两种状态。每项的权重取决于它在校准中区分两种状态的能力，分不开或方向相反的项权重为 0；头部静止最多占三成。校准结果会打印在终端里。
- `vendor/muse-lsl` 是 [muse-lsl](https://github.com/alexandrebarachant/muse-lsl) 的 git submodule（v2.5.3）。
- 原来的音频链路还在工程里，但声音输出已关，也不再驱动画面。

## 运行

需要 macOS、[uv](https://docs.astral.sh/uv/)、TouchDesigner 2025.33230 或更新的版本，以及一只 Muse 2 头环。

```bash
git clone --recurse-submodules git@github.com:ZQC8848/MuseSilk.git
```

```bash
cd MuseSilk && ./setup.sh
```

`setup.sh` 会拉取 muse-lsl submodule，用 Python 3.12 建 `.venv`，并按 `constraints.txt` 里固定的版本安装依赖。装好之后：

```bash
.venv/bin/muselsl stream --ppg --acc --gyro   # 保持运行
.venv/bin/python py/muse_bridge.py            # 另开一个终端
.venv/bin/python py/muse_panel.py             # 可选：信号面板，显示平静分数和脑电波形
```

然后在 TouchDesigner 里打开 `toe/MuseSilk.toe`，按 F1 全屏。`py/alpha_test.py` 是带语音提示的睁眼/闭眼 alpha 对比测试。

几点说明：

- 头环通过低功耗蓝牙直连电脑。第一次运行 `muselsl stream` 时，macOS 会要求给终端蓝牙权限。找不到设备时先跑 `.venv/bin/muselsl list`，再用 `--address` 指定。
- 语音提示用的是 macOS 的 `say`。其他系统加 `--no-voice`，提示只打印在终端里。
- 工程里嵌着官方的 TDMCP 组件（`/project1/TDMCP`），打开工程时它会在本机 13316 端口起一个 MCP 服务，供 Claude 操作 TD。不需要的话在 TD 里删掉这个组件，不影响画面。
- 没有头环也能打开工程看画面，只是流速不会随脑电变化。

## 目录

| 目录 | 内容 |
|---|---|
| `toe/` | 主工程 `MuseSilk.toe`，递增保存为 `MuseSilk.N.toe`；音频素材 `ancient-ambient-144655.mp3` 放在工程旁边，工程用相对路径引用它 |
| `tox/` | 可复用组件 |
| `py/` | `muse_bridge.py` 桥接脚本，`muse_panel.py` 信号面板，`alpha_test.py` alpha 测试 |
| `glsl/` | GLSL 着色器 |
| `docs/` | 规格文档 |
| `vendor/muse-lsl/` | muse-lsl submodule，不在这里改 |

大文件在 `~/Assets/MuseSilk/`：`footage/` 输入素材，`cache/` 缓存，`renders/` 渲染，`exports/` 成品视频。工程里的路径用 `project.folder` 加相对路径，不要写绝对路径。

## 来源

- TD 工程和音频来自下载的「音画互动粒子丝绸」教程工程，原作者和授权未确认，公开仓库前需要核实。
- muse-lsl 为 BSD 3-Clause 许可。
