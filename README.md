# QuadTodo

> 桌面四象限（艾森豪威尔矩阵）待办小窗 — 置顶、可折叠贴边、纯本地、零依赖、中英双语界面。
> A pinned, collapsible Eisenhower-matrix to-do widget for Windows & Linux. Pure tkinter, zero dependencies, bilingual UI (中文 / English).

<p align="center">
  <img src="assets/shot-main-zh.png" alt="QuadTodo 主界面：四象限待办" width="620"><br>
  <img src="assets/shot-pill-zh.png" alt="折叠后的贴边数字药丸" width="60">
</p>

当前版本：**v1.0** ・ License：[MIT](LICENSE)

**最快上手（推荐）**：点击本仓库页面上方的 **Releases / 发行版** 入口，下载最新的 `QuadTodo-v*-win64-portable.zip`，解压后双击 `QuadTodo.bat` —— 内置运行时，无需安装 Python。Linux 用户请看下方 [Linux](#linux) 章节（源码直跑）。

- Gitee 发行版（国内推荐）：<https://gitee.com/geekkkk404/quad-todo/releases>
- GitHub Releases：<https://github.com/geekkkk404/quad-todo/releases/latest>

> ⚠️ 请认准发行版里的绿色包 zip。仓库代码页的「下载 zip / tar.gz」按钮是**源码包**，不含运行时，无法双击直接使用。

**源码方式**：下载 `quad_todo.pyw` 双击运行，需已安装 Python 3.8+（仅标准库 tkinter，无需 pip 安装任何东西）。

> 国内镜像：[gitee.com/geekkkk404/quad-todo](https://gitee.com/geekkkk404/quad-todo)（Actions 自动同步，发行版同步发布）。Issue 请统一到 GitHub 提交。

[**English →**](#english)

## 特性

- **四象限管理**：重要/紧急二维分类，红/橙/蓝/灰四色分区，右键拖移象限
- **桌面常驻**：置顶无边框小窗；鼠标离开约 0.75 秒自动折叠成贴边药丸（显示待办数与红区数），移上去展开；指针静止时不弹跳，拖动中不折叠
- **中英双语界面**：首次运行随系统语言自动选择（非中文系统默认英文），标题栏右键 → 设置… → 「English UI」勾选即切换
- **置顶自愈**：全屏应用覆盖、睡眠唤醒、RDP 重连等导致窗口被盖住或跑出屏幕后，后台自动恢复置顶并钳回屏内（含「置顶位还在但窗口被埋住」的系统级盲区，取证日志留痕）
- **工具内设置**：标题栏右键 → 设置…，开机自启、看门狗保活（进程意外死亡后自动拉活）勾选即生效
- **完整任务操作**：快速添加、勾选完成、双击编辑、右键菜单（编辑/移动/归档/删除）
- **归档箱**：收纳完成的任务，支持恢复到原象限、彻底删除、一键清空
- **纯本地**：数据存单个 JSON 文件，放进 OneDrive/坚果云等同步盘即可多机同步
- **极轻量**：空闲内存约 28 MB，零第三方依赖

## 环境要求

- Windows 10 / 11
- 绿色免安装包：无任何外部依赖，开箱即用
- 源码运行：Python 3.8+
- Linux：源码直跑，见下方 [Linux](#linux) 章节

## 使用

- 双击 `quad_todo.pyw` 启动（无控制台窗口）。
- 各象限右上角 **＋** 快速添加任务，回车确认。
- **左键勾选**完成（划线保留）；**双击**编辑；**右键** → 编辑 / 移动到其他象限 / 归档 / 删除。
- **归档**：右键任务 → 归档，任务收进归档箱不再显示；标题栏 **箱** 打开归档箱，每条 ↩ 恢复到原象限、✕ 彻底删除，右上角"清空全部"带确认弹窗。
- 标题栏 **—** 立即折叠；**自动**（绿=开）控制悬停自动展开/离开自动折叠；拖住标题栏移动位置；**右键标题栏** → 设置… / 退出；**✕** 退出。
- **切英文**：右键标题栏 → 设置… → 勾选「English UI」，立即生效。
- 滚轮在列表内滚动查看更多任务。

## 数据与备份

所有任务保存在脚本同目录的 `tasks.json`（含窗口位置与设置），纯文本，可直接备份。

## 开机自启与看门狗保活

标题栏右键 → **设置…**，全部在工具内完成，无需任何外部脚本：

- **开机自启**：写入注册表 HKCU Run 键（免管理员），登录后自动运行并直接折叠成右缘药丸。勾选框每次打开都实时读注册表（唯一事实源），勾选即生效。
- **看门狗保活**（默认关）：注册一条计划任务，每 30 分钟兜底 + 系统退出待机时即时检查；进程意外死亡（他杀/崩溃，取证日志 `%TEMP%\qt_exit.log` 留痕）后自动拉活。你主动退出（✕ / 右键菜单 → 退出）不会被拉活——看门狗读退出日志区分「主动退出」与「意外死亡」。状态行以任务计划程序为准；任务被手删后，下次启动自动补注册。

## Linux

同一份代码源码直跑（单文件，零第三方依赖）：

```bash
python3 quad_todo.pyw
```

- **依赖**：系统 Python 3 + Tk 包（Windows 官方 Python 自带，Linux 发行版普遍拆为独立包）。缺失时启动会直接打印对应安装命令，不会甩裸堆栈：

  | 发行版 | 安装命令 |
  |---|---|
  | Debian / Ubuntu / Mint | `sudo apt install python3-tk` |
  | Fedora / RHEL 系 | `sudo dnf install python3-tkinter` |
  | Arch 系 | `sudo pacman -S tk` |
  | openSUSE | `sudo zypper install python3-tk` |

- **支持面声明**：GNOME（Wayland 会话经 Xwayland，及原生 X11 会话）实测可用；其余桌面尽力兼容、未实测不承诺。
- **开机自启与看门狗**：设置弹窗勾选即生效。自启落 `~/.config/autostart/quad-todo.desktop`（Freedesktop 规范，登录后直接折叠成右缘药丸）；看门狗为 systemd user timer（每 30 分钟兜底检查，意外死亡自动拉活、主动退出不拉活），取证日志在 `~/.local/state/quad-todo/qt_exit.log`。
- **自动折叠（可选权限）**：光标移到桌面/原生应用上后的自动折叠依赖内核指针事件，需把用户加入 `input` 组：`sudo usermod -aG input $USER`（重新登录生效）。不加也能正常用：窗口之间移动照常自动折叠，仅「光标停在桌面不动」这一种场景退化为手动折叠（点药丸即可展开）。
- **已知差异**：光标在原生桌面停住不动时不自动折叠（稍晃即折）；多屏环境的越界钳回未适配（单屏正常）。

## 自定义

- 窗口默认尺寸：`quad_todo.pyw` 顶部 `W, H`
- 界面文案（中/英）：`_STR` 字典；象限颜色：`QUADS` 列表
- 测试/截图隔离实例：`python quad_todo.pyw --data <path>`（数据、取证日志、互斥三件隔离，绝不触碰真实 `tasks.json`）
- 自检模式：`python quad_todo.pyw --smoke`

## English

QuadTodo is a pinned, borderless Eisenhower-matrix (four-quadrant) to-do widget for Windows & Linux.
It always stays on top, auto-collapses into a tiny numeric pill at the screen edge when the
mouse leaves, and keeps all data in a single local JSON file. Pure Python standard library
(tkinter), zero third-party dependencies.

<p align="center">
  <img src="assets/shot-main-en.png" alt="QuadTodo main window: four quadrants" width="620"><br>
  <img src="assets/shot-pill-en.png" alt="Collapsed edge pill" width="60">
</p>

### Quick start

1. Open the **Releases** page (button at the top of this repo page) and download the latest
   `QuadTodo-v*-win64-portable.zip` — the runtime is bundled, no Python needed. Unzip and
   double-click `QuadTodo.bat`.
2. Or run from source: download `quad_todo.pyw` and double-click (Windows, Python 3.8+),
   or run `python3 quad_todo.pyw` on Linux — needs the distro Tk package (e.g.
   `sudo apt install python3-tk`; the app prints the exact command if missing).
   GNOME (Wayland via Xwayland, and native X11) is tested; other desktops are best-effort.
   See the Chinese [Linux](#linux) section for autostart / watchdog / permissions details.
3. Gitee mirror (China): <https://gitee.com/geekkkk404/quad-todo/releases>

### Features

- **Four quadrants** (Eisenhower matrix): Urgent/Important color-coded zones, right-click to move tasks
- **Edge pill**: auto-collapses to a tiny pill showing pending/red-zone counts; hover to expand
- **Bilingual UI**: auto-follows the system language on first run (non-Chinese systems default to
  English); switch anytime via right-click title bar → Settings… → "English UI"
- **Self-healing**: re-asserts always-on-top after fullscreen apps / sleep-wake / RDP reconnects,
  clamps itself back on-screen after resolution changes, and a watchdog scheduled task revives the
  process after an unexpected death (opt-in, in Settings)
- **Settings in-app**: autostart at login + watchdog, right-click the title bar → Settings…
- **Tasks**: quick-add, check off, double-click to edit, right-click menu (edit / move / archive / delete)
- **Archive box**: park finished tasks, restore or delete forever
- **Local-only**: a single `tasks.json` next to the script — put the folder in OneDrive/Nutstore to sync
- **Lightweight**: ~28 MB idle memory, zero dependencies

### Data & feedback

All tasks live in `tasks.json` next to the script (plain JSON, easy to back up).
Issues: <https://github.com/geekkkk404/quad-todo/issues>

## 发布新版本（维护者）

一键发版：把本次更新内容写进仓库根目录的 `RELEASE_NOTES.md`（markdown 列表），然后双击 `scripts\发版-一键发布.bat`。脚本自动完成：

1. 预检（main 分支、与远端同步、工作区干净）；
2. 输入版本号（回车取默认 = 当前小版本 +1，自动回写 `APP_VERSION` 与 README 版本号并提交）→ 打 tag 推送；
3. 等待 CI 构建发布（GitHub Release + Gitee 发行版说明），失败会给出排查链接与清理命令；
4. 从 GitHub Release 下载绿色包到 `dist\`，复用 `scripts\upload-gitee-release.ps1` 从本地网络补传 Gitee 附件（令牌读 `.gitee-token`）。

手动兜底（脚本中断时）：tag 已推送则等 CI 完成后手动下载 zip 放进 `dist\`，再跑 `python scripts/gitee_release.py vX.Y dist/<zip> dist/RELEASE.md`（或双击 `scripts\发行版-上传附件到Gitee.bat`）。实测 GitHub 机房到 Gitee 的大文件传输不可用，附件必须走国内网络。

## License

[MIT](LICENSE)
