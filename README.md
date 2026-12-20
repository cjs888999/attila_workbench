AI做了游戏mod，感觉不够又用AI用了这个工具，大部分兵种建筑、派系的修修改改都没有什么问题，从零开始新建派系可能有问题，没有严谨测试过。想着大肥鱼吃了大把米饭，总要用起来。就给发上来了，修改第三方mod的数据还是很好用。

# Attila 数据工作台 v0.3（数据浏览 + 工程 + 直接编辑）

本地单用户 Web 工具，用来查看 Total War: ATTILA 1.6.0 的 DB 表和本地化数据、追溯每个值的来源、维护数据字典和表关系，并在工作区内维护工程文件、变更层并导出独立 pack。游戏目录、`data.pack`、已有 mod 包和 `used_mods.txt` 保持只读，不做修改。本项目是独立 Git 项目；`config.local.json`、`data/`、旧原型数据库等本机运行数据不入库。

GitHub 仓库：<https://github.com/cjs888999/attila_workbench>。

完整需求规格和从零重建基线见 [docs/19-数据工作台需求规格与重建基线.md](docs/19-数据工作台需求规格与重建基线.md)；安装、语言切换和日常操作见 [docs/20-数据工作台使用手册与安装.md](docs/20-数据工作台使用手册与安装.md)；详细功能、目录和限制见 [docs/21-数据工作台功能清单与项目结构.md](docs/21-数据工作台功能清单与项目结构.md)。

英文说明见页面底部：[English](#english)。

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
- 单位卡页步兵默认使用游戏 `STAND`，骑乘单位默认使用 `RIDER_STAND`，也可从当前兵种的动作片段选择其他动作和帧；使用官方/正面/侧面镜头与官方/工作室/日光灯光预设。武器、盾牌和弹药优先按 VMD 的 `attach_point`（`weapon_01..05` → `bn_weapon_01..05`）原生插槽挂接，只有固定站姿备用或无插槽时才回退到手骨偏移。坐骑在骑乘姿势放到骑手下方，在非骑乘姿势和动物/战犬时放到人物旁边；马匹骑乘时会补上 `horse_stand.anim` 的坐骑站立根骨位移，避免骑手落在马颈。RPFM glTF 在 Attila RigidModel 上存在顶点属性错位，后端会读取 decoded RigidModel 修复 UV、NORMAL 和 TANGENT；Blender 侧贴图统一使用 UV0，支持 VMD `mask0/1/2` 通道重映射；皮肤/头发/胡须/眼睛/牙齿不套队伍色 Mask。TINT、Specular、SkinMask、DecalDirtmap/DecalDirtmask、DecalNormal 也已接入近似着色；VMD 附件点（例如盔缨 `crest_centre`）按 RigidModel 附件矩阵挂到对应骨骼。
- Blender 拍照或快速预览生成后，可点击输出缩略图或「查看大图」放大查看；Blender 输出图为 512×1216。

## 更多文档

- [docs/21-数据工作台功能清单与项目结构.md](docs/21-数据工作台功能清单与项目结构.md)：从 README 拆出的详细功能、目录、当前数据事实、上游资料和实现限制。
- [docs/19-数据工作台需求规格与重建基线.md](docs/19-数据工作台需求规格与重建基线.md)：完整需求规格与从零重建基线。
- [docs/20-数据工作台使用手册与安装.md](docs/20-数据工作台使用手册与安装.md)：安装、首次导入、日常操作和故障排查。
- [docs/17-数据工作台技术架构与实现记录.md](docs/17-数据工作台技术架构与实现记录.md)：技术架构和逐项实现记录。
- [docs/16-数据工作台需求.md](docs/16-数据工作台需求.md)：历史需求讨论。

## 许可证

本项目采用 **MIT License**，可以自由使用、修改、分发和商用；详见 [LICENSE](LICENSE)。第三方工具（RPFM、Java、twuiplug、Blender 等）不随仓库分发，遵循各自许可证。

---

# English

**Attila Data Workbench v0.3 (Data Browsing + Projects + Direct Editing)**

## Overview

I used AI to create a game mod, then used AI again to build this tool because I wanted more control. Most edits to units, buildings and factions work fine; creating a new faction from scratch may have issues, and the tool has not been rigorously tested. I figured that if a big fat fish has eaten a lot of rice, it might as well be put to use, so I released it. It is particularly useful for editing data in third-party mods.

Attila Data Workbench is a local, single-user web tool for Total War: ATTILA 1.6.0. It lets you browse DB tables and localization data, trace the provenance of each value, maintain data dictionaries and table relationships, and manage project files, change layers and standalone Mod pack export. The game directory, `data.pack`, existing mod packs and `used_mods.txt` remain read-only, and are never modified. This is an independent Git project; machine-specific runtime data such as `config.local.json`, `data/` and the legacy prototype database is not committed.

GitHub repository: <https://github.com/cjs888999/attila_workbench>.

The full requirements and rebuild baseline are in [docs/19](docs/19-数据工作台需求规格与重建基线.md); installation, language switching and daily usage are covered in [docs/20](docs/20-数据工作台使用手册与安装.md); detailed features, project layout and limitations are in [docs/21](docs/21-数据工作台功能清单与项目结构.md). The main documentation is currently in Chinese.

## Third-Party Dependencies (Important)

This repository contains only the workbench's own source code and does **not** bundle third-party tools. RPFM is required for the core workflow; UI layout editing also needs Java + twuiplug; Blender is used only for final unit-card rendering.

| Dependency | Requirement | Purpose | Installation / Notes |
| --- | --- | --- | --- |
| **RPFM** (`rpfm_server.exe`) | **Required**: import, export, Startpos and `export_gltf` | Reads schema/packs, exports packs and handles Startpos-related calls | Not bundled; `install.ps1` can download it from the GitHub release after confirmation; run `rpfm_ui.exe` once, select ATTILA and download its schema; default port 45127 |
| **Java + twuiplug** | **Optional**: needed only for UI layout editing | Converts `.ui` / extensionless layouts to XML and back | Java is a runtime dependency of twuiplug; the install script can install Java through winget, while twuiplug must be supplied separately; set `java_exe` and `twuiplug_dir` in Settings; without them DB, loc, resource browsing and other editing still work |
| **Blender 4.5 LTS** | Optional: final unit-card rendering | Renders unit-card images with Blender headless | Not bundled; the install script can download the portable build; if missing, Three.js preview is still available |
| **Python 3.12+** + Pillow / numpy / openpyxl | Required | Runs the workbench and its dependencies | `install.ps1` checks and installs `requirements.txt` |

- RPFM and twuiplug are independent third-party tools; their licenses and release schedules are controlled by their own projects. This project's MIT license covers only the workbench's own code and the content bundled with the repository.
- When only viewing an existing snapshot, the workbench can read the SQLite snapshot; importing a new snapshot and exporting a pack still require the RPFM service.
- The install script confirms each third-party service separately and defaults to "do not install"; `install.ps1 -CheckOnly` only checks, without network access, installation or config writes.

## Installation

```powershell
# Check the environment only; no network access, installation or config writes
powershell -ExecutionPolicy Bypass -File .\install.ps1 -CheckOnly

# Guided installation of Python dependencies, RPFM, Blender, Java and twuiplug;
# each third-party service is confirmed separately
powershell -ExecutionPolicy Bypass -File .\install.ps1
```

The install script installs into the workbench's own `data/tools/` and updates `config.local.json`; it never writes to the game directory. Already installed dependencies are skipped. If Python is missing or you want to specify an interpreter, add `-PythonExe "C:\...\python.exe"`.

## Run

Default URL: <http://127.0.0.1:8765/>

```powershell
# Start from the project root
powershell -ExecutionPolicy Bypass -File .\start.ps1 -Port 8765

# Start and open the browser
powershell -ExecutionPolicy Bypass -File .\start.ps1 -Port 8765 -OpenBrowser
```

The Settings page lets you change the RPFM path, game root and Blender path, and start/stop RPFM manually. The UI defaults to Chinese; the top of the left navigation has a "语言 / Language" selector for English.

## First Use

1. Open **Settings**, confirm the game root and the RPFM service path, and optionally start RPFM manually.
2. Go to **Overview** and click **Import New Snapshot**, or import from the **Snapshots & Layers** page. The dialog lists available official packs and the workspace Mod load list, with usable entries selected by default. You can uncheck packs you do not need (`data.pack` is required and cannot be unchecked), and only the selected packs are loaded. The Mod list is maintained under **Manage Mod List** on the **Snapshots & Layers** page: add, remove, reorder and save. It neither reads nor modifies the game's `used_mods.txt`. A first full import takes about 25 seconds and about 241 MiB.
3. Browse through **Data Tables / Business Objects / Data Dictionary / Table Relationships / Localization**.
4. In **Projects**, create a project from the current snapshot, add change layers and edits, preview and export a pack. Output is written only to `data/exports/`.

## Blender (Final Unit-Card Rendering)

The **Blender Snapshot** action on the **Unit Card** page uses Blender 4.5 LTS headless for final card rendering. Blender itself is not bundled with the repository.

- Portable build: download `blender-4.5.15-windows-x64.zip` and extract it to `data/tools/blender-4.5.15-windows-x64/` in this repository (relative to the workspace root: `workbench/data/tools/...`; `data/` is ignored and not committed).
- Alternatively, set `blender_path` in **Settings** to the absolute path of `blender.exe`.
- Settings shows `blender_available` and the resolved `blender_effective_path`; when Blender is missing the button is disabled, but Three.js quick preview still works.
- Backend endpoint: `POST /api/unitcard/render`; the Blender worker is `wb/blender_unitcard.py`.
- The GLB exported by **Blender Snapshot** contains the skeleton hierarchy, inverse bind data and `JOINTS_0`/`WEIGHTS_0`; Blender imports it as an Armature, with weapons/shields as child bones, so poses can be adjusted in Blender Pose Mode.
- On the **Unit Card** page infantry default to the game's `STAND` pose and mounted units to `RIDER_STAND`; you can also choose another action fragment and frame, plus official/front/side camera presets and official/studio/sun lighting presets. Weapon, shield and ammunition parts prefer their native VMD `attach_point` sockets (`weapon_01..05` → `bn_weapon_01..05`); the old hand-bone offsets are only a fallback for the fixed standing pose or missing sockets. Mounts sit under the rider in riding poses and beside the character in non-riding poses, as do animals and wardogs; horse riders also receive the `horse_stand.anim` mount stand root offset so they sit on the saddle rather than the horse's neck. RPFM's glTF export mis-maps vertex attributes on Attila RigidModels; the backend reads the decoded RigidModel and repairs UV, NORMAL and TANGENT. The Blender worker uses UV0 for all maps, supports VMD `mask0/1/2` channel remapping, and does not tint skin, hair, beards, eyes or teeth with faction colours. TINT, Specular, SkinMask, DecalDirtmap/DecalDirtmask and DecalNormal are also applied with approximations; VMD attachment points such as a crest's `crest_centre` are resolved from the RigidModel attachment matrix and ridden on the matching bone.
- After a Blender capture or quick preview, click the output thumbnail or **View large** to inspect it enlarged; the Blender output is 512×1216.

## More Documentation

- [docs/21](docs/21-数据工作台功能清单与项目结构.md): detailed features, directory layout, current data facts, upstream references and limitations moved out of the README.
- [docs/19](docs/19-数据工作台需求规格与重建基线.md): full requirements specification and rebuild baseline.
- [docs/20](docs/20-数据工作台使用手册与安装.md): installation, first import, daily operations and troubleshooting.
- [docs/17](docs/17-数据工作台技术架构与实现记录.md): technical architecture and implementation records.
- [docs/16](docs/16-数据工作台需求.md): historical requirements discussion.

## License

This project is released under the **MIT License**. You may freely use, modify, distribute and use it commercially; see [LICENSE](LICENSE). Third-party tools (RPFM, Java, twuiplug, Blender, etc.) are not bundled and remain under their respective licenses.
