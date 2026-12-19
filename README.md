AI做了游戏mod，感觉不够又用AI用了这个工具，大部分兵种建筑、派系的修修改改都没有什么问题，从零开始新建派系可能有问题，没有严谨测试过。想着大肥鱼吃了大把米饭，总要用起来。就给发上来了，修改第三方mod的数据还是很好用。

# Attila 数据工作台 v0.3（数据浏览 + 工程 + 直接编辑）

本地单用户 Web 工具，用来查看 Total War: ATTILA 1.6.0 的 DB 表和本地化数据、追溯每个值的来源、维护数据字典和表关系，并在工作区内维护工程文件、变更层并导出独立 pack。游戏目录、`data.pack`、已有 mod 包和 `used_mods.txt` 保持只读，不做修改。本项目是独立 Git 项目；`config.local.json`、`data/`、旧原型数据库等本机运行数据不入库。

GitHub 仓库：<https://github.com/cjs888999/attila_workbench>。

完整需求规格和从零重建基线见 [docs/19-数据工作台需求规格与重建基线.md](docs/19-数据工作台需求规格与重建基线.md)；安装、语言切换和日常操作见 [docs/20-数据工作台使用手册与安装.md](docs/20-数据工作台使用手册与安装.md)；详细功能、目录和限制见 [docs/21-数据工作台功能清单与项目结构.md](docs/21-数据工作台功能清单与项目结构.md)。

## English

I used AI to create a game mod, then used AI again to build this tool because I wanted more control. Most edits to units, buildings and factions work fine; creating a new faction from scratch may have issues, and the tool has not been rigorously tested. I figured that if a big fat fish has eaten a lot of rice, it might as well be put to use, so I released it. It is particularly useful for editing data in third-party mods.

Attila Data Workbench is a local, single-user web tool for Total War: ATTILA 1.6.0. It lets you browse DB tables and localisation data, trace the provenance of each value, maintain data dictionaries and table relationships, and manage project files, change layers and standalone Mod pack export. The game directory, `data.pack`, existing mod packs and `used_mods.txt` remain read-only.

Third-party dependencies are not bundled: **RPFM** is required for import/export, Startpos and GLTF export; **Java + twuiplug** are needed only for UI layout editing (Java is a runtime dependency of twuiplug); **Blender** is optional for final unit-card rendering; Python 3.12+ with Pillow/numpy/openpyxl is required. Run `install.ps1 -CheckOnly` to check the environment and `install.ps1` to install dependencies step by step; start the tool with `start.ps1`.

The main documentation is currently in Chinese: [requirements](docs/19-数据工作台需求规格与重建基线.md), [installation and usage](docs/20-数据工作台使用手册与安装.md), and [detailed features/project layout](docs/21-数据工作台功能清单与项目结构.md). License: MIT.

## 第三方依赖（重点）

本仓库只包含工作台自身源码，**不打包第三方工具**。运行前至少要准备 RPFM；UI 布局编辑还需要 Java + twuiplug；Blender 只用于单位卡最终渲染。

| 依赖 | 必需性 | 用途 | 安装 / 注意 |
| --- | --- | --- | --- |
| **RPFM**（`rpfm_server.exe`） | **必需**：导入、导出、Startpos、`export_gltf` | 读取 schema / pack、导出 pack、Startpos 相关调用 | 不随仓库分发；`install.ps1` 可按确认从 GitHub release 安装；首次运行 `rpfm_ui.exe` 选择 ATTILA 并下载 schema；默认端口 45127 |
| **Java + twuiplug** | **可选**：仅 UI 布局编辑需要 | 将 `.ui` / 无扩展名布局转换为 XML 再转回 | Java 是 twuiplug 的运行时依赖；安装脚本可通过 winget 安装 Java，twuiplug 需单独提供目录；在设置页填写 `java_exe` 和 `twuiplug_dir`；缺少它们不影响 DB、loc、资源浏览和其他编辑 |
| **Blender 4.5 LTS** | 可选：单位卡最终渲染 | Blender headless 渲染单位卡面 | 不随仓库分发；安装脚本可下载便携版；缺失时可使用 Three.js 快速预览 |
| **Python 3.12+** + Pillow / numpy / openpyxl | 必需 | 运行工作台和依赖 | `install.ps1` 检查并安装 `requirements.txt` |

- RPFM 与 twuiplug 是独立的第三方工具，许可证和发布节奏由各自项目决定；本项目的 MIT 许可证只覆盖工作台自身代码和随仓库分发的内容。
- 仅查看已有快照时，工作台可以读取 SQLite 快照；但导入新快照和导出 pack 仍需要 RPFM 服务。
- 安装脚本逐项确认第三方服务，默认回答“不安装”；`install.ps1 -CheckOnly` 只检查，不联网、不安装、不写配置。

## 安装

```powershell
# 只检查环境，不联网、不安装、不写配置
powershell -ExecutionPolicy Bypass -File .\install.ps1 -CheckOnly

# 引导安装 Python 依赖、RPFM、Blender、Java、twuiplug；每个第三方服务单独确认
powershell -ExecutionPolicy Bypass -File .\install.ps1
```

安装脚本默认安装到工作台自己的 `data/tools/` 并更新 `config.local.json`；不会写游戏目录。已安装的依赖会跳过。没有 Python 或想用指定 Python 时加 `-PythonExe "C:\...\python.exe"`。

## 打开

默认地址：<http://127.0.0.1:8765/>

```powershell
# 在项目根目录启动
powershell -ExecutionPolicy Bypass -File .\start.ps1 -Port 8765

# 启动并打开浏览器
powershell -ExecutionPolicy Bypass -File .\start.ps1 -Port 8765 -OpenBrowser
```

设置页可以修改 RPFM 路径、游戏根目录、Blender 路径并手动启停 RPFM。界面默认中文，左侧导航顶部有「语言 / Language」选择，可切换英文。

## 首次使用

1. 打开「设置」，确认游戏根目录和 RPFM 服务程序路径；可以手动启动 RPFM。
2. 回到「总览」点击「导入新快照」，或在「快照与图层」页导入。弹窗会列出当前可用的官方包和工作区 Mod 加载清单，默认勾选可用项；你可以取消不需要的 pack（`data.pack` 必需且不可取消），确认后只加载所选的 pack。Mod 清单在「快照与图层」页的「管理 Mod 清单」中维护：可添加、移除、上下调整顺序并保存，不使用也不修改游戏的 `used_mods.txt`。首次全量导入约 25 秒，占用约 241 MiB。
3. 在「数据表 / 业务对象 / 数据字典 / 表关系 / 本地化」中浏览。
4. 在「工程」中基于当前快照创建工程，添加变更层和改动，预览后导出 pack；输出只在 `data/exports/`。

## Blender（单位卡最终渲染）

「单位卡」页的「Blender 拍照」使用 Blender 4.5 LTS headless 做最终卡面渲染，Blender 本体不随仓库分发。

- 便携版：下载 `blender-4.5.15-windows-x64.zip`，解压到本仓库的 `data/tools/blender-4.5.15-windows-x64/`（从工作区根目录看是 `workbench/data/tools/...`；`data/` 已忽略，不入库）。
- 或在「设置」里把 `blender_path` 填为 `blender.exe` 的绝对路径。
- 设置页显示 `blender_available` 和解析后的 `blender_effective_path`；缺失时按钮禁用，仍可使用 Three.js 快速预览。
- 后端端点 `POST /api/unitcard/render`，Blender worker 是 `wb/blender_unitcard.py`。
- 「Blender 拍照」导出的 GLB 包含骨架层级、inverse bind 和 `JOINTS_0`/`WEIGHTS_0`；Blender 以 Armature 导入，武器/盾牌是骨骼子级，可在 Blender Pose Mode 继续调整。

## 更多文档

- [docs/21-数据工作台功能清单与项目结构.md](docs/21-数据工作台功能清单与项目结构.md)：从 README 拆出的详细功能、目录、当前数据事实、上游资料和实现限制。
- [docs/19-数据工作台需求规格与重建基线.md](docs/19-数据工作台需求规格与重建基线.md)：完整需求规格与从零重建基线。
- [docs/20-数据工作台使用手册与安装.md](docs/20-数据工作台使用手册与安装.md)：安装、首次导入、日常操作和故障排查。
- [docs/17-数据工作台技术架构与实现记录.md](docs/17-数据工作台技术架构与实现记录.md)：技术架构和逐项实现记录。
- [docs/16-数据工作台需求.md](docs/16-数据工作台需求.md)：历史需求讨论。

## 许可证

本项目采用 **MIT License**，可以自由使用、修改、分发和商用；详见 [LICENSE](LICENSE)。第三方工具（RPFM、Java、twuiplug、Blender 等）不随仓库分发，遵循各自许可证。
