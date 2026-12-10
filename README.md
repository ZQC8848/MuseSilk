# MuseSilk

用 Muse 2 头环的脑电信号驱动 TouchDesigner 粒子丝绸动画。

- 许可：（Non-Commercial / Educational / Commercial，待填）
- 用途：脑电驱动的音画互动实验
- 输出：1280×720（工程当前的 Render TOP 设置）

## 现状

- `toe/MuseSilk.toe` 是原始的「音画互动粒子丝绸」工程，还没有接脑电。目前只有音频响度（`null4`）驱动 `noise6` 的平移。
- `vendor/muse-lsl` 是 [muse-lsl](https://github.com/alexandrebarachant/muse-lsl) 的 git submodule（v2.5.3），负责把 Muse 2 的 EEG、PPG、加速度计、陀螺仪推成 LSL 流。
- 计划的数据链路：`muselsl stream` → Python 桥接脚本（`py/`，算频段功率，发 OSC）→ TD 的 OSC In CHOP。桥接脚本还没写。

## 克隆

```bash
git clone --recurse-submodules git@github.com:ZQC8848/MuseSilk.git
```

## 目录

| 目录 | 内容 |
|---|---|
| `toe/` | 主工程 `MuseSilk.toe`，递增保存为 `MuseSilk.N.toe`；音频素材 `ancient-ambient-144655.mp3` 放在工程旁边，工程用相对路径引用它 |
| `tox/` | 可复用组件 |
| `py/` | Python 脚本，脑电桥接脚本放这里 |
| `glsl/` | GLSL 着色器 |
| `docs/` | 规格文档 |
| `vendor/muse-lsl/` | muse-lsl submodule，不在这里改 |

大文件在 `~/Assets/MuseSilk/`：`footage/` 输入素材，`cache/` 缓存，`renders/` 渲染，`exports/` 成品视频。工程里的路径用 `project.folder` 加相对路径，不要写绝对路径。

## 来源

- TD 工程和音频来自下载的「音画互动粒子丝绸」教程工程，原作者和授权未确认，公开仓库前需要核实。
- muse-lsl 为 BSD 3-Clause 许可。
