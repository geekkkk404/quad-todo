#!/usr/bin/env python3
"""QuadTodo — 桌面四象限待办小窗
置顶、无边框、自动折叠贴边（鼠标移上去展开），数据纯本地（脚本同目录 tasks.json）。
用法：双击运行；`python quad_todo.pyw --smoke` 为自检模式；
`--collapsed` 启动即折叠成贴边药丸（开机自启命令自带，手动双击不带、仍开完整窗）；
`--watchdog-check` 为看门狗短命检查模式（Windows=计划任务触发；Linux=systemd user timer
触发 oneshot service：判活→读取证日志→该拉就拉→即退）；
`--data <path>` 用指定数据文件启动（测试/截图的演示实例：数据、取证日志、互斥三件
随之隔离，与真实 tasks.json 及其常驻实例互不干扰）。
Linux：源码直跑 `python3 quad_todo.pyw`（P-026 适配施工中，需系统 python3-tk 包，
缺失时启动会打印发行版对应安装指引而非裸堆栈）。
"""
import ctypes
import hashlib
import json
import os
import struct
import subprocess
import sys
import tempfile
import traceback
from datetime import datetime

# ---------------------------------------------------------------- 平台旗标（P-026 M1 骨架）
# 平台差异一律 sys.platform 分支收口在单文件内（账本铁律，不拆多文件包）；
# 判据/钳制/文案纯逻辑跨平台共享，现有回归照跑。
IS_WINDOWS = sys.platform == "win32"
IS_LINUX = sys.platform.startswith("linux")

if IS_WINDOWS:
    import winreg        # 仅 Windows 存在此模块；Linux 自启 M3 落 ~/.config/autostart/*.desktop
if IS_LINUX:
    import fcntl         # 仅 Linux 存在此模块；M4 flock 单实例互斥（锁件不 unlink）


def tk_install_cmd(distro_id):
    """纯函数：/etc/os-release 的发行版 ID → 系统 Tk 包安装命令；未知/空 → None（走通用提示）。"""
    did = (distro_id or "").strip().strip('"').lower()
    if did in ("ubuntu", "debian", "linuxmint", "pop", "neon", "elementary", "zorin"):
        return "sudo apt install python3-tk"
    if did in ("fedora", "rhel", "centos", "rocky", "almalinux", "ol"):
        return "sudo dnf install python3-tkinter"
    if did in ("arch", "manjaro", "endeavouros"):
        return "sudo pacman -S tk"
    if did.startswith("opensuse") or did in ("suse", "sles"):
        return "sudo zypper install python3-tk"
    return None


def _os_release_id(text):
    """纯函数：os-release 文本 → 首个 ID= 值（去引号、小写）；解析不出 → None。"""
    for line in text.splitlines():
        if line.startswith("ID="):
            return line[3:].strip().strip('"').lower() or None
    return None


def _tk_missing_message():
    """tkinter 缺失求助文案（P-026 M1 四小件：Linux 发行版普遍把 tkinter 拆为独立
    系统包，缺包给发行版对应安装命令，不甩裸堆栈；Windows 官方 Python 自带，永不触发）。"""
    distro = None
    try:
        with open("/etc/os-release", encoding="utf-8") as f:
            distro = _os_release_id(f.read())
    except OSError:
        pass
    cmd = tk_install_cmd(distro)
    hint = cmd or ("sudo apt install python3-tk (Debian/Ubuntu) | "
                   "sudo dnf install python3-tkinter (Fedora) | sudo pacman -S tk (Arch)")
    return ("QuadTodo requires the system Tk package (tkinter not found).\n"
            f"  Fix / 修复: {hint}\n")


# tkinter 前置诊断：必须在 import tkinter 之前拦住
try:
    import tkinter as tk
    import tkinter.font as tkfont
    from tkinter import Menu, messagebox
except ImportError:
    if IS_WINDOWS:
        raise                 # Windows 侧 tkinter 损坏属打包问题（P-007），不吞、不误导
    sys.stderr.write(_tk_missing_message())
    raise SystemExit(1)

APP_VERSION = "1.0"

APP_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_FILE = os.path.join(APP_DIR, "tasks.json")

RUN_KEY_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"  # 开机自启落点（HKCU，免管理员）
AUTOSTART_NAME = "QuadTodo"                                      # Run 键值名（任务管理器「启动应用」页显示这个名字）
_XDG_CONFIG = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
XDG_AUTOSTART_FILE = os.path.join(_XDG_CONFIG, "autostart", "quad-todo.desktop")        # Linux 自启落点（M3）
_SYSTEM_AUTOSTART_FILE = "/etc/xdg/autostart/quad-todo.desktop"   # 系统级同名条目（Freedesktop 规范）
if IS_WINDOWS:
    CRASH_LOG = os.path.join(tempfile.gettempdir(), "qt_exit.log")   # 取证日志（deepl-quick U-006 同机制）
    SESSION_ENV_FILE = None                                          # Linux 专用（M4 复活环境快照），Windows 恒 None
else:
    # P-026 铁律：Linux 取证日志绝不落 /tmp（重启即清，尸检证据全毁；Windows %TEMP%
    # 可过重启，此差异易踩）——M4 双轨落定：生产实例走 $XDG_STATE_HOME（跨重启留存，
    # 尸检证据在），演示实例随 --data 落 <data>.exit.log（main() 分派）
    _state_home = os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state")
    CRASH_LOG = os.path.join(_state_home, "quad-todo", "qt_exit.log")
    SESSION_ENV_FILE = os.path.join(_state_home, "quad-todo", "session.env")  # 复活实例的 DISPLAY 等环境注入源（M4）
SINGLE_INSTANCE_MUTEX = "quad_todo_singleton"                    # 防双开互斥名（看门狗判活也用它）
WATCHDOG_TASK_NAME = r"\quad-todo\watchdog"                      # 计划任务路径（任务计划程序可见，透明）
WATCHDOG_INTERVAL_MIN = 30                                       # 周期兜底检查间隔（分钟）
# 待机唤醒事件（Kernel-Power 507=退出连接待机）触发器；Subscription 内嵌 XML 须转义
WD_EVENT_QUERY = "*[System[Provider[@Name='Microsoft-Windows-Kernel-Power'] and (EventID=507)]]"
WD_SUBSCRIPTION_ESCAPED = (
    '&lt;QueryList&gt;&lt;Query Id="0" Path="System"&gt;'
    '&lt;Select Path="System"&gt;' + WD_EVENT_QUERY + '&lt;/Select&gt;&lt;/Query&gt;&lt;/QueryList&gt;'
)
# Linux（M4）：systemd user 单元对（任务计划程序 \quad-todo\watchdog 的同位物）
WD_SYSTEMD_NAME = "quad-todo-watchdog"
WD_UNIT_DIR = os.path.join(_XDG_CONFIG, "systemd", "user")
SESSION_ENV_KEYS = ("DISPLAY", "WAYLAND_DISPLAY", "XAUTHORITY",          # 复活实例需要的图形环境键
                    "XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS")       # （session.env 快照按此序写）

QUADS = [
    (1, "重要且紧急", "#c0392b", "立即做"),
    (2, "重要不紧急", "#d68910", "排时间做"),
    (3, "紧急不重要", "#2874a6", "想办法少做"),
    (4, "不紧急不重要", "#7f8c8d", "尽量不做"),
]

# ---------------------------------------------------------------- 界面文案（P-025：中/英双语，设置弹窗切换）
# zh 为唯一事实键集；en 与 zh 键集必须一一对应（smoke 有键集奇偶校验 + EN 无 CJK 残留审计）。
# 药丸纯数字（P-017）天然免译；静态控件换语言走 apply_language()，行菜单/空态/归档行
# 本就每次重建，refresh 自动跟随。
_STR = {
    "zh": {
        "app_title": "四象限待办",
        "q1": "重要且紧急", "q1_hint": "立即做",
        "q2": "重要不紧急", "q2_hint": "排时间做",
        "q3": "紧急不重要", "q3_hint": "想办法少做",
        "q4": "不紧急不重要", "q4_hint": "尽量不做",
        "btn_collapse": "—", "btn_auto": "自动", "btn_arch": "箱", "btn_quit": "✕",
        "tip_collapse": "折叠到屏幕边缘",
        "tip_auto": "鼠标离开时自动折叠/展开",
        "tip_arch": "归档箱：收纳完成/告一段落的任务",
        "tip_quit": "退出",
        "menu_toggle": "折叠 / 展开", "menu_settings": "设置…", "menu_quit": "退出",
        "row_edit": "编辑…", "row_move": "移动到",
        "row_archive": "归档（收进归档箱）", "row_delete": "删除",
        "edit_title": "编辑任务", "edit_prompt": "任务内容：",
        "save": "保存", "cancel": "取消",
        "set_title": "设置",
        "set_autostart": "开机自启（登录后自动运行，缩成右缘药丸）",
        "set_watchdog": "看门狗保活（进程意外死亡后自动拉起）",
        "set_lang": "English UI（界面显示英文）",
        "set_wd_state": "看门狗任务状态（以任务计划程序为准）：{state}",
        "wd_on": "已注册", "wd_off": "未注册", "wd_fail": "查询失败",
        "close": "关闭", "save_fail": "写入失败：{e}",
        "arch_title": "归档箱",
        "arch_help": "↩ 恢复到原象限 · ✕ 彻底删除",
        "arch_clear": "清空全部",
        "arch_empty": "空。在任务上右键 → 归档，完成的事就收进这里。",
        "arch_restore": "恢复到原象限", "arch_delete": "彻底删除",
        "clear_title": "清空归档",
        "clear_confirm": "彻底删除全部 {n} 条归档任务？不可恢复。",
        "empty_hint": "点右上角 ＋ 添加：{hint}",
    },
    "en": {
        "app_title": "Quad Todo",
        "q1": "Urgent & Important", "q1_hint": "Do it now",
        "q2": "Important, Not Urgent", "q2_hint": "Schedule it",
        "q3": "Urgent, Not Important", "q3_hint": "Minimize it",
        "q4": "Neither Urgent nor Important", "q4_hint": "Avoid it",
        "btn_collapse": "—", "btn_auto": "Auto", "btn_arch": "Arch", "btn_quit": "✕",
        "tip_collapse": "Collapse to the screen edge",
        "tip_auto": "Auto collapse/expand on mouse leave",
        "tip_arch": "Archive: park finished or on-hold tasks",
        "tip_quit": "Quit",
        "menu_toggle": "Collapse / Expand", "menu_settings": "Settings…", "menu_quit": "Quit",
        "row_edit": "Edit…", "row_move": "Move to",
        "row_archive": "Archive", "row_delete": "Delete",
        "edit_title": "Edit Task", "edit_prompt": "Task:",
        "save": "Save", "cancel": "Cancel",
        "set_title": "Settings",
        "set_autostart": "Run at login (starts collapsed as the edge pill)",
        "set_watchdog": "Watchdog (relaunch after unexpected death)",
        "set_lang": "English UI（界面显示英文）",
        "set_wd_state": "Watchdog task status (per Task Scheduler): {state}",
        "wd_on": "registered", "wd_off": "not registered", "wd_fail": "query failed",
        "close": "Close", "save_fail": "Write failed: {e}",
        "arch_title": "Archive",
        "arch_help": "↩ Restore to quadrant · ✕ Delete forever",
        "arch_clear": "Clear all",
        "arch_empty": "Empty. Right-click a task → Archive to park finished items here.",
        "arch_restore": "Restore to quadrant", "arch_delete": "Delete forever",
        "clear_title": "Clear Archive",
        "clear_confirm": "Permanently delete all {n} archived tasks? This cannot be undone.",
        "empty_hint": "Click ＋ in a quadrant corner to add: {hint}",
    },
}

_LANG = "zh"      # 当前界面语言（App 初始化按 settings.ui_lang / 系统 locale 决定；模块级，全部弹窗共用）


def tr(key):
    """取当前语言文案。缺键回落中文、再回落键名——半翻译永不抛错。"""
    return _STR.get(_LANG, _STR["zh"]).get(key) or _STR["zh"].get(key) or key


def detect_lang_code(langid):
    """纯函数：LANGID 主语言位（低 10 位）→ 界面语言。中文族→zh，其余一律 en（海外默认英文）。"""
    return "zh" if (int(langid) & 0x3FF) == 0x04 else "en"


def _lang_from_env(value):
    """纯函数：Linux locale 串（LC_ALL/LC_MESSAGES/LANG）→ 界面语言。zh* → zh；
    其余（en/C/POSIX/空/缺失）→ en——与 Windows 侧「非中文族一律 en」同判法（P-026 M1）。"""
    return "zh" if value and value.lower().startswith("zh") else "en"


def system_lang():
    """读系统界面语言。Windows：GetUserDefaultUILanguage，查询失败回落 zh（存量中文
    用户现状不变）。Linux：环境变量逐级探测，全缺回落 en（海外默认英文，P-026 M1）。"""
    if not IS_WINDOWS:
        for key in ("LC_ALL", "LC_MESSAGES", "LANG"):
            value = os.environ.get(key)
            if value:
                return _lang_from_env(value)
        return "en"
    try:
        return detect_lang_code(ctypes.windll.kernel32.GetUserDefaultUILanguage())
    except Exception:
        return "zh"

W, H = 680, 440
PILL_H = 64           # 药丸高：两行数字（红区=0 时单行仍垂直居中）；宽按"99+"实测自适应（self.pill_w）
PILL_HOT_FG = "#e74c3c"  # 红区数字：提亮版红区色（#c0392b 在深底 #2f3640 上对比不足）
FONT = "Microsoft YaHei UI"   # Windows 基准字体（恒定，零变化）
# Linux 字体回退链（P-026 M1 四小件）：显式锁 SC 防日文异体字混入（fontconfig 默认序
# 常命中 Noto Sans CJK JP）；全 miss 回落 FONT 交 Tk fontconfig 兜底替换
FONT_FALLBACK_LINUX = ("Noto Sans CJK SC", "WenQuanYi Zen Hei", "Noto Sans")
_FONT_FAMILY = FONT           # 实际生效字族：App 初始化时 pick_font_family 解析（Windows 恒=FONT）


def _first_present(available, candidates, fallback):
    """纯函数：按 candidates 顺序扫 available（集合），命中即返回；全 miss → fallback。"""
    for name in candidates:
        if name in available:
            return name
    return fallback


def pick_font_family(root):
    """启动字族选择。Windows 原样返回 FONT（零变化，不触 Tk）；Linux 用 families()
    实测可用集走回退链。"""
    if IS_WINDOWS:
        return FONT
    try:
        available = set(tkfont.families(root))
    except Exception:
        return FONT
    return _first_present(available, FONT_FALLBACK_LINUX, FONT)


def _motif_undecorate(win):
    """向 WM 写 _MOTIF_WM_HINTS(flags=2, decorations=0) 去窗口装饰（P-028 修复版）。
    四条 X11 现实入码（探针 M/验收 segfault 实锤）：①调用前窗必须已物化（调用方先
    update()）；②写入目标＝「winfo_id 的直接父窗」＝Tk 的 wrapper——X11 顶层窗是
    三层结构（mutter frames 窗 > Tk wrapper > 内窗），爬到根直接子窗＝爬过头写到
    mutter 的 frames 窗上；③Xlib 的 format=32 数据按 long（64 位）读取，缓冲必须
    c_ulong（c_uint32 会栈越读出垃圾）；④**XSetErrorHandler 是线程全局而非按连接
    隔离**——装完不恢复＝劫持 Tk 连接的错误处理，Tk 的瞬态 X 错误全部路由进 ctypes
    回调→GIL 重入→间歇性 SIGSEGV（M3 验收两次崩溃+探针 N 稳定复现的根因）。
    故吞错 handler 只在本函数窗口内安装、finally 恢复原 handler。"""
    try:
        x11 = ctypes.CDLL("libX11.so.6")
        x11.XOpenDisplay.restype = ctypes.c_void_p
        x11.XInternAtom.restype = ctypes.c_ulong
        x11.XInternAtom.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int]
        x11.XQueryTree.argtypes = [ctypes.c_void_p, ctypes.c_ulong,
                                   ctypes.POINTER(ctypes.c_ulong),
                                   ctypes.POINTER(ctypes.c_ulong),
                                   ctypes.POINTER(ctypes.POINTER(ctypes.c_ulong)),
                                   ctypes.POINTER(ctypes.c_uint)]
        x11.XChangeProperty.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong,
                                        ctypes.c_ulong, ctypes.c_int, ctypes.c_int,
                                        ctypes.POINTER(ctypes.c_ulong), ctypes.c_int]
        x11.XFlush.argtypes = [ctypes.c_void_p]
        x11.XCloseDisplay.argtypes = [ctypes.c_void_p]
        dpy = x11.XOpenDisplay(None)
        if not dpy:
            return
        # 吞错 handler 只罩本函数自身的 X 调用（防 BadWindow 退化成致命），用完必恢复
        _ErrCb = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p)
        _swallow = _ErrCb(lambda _d, _e: 1)
        x11.XSetErrorHandler.restype = ctypes.c_void_p
        x11.XSetErrorHandler.argtypes = [ctypes.c_void_p]
        _old = x11.XSetErrorHandler(ctypes.cast(_swallow, ctypes.c_void_p))
        try:
            rt, pa = ctypes.c_ulong(), ctypes.c_ulong()
            kids = ctypes.POINTER(ctypes.c_ulong)()
            nk = ctypes.c_uint()
            if not x11.XQueryTree(dpy, int(win.winfo_id()), ctypes.byref(rt),
                                  ctypes.byref(pa), ctypes.byref(kids), ctypes.byref(nk)):
                return
            if kids:
                x11.XFree(kids)
            wrapper = pa.value
            if not wrapper or wrapper == rt.value:
                return        # 无 WM 托管（OR 窗）：本就无装饰，不写
            motif = x11.XInternAtom(dpy, b"_MOTIF_WM_HINTS", False)
            data = (ctypes.c_ulong * 5)(2, 0, 0, 0, 0)   # flags=2 装饰位, decorations=0
            x11.XChangeProperty(dpy, wrapper, motif, motif, 32, 0, data, 5)
            x11.XFlush(dpy)
        finally:
            x11.XSetErrorHandler(_old)   # 线程全局恢复——不恢复＝劫持 Tk 连接（教训④）
            x11.XCloseDisplay(dpy)
    except Exception:
        pass


MENU_BG, MENU_FG = "#ffffff", "#333333"                # 右键菜单白底深字
MENU_ACTIVE_BG, MENU_ACTIVE_FG = "#2f3640", "#ffffff"  # 悬停反色（同标题栏）

# topmost 自愈（P-020）：Tk 的 -topmost 读取返回内部缓存，外部 SetWindowPos 降级后
# 仍报 True（探针实测），检测必须读真实样式位；治愈用 attributes(True) 即可（实测
# 缓存态下也真发 SetWindowPos，不带激活、不动几何）。ctypes 为标准库，零依赖铁律无涉。
# P-026 M5 已落 Linux 检测路径（_ensure_topmost_linux）：真值=xprop 外读 _NET_WM_STATE
# （Tk -topmost 在 X11 回读恒 False，Spike A「缓存不可信」X11 版）；fork 子进程不能
# 每 250ms 一来，降频 _TOPMOST_CHECK_BEATS 拍一探；dock 型药丸由 WM 保证置顶不探
# （Spike E panel 待遇），退化托管窗与主窗同路径。
GA_ROOT = 2
GWL_EXSTYLE = -20
WS_EX_TOPMOST = 0x8
_TOPMOST_CHECK_BEATS = 40   # Linux xprop 探测降频：40×250ms=10s 一探（fork 子进程不能每拍来）


class _POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


_u32 = None
if IS_WINDOWS:
    _u32 = ctypes.WinDLL("user32")
    _u32.GetAncestor.argtypes = [ctypes.c_void_p, ctypes.c_uint]
    _u32.GetAncestor.restype = ctypes.c_void_p   # HWND 不可按 c_int 收发，负值 HWND_* 会被零扩展（P-020 教训）
    _u32.GetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int]
    _u32.GetWindowLongW.restype = ctypes.c_long
    _u32.WindowFromPoint.argtypes = (_POINT,)    # 带序盲区检测用（P-021）；同族纪律：显式 argtypes/restype
    _u32.WindowFromPoint.restype = ctypes.c_void_p


def _crashlog(msg):
    """取证日志（deepl-quick U-006 同机制）：pythonw 静默退出不留任何系统痕迹，
    启动/回调异常/致命错误/干净退出逐行落 %TEMP%\\qt_exit.log，死后可尸检；
    看门狗复活判据也读它（exit: clean = 用户主动退出，不拉活）。"""
    try:
        ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        if not IS_WINDOWS:                       # XDG 目录可能不存在；Windows %TEMP% 恒在，路径零扰动
            _dir = os.path.dirname(CRASH_LOG)
            if _dir and not os.path.isdir(_dir):
                os.makedirs(_dir, exist_ok=True)
        with open(CRASH_LOG, "a", encoding="utf-8") as f:
            f.write(f"[{ts} pid={os.getpid()}] v{APP_VERSION} {msg}\n")
    except OSError:
        pass


def _clamp_xy(x, y, w, h, sw, sh):
    """把窗口坐标夹回主屏内（纯函数，deepl-quick U-006 方案 B 同机制）。
    RDP 换客户端/重连、竖横屏切换等分辨率变化后，按旧屏宽算出的折叠药丸
    坐标会整体滞留屏外（2026-11-20 用户实测：多机 RDP 场景药丸消失）——
    越界就夹回当前屏，药丸态贴当前右缘。"""
    x = max(0, min(int(x), int(sw) - int(w)))
    y = max(0, min(int(y), int(sh) - int(h)))
    return x, y


def _wheel_steps(delta=0, num=0):
    """滚轮事件 → yview_scroll 步数（纯函数）。Windows <MouseWheel> 按 event.delta
    （-delta//120 原语义逐字节保真：±240 大步长/非整除全保真）；Linux X11 无
    <MouseWheel>：滚轮上=<Button-4> → -1、下=<Button-5> → +1（P-026 M1 四小件）。
    Windows 事件 num 为 "??"，不落 (4,5) 分支；调用方每步乘 3（原 *3 保留）。"""
    if num in (4, 5):
        return -1 if num == 4 else 1
    return -delta // 120


# ---------------------------------------------------------------- Linux 指针运动证人（P-029）
# 环境真理（P-029 实验一 X99 实锤）：Xwayland 的指针只在光标位于 X 窗口上时才存在——
# 光标移入原生 Wayland 面（桌面/原生应用）后，XQueryPointer 冻结在离窗前旧值、
# <Leave>/<Enter> crossing 事件零投递、XI2 RawMotion 同样为零（95s 仅 4 个且全部落在
# 掠过 X 窗口的瞬间）。X 协议内无真相可读，唯一仍流动真实指针运动的通道是内核 evdev
# （/dev/input/event*，需 input 组或 uaccess 授权；不可读时恒 False 优雅降级——
# 折叠退化为仅新鲜轮询 + <Leave> 双通道）。证人只解析 type/code 计数轴运动，
# 不读任何值内容（键盘 EV_KEY 事件逐字节忽略）。
_EVDEV_FMT = "=2QHHi"      # input_event：timeval(2×long) + u16 type + u16 code + s32 value
_EVDEV_POS_CODES = {(2, 0), (2, 1), (2, 2),          # REL_X/Y/Z
                    (3, 0), (3, 1),                  # ABS_X/Y
                    (3, 0x35), (3, 0x36)}            # ABS_MT_POSITION_X/Y（触摸板/屏）
# 滚轮 REL_WHEEL=8 刻意排除：悬停窗内滚轮滚动不该触发折叠

_evdev_fds = None         # None=未初始化；[]=不可用（无权限/无设备）；其余=open fd 列表


def _evdev_open_all():
    fds = []
    if struct.calcsize(_EVDEV_FMT) != 24:                # 非 x86_64 布局：证人不可用
        return fds
    try:
        names = os.listdir("/dev/input")
    except OSError:
        return fds
    for name in sorted(names):
        if not name.startswith("event"):
            continue
        try:
            fds.append(os.open(os.path.join("/dev/input", name),
                               os.O_RDONLY | os.O_NONBLOCK))
        except OSError:
            pass
    return fds


def _evdev_data_has_motion(data):
    """解析 input_event 块 → 是否含指针轴运动（纯函数，smoke 喂合成 buffer 覆盖）。
    iter_unpack 产出 5 元组 (tv_sec, tv_usec, type, code, value)——元数写错只会在
    第一批真实内核数据到达时炸（Windows 无 /dev/input 测不到），故独立成纯函数。"""
    for _tv, _tu, etype, ecode, _val in struct.iter_unpack(
            _EVDEV_FMT, data[:len(data) // 24 * 24]):
        if (etype, ecode) in _EVDEV_POS_CODES:
            return True
    return False


def _evdev_motion():
    """自上次调用以来内核侧是否有指针轴运动（纯谓词，逐拍抽干 fd 防缓冲堆积）。"""
    global _evdev_fds
    if _evdev_fds is None:
        _evdev_fds = _evdev_open_all()
        _crashlog("evdev witness: %d device(s)%s"
                  % (len(_evdev_fds),
                     "" if _evdev_fds else " (unavailable — degrade)"))
    saw = False
    for fd in list(_evdev_fds):
        try:
            while True:
                try:
                    data = os.read(fd, 4096)
                except BlockingIOError:
                    break                 # EAGAIN＝本拍无新数据，正常空闲（勿当设备错误）
                if not data:
                    break
                if _evdev_data_has_motion(data):
                    saw = True
        except OSError:
            try:                          # 设备拔出：剔除本 fd，不连坐其他设备
                os.close(fd)
            except OSError:
                pass
            _evdev_fds.remove(fd)
    return saw


def _linux_fold_decision(fresh, inside, motion, stale_ticks, outside_ticks):
    """Linux 折叠决策纯函数（P-029，smoke 真值表覆盖）。返回 'fresh' / 'witness' / ''。
    fresh=本拍 XQueryPointer 读数有变化（X 真看见了运动，读数可信）；
    inside=按当前读数指针在本窗内；motion=evdev 证人本拍见到指针轴运动；
    stale_ticks=连续冻结拍数；outside_ticks=连续新鲜离窗拍数。
    冻结拍读数虽可能是「离窗前旧值」（谎报 inside），但 motion+冻结满 2 拍
    ⇒ 指针在原生面上 ⇒ 必不在本窗 ⇒ 折叠；闲置（无 fresh 无 motion）永不折叠。"""
    if fresh:
        if inside:
            return ""
        return "fresh" if outside_ticks >= 3 else ""
    if motion and stale_ticks >= 2:
        return "witness"
    return ""


def load_data():
    if not os.path.exists(DATA_FILE):
        return {"window": {}, "tasks": []}
    try:
        with open(DATA_FILE, encoding="utf-8") as f:
            d = json.load(f)
        d.setdefault("window", {})
        d.setdefault("tasks", [])
        return d
    except Exception:
        try:
            os.replace(DATA_FILE, DATA_FILE + ".corrupt")
        except OSError:
            pass
        return {"window": {}, "tasks": []}


# ---------------------------------------------------------------- topmost 检测（P-020 + P-021 带序盲区）

def _is_real_topmost(hwnd):
    """读 Windows 真实样式位判断 topmost。Tk 的 wm_attributes("-topmost") 返回内部
    缓存，外部程序经 Win32 SetWindowPos 直接降级后仍报 True（P-020 探针实测），
    必须问系统本人；winfo_id 可能是内部子窗句柄，先 GetAncestor(GA_ROOT) 上到真顶层。"""
    try:
        hwnd = int(hwnd)
    except (TypeError, ValueError):
        return False
    if not hwnd:
        return False
    try:
        root_hwnd = _u32.GetAncestor(hwnd, GA_ROOT) or hwnd
        ex = _u32.GetWindowLongW(root_hwnd, GWL_EXSTYLE)
        return bool(ex & WS_EX_TOPMOST)
    except Exception:
        return False


def _lost_topmost_band(hwnd, x, y, w, h):
    """带序盲区检测（deepl-quick U-008 同款）：位=1 但真实带序已掉（bit-on/band-off）
    ——窗中心 WindowFromPoint 命中的根窗口不是自己、且命中者不带 WS_EX_TOPMOST 位，
    即被普通带窗口盖住。位读取看不见该状态：系统对非 topmost 带窗口的 SetWindowLong
    写位静默过滤，位可在带已丢时残留为 1；该状态只能由系统级转换产生（RDP 重连/
    睡眠唤醒/全屏切换候选），公开 API 无法伪造。命中 topmost 带邻居不视为丢失
    ——带内不争顶（任务管理器等置顶工具盖住属刻意容忍，见账本「已知限制」）。"""
    try:
        hwnd = int(hwnd)
    except (TypeError, ValueError):
        return False
    if not hwnd:
        return False
    try:
        root_hwnd = _u32.GetAncestor(hwnd, GA_ROOT) or hwnd
        hit = _u32.WindowFromPoint(_POINT(int(x) + int(w) // 2, int(y) + int(h) // 2))
        if not hit:
            return False
        hit_root = _u32.GetAncestor(hit, GA_ROOT) or hit
        if hit_root == root_hwnd:
            return False
        ex = _u32.GetWindowLongW(hit_root, GWL_EXSTYLE)
        return not (ex & WS_EX_TOPMOST)
    except Exception:
        return False


def _parse_net_wm_state(text):
    """纯函数（P-026 M5）：xprop _NET_WM_STATE 输出 → EWMH 状态原子集合。形如
    '_NET_WM_STATE(ATOM) = _NET_WM_STATE_ABOVE, _NET_WM_STATE_SKIP_TASKBAR'；
    只认属性行（键名开头），其他行的值里混入同名原子不误收；「not found.」
    （无等号）/空文本 → 空集（状态未设）。"""
    atoms = set()
    for line in text.splitlines():
        if not line.startswith("_NET_WM_STATE") or "=" not in line:
            continue
        for tok in line.split("=", 1)[1].replace(",", " ").split():
            if tok.startswith("_NET_WM_STATE_"):
                atoms.add(tok)
    return frozenset(atoms)


def _linux_wm_states(wid):
    """xprop 外读窗口 _NET_WM_STATE（Linux topmost 真值——Tk attributes("-topmost")
    在 X11 回读恒 False（Spike A「缓存不可信」X11 版），必须问系统本人）。
    xprop 缺失/超时/查询失败 → None（判不出，调用方放弃本拍，绝不盲目动手——
    重申有 z 序副作用，P-020 教训同源）。"""
    try:
        p = subprocess.run(["xprop", "-id", f"0x{int(wid):x}", "_NET_WM_STATE"],
                           capture_output=True, timeout=2)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if p.returncode != 0:
        return None
    return _parse_net_wm_state(p.stdout.decode("utf-8", errors="replace"))


# ---------------------------------------------------------------- 单实例互斥（防双开 + 看门狗判活）

def _xdg_runtime_dir():
    """$XDG_RUNTIME_DIR（缺省 /run/user/<uid>，systemd 发行版登录即有）——flock 锁件落点。"""
    return os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"


def _flock_lock_path(name, runtime_dir):
    """纯函数：互斥名 → flock 锁件路径（smoke 可测；演示实例互斥名同走此派生）。"""
    return os.path.join(runtime_dir, f"{name}.lock")


def acquire_single_instance(name=SINGLE_INSTANCE_MUTEX, runtime_dir=None):
    """防双开：自启药丸常驻时再手动双击会叠出两枚（X99 双实例叠影事故的结构件）。
    成功分支的 fd 刻意随进程存活不关闭（Windows 互斥句柄同语义），进程死亡内核即放锁；
    锁件**不 unlink**——unlink 会制造「旧 inode 持锁 vs 新文件后来居上」的双持锁窗口。
    锁件建不出/上锁失败（非占用类）宁可放行也不拦启动（fail-open，Windows 同判法）。
    BlockingIOError 是 OSError 子类必须先捕，否则误入 fail-open 把双开放进来（P-029 防复发）。"""
    if not IS_WINDOWS:
        path = _flock_lock_path(name, runtime_dir or _xdg_runtime_dir())
        try:
            fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
        except OSError:
            return True
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:                  # 锁被占 = 已有实例
            os.close(fd)
            return False
        except OSError:                          # 占用以外的上锁失败 → fail-open
            os.close(fd)
            return True
        return True
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    handle = k32.CreateMutexW(None, False, name)
    if not handle:
        return True
    if ctypes.get_last_error() == 183:       # ERROR_ALREADY_EXISTS
        k32.CloseHandle(handle)
        return False
    return True


def _instance_alive(name=SINGLE_INSTANCE_MUTEX, runtime_dir=None):
    """试锁判活（看门狗用）：锁被占=有活实例；试锁成功=无实例（fd 立即关闭，让位给
    随后复活的实例）。fail-closed：锁件开不出/上锁异常一律当「活着」，绝不误拉（Windows 同判法）。"""
    if not IS_WINDOWS:
        path = _flock_lock_path(name, runtime_dir or _xdg_runtime_dir())
        try:
            fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
        except OSError:
            return True
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:                  # 锁被占 = 有活实例
            os.close(fd)
            return True
        except OSError:                          # fail-closed：判不出当「活着」
            os.close(fd)
            return True
        os.close(fd)
        return False
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    handle = k32.CreateMutexW(None, False, name)
    if not handle:
        return True
    alive = ctypes.get_last_error() == 183
    k32.CloseHandle(handle)
    return alive


# ---------------------------------------------------------------- 开机自启（注册表 HKCU Run 键，deepl-quick U-004 同机制）

def _autostart_cmd():
    """自启命令：pythonw 免登录闪控制台；--collapsed 使登录启动直接呈贴边药丸
    （手动双击不带此参数、仍开完整窗）。脚本路径取 __file__——从任何导入方调用
    都指向本文件（deepl-quick U-007 的 argv[0] 陷阱教训前置规避）。"""
    exe = sys.executable
    pyw = os.path.join(os.path.dirname(exe), "pythonw.exe")
    if os.path.basename(exe).lower() != "pythonw.exe" and os.path.exists(pyw):
        exe = pyw
    return f'"{exe}" "{os.path.abspath(__file__)}" --collapsed'


def _xdg_autostart_content(exe=None, script=None):
    """Freedesktop Autostart .desktop 内容（纯函数，smoke 可测）。Exec 双引号包路径
    （与 Windows _autostart_cmd 同形）；--collapsed 使登录启动直呈药丸。"""
    exe = exe or sys.executable
    script = script or os.path.abspath(__file__)
    return ('[Desktop Entry]\nType=Application\nName=QuadTodo\n'
            f'Exec="{exe}" "{script}" --collapsed\n'
            'Terminal=false\nStartupNotify=false\n')


def autostart_enabled(key_path=RUN_KEY_PATH):
    if not IS_WINDOWS:
        # 唯一事实源=用户级 .desktop 存在且未被 Hidden 屏蔽（Freedesktop 规范，P-022 同判法）
        try:
            with open(XDG_AUTOSTART_FILE, encoding="utf-8") as f:
                return not any(ln.strip() == "Hidden=true" for ln in f)
        except OSError:
            return False
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_READ) as k:
            winreg.QueryValueEx(k, AUTOSTART_NAME)
        return True
    except OSError:
        return False


def autostart_enable(key_path=RUN_KEY_PATH):
    """upsert：条目不存在则建；文件移动后重新保存一次设置即自愈。"""
    if not IS_WINDOWS:
        os.makedirs(os.path.dirname(XDG_AUTOSTART_FILE), exist_ok=True)
        with open(XDG_AUTOSTART_FILE, "w", encoding="utf-8") as f:
            f.write(_xdg_autostart_content())
        return
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, key_path) as k:
        winreg.SetValueEx(k, AUTOSTART_NAME, 0, winreg.REG_SZ, _autostart_cmd())


def autostart_disable(key_path=RUN_KEY_PATH):
    """幂等：条目不存在时静默成功；检测到系统级同名条目则以用户级 Hidden=true 覆盖禁用
    （Freedesktop Autostart 规范的个人目录高优先级语义）。"""
    if not IS_WINDOWS:
        try:
            os.remove(XDG_AUTOSTART_FILE)
        except OSError:
            pass
        if os.path.exists(_SYSTEM_AUTOSTART_FILE):
            os.makedirs(os.path.dirname(XDG_AUTOSTART_FILE), exist_ok=True)
            with open(XDG_AUTOSTART_FILE, "w", encoding="utf-8") as f:
                f.write(_xdg_autostart_content() + "Hidden=true\n")
        return
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_SET_VALUE) as k:
            winreg.DeleteValue(k, AUTOSTART_NAME)
    except FileNotFoundError:
        pass


# ---------------------------------------------------------------- 看门狗保活（deepl-quick U-007 同机制：OS 调度短命检查进程）
# 双侧五次死亡（QuadTodo 两次 + deepl-quick 三次，2026-11-15/11-17 尸检）都无 Python 层
# 痕迹=外部硬杀，防死做不到，只能死后快速复活。看门狗不设常驻进程：计划任务每次触发
# 临时起一个 --watchdog-check 实例，判活→读取证日志→该拉就拉→即退（秒级）。调度权在
# Windows 手里——检查进程被杀也无所谓，下个周期照常再跑，「谁看门看门狗」的递归在
# OS 层终结。触发器=每 30 分钟周期兜底 + 待机唤醒事件（507）即时检查（双侧死亡窗都
# 与待机转换重合）；登录场景由自启承担，双触发会在登录瞬间三实例竞态，不重复注册。
# Linux（P-026 M4）：同构映射=systemd user timer（30 分钟兜底）触发 oneshot service
# 跑本检查；退出待机即时触发无用户态对应物（systemd ≥256 的 OnResumeSec 记二期候选）。
# 复活实例的图形环境经 session.env 快照（主实例每次启动重写）+ EnvironmentFile 注入
# ——user manager 环境无 DISPLAY，不注入则复活体连不上 X；service 用 KillMode=none，
# 否则检查进程退出时 systemd 清 cgroup 会把同组的复活实例一并 SIGKILL。

def _watchdog_paths():
    """(exe, script)：pythonw 优先（免控制台闪现）。脚本路径取 __file__ 而非
    sys.argv[0]——从任何导入方（探针/宿主进程）调用注册时 argv[0] 是调用方路径，
    任务动作会指错目标（deepl-quick U-007 E2E 实测教训）。"""
    exe = sys.executable
    pyw = os.path.join(os.path.dirname(exe), "pythonw.exe")
    if os.path.basename(exe).lower() != "pythonw.exe" and os.path.exists(pyw):
        exe = pyw
    return exe, os.path.abspath(__file__)


def _watchdog_cmd():
    exe, script = _watchdog_paths()
    return f'"{exe}" "{script}" --watchdog-check'


def _watchdog_task_xml(start=None, arm_triggers=True):
    """计划任务定义 XML（现拼免外部文件）。arm_triggers=False 仅供 smoke 的
    roundtrip 用：只验注册/查询/注销链路，不武装真实触发器，保证自检零副作用。"""
    exe, script = _watchdog_paths()
    args = f'"{script}" --watchdog-check'
    start = start or datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
    triggers = ""
    if arm_triggers:
        triggers = f'''    <TimeTrigger>
      <StartBoundary>{start}</StartBoundary>
      <Enabled>true</Enabled>
      <Repetition>
        <Interval>PT{WATCHDOG_INTERVAL_MIN}M</Interval>
        <StopAtDurationEnd>false</StopAtDurationEnd>
      </Repetition>
    </TimeTrigger>
    <EventTrigger>
      <Enabled>true</Enabled>
      <Subscription>{WD_SUBSCRIPTION_ESCAPED}</Subscription>
    </EventTrigger>
'''
    return f'''<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Description>QuadTodo watchdog: revive after silent process death; skips revive when the last exit was clean (user closed)</Description>
    <URI>/quad-todo/watchdog</URI>
  </RegistrationInfo>
  <Triggers>
{triggers}  </Triggers>
  <Principals>
    <Principal id="Author">
      <LogonType>InteractiveToken</LogonType>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <AllowHardTerminate>true</AllowHardTerminate>
    <StartWhenAvailable>true</StartWhenAvailable>
    <RunOnlyIfNetworkAvailable>false</RunOnlyIfNetworkAvailable>
    <WakeToRun>false</WakeToRun>
    <ExecutionTimeLimit>PT2M</ExecutionTimeLimit>
    <Priority>7</Priority>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>{exe}</Command>
      <Arguments>{args}</Arguments>
    </Exec>
  </Actions>
</Task>
'''


def _schtasks(args):
    """schtasks 子进程封装：失败抛 RuntimeError（rc+输出摘要）。解码用 mbcs
    （schtasks 输出走控制台 ANSI 代码页——跨进程编码两端都要显式）。"""
    try:
        p = subprocess.run(["schtasks"] + args, capture_output=True)
    except OSError as e:
        raise RuntimeError(f"schtasks spawn failed: {e}")
    if p.returncode != 0:
        detail = (p.stderr or b"").strip() or (p.stdout or b"").strip()
        raise RuntimeError(f"schtasks {' '.join(args)} exit {p.returncode}: "
                           f"{detail.decode('mbcs', errors='replace')[:200]}")


def _wd_service_unit(python, script, env_file):
    """systemd user service 单元内容（纯函数，smoke 可测）：oneshot 跑一次 --watchdog-check
    即退。EnvironmentFile 前导 - = 快照缺失不致命（开机后 GUI 首跑之前还没有快照）；
    KillMode=none 是复活体存活的关键——默认 control-group 会在检查进程退出时把同 cgroup
    的复活实例一并 SIGKILL（systemd ≥254 会告警 deprecated，预期内；systemd-run scope
    替代方案记二期）。
    防复发（2026-12-10 真机 216/GROUP）：勿给 user 单元加 SupplementaryGroups=——
    user manager 无 CAP_SETGID，组不在 manager 启动时刻的补组快照里即 EPERM 硬失败
    （服务整条起不来，比复活体降级更糟）；组在快照里时补了也纯冗余。复活体的 evdev
    权限只能等 manager 重启/re-login 后自然继承（降级通道已文档化）。"""
    return f'''[Unit]
Description=QuadTodo watchdog: revive after silent process death; skips revive when the last exit was clean (user closed)

[Service]
Type=oneshot
EnvironmentFile=-{env_file}
ExecStart="{python}" "{script}" --watchdog-check
# KillMode=none: the revived instance is spawned in this service's cgroup and must survive the check exiting
KillMode=none
'''


def _wd_timer_unit(interval_min):
    """systemd user timer 单元内容（纯函数）：登录后 interval 分首查（OnBootSec 相对
    user manager 启动），此后每查一次重锚 interval（OnUnitActiveSec，对齐 Windows
    TimeTrigger 的 PT30M 重复；退出待机即时触发无用户态对应物，二期）。"""
    return f'''[Unit]
Description=QuadTodo watchdog timer ({interval_min} min fallback checks)

[Timer]
OnBootSec={interval_min}min
OnUnitActiveSec={interval_min}min

[Install]
WantedBy=timers.target
'''


def _session_env_content(env=None):
    """纯函数：环境字典 → EnvironmentFile 文本（仅取图形相关键、有值才写、按
    SESSION_ENV_KEYS 稳定排序）。空会话 → 空串（调用方另有显示环境门槛，双保险）。"""
    env = os.environ if env is None else env
    return "".join(f"{k}={env[k]}\n" for k in SESSION_ENV_KEYS if env.get(k))


def _write_session_env():
    """主/演示实例每次启动重写 session.env（M4）：systemd 看门狗 service 经
    EnvironmentFile 把它注入复活实例——user manager 环境无 DISPLAY，不注入则复活体
    连不上 X。仅在有显示环境的会话里写（SSH 无头启动不会把它覆盖成空文件）；失败
    绝不影响主启动。"""
    if not any(os.environ.get(k) for k in ("DISPLAY", "WAYLAND_DISPLAY")):
        return
    try:
        os.makedirs(os.path.dirname(SESSION_ENV_FILE), exist_ok=True)  # 演示实例路径不落 state 目录，此处可能是首次创建
        with open(SESSION_ENV_FILE, "w", encoding="utf-8") as f:
            f.write(_session_env_content())
    except OSError:
        pass


def _systemctl_user(args):
    """systemctl --user 子进程封装：失败抛 RuntimeError（rc+输出摘要；_schtasks 同判法）。"""
    try:
        p = subprocess.run(["systemctl", "--user"] + args, capture_output=True)
    except OSError as e:
        raise RuntimeError(f"systemctl spawn failed: {e}")
    if p.returncode != 0:
        detail = ((p.stderr or b"") + (p.stdout or b"")).strip()
        raise RuntimeError(f"systemctl --user {' '.join(args)} exit {p.returncode}: "
                           f"{detail.decode('utf-8', errors='replace')[:200]}")


def watchdog_task_registered(task_name=WATCHDOG_TASK_NAME):
    if not IS_WINDOWS:
        # systemd user timer（拍板 timer 先行；service Restart=on-failure 秒级模式记二期）：
        # registered = timer 处于 enabled。disable 路径删单元文件，残留 disabled 只可能来自
        # 用户手改，按未注册处理让自愈重挂（Windows registered=计划任务存在 同位语义）。
        try:
            p = subprocess.run(["systemctl", "--user", "is-enabled", f"{WD_SYSTEMD_NAME}.timer"],
                               capture_output=True)
        except OSError:
            return False
        return p.returncode == 0 and p.stdout.decode(errors="replace").strip() == "enabled"
    try:
        _schtasks(["/query", "/tn", task_name])
        return True
    except RuntimeError:
        return False


def watchdog_task_enable(task_name=WATCHDOG_TASK_NAME, arm_triggers=True):
    """upsert：单元文件落 ~/.config/systemd/user/ → daemon-reload → enable+restart
    （已在跑也重锚，schtasks /f 覆盖同语义）。动作指向当前 python3+脚本，脚本/解释器
    移动后重存一次设置即自愈。arm_triggers 为 Windows 侧 smoke 参数，Linux 恒武装。"""
    if not IS_WINDOWS:
        os.makedirs(WD_UNIT_DIR, exist_ok=True)
        units = (
            (f"{WD_SYSTEMD_NAME}.service",
             _wd_service_unit(sys.executable, os.path.abspath(__file__), SESSION_ENV_FILE)),
            (f"{WD_SYSTEMD_NAME}.timer", _wd_timer_unit(WATCHDOG_INTERVAL_MIN)),
        )
        for fname, content in units:
            with open(os.path.join(WD_UNIT_DIR, fname), "w", encoding="utf-8") as f:
                f.write(content)
        _systemctl_user(["daemon-reload"])                        # 新单元文件入 manager 视野
        _systemctl_user(["enable", f"{WD_SYSTEMD_NAME}.timer"])   # 登录自启（登录场景主实例由 .desktop 承担，timer 只是兜底哨）
        _systemctl_user(["restart", f"{WD_SYSTEMD_NAME}.timer"])
        return
    xml = _watchdog_task_xml(arm_triggers=arm_triggers)
    fd, tmp = tempfile.mkstemp(suffix=".xml")
    try:
        with os.fdopen(fd, "w", encoding="utf-16") as f:
            f.write(xml)
        _schtasks(["/create", "/f", "/tn", task_name, "/xml", tmp])
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass


def watchdog_task_disable(task_name=WATCHDOG_TASK_NAME):
    """幂等：任务/单元不存在时静默成功（disable 失败忽略、文件删除失败忽略）。"""
    if not IS_WINDOWS:
        try:
            _systemctl_user(["disable", "--now", f"{WD_SYSTEMD_NAME}.timer"])
        except RuntimeError:
            pass
        for fname in (f"{WD_SYSTEMD_NAME}.service", f"{WD_SYSTEMD_NAME}.timer"):
            try:
                os.remove(os.path.join(WD_UNIT_DIR, fname))
            except OSError:
                pass
        try:
            _systemctl_user(["daemon-reload"])
        except RuntimeError:
            pass
        return
    try:
        _schtasks(["/delete", "/f", "/tn", task_name])
    except RuntimeError:
        pass


def _log_tail_app_line(path=None):
    """取证日志末条「应用写的行」（wd-check 审计行不是状态，跳过）；无日志/全空 → None。
    path=None 延迟到调用时解析 CRASH_LOG——默认参数会在模块加载时绑死原路径，
    smoke 的临时目录重定向就失效了（deepl-quick 在册教训）。"""
    if path is None:
        path = CRASH_LOG
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            lines = [ln.strip() for ln in f if ln.strip()]
    except OSError:
        return None
    for ln in reversed(lines):
        if "wd-check" not in ln:
            return ln
    return None


def wd_should_revive(tail):
    """纯函数：末条应用行决定复活意图。exit: clean = 用户主动退出，尊重不拉活；
    其余（startup / startup (revived) / FATAL / exit: mutex / 无日志）= 他杀或未知，拉活。"""
    if not tail:
        return True
    return "exit: clean" not in tail


def _watchdog_revive():
    """拉活。Windows：CREATE_BREAKAWAY_FROM_JOB 优先——计划任务给实例配作业对象，分离后
    复活体不随任务收尾连坐（deepl-quick 实测复活体存活 2m50s > PT2M 执行限）；作业拒绝
    分离时退普通 Popen。pythonw 无窗口，两秒后父进程即退。
    Linux（M4）：检查进程跑在 systemd user service 里，无作业对象可挣；start_new_session
    断终端连坐（SSH 手跑 --watchdog-check 场景防 SIGHUP，systemd 下无终端无害）；复活体
    在检查进程退出后存活靠 service 的 KillMode=none。"""
    if not IS_WINDOWS:
        exe, script = _watchdog_paths()
        cmd = [exe, script, "--collapsed", "--revived"]
        try:
            subprocess.Popen(cmd, start_new_session=True)
        except OSError:
            subprocess.Popen(cmd)
        return
    exe, script = _watchdog_paths()
    cmd = [exe, script, "--collapsed", "--revived"]
    try:
        subprocess.Popen(cmd, creationflags=subprocess.CREATE_BREAKAWAY_FROM_JOB)
    except OSError:
        subprocess.Popen(cmd)


def run_watchdog_check():
    """看门狗短命模式：由计划任务（Windows）/ systemd user timer（Linux）触发，
    判活 → 读取证日志末行 → 该拉就拉 → 即退。双平台同一流程（判据纯函数共享）。
    注意本进程不写普通 startup 行（会污染末行判据），只写 wd-check 审计行。"""
    if _instance_alive():
        return 0
    tail = _log_tail_app_line()
    if not wd_should_revive(tail):
        _crashlog("wd-check: skip (user closed)")
        return 0
    _crashlog(f"wd-check: revive (tail={tail})")
    _watchdog_revive()
    return 0


# ---------------------------------------------------------------- 演示实例隔离（--data：测试/截图专用，绝不触碰真实件）

def parse_data_arg(argv):
    """纯函数：取 `--data <path>` 的路径；未提供或缺路径返回 None（正常实例）。"""
    if "--data" not in argv:
        return None
    i = argv.index("--data")
    return argv[i + 1] if i + 1 < len(argv) else None


def demo_mutex_name(data_path):
    """演示实例互斥名按数据路径派生：与生产互斥（真实 tasks.json 那枚）互不干扰，
    多个演示实例之间也可并存。同一路径天然去重（同数据文件仍然防双开）。"""
    digest = hashlib.md5(os.path.abspath(data_path).encode("utf-8")).hexdigest()[:10]
    return f"quad_todo_demo_{digest}"


class EditDialog(tk.Toplevel):
    """主题化编辑弹窗，替代 tkinter 自带的古董输入弹窗（无主题 + 默认羽毛图标，P-016）。
    OK 后 self.result = 输入原文（调用方自行 strip 判空），取消 = None。
    """

    def __init__(self, parent, title, label, initial=""):
        super().__init__(parent)
        self.result = None
        self.withdraw()                    # 先藏起，show() 居中后再亮，避免闪跳
        self.title(title)
        self.configure(bg="#f2f3f5")
        self.resizable(False, False)
        self.transient(parent)

        body = tk.Frame(self, bg="#f2f3f5")
        body.pack(fill="both", expand=True, padx=16, pady=(14, 12))
        tk.Label(body, text=label, bg="#f2f3f5", fg="#333333",
                 font=(FONT, 10)).pack(anchor="w")
        self.ent = tk.Entry(body, font=(_FONT_FAMILY, 11), bg="white", relief="flat",
                            highlightthickness=1, highlightbackground="#d0d4d8",
                            highlightcolor="#2f3640", insertbackground="#333333")
        self.ent.pack(fill="x", pady=(4, 14), ipady=3)
        btns = tk.Frame(self, bg="#f2f3f5")
        btns.pack(fill="x", padx=16, pady=(0, 14))
        ok = tk.Label(btns, text=tr("save"), bg="#2f3640", fg="white",
                      font=(_FONT_FAMILY, 10), padx=18, pady=3, cursor="hand2")
        ok.pack(side="right")
        no = tk.Label(btns, text=tr("cancel"), bg="#e4e6e9", fg="#333333",
                      font=(_FONT_FAMILY, 10), padx=18, pady=3, cursor="hand2")
        no.pack(side="right", padx=(0, 8))

        self.ent.insert(0, initial)
        for w in (self, self.ent):
            w.bind("<Return>", lambda e: self.done())
            w.bind("<Escape>", lambda e: self.cancel())
        ok.bind("<Button-1>", lambda e: self.done())
        no.bind("<Button-1>", lambda e: self.cancel())
        self.protocol("WM_DELETE_WINDOW", self.cancel)

    def done(self):
        self.result = self.ent.get()
        self._close()

    def cancel(self):
        self.result = None
        self._close()

    def _close(self):
        try:
            self.grab_release()
        except tk.TclError:
            pass
        self.destroy()

    def show(self):
        # 居中于父窗口显示；模态由调用方 wait_window 承接（P-014 教训：阻塞式生命周期）
        self.deiconify()
        self.update_idletasks()
        m = self.master
        x = m.winfo_rootx() + (m.winfo_width() - self.winfo_reqwidth()) // 2
        y = m.winfo_rooty() + (m.winfo_height() - self.winfo_reqheight()) // 2
        self.wm_geometry(f"+{x}+{y}")
        self.attributes("-topmost", True)  # 主窗常置顶，弹窗必须压在其上
        self.ent.focus_set()
        self.ent.select_range(0, "end")
        self.ent.icursor("end")
        self.wait_visibility()
        self.grab_set()


class SettingsDialog(tk.Toplevel):
    """设置弹窗：开机自启 + 看门狗保活（deepl-quick 同机制的工具内开关，P-022）。
    勾选即生效；勾选框初值每次打开实时查注册表/任务计划程序（唯一事实源=系统，
    不信 tasks.json 纸面值），写失败立即回弹并以红字提示。主题沿用 EditDialog。"""

    def __init__(self, app):
        super().__init__(app.root)
        self.app = app
        self.withdraw()
        self.title(tr("set_title"))
        self.configure(bg="#f2f3f5")
        self.resizable(False, False)
        self.transient(app.root)
        self.protocol("WM_DELETE_WINDOW", self.destroy)

        body = tk.Frame(self, bg="#f2f3f5")
        body.pack(fill="both", expand=True, padx=16, pady=(14, 8))

        self.var_as = tk.BooleanVar(value=autostart_enabled())
        self.chk_as = tk.Checkbutton(body, text=tr("set_autostart"),
                                     variable=self.var_as, bg="#f2f3f5", fg="#333333",
                                     activebackground="#f2f3f5", font=(_FONT_FAMILY, 10),
                                     anchor="w", highlightthickness=0,
                                     command=self._apply_autostart)
        self.chk_as.pack(fill="x")

        self.var_wd = tk.BooleanVar(value=app.watchdog_enabled)
        self.chk_wd = tk.Checkbutton(body, text=tr("set_watchdog"),
                                     variable=self.var_wd, bg="#f2f3f5", fg="#333333",
                                     activebackground="#f2f3f5", font=(_FONT_FAMILY, 10),
                                     anchor="w", highlightthickness=0,
                                     command=self._apply_watchdog)
        self.chk_wd.pack(fill="x", pady=(6, 0))

        # 界面语言（P-025）：勾=英文。存 settings.ui_lang，勾选即生效并全局重刷文案；
        # 演示实例（--data）里切换只写演示数据文件，生产件零触碰
        self.var_lang = tk.BooleanVar(value=(_LANG == "en"))
        self.chk_lang = tk.Checkbutton(body, text=tr("set_lang"),
                                       variable=self.var_lang, bg="#f2f3f5", fg="#333333",
                                       activebackground="#f2f3f5", font=(_FONT_FAMILY, 10),
                                       anchor="w", highlightthickness=0,
                                       command=self._apply_lang)
        self.chk_lang.pack(fill="x", pady=(6, 0))

        try:
            self._wd_ok = watchdog_task_registered()
        except Exception:
            self._wd_ok = None
        self.lbl_state = tk.Label(body, text=self._wd_state_text(),
                                  bg="#f2f3f5", fg="#999999", font=(_FONT_FAMILY, 8), wraplength=300,
                                  justify="left", anchor="w")
        self.lbl_state.pack(fill="x", pady=(2, 0))

        self.lbl_hint = tk.Label(body, text="", bg="#f2f3f5", fg="#c0392b",
                                 font=(_FONT_FAMILY, 8), wraplength=300,
                                 justify="left", anchor="w")
        self.lbl_hint.pack(fill="x", pady=(2, 0))

        self.lbl_close = tk.Label(self, text=tr("close"), bg="#e4e6e9", fg="#333333",
                                  font=(_FONT_FAMILY, 10), padx=18, pady=3, cursor="hand2")
        self.lbl_close.pack(side="bottom", anchor="e", padx=16, pady=(0, 12))
        self.lbl_close.bind("<Button-1>", lambda e: self.destroy())
        self.bind("<Escape>", lambda e: self.destroy())

    def _wd_state_text(self):
        state = {True: tr("wd_on"), False: tr("wd_off"), None: tr("wd_fail")}[self._wd_ok]
        return tr("set_wd_state").format(state=state)

    def _retext(self):
        """语言切换后重刷弹窗自身文案（勾选即切换，弹窗不关）。
        语言勾选框文案不随语言变——"English UI" 本身就是切换目标的名字；
        lbl_hint 是写失败的临时红字，生命周期到下次操作为止，不追换语言。"""
        self.title(tr("set_title"))
        self.chk_as.configure(text=tr("set_autostart"))
        self.chk_wd.configure(text=tr("set_watchdog"))
        self.chk_lang.configure(text=tr("set_lang"))
        self.lbl_state.configure(text=self._wd_state_text())
        self.lbl_close.configure(text=tr("close"))

    def _apply_lang(self):
        new = "en" if self.var_lang.get() else "zh"
        if new == _LANG:
            return
        globals()["_LANG"] = new
        self.app.settings["ui_lang"] = new
        self.app.save()
        self.app.apply_language()
        self._retext()

    def _fail(self, var, e):
        # 写失败即回弹勾选框，让它永远反映系统真实态；错误留在弹窗内红字提示
        var.set(not var.get())
        self.lbl_hint.configure(text=tr("save_fail").format(e=e))

    def _apply_autostart(self):
        try:
            if self.var_as.get():
                autostart_enable()
            else:
                autostart_disable()
        except OSError as e:
            self._fail(self.var_as, e)

    def _apply_watchdog(self):
        try:
            if self.var_wd.get():
                watchdog_task_enable()
            else:
                watchdog_task_disable()
            self.app.watchdog_enabled = bool(self.var_wd.get())
            self.app.settings["watchdog_enabled"] = self.app.watchdog_enabled
            self.app.save()
        except Exception as e:
            self._fail(self.var_wd, e)

    def show(self):
        # 居中于主窗显示；模态由调用方 wait_window 承接（P-014 教训同款）
        self.deiconify()
        self.update_idletasks()
        m = self.master
        x = m.winfo_rootx() + (m.winfo_width() - self.winfo_reqwidth()) // 2
        y = m.winfo_rooty() + (m.winfo_height() - self.winfo_reqheight()) // 2
        self.wm_geometry(f"+{x}+{y}")
        self.attributes("-topmost", True)
        self.wait_visibility()
        self.grab_set()


class PseudoMenu(tk.Toplevel):
    """Linux 伪菜单（P-027/M3）：tk_popup 菜单在 mutter/Xwayland 下不映射（探针 K），
    改用托管 Toplevel 自绘行——点击聚焦/Escape/FocusOut 关闭全走标准应用路径。
    Windows 仍走原生 tk_popup（P-014 模态语义），本类只服务 Linux。"""

    def __init__(self, app):
        super().__init__(app.root)
        self.app = app
        self.withdraw()
        self.transient(app.root)
        self.configure(bg=MENU_BG, bd=1, relief="flat")
        try:
            self.attributes("-topmost", True)
        except tk.TclError:
            pass
        self._hints_done = False
        self._closing = False
        self._opening = False
        self.bind("<Escape>", lambda e: self.close())
        self.bind("<FocusOut>", lambda e: self._focus_out())

    def _focus_out(self):
        # show() 的舞蹈（withdraw 写 hints）会瞬时失焦——演出期间不关，否则菜单自我
        # 销毁、show 后续步骤踩上已销毁窗口→TclError 逃逸主循环（M3 验收事故实锤：
        # exit log 抓到 wait_visibility "deleted before visibility"）
        if self._closing or self._opening:
            return
        self.close()

    def show(self, entries, x, y):
        """entries：[(label, callable)] 普通项；('__head__', text) 为分组小标题。"""
        if self._closing:
            return
        self._opening = True
        try:
            for c in self.winfo_children():
                c.destroy()
            for entry in entries:
                if entry[0] == "__head__":
                    # 两值 pady 属 pack 语法，Label 自身 -pady 只吃单值（M3 验收 Bug B：
                    # 元组写法 TclError "bad screen distance" 被 show 的兜底吞掉＝菜单无声消失）
                    tk.Label(self, text=entry[1], bg=MENU_BG, fg="#999999",
                             font=(_FONT_FAMILY, 8), anchor="w", padx=12).pack(
                        fill="x", pady=(5, 1))
                    continue
                label, cmd = entry
                row = tk.Label(self, text=label, bg=MENU_BG, fg=MENU_FG,
                               font=(_FONT_FAMILY, 10), anchor="w", padx=14, pady=4,
                               cursor="hand2")
                row.pack(fill="x")
                row.bind("<Enter>", lambda e, r=row: r.configure(bg=MENU_ACTIVE_BG, fg=MENU_ACTIVE_FG))
                row.bind("<Leave>", lambda e, r=row: r.configure(bg=MENU_BG, fg=MENU_FG))
                row.bind("<Button-1>", lambda e, c=cmd: self.choose(c))
            app = self.app
            sw, sh = app.root.winfo_screenwidth(), app.root.winfo_screenheight()
            self.update_idletasks()
            if not self._hints_done:
                # 首次：映射后写 hints（此时 X 窗已物化、目标正确），撤下后重映射——
                # mutter 在每次映射时重读装饰属性，第二次映射起无标题栏
                self.wm_geometry(f"+{max(0, min(x, sw - 40))}+{max(0, min(y, sh - 40))}")
                self.deiconify()
                self.wait_visibility()
                _motif_undecorate(self)
                self.withdraw()
                self._hints_done = True
            w = max(1, self.winfo_reqwidth())
            h = max(1, self.winfo_reqheight())
            x = max(0, min(x, sw - w))
            y = max(0, min(y, sh - h))
            self.wm_geometry(f"+{x}+{y}")
            self.deiconify()
            self.wait_visibility()
            self.focus_set()
            app._menu_open = True    # P-014 同语义：菜单开着，暂停自动折叠
        except tk.TclError as e:
            # 竞态兜底：撤下收场，绝不让 TclError 逃出回调；壳保留供复用。
            # 红线修正：吞掉必须留痕（M3 验收 Bug B——pady 元组写法的 TclError 被
            # 此处静默吞掉＝「右键毫无反应」且零日志，排查多花一轮）
            _crashlog("pseudo menu show failed: %s" % e)
            self.app._menu_open = False
            try:
                self.withdraw()
            except tk.TclError:
                pass
        finally:
            self._opening = False

    def choose(self, cmd):
        self.close()
        cmd()

    def close(self):
        if self._closing:
            return
        self._closing = True
        try:
            self.grab_release()
        except tk.TclError:
            pass
        self.app._menu_open = False
        # 常驻壳只撤下不销毁（同 Windows ctx_menu 复用语义）；瞬时闭锁防
        # withdraw 引发的 FocusOut 重入，解除后可再开
        self.withdraw()
        self._closing = False


class App:
    def __init__(self, root):
        self.root = root
        self.root.report_callback_exception = self._report_cb_exc  # 回调异常落取证日志（原默认 print 到 None stderr＝静默吞掉）
        self.data = load_data()
        self.settings = self.data.setdefault("settings", {})       # 工具内开关（看门狗），随 tasks.json 持久化
        self.watchdog_enabled = bool(self.settings.get("watchdog_enabled", False))
        global _LANG
        _lang_saved = self.settings.get("ui_lang")
        _LANG = _lang_saved if _lang_saved in _STR else system_lang()   # P-025：设置优先，未设随系统 locale
        self.tasks = self.data["tasks"]
        self.collapsed = False
        self._editing = False          # 有输入框/对话框打开时暂停自动折叠
        self._outside = 0              # 指针离开窗口的轮询计数
        self._pressing = False         # 鼠标左键按住（拖动中）时暂停自动折叠/展开
        self._menu_open = False        # 右键菜单弹出中（tk_popup 模态阻塞期间），暂停自动折叠
        self._ptr_at_collapse = None   # 上次折叠时的指针位置：没挪动就不自动展开
        self.quads = []                # [{id, canvas, inner, name_lbl, ...}]
        self._view = "quads"           # "quads" 四象限 | "arch" 归档箱
        self._retextable = []          # (文案键, 静态控件) 表：apply_language 一键重刷（P-025）
        self._pending_pill_geo = False # P-024：collapse 后 geometry 收敛哨（到位即撤）
        self._add_cancel = None        # 正在打开的快速添加输入框的取消函数
        self._top_hwnd = None          # 主窗顶层 HWND（惰性解析，topmost 自愈用，P-020）
        self._band_loss_logged = False  # 带掉取证日志的每事件闩（健康拍复位，防洪）
        self._top_beat = 0             # Linux xprop 探测降频计数（_TOPMOST_CHECK_BEATS 一探，M5）
        self._tips = []                # 全部 tooltip Toplevel：映射中暂停自愈，防重申把 tooltip 盖住
        self._modal_open = False       # 模态弹窗可视锚（Linux 折叠守卫自愈的豁免条件，M3）
        self._stuck_out = 0            # 指针连续离窗拍数（守卫粘住自愈的计时器，M3）
        self.auto = tk.BooleanVar(value=self.data.get("window", {}).get("auto", True))

        global _FONT_FAMILY
        _FONT_FAMILY = pick_font_family(root)   # P-026 M1：Windows 恒 FONT（零变化）；Linux 走 families() 回退链
        self.f_title = tkfont.Font(family=_FONT_FAMILY, size=10, weight="bold")
        self.f_task = tkfont.Font(family=_FONT_FAMILY, size=10)
        self.f_done = tkfont.Font(family=_FONT_FAMILY, size=10, overstrike=1)
        self.f_small = tkfont.Font(family=_FONT_FAMILY, size=9)

        root.title(tr("app_title"))
        if IS_WINDOWS:
            root.overrideredirect(True)
        # Linux（P-027 二轮）：方案 B（单 dock 窗双态）被真机生态反噬——dock 窗兼任
        # 主窗时焦点/IME(fcitx5)/菜单全线病变，两次全桌面冻结（详见 P-027）。改方案 A：
        # 主窗=普通托管窗（MOTIF hints 去装饰；点击聚焦/IME/对话框全走标准应用路径），
        # dock 型只留给药丸（零交互面，悬停展开纯靠位置轮询）。
        # 去装饰调用在 __init__ 末尾（root.update() 物化之后）
        root.attributes("-topmost", True)
        root.attributes("-alpha", 0.94)
        root.configure(bg="#f2f3f5")
        self.pill_win = None            # Linux：药丸专用 dock Toplevel（方案 A 双窗）
        if not IS_WINDOWS:
            self.pill_win = tk.Toplevel(root)
            self.pill_win.withdraw()    # 折叠时才亮
            self._pill_dock_ok = True   # M5：dock 型成立与否（退化托管窗时 topmost 探针要接管药丸）
            try:
                self.pill_win.attributes("-type", "dock")
            except tk.TclError:
                # 非 EWMH WM（不吃 _NET_WM_WINDOW_TYPE）或 Tk 拒设：退化托管窗，置顶
                # 只剩 ABOVE 属性——落一条结构化降级记录（尸检可见），探针列表接管药丸
                self._pill_dock_ok = False
                _crashlog("pill: -type dock rejected -> managed fallback "
                          "(topmost via ABOVE only, probe takes over)")
            self.pill_win.attributes("-topmost", True)
        self._make_icon()

        self._build_header()
        self._build_body()
        self._build_arch()
        self._build_pill()
        self._build_menu()
        self._restore_pos()
        self.refresh()

        root.bind_all("<MouseWheel>", self._wheel)
        if not IS_WINDOWS:
            # X11 无 <MouseWheel>：滚轮上=<Button-4> 下=<Button-5>（P-026 M1 四小件）
            root.bind_all("<Button-4>", self._wheel)
            root.bind_all("<Button-5>", self._wheel)
        root.bind_all("<ButtonPress-1>", self._press_mark, add="+")
        root.bind_all("<ButtonRelease-1>", self._press_clear, add="+")
        root.protocol("WM_DELETE_WINDOW", self.quit)
        root.after(250, self._poll)
        self._watchdog_selfheal()
        self._out_latched = False   # 指针已真实离窗（Leave 事件闩——Linux 折叠驱动）
        self._leave_timer = None
        self._last_poll_ptr = None  # P-029：上拍 XQueryPointer 读数（新鲜度门控）
        self._stale_ticks = 0       # P-029：X 连续冻结拍数（证人触发需 ≥2）
        if not IS_WINDOWS:
            # Linux 折叠双通道（P-029 实验一定案）：①<Leave>/<Enter> 仅在 X 窗口间
            # 跨越时投递（X↔X 可信）；②光标入原生 Wayland 面（桌面/原生应用）后 X
            # 全面失明——坐标冻结、crossing 事件零投递、XI2 RawMotion 同死，该场景
            # 由 _poll 的「新鲜度门控轮询 + 内核 evdev 运动证人」兜底。
            root.bind("<Leave>", self._on_root_leave)
            root.bind("<Enter>", self._on_root_enter)
        if not IS_WINDOWS:
            root.update()               # 物化真实 X 窗（winfo_id 映射前是占位 id，P-027）
            _motif_undecorate(root)     # 方案 A 主窗去装饰（mutter 读 _MOTIF_WM_HINTS）
            # 撤下→重映射一轮：mutter 挂框时机与属性写入存在赛跑（268942 实例标题栏
            # 回归＝属性后到、框先挂上且不重算）——重映射后 mutter 重挂框必重读属性，
            # 去装饰确定性生效（M3 验收「标题栏回归」的根因：一次编辑碰撞曾把本段
            # 挤进 --smoke 分支＝正常启动永不执行）
            root.withdraw()
            root.deiconify()
        if "--smoke" in sys.argv:
            root.after(500, root.destroy)

    def _report_cb_exc(self, exc, val, tb):
        _crashlog("callback exception: " + "".join(traceback.format_exception(exc, val, tb)))

    def _watchdog_selfheal(self):
        """自愈一致性：开关开但看门狗不在（计划任务/systemd timer 被手删、换机搬运）→
        静默补注册。只在勾过看门狗时才查（默认关=零子进程开销）；失败仅落取证日志，
        绝不影响主窗。"""
        if not self.watchdog_enabled:
            return
        try:
            if not watchdog_task_registered():
                watchdog_task_enable()
                _crashlog("watchdog: task re-registered (self-heal)")
        except Exception as e:
            _crashlog(f"watchdog: self-heal failed: {e}")

    # ---------- UI 构建 ----------
    def _build_header(self):
        h = tk.Frame(self.root, bg="#2f3640", height=30)
        h.pack(side="top", fill="x")
        h.pack_propagate(False)
        self.header = h

        t = tk.Label(h, text=tr("app_title"), bg="#2f3640", fg="white", font=self.f_title)
        t.pack(side="left", padx=10)
        self._bind_drag(h)
        self._bind_drag(t)
        self._retextable.append(("app_title", t))

        for key, cmd, tip in (("btn_collapse", self.collapse, "tip_collapse"),
                              ("btn_auto", self._toggle_auto, "tip_auto"),
                              ("btn_arch", self._toggle_arch, "tip_arch"),
                              ("btn_quit", self.quit, "tip_quit")):
            b = tk.Label(h, text=tr(key), bg="#2f3640", fg="#bbbbbb",
                         font=self.f_small, padx=8, cursor="hand2")
            b.pack(side="right")
            b.bind("<Button-1>", lambda e, c=cmd: c())
            self._tip(b, lambda k=tip: tr(k))
            self._retextable.append((key, b))
            if key == "btn_auto":
                self.auto_btn = b
            elif key == "btn_arch":
                self.arch_btn = b

        self._update_auto_btn()
        h.bind("<Button-3>", lambda e: self._title_menu(e))

    def _build_body(self):
        body = tk.Frame(self.root, bg="#f2f3f5")
        body.pack(side="top", fill="both", expand=True)
        self.body = body

        for r in range(2):
            body.grid_rowconfigure(r, weight=1, uniform="q")
        for c in range(2):
            body.grid_columnconfigure(c, weight=1, uniform="q")

        for i, (qid, name, color, hint) in enumerate(QUADS):
            cell = tk.Frame(body, bg="white", bd=1, relief="solid",
                            highlightthickness=0)
            cell.grid(row=i // 2, column=i % 2, padx=4, pady=4, sticky="nsew")

            head = tk.Frame(cell, bg=color, height=24)
            head.pack(side="top", fill="x")
            head.pack_propagate(False)
            nl = tk.Label(head, text=tr(f"q{qid}"), bg=color, fg="white",
                          font=self.f_title, cursor="hand2")
            nl.pack(side="left", padx=8)
            self._tip(nl, lambda k=qid: tr(f"q{k}_hint"))
            add = tk.Label(head, text="＋", bg=color, fg="white",
                           font=self.f_title, cursor="hand2", padx=6)
            add.pack(side="right")
            add.bind("<Button-1>", lambda e, qi=i: self._add_open(qi))

            wrap = tk.Frame(cell, bg="white")
            wrap.pack(side="top", fill="both", expand=True)
            canvas = tk.Canvas(wrap, bg="white", bd=0, highlightthickness=0)
            sb = tk.Scrollbar(wrap, orient="vertical", width=8, command=canvas.yview)
            canvas.configure(yscrollcommand=sb.set)
            sb.pack(side="right", fill="y")
            canvas.pack(side="left", fill="both", expand=True)
            inner = tk.Frame(canvas, bg="white")
            canvas.create_window((0, 0), window=inner, anchor="nw", tags="inner")
            inner.bind("<Configure>",
                       lambda e, cv=canvas: cv.configure(scrollregion=cv.bbox("all")))
            canvas.bind("<Configure>",
                        lambda e, cv=canvas: cv.itemconfigure("inner", width=e.width))

            self.quads.append({"id": qid, "name": name, "color": color,
                               "hint": hint, "canvas": canvas, "inner": inner,
                               "name_lbl": nl})
        self.qmap = {q["id"]: q for q in self.quads}

    def _build_pill(self):
        # 纯数字药丸（P-017）：总数白、红区红，颜色即语义——悬停即展开挂不了 tooltip
        # 方案 A（Linux）：药丸建在独立 dock Toplevel 里，与主窗换 visibility
        parent = self.pill_win if self.pill_win is not None else self.root
        p = tk.Frame(parent, bg="#2f3640", cursor="hand2")
        # Tk 事件不会从子控件冒泡到父 Frame，标签必须各自绑定点击
        go = lambda e: self.expand()
        self.pill_total = tk.Label(p, text="", bg="#2f3640", fg="white",
                                   font=self.f_title, cursor="hand2")
        self.pill_hot = tk.Label(p, text="", bg="#2f3640", fg=PILL_HOT_FG,
                                 font=self.f_title, cursor="hand2")
        # expand+fill：红区=0 剩一行时，数字垂直居中而非堆在顶部
        self.pill_total.pack(side="top", expand=True, fill="both")
        self.pill_hot.pack(side="top", expand=True, fill="both")
        for w in (p, self.pill_total, self.pill_hot):
            w.bind("<Button-1>", go)
        # 宽度取"99+"实测值（>99 封顶显示），避免不同 DPI/字体下数字被裁掉一半
        self.pill_w = self.f_title.measure("99+") + 12
        self.pill = p
        if self.pill_win is not None:
            self.pill.pack(side="top", fill="both", expand=True)   # Linux：常驻 pill_win

    def _make_icon(self):
        # 程序内画 32px 四象限色块图标，替代 Tk 默认"羽毛"（弹窗标题栏可见）
        s = 32
        h = s // 2
        img = tk.PhotoImage(width=s, height=s)
        img.put(QUADS[0][2], to=(0, 0, h, h))
        img.put(QUADS[1][2], to=(h, 0, s, h))
        img.put(QUADS[2][2], to=(0, h, h, s))
        img.put(QUADS[3][2], to=(h, h, s, s))
        self.root.iconphoto(True, img)   # True：根窗口 + 之后所有 Toplevel 共用
        self._icon = img                 # 必须持引用，PhotoImage 被 GC 图标会丢

    def _new_menu(self, parent=None):
        # 扁平右键菜单：白底深字、悬停深底白字反色、去 3D 边框（P-016）
        return Menu(parent or self.root, tearoff=0, font=(_FONT_FAMILY, 10),
                    bg=MENU_BG, fg=MENU_FG,
                    activebackground=MENU_ACTIVE_BG,
                    activeforeground=MENU_ACTIVE_FG,
                    borderwidth=1, relief="flat", activeborderwidth=0)

    def _build_menu(self):
        if IS_WINDOWS:
            self.ctx_menu = self._new_menu()
            self.ctx_menu.add_command(label=tr("menu_toggle"), command=lambda: self.expand() if self.collapsed else self.collapse())
            self.ctx_menu.add_command(label=tr("menu_settings"), command=self._open_settings)
            self.ctx_menu.add_command(label=tr("menu_quit"), command=self.quit)
        else:
            # Linux：tk_popup 菜单 mutter/Xwayland 不映射（探针 K/P-027）——伪菜单，
            # 条目每次 show() 时以 tr() 现取，切语言自动跟随
            self.ctx_menu = None
            self.pseudo = PseudoMenu(self)

    def apply_language(self):
        # P-025：切语言重刷全部静态文案。动态站点（行菜单/空态提示/归档行）本就每次
        # 重建，refresh() 自动跟随；tooltip 惰性取词（悬停时 tr），无需处理。
        self.root.title(tr("app_title"))
        for key, w in self._retextable:
            w.configure(text=tr(key))
        if IS_WINDOWS:
            self.ctx_menu.entryconfigure(0, label=tr("menu_toggle"))
            self.ctx_menu.entryconfigure(1, label=tr("menu_settings"))
            self.ctx_menu.entryconfigure(2, label=tr("menu_quit"))
        self.refresh()

    def _open_settings(self):
        # P-014/P-016 教训同款：阻塞式弹窗用 try/finally 管 _editing，
        # 弹窗打开期间 _poll 暂停自动折叠与 topmost 重申
        if self._editing:
            return
        self._editing = True
        self._modal_open = True
        try:
            dlg = SettingsDialog(self)
            dlg.show()
            dlg.wait_window()
        finally:
            self._editing = False
            self._modal_open = False

    def _title_menu(self, event):
        if not IS_WINDOWS:
            self.pseudo.show([(tr("menu_toggle"), lambda: self.expand() if self.collapsed else self.collapse()),
                              (tr("menu_settings"), self._open_settings),
                              (tr("menu_quit"), self.quit)],
                             event.x_root, event.y_root)
            return
        self._popup(self.ctx_menu, event.x_root, event.y_root)

    def _popup(self, menu, x, y):
        # Windows 上 tk_popup 模态阻塞到菜单收起，期间 after 定时器照常运行；
        # 不暂停的话 _poll 把"指针悬在菜单上"判为已离开，右键约 750ms 后
        # 主窗缩成药丸、菜单孤零零留下（P-014）。阻塞覆盖菜单全生命周期（含级联）。
        if not IS_WINDOWS:
            # P-027（2026-12-09 真机事故）：mutter/Xwayland 下 tk_popup 菜单窗口不映射
            # （探针 K 进程内直发亦不可见，全程仅 1 可见窗），不可见抓取＝全局输入风险；
            # 且 X11 tk_popup 非阻塞，P-014 的模态假设失效、_menu_open 瞬时复位护不住轮询。
            # 菜单整体禁用至 M3 落替代机制（托管 Toplevel 伪菜单）；编辑走双击、
            # 折叠/退出走标题栏按钮，设置入口随 M3 菜单一并恢复。
            _crashlog("menu suppressed on linux (P-027)")
            return
        self._menu_open = True
        try:
            menu.tk_popup(x, y)
        finally:
            self._menu_open = False

    def _tip(self, widget, text):
        # P-027 四轮（2026-12-09 用户拍板）：tooltip 双平台整体移除。考古定案三重死刑：
        # 账本无出生记录＝非需求的惯例装饰；lbl 从未 pack＝先天残疾、全平台从未显示过
        # 文字（一直是空心白块）；Linux 侧 mutter/Xwayland 渲染损坏＋截获指针（白块咬
        # 指针、compositor 自旋成分）。本方法保留为 no-op：7 个调用点/_tips 收口/`_poll`
        # 守卫原样不动（单变量实验归因纯净），死代码清理归 M5。
        return

    # ---------- 数据 / 渲染 ----------
    def save(self):
        self.data["window"] = {"x": self._pos[0], "y": self._pos[1],
                               "auto": self.auto.get()}
        self.data["settings"] = self.settings
        self.data["tasks"] = self.tasks
        tmp = DATA_FILE + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.data, f, ensure_ascii=False, indent=1)
            os.replace(tmp, DATA_FILE)
        except OSError:
            pass

    def refresh(self):
        for qi, q in enumerate(self.quads):
            for c in q["inner"].winfo_children():
                c.destroy()
            mine = [t for t in self.tasks
                    if t["quad"] == q["id"] and not t.get("archived")]
            undone = sum(1 for t in mine if not t["done"])
            q["name_lbl"].configure(text=f"{tr('q%d' % q['id'])}  {undone and undone or ''}".strip())
            if not mine:
                tk.Label(q["inner"], text=tr("empty_hint").format(hint=tr(f"q{q['id']}_hint")),
                         bg="white", fg="#b8bdc2", font=self.f_small,
                         pady=10).pack(side="top", fill="x")
            for t in mine:
                self._make_row(qi, t)
        self._refresh_arch()
        if self.collapsed:
            self._update_pill()

    def _make_row(self, qi, task):
        row = tk.Frame(self.quads[qi]["inner"], bg="white")
        row.pack(side="top", fill="x")
        cb = tk.Checkbutton(
            row, text=task["title"], anchor="w", bg="white",
            activebackground="white", bd=0, highlightthickness=0,
            font=self.f_done if task["done"] else self.f_task,
            fg="#a6adb3" if task["done"] else "#333333",
            wraplength=280, justify="left",
            command=lambda t=task: self._toggle(t))
        cb.pack(side="left", fill="x", expand=True, padx=(6, 0), pady=1)
        cb.bind("<Double-Button-1>", lambda e, t=task: self._edit(t))
        cb.bind("<Button-3>", lambda e, t=task: self._row_menu(e, t))

    def _row_menu(self, event, task):
        if not IS_WINDOWS:
            # Linux 伪菜单（P-027）：「移动到」子菜单拍平成分组标题+条目
            items = [(tr("row_edit"), lambda: self._edit(task)),
                     ("__head__", tr("row_move"))]
            items += [(tr(f"q{qid}"), lambda q=qid: self._move(task, q))
                      for qid, _n, _c, _h in QUADS if qid != task["quad"]]
            items += [(tr("row_archive"), lambda: self._archive(task)),
                      (tr("row_delete"), lambda: self._delete(task))]
            self.pseudo.show(items, event.x_root, event.y_root)
            return
        m = self._new_menu()
        m.add_command(label=tr("row_edit"), command=lambda: self._edit(task))
        sub = self._new_menu(m)
        for qid, _name, _color, _hint in QUADS:
            if qid != task["quad"]:
                sub.add_command(label=tr(f"q{qid}"), command=lambda q=qid: self._move(task, q))
        m.add_cascade(label=tr("row_move"), menu=sub)
        m.add_separator()
        m.add_command(label=tr("row_archive"), command=lambda: self._archive(task))
        m.add_command(label=tr("row_delete"), command=lambda: self._delete(task))
        self._popup(m, event.x_root, event.y_root)

    def _toggle(self, task):
        task["done"] = not task["done"]
        self.save()
        self.refresh()

    def _edit(self, task):
        if self._editing:
            return
        self._editing = True
        self._modal_open = True
        try:
            dlg = EditDialog(self.root, tr("edit_title"), tr("edit_prompt"), task["title"])
            dlg.show()
            dlg.wait_window()      # 阻塞到弹窗关闭，期间 after 定时器照常服务
            new = dlg.result
        finally:
            self._editing = False  # 异常路径同样复位（P-014 教训同款 try/finally）
            self._modal_open = False
        if new is not None and new.strip():
            task["title"] = new.strip()
            self.save()
        self.refresh()

    def _move(self, task, quad):
        task["quad"] = quad
        self.save()
        self.refresh()

    def _delete(self, task):
        self.tasks.remove(task)
        self.save()
        self.refresh()

    # ---------- 归档 ----------
    def _archive(self, task):
        task["archived"] = True
        task["archived_at"] = datetime.now().strftime("%Y-%m-%d %H:%M")
        self.save()
        self.refresh()

    def _arch_restore(self, task):
        task["archived"] = False
        task.pop("archived_at", None)
        self.save()
        self.refresh()

    def _arch_delete(self, task):
        self.tasks.remove(task)
        self.save()
        self.refresh()

    def _arch_clear(self, e=None):
        n = sum(1 for t in self.tasks if t.get("archived"))
        if not n:
            return
        self._editing = True
        self._modal_open = True
        self.root.attributes("-topmost", False)
        ok = messagebox.askyesno(tr("clear_title"),
                                 tr("clear_confirm").format(n=n),
                                 parent=self.root)
        self.root.attributes("-topmost", True)
        self._editing = False
        self._modal_open = False
        if ok:
            self.tasks[:] = [t for t in self.tasks if not t.get("archived")]
            self.save()
            self.refresh()

    def _toggle_arch(self):
        self._view = "arch" if self._view == "quads" else "quads"
        self._apply_view()

    def _apply_view(self):
        self.body.pack_forget()
        self.body_arch.pack_forget()
        if self._view == "arch":
            self.body_arch.pack(side="top", fill="both", expand=True)
            self.arch_btn.configure(fg="#2ecc71")
        else:
            self.body.pack(side="top", fill="both", expand=True)
            self.arch_btn.configure(fg="#bbbbbb")
        self.refresh()

    def _build_arch(self):
        body = tk.Frame(self.root, bg="#f7f7f8")
        bar = tk.Frame(body, bg="#f7f7f8")
        bar.pack(side="top", fill="x")
        t1 = tk.Label(bar, text=tr("arch_title"), bg="#f7f7f8", fg="#444",
                      font=self.f_title)
        t1.pack(side="left", padx=8, pady=4)
        t2 = tk.Label(bar, text=tr("arch_help"), bg="#f7f7f8",
                      fg="#999999", font=self.f_small)
        t2.pack(side="left", padx=4)
        clr = tk.Label(bar, text=tr("arch_clear"), bg="#f7f7f8", fg="#c0392b",
                       font=self.f_small, cursor="hand2", padx=8)
        clr.pack(side="right")
        self._retextable += [("arch_title", t1), ("arch_help", t2), ("arch_clear", clr)]
        clr.bind("<Button-1>", self._arch_clear)
        wrap = tk.Frame(body, bg="white")
        wrap.pack(side="top", fill="both", expand=True, padx=4, pady=(0, 4))
        self.arch_canvas = tk.Canvas(wrap, bg="white", bd=0, highlightthickness=0)
        sb = tk.Scrollbar(wrap, orient="vertical", width=8,
                          command=self.arch_canvas.yview)
        self.arch_canvas.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.arch_canvas.pack(side="left", fill="both", expand=True)
        self.arch_inner = tk.Frame(self.arch_canvas, bg="white")
        self.arch_canvas.create_window((0, 0), window=self.arch_inner,
                                       anchor="nw", tags="inner")
        self.arch_inner.bind("<Configure>", lambda e: self.arch_canvas.configure(
            scrollregion=self.arch_canvas.bbox("all")))
        self.arch_canvas.bind("<Configure>", lambda e: self.arch_canvas.itemconfigure(
            "inner", width=e.width))
        self.body_arch = body

    def _refresh_arch(self):
        for c in self.arch_inner.winfo_children():
            c.destroy()
        items = [t for t in self.tasks if t.get("archived")]
        items.sort(key=lambda t: t.get("archived_at", ""), reverse=True)
        if not items:
            tk.Label(self.arch_inner,
                     text=tr("arch_empty"),
                     bg="white", fg="#b8bdc2", font=self.f_small,
                     pady=10).pack(side="top", fill="x")
        for t in items:
            self._make_arch_row(t)

    def _make_arch_row(self, task):
        row = tk.Frame(self.arch_inner, bg="white")
        row.pack(side="top", fill="x")
        q = self.qmap.get(task["quad"])
        tk.Label(row, text=tr(f"q{q['id']}"), bg=q["color"], fg="white",
                 font=self.f_small, padx=4).pack(side="left", padx=(6, 4), pady=3)
        lbl = tk.Label(row, text=task["title"], bg="white", fg="#555555",
                       font=self.f_task, anchor="w")
        lbl.pack(side="left", fill="x", expand=True)
        if task.get("archived_at"):
            tk.Label(row, text=task["archived_at"], bg="white", fg="#b0b6bb",
                     font=self.f_small).pack(side="right", padx=(0, 6))
        for text, cmd, color in (("✕", self._arch_delete, "#c0392b"),
                                 ("↩", self._arch_restore, "#2874a6")):
            b = tk.Label(row, text=text, bg="white", fg=color, font=self.f_small,
                         cursor="hand2", padx=5)
            b.pack(side="right")
            b.bind("<Button-1>", lambda e, c=cmd, t=task: c(t))
        lbl.bind("<Button-3>", lambda e, t=task: self._arch_menu(e, t))

    def _arch_menu(self, event, task):
        if not IS_WINDOWS:
            self.pseudo.show([(tr("arch_restore"), lambda: self._arch_restore(task)),
                              (tr("arch_delete"), lambda: self._arch_delete(task))],
                             event.x_root, event.y_root)
            return
        m = self._new_menu()
        m.add_command(label=tr("arch_restore"), command=lambda: self._arch_restore(task))
        m.add_command(label=tr("arch_delete"), command=lambda: self._arch_delete(task))
        self._popup(m, event.x_root, event.y_root)

    # ---------- 快速添加 ----------
    def _add_open(self, qi):
        if self._editing or self.collapsed:
            return
        self._editing = True
        state = {"done": False}
        q = self.quads[qi]
        ent = tk.Entry(q["inner"], font=self.f_task, bg="#fffbe8",
                       highlightthickness=1, highlightcolor=q["color"],
                       highlightbackground="#d0d4d8")
        ent.pack(side="top", fill="x", padx=6, pady=3, before=q["inner"].winfo_children()[0]
                 if q["inner"].winfo_children() else None)

        def _finish():
            self._editing = False
            self._add_cancel = None

        def commit(_=None):
            if state["done"]:
                return
            state["done"] = True
            title = ent.get().strip()
            _finish()
            ent.destroy()
            if title:
                self.tasks.append({"id": max([t["id"] for t in self.tasks], default=0) + 1,
                                   "title": title, "quad": q["id"], "done": False})
                self.save()
            self.refresh()

        def cancel(_=None):
            if state["done"]:
                return
            state["done"] = True
            _finish()
            try:
                ent.destroy()
            except tk.TclError:
                pass

        self._add_cancel = cancel

        ent.bind("<Return>", commit)
        ent.bind("<Escape>", cancel)
        ent.bind("<FocusOut>", cancel)
        ent.focus_set()
        if not IS_WINDOWS:
            self.root.focus_force()   # 同 expand：dock 窗无 X 级焦点时 Entry 收不到键盘（P-026 M2）

    # ---------- 折叠 / 展开 / 位置 ----------
    def _restore_pos(self):
        win = self.data.get("window", {})
        sw = self.root.winfo_screenwidth()
        x = win.get("x", sw - W - 20)
        y = win.get("y", 90)
        x = max(0, min(x, sw - 100))
        y = max(0, min(y, self.root.winfo_screenheight() - 100))
        self._pos = [x, y]
        self.root.geometry(f"{W}x{H}+{x}+{y}")

    def _toggle_auto(self):
        self.auto.set(not self.auto.get())
        self._update_auto_btn()
        self.save()

    def _update_auto_btn(self):
        self.auto_btn.configure(
            fg="#2ecc71" if self.auto.get() else "#777777")

    def collapse(self):
        if self.collapsed:
            return
        if self._add_cancel:          # 折叠前关掉没提交的输入框
            self._add_cancel()
        sw = self.root.winfo_screenwidth()
        w = int(self.pill_w)
        if self.pill_win is not None:
            # 方案 A（Linux）：双窗换 visibility——药丸先亮、主窗再藏，无桌面穿透闪烁
            self.pill_win.geometry(f"{w}x{PILL_H}+{sw - w}+{self._pos[1]}")  # 贴死右缘（P-017）
            self._pending_pill_geo = True   # P-024：开机路径 geometry 可能被吞，收敛哨兜底
            self.pill_win.deiconify()
            self.root.withdraw()
            _crashlog("collapse (linux)")   # P-027 取证：状态转换留痕（与 expand 对称）
        else:
            self.root.geometry(f"{w}x{PILL_H}+{sw - w}+{self._pos[1]}")  # 贴死右缘：边缘热区无限宽（P-017）
            self._pending_pill_geo = True   # P-024：这一枪 geometry 可能被吞（开机自启路径），收敛哨兜底
            self.header.pack_forget()
            self.body.pack_forget()
            self.body_arch.pack_forget()
            self.pill.pack(side="top", fill="both", expand=True)
            self.root.attributes("-alpha", 0.85)
        self.collapsed = True
        self._ptr_at_collapse = (self.root.winfo_pointerx(),
                                 self.root.winfo_pointery())
        self._update_pill()

    def expand(self):
        if not self.collapsed:
            return
        self.collapsed = False
        self._pending_pill_geo = False   # 已展开，收敛哨作废
        if self.pill_win is not None:
            # 方案 A（Linux）：主窗先亮、药丸再藏（避免桌面穿透闪烁）；内容 pack 关系不变
            self.root.deiconify()
            self.pill_win.withdraw()
        else:
            self.pill.pack_forget()
            self.header.pack(side="top", fill="x")
        self._apply_view()
        # 贴着药丸展开（屏幕右缘、同一高度），指针必然落进窗口内；
        # 若展开到别处而指针停在药丸上，会陷入"展开-折叠"死循环（P-003）
        sw = self.root.winfo_screenwidth()
        x = max(0, sw - W)   # 右缘与贴边药丸对齐，折叠/展开不横跳（P-017）
        # y 钳回屏内：药丸贴屏底时（P-023 clamp 后的合法位置）直接展开会下半出屏；
        # 窗体仍覆盖药丸区，指针必落窗内（P-003 假设不破）
        y = max(0, min(self._pos[1], self.root.winfo_screenheight() - H))
        self._pos = [x, y]
        self.root.geometry(f"{W}x{H}+{x}+{y}")
        self._out_latched = False       # 指针已回窗（Linux 事件闩复位）
        if self._leave_timer:
            self.root.after_cancel(self._leave_timer)
            self._leave_timer = None
        if IS_WINDOWS:
            self.root.attributes("-alpha", 0.94)
        else:
            self.root.focus_force()      # 托管窗标准激活兜底（点击聚焦为主路径）
            self.root.attributes("-topmost", True)   # M5：折叠隐藏期 mutter 可能丢 ABOVE，上屏瞬间重申（no-op 当健康）
            _crashlog("expand (linux)")  # P-027 取证：状态转换留痕（死亡根因协议同向）

    def _update_pill(self):
        undone = sum(1 for t in self.tasks
                     if not t["done"] and not t.get("archived"))
        hot = sum(1 for t in self.tasks if not t["done"] and t["quad"] == 1
                  and not t.get("archived"))
        # 0 也照常显示（灰白）：药丸是悬停展开的唯一入口，不能消失（P-003）
        self.pill_total.configure(text="99+" if undone > 99 else str(undone),
                                  fg="#95a5a6" if undone == 0 else "white")
        if hot:
            self.pill_hot.configure(text="99+" if hot > 99 else str(hot))
            self.pill_hot.pack(side="top", expand=True, fill="both")
        else:
            self.pill_hot.pack_forget()

    def _inside_by_coords(self, px, py):
        w = self.root.winfo_containing(px, py)
        while w is not None:
            if w is self.root:
                return True
            parent = w.winfo_parent()
            w = self.root.nametowidget(parent) if parent else None
        return False

    def _pointer_inside(self):
        return self._inside_by_coords(self.root.winfo_pointerx(),
                                      self.root.winfo_pointery())

    def _on_root_leave(self, event):
        # 真实指针离窗（事件坐标是 crossing 自带真值，不受坐标冻结影响；
        # 内部子窗间移动 inferior crossing 的坐标也新鲜，包含判定可放心放行）
        if self.collapsed:
            return
        if self._inside_by_coords(event.x_root, event.y_root):
            return
        self._out_latched = True
        if not self._leave_timer:
            self._leave_timer = self.root.after(750, self._leave_collapse)

    def _on_root_enter(self, _event):
        self._out_latched = False
        if self._leave_timer:
            self.root.after_cancel(self._leave_timer)
            self._leave_timer = None

    def _leave_collapse(self):
        self._leave_timer = None
        if not self._out_latched or self.collapsed or not self.auto.get():
            return
        if self._pressing or self._editing or self._menu_open or self._modal_open:
            # 守卫占用（弹窗/伪菜单开着）：挂起重试——守卫解除即自动完成折叠
            self._leave_timer = self.root.after(750, self._leave_collapse)
            return
        self.collapse()

    def _press_mark(self, _):
        self._pressing = True

    def _press_clear(self, _):
        self._pressing = False

    def _ensure_topmost(self):
        # topmost 自愈（P-020 + P-021 带序盲区）：①位被清（全屏覆盖/睡眠唤醒的样式降级）
        # →重申；②位在带掉（U-008：位=1 但窗口被埋进普通带，系统级转换产物，位读取
        # 看不见）→窗中心自命中检测兜底，重申前落一条取证日志（每事件闩，健康拍复位防洪）；
        # ③健康→不动。治愈走 attributes(True)——缓存态下也会真发 SetWindowPos，不带
        # 激活、不动几何；带内被置顶邻居盖住不在此列（刻意容忍，勿在此抢带顶）。
        if not IS_WINDOWS:
            self._ensure_topmost_linux()
            return
        if self._top_hwnd is None:
            hwnd = _u32.GetAncestor(self.root.winfo_id(), GA_ROOT)
            if not hwnd:
                return
            self._top_hwnd = hwnd
        try:
            if not _is_real_topmost(self._top_hwnd):
                self.root.attributes("-topmost", True)
            elif _lost_topmost_band(self._top_hwnd, self.root.winfo_rootx(),
                                    self.root.winfo_rooty(),
                                    self.root.winfo_width(), self.root.winfo_height()):
                if not self._band_loss_logged:
                    _crashlog("topmost band-loss detected (bit set, buried) -> re-assert")
                    self._band_loss_logged = True
                self.root.attributes("-topmost", True)
            else:
                self._band_loss_logged = False
        except tk.TclError:
            pass

    def _ensure_topmost_linux(self):
        # P-026 M5：Linux 检测路径——真值=xprop 外读 _NET_WM_STATE（Tk 缓存不可信），
        # dock 型药丸由 WM 保证置顶不探（Spike E），退化托管窗与主窗同探。每
        # _TOPMOST_CHECK_BEATS 拍（10s）才 fork 一次 xprop；探针失败（缺失/超时）当
        # 「判不出」放弃本拍——绝不因读不到就盲目重申（z 序副作用，P-020 教训同源）。
        # ABOVE 缺失时 attributes(True) 重申：EWMH add 已置顶态=WM 侧 no-op，健康路径零扰动。
        # 只探映射中的窗（真机实证：mutter 撤窗即删 _NET_WM_STATE 属性，探撤下窗=
        # 恒空集=伪自愈）；隐藏期丢的 ABOVE 由 expand() 上屏瞬间重申兜住。
        self._top_beat = (self._top_beat + 1) % _TOPMOST_CHECK_BEATS
        if self._top_beat:
            return
        targets = [("root", self.root)]
        if (self.pill_win is not None and not self._pill_dock_ok
                and self.pill_win.winfo_ismapped()):
            targets.append(("pill", self.pill_win))
        healed = []
        for name, win in targets:
            if not win.winfo_ismapped():
                continue
            try:
                states = _linux_wm_states(win.winfo_id())
                if states is not None and "_NET_WM_STATE_ABOVE" not in states:
                    win.attributes("-topmost", True)
                    healed.append(name)
            except tk.TclError:
                continue
        if healed:
            if not self._band_loss_logged:
                _crashlog("topmost state-loss detected (xprop): %s -> re-assert"
                          % ",".join(healed))
                self._band_loss_logged = True
        else:
            self._band_loss_logged = False

    def _clamp_into_screen(self):
        # 越界自愈（dq U-006 方案 B 同机制）：RDP 换客户端/重连、竖横屏切换导致
        # 会话分辨率变化后，按旧屏宽算出的窗口坐标整体滞留屏外（2026-11-20 用户
        # 实测：多机 RDP 场景药丸消失于屏外）。屏宽用实时值（Tk 随会话自动跟上）；
        # 全串 geometry 重发——dq 在册教训：紧跟 geometry 请求的首 call 可能被吞，
        # 自愈收敛式（越界持续为真则每 250ms 重发），实测第二拍必落地。
        # P-026 M5：Linux 折叠态可见面=pill_win（root 已藏起），钳制目标随可见窗走，
        # y 记忆同步后展开不跳高；Windows 单窗同体，原路径零变化。
        if not IS_WINDOWS and self.collapsed and self.pill_win is not None:
            sw = self.root.winfo_screenwidth()
            sh = self.root.winfo_screenheight()
            w = self.pill_win.winfo_width()
            h = self.pill_win.winfo_height()
            x = self.pill_win.winfo_x()
            y = self.pill_win.winfo_y()
            if x < 0 or y < 0 or x + w > sw or y + h > sh:
                nx, ny = _clamp_xy(x, y, w, h, sw, sh)
                self.pill_win.geometry(f"{w}x{h}+{nx}+{ny}")
                self._pos[1] = ny
            return
        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        w = self.root.winfo_width()
        h = self.root.winfo_height()
        x = self.root.winfo_x()
        y = self.root.winfo_y()
        if x < 0 or y < 0 or x + w > sw or y + h > sh:
            nx, ny = _clamp_xy(x, y, w, h, sw, sh)
            self.root.geometry(f"{w}x{h}+{nx}+{ny}")
            if self.collapsed:
                self._pos[1] = ny       # 药丸 y 记忆同步：展开后不跳高
            else:
                self._pos = [nx, ny]

    def _converge_pill_geo(self):
        # P-024 开机大药丸：--collapsed 自启（含看门狗 --revived 复活）在 mainloop 前
        # 连发两枪 geometry（_restore_pos 全窗 → collapse 药丸），开机时段（会话/桌面
        # 尚未就绪）第二枪可能被系统吞掉——窗口滞留 680x440 全窗尺寸、只剩药丸内容。
        # 探针实测会话中途手动 --collapsed 不复现，属开机窗口期特有；对策与 P-023 clamp
        # 同款收敛式：不到位就整串重发（250ms 一拍），到位即撤哨，健康路径零扰动。
        w = int(self.pill_w)
        if self.pill_win is not None:
            # 方案 A（Linux）：收敛目标=pill_win（root 已藏起）
            if (self.pill_win.winfo_width() == w
                    and self.pill_win.winfo_height() == PILL_H):
                self._pending_pill_geo = False
                return
            sw = self.root.winfo_screenwidth()
            self.pill_win.geometry(f"{w}x{PILL_H}+{sw - w}+{self._pos[1]}")
            return
        if self.root.winfo_width() == w and self.root.winfo_height() == PILL_H:
            self._pending_pill_geo = False
            return
        sw = self.root.winfo_screenwidth()
        self.root.geometry(f"{w}x{PILL_H}+{sw - w}+{self._pos[1]}")

    def _poll(self):
        # 心跳先重挂（P-029 教训：回调异常若发生在重挂之前＝整条轮询链死亡——
        # 悬停展开/证人/折叠全灭而点击路径存活，正是「点击才展开、永不折回」的根因）
        self.root.after(250, self._poll)
        # P-027/M3 折叠守卫自愈（Linux 丢事件环境的机制无关兜底，Windows 零改动）：
        # 指针连续离窗 10s 取证一行「哪个守卫粘住了」、12s 强制放行。真实拖拽/弹窗
        # 交互中指针必在窗或弹窗上（inside=True 归零计时），永不误触发；_modal_open
        # 豁免模态弹窗场景。菜单旗标另以伪菜单实际映射状态实时纠偏。
        if IS_LINUX:
            if self._menu_open and self.pseudo is not None \
                    and not self.pseudo.winfo_ismapped():
                self._menu_open = False
            if not self._pointer_inside():
                self._stuck_out += 1
                stuck = self._pressing or self._editing or self._menu_open
                if stuck and not self._modal_open:
                    if self._stuck_out == 40:
                        _crashlog("no-collapse: guards stuck pressing=%s editing=%s "
                                  "menu_open=%s" % (self._pressing, self._editing,
                                                    self._menu_open))
                    if self._stuck_out >= 48:
                        _crashlog("no-collapse: guards force-released")
                        self._pressing = False
                        self._editing = False
                        if self._add_cancel:
                            self._add_cancel()
                        self._menu_open = False
                        self._stuck_out = 0
                elif self._stuck_out >= 60:
                    self._stuck_out = 0
            else:
                self._stuck_out = 0
        # topmost 重申有 z 序副作用（主窗插回 topmost 带顶），拖动/对话框/右键菜单期间
        # 跳过，tooltip 映射中也跳过——否则会把 tooltip 压到主窗之下（deepl-quick P-016 同款教训）。
        # clamp/P-024 收敛哨同样动几何，不碰交互中的窗口，共用同一守卫块。
        if not self._pressing and not self._editing and not self._menu_open \
                and not any(t.winfo_ismapped() for t in self._tips):
            if self.collapsed and self._pending_pill_geo:
                self._converge_pill_geo()
            self._ensure_topmost()
            self._clamp_into_screen()
        if self.auto.get() and not self._menu_open and not self._editing and not self._pressing:
            inside = self._pointer_inside()
            if inside:
                self._outside = 0
                if self.collapsed and self._ptr_at_collapse != (
                        self.root.winfo_pointerx(), self.root.winfo_pointery()):
                    # 指针自上次折叠后挪动过才算"悬停"：
                    # 鼠标停在药丸位置不动时保持收起，避免弹跳循环
                    self.expand()
            elif not IS_LINUX:
                # Windows：坐标轮询折叠（可靠，指针坐标恒新鲜）
                self._outside += 1
                if self._outside >= 3 and not self.collapsed:  # 约 750ms 后折叠
                    self._outside = 0
                    self.collapse()
            if IS_LINUX:
                # P-029 冻结环境折叠决策（实验一定案：光标入原生 Wayland 面后 X 全面
                # 失明——坐标冻结/事件零投递/XI2 RawMotion 同死）。真相仅剩两路：
                # ①读数有变化=fresh，X 真看见了运动，轮询语义可信（离窗 3 拍折叠）；
                # ②evdev 证人见轴运动而 X 冻结满 2 拍 ⇒ 指针在原生面上 ⇒ 必不在本窗。
                # 闲置（无 fresh 无 motion）永不折叠——语义与 Windows 对齐。
                px, py = self.root.winfo_pointerx(), self.root.winfo_pointery()
                fresh = (self._last_poll_ptr is not None
                         and (px, py) != self._last_poll_ptr)
                self._last_poll_ptr = (px, py)
                motion = _evdev_motion()
                if fresh:
                    self._stale_ticks = 0
                else:
                    self._stale_ticks += 1
                if fresh and not inside:
                    self._outside += 1      # 与 Windows 轮询计数同拍语义
                verdict = ("" if self.collapsed
                           else _linux_fold_decision(fresh, inside, motion,
                                                     self._stale_ticks,
                                                     self._outside))
                if verdict == "fresh":
                    self._outside = 0
                    _crashlog("fold: poll fresh-outside (linux)")
                    self.collapse()
                elif verdict == "witness":
                    self._stale_ticks = 0
                    _crashlog("fold: evdev motion-while-frozen (linux)")
                    self.collapse()

    def _bind_drag(self, widget):
        widget.bind("<Button-1>", self._drag_start)
        widget.bind("<B1-Motion>", self._drag_move)
        widget.bind("<ButtonRelease-1>", self._drag_end)

    def _drag_start(self, e):
        self._dx = e.x_root - self.root.winfo_x()
        self._dy = e.y_root - self.root.winfo_y()

    def _drag_move(self, e):
        x = max(0, min(e.x_root - self._dx,
                       self.root.winfo_screenwidth() - 60))
        y = max(0, e.y_root - self._dy)
        if not self.collapsed:
            self._pos = [x, y]
        self.root.geometry(f"+{x}+{y}")

    def _drag_end(self, e):
        if not self.collapsed:
            self.save()

    def _wheel(self, e):
        w = self.root.winfo_containing(e.x_root, e.y_root)
        target = None
        areas = [(q["canvas"], q["inner"]) for q in self.quads] + \
                [(self.arch_canvas, self.arch_inner)]
        while w is not None and target is None:
            for cv, inner in areas:
                if w is cv or w is inner:
                    target = cv
                    break
            parent = w.winfo_parent()
            w = self.root.nametowidget(parent) if parent else None
        if target is not None:
            target.yview_scroll(_wheel_steps(getattr(e, "delta", 0),
                                             getattr(e, "num", 0)) * 3, "units")

    def quit(self):
        self.save()
        self.root.destroy()


# ---------------------------------------------------------------- 自检（P-006 纪律：数据/注册表/计划任务全走临时目录与 scratch，绝不碰真实件）

def run_smoke():
    global DATA_FILE, CRASH_LOG
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")   # CI 管道 locale 编码防崩（dq P-014 教训前置）
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    tmp = tempfile.mkdtemp(prefix="qt_smoke_")
    real_data = DATA_FILE
    real_crash = CRASH_LOG                    # 平台缝检查要用原始落点（重定向前捕获）
    DATA_FILE = os.path.join(tmp, "tasks.json")
    CRASH_LOG = os.path.join(tmp, "qt_exit.log")

    results = []

    def check(name, cond):
        results.append((name, bool(cond)))

    # 0 真实数据保护基线：全文自检前后哈希一致
    try:
        with open(real_data, "rb") as f:
            h0 = f.read()
    except OSError:
        h0 = None

    # 1 数据文件损坏兜底
    with open(DATA_FILE, "w", encoding="utf-8") as f:
        f.write("{broken json")
    d = load_data()
    check("corrupt data recover", d == {"window": {}, "tasks": []}
          and os.path.exists(DATA_FILE + ".corrupt"))

    # 2 取证日志（pid/版本逐行）
    _crashlog("smoke entry test")
    _crashlog("FATAL: smoke traceback test")
    with open(CRASH_LOG, encoding="utf-8") as f:
        lines = f.read().strip().splitlines()
    check("crashlog pid/version", len(lines) == 2 and f"pid={os.getpid()}" in lines[0]
          and f"v{APP_VERSION}" in lines[0] and "FATAL:" in lines[1])

    # 3 开机自启：命令形状 + scratch 键 roundtrip（绝不碰真实 Run 键；winreg 直用段
    # 仅 Windows——M5 双平台改造工单①随 M4 验证需求拉前处理）
    if IS_WINDOWS:
        cmd = _autostart_cmd()
        check("autostart cmd shape", cmd.startswith('"') and cmd.endswith('" --collapsed')
              and '" "' in cmd and ".pyw" in cmd and "pythonw" in cmd.lower())
        scratch = r"Software\quad_todo_smoke_test"
        try:
            check("autostart initial off", not autostart_enabled(scratch))
            autostart_enable(scratch)
            check("autostart enable", autostart_enabled(scratch))
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, scratch, 0, winreg.KEY_READ) as k:
                stored = winreg.QueryValueEx(k, AUTOSTART_NAME)[0]
            check("autostart stored cmd", stored == cmd)
            autostart_enable(scratch)                     # upsert（文件移动后重存自愈）
            check("autostart upsert", autostart_enabled(scratch))
            autostart_disable(scratch)
            check("autostart disable", not autostart_enabled(scratch))
            autostart_disable(scratch)                    # 幂等：键值已删，静默成功
            check("autostart disable idempotent", not autostart_enabled(scratch))
        finally:
            try:
                winreg.DeleteKey(winreg.HKEY_CURRENT_USER, scratch)
            except OSError:
                pass

    # 4 单实例互斥 + 看门狗判活（scratch 名 + smoke 临时目录作锁件落点，不与真实
    # 运行实例冲突；Linux 侧此处即 flock 行为的进程级双开预演）
    mname = f"quad_todo_smoke_{os.getpid()}"
    check("mutex first", acquire_single_instance(mname, tmp) is True)
    check("mutex second", acquire_single_instance(mname, tmp) is False)
    m2 = f"quad_todo_smoke_alive_{os.getpid()}"
    check("alive none", _instance_alive(m2, tmp) is False)
    check("alive held", (acquire_single_instance(m2, tmp), _instance_alive(m2, tmp))[1] is True)

    # 5 看门狗复活判据纯函数（6 态）
    check("revive no-log", wd_should_revive(None) is True)
    check("revive clean", wd_should_revive(f"[2026-11-20 10:00:00 pid=1] v{APP_VERSION} exit: clean (mainloop returned)") is False)
    check("revive startup", wd_should_revive(f"[2026-11-20 10:00:00 pid=1] v{APP_VERSION} startup") is True)
    check("revive fatal", wd_should_revive(f"[2026-11-20 10:00:00 pid=1] v{APP_VERSION} FATAL: traceback") is True)
    check("revive mutex", wd_should_revive(f"[2026-11-20 10:00:00 pid=1] v{APP_VERSION} exit: mutex busy") is True)
    check("revive revived", wd_should_revive(f"[2026-11-20 10:00:00 pid=1] v{APP_VERSION} startup (revived)") is True)

    # 6 判据读取：末条应用行（跳过 wd-check 审计行）/ 空日志 / 缺日志
    with open(CRASH_LOG, "w", encoding="utf-8") as f:
        f.write("[1] app line A\n[2] wd-check: alive\n[3] wd-check: skip\n")
    check("tail skips audit", _log_tail_app_line() == "[1] app line A")
    with open(CRASH_LOG, "w", encoding="utf-8") as f:
        f.write("   \n")
    check("tail empty", _log_tail_app_line() is None)
    check("tail missing", _log_tail_app_line(os.path.join(tmp, "no_such.log")) is None)

    # 7 计划任务 XML：动作形状 / 触发器武装与裸版 / 良构
    xml_arm = _watchdog_task_xml(start="2030-01-01T00:00:00", arm_triggers=True)
    xml_bare = _watchdog_task_xml(start="2030-01-01T00:00:00", arm_triggers=False)
    check("wd xml action", "--watchdog-check" in xml_bare and "InteractiveToken" in xml_bare
          and "quad_todo" in xml_bare and "<Command>" in xml_bare)
    check("wd xml triggers armed", f"PT{WATCHDOG_INTERVAL_MIN}M" in xml_arm
          and "EventID=507" in xml_arm and "&lt;QueryList&gt;" in xml_arm)
    check("wd xml triggers bare", "<TimeTrigger>" not in xml_bare and "<EventTrigger>" not in xml_bare)
    import xml.etree.ElementTree as ET
    try:
        ET.fromstring(xml_arm)
        ET.fromstring(xml_bare)
        wf = True
    except ET.ParseError:
        wf = False
    check("wd xml wellformed", wf)

    # 8 schtasks roundtrip（scratch 平铺任务名、不武装触发器——自检零副作用，绝不触碰
    # 真实任务；仅 Windows：Linux 侧单元名固定，roundtrip 会碰真件，交给真机验收段）
    if IS_WINDOWS:
        scratch_task = r"\quad_todo_smoke_watchdog"
        try:
            check("wd task initial absent", not watchdog_task_registered(scratch_task))
            watchdog_task_enable(scratch_task, arm_triggers=False)
            check("wd task created", watchdog_task_registered(scratch_task))
            watchdog_task_enable(scratch_task, arm_triggers=False)
            check("wd task upsert", watchdog_task_registered(scratch_task))
        finally:
            watchdog_task_disable(scratch_task)
        check("wd task removed", not watchdog_task_registered(scratch_task))
        watchdog_task_disable(scratch_task)
        check("wd task disable idempotent", not watchdog_task_registered(scratch_task))

    # 9 topmost 检测纯函数：非法句柄契约
    check("real topmost invalid hwnd", _is_real_topmost(0) is False and _is_real_topmost(None) is False)
    check("band-loss invalid hwnd", _lost_topmost_band(0, 10, 10, 38, 64) is False
          and _lost_topmost_band(None, 10, 10, 38, 64) is False)

    # 11 越界夹回纯函数（P-023：RDP 分辨率变化自愈，dq 同款 4 边界）
    check("clamp inside stays", _clamp_xy(100, 100, 400, 600, 1920, 1080) == (100, 100))
    check("clamp right/bottom edge", _clamp_xy(5000, 800, 400, 600, 1920, 1080) == (1520, 480))
    check("clamp negative", _clamp_xy(-50, -20, 400, 600, 1920, 1080) == (0, 0))
    check("clamp oversized window", _clamp_xy(100, 100, 2000, 1200, 1920, 1080) == (0, 0))

    # 12 P-025 文案与演示实例纯函数
    check("STR key parity zh/en", set(_STR["zh"]) == set(_STR["en"]))
    check("tr fallback unknown key", tr("__no_such_key__") == "__no_such_key__")
    check("detect lang zh", detect_lang_code(0x0804) == "zh" and detect_lang_code(0x0404) == "zh")
    check("detect lang en", detect_lang_code(0x0409) == "en" and detect_lang_code(0x0407) == "en"
          and detect_lang_code(0x0000) == "en")
    check("parse --data", parse_data_arg(["x", "--data", "p.json"]) == "p.json"
          and parse_data_arg(["--collapsed", "--data", "d.json"]) == "d.json")
    check("parse --data absent", parse_data_arg(["--collapsed"]) is None
          and parse_data_arg(["--data"]) is None)
    check("demo mutex stable+distinct", demo_mutex_name(DATA_FILE) == demo_mutex_name(DATA_FILE)
          and demo_mutex_name(DATA_FILE) != demo_mutex_name(DATA_FILE + ".demo")
          and demo_mutex_name(DATA_FILE).startswith("quad_todo_demo_"))

    # 14 P-026 M1 平台骨架与四小件（Windows 上验证骨架零变化 + 纯逻辑；Linux 分支断言随平台自切换）
    check("platform flags xor", IS_WINDOWS != IS_LINUX)
    check("winreg import guarded", ("winreg" in sys.modules) == IS_WINDOWS)
    check("wheel steps win semantics",
          _wheel_steps(120, "??") == -1 and _wheel_steps(-120, "??") == 1
          and _wheel_steps(-240, "??") == 2 and _wheel_steps(240, "??") == -2
          and _wheel_steps(0, "??") == 0)                    # -delta//120 原语义保真（含非整除/大步长）
    check("wheel steps x11 buttons", _wheel_steps(0, 4) == -1 and _wheel_steps(0, 5) == 1
          and _wheel_steps(120, 5) == 1)                     # X11 分支优先于 delta
    check("font fallback chain",
          _first_present(set(), FONT_FALLBACK_LINUX, FONT) == FONT
          and _first_present({"WenQuanYi Zen Hei"}, FONT_FALLBACK_LINUX, FONT) == "WenQuanYi Zen Hei"
          and _first_present({"Noto Sans CJK SC", "WenQuanYi Zen Hei"},
                             FONT_FALLBACK_LINUX, FONT) == "Noto Sans CJK SC")
    check("tk install cmd by distro",
          tk_install_cmd("ubuntu") == "sudo apt install python3-tk"
          and tk_install_cmd("linuxmint") == "sudo apt install python3-tk"
          and tk_install_cmd("fedora") == "sudo dnf install python3-tkinter"
          and tk_install_cmd("rocky") == "sudo dnf install python3-tkinter"
          and tk_install_cmd("arch") == "sudo pacman -S tk"
          and tk_install_cmd("opensuse-leap") == "sudo zypper install python3-tk"
          and tk_install_cmd("gentoo") is None
          and tk_install_cmd("") is None and tk_install_cmd(None) is None
          and tk_install_cmd("Ubuntu") == "sudo apt install python3-tk")   # 大小写不敏感
    check("os-release id parse",
          _os_release_id('NAME="Ubuntu"\nID=ubuntu\nID_LIKE=debian\n') == "ubuntu"
          and _os_release_id('ID="arch"\n') == "arch"
          and _os_release_id("NAME=Foo\n") is None
          and _os_release_id("") is None)
    check("xdg autostart content shape",
          _xdg_autostart_content("/usr/bin/python3", "/opt/q/quad_todo.pyw")
          == '[Desktop Entry]\nType=Application\nName=QuadTodo\n'
             'Exec="/usr/bin/python3" "/opt/q/quad_todo.pyw" --collapsed\n'
             'Terminal=false\nStartupNotify=false\n')
    check("lang from env",
          _lang_from_env("zh_CN.UTF-8") == "zh" and _lang_from_env("zh_TW") == "zh"
          and _lang_from_env("en_US.UTF-8") == "en" and _lang_from_env("C") == "en"
          and _lang_from_env("C.UTF-8") == "en" and _lang_from_env("") == "en"
          and _lang_from_env(None) == "en")
    check("system_lang sane", system_lang() in ("zh", "en"))
    check("crashlog platform seam",
          (os.path.join(tempfile.gettempdir(), "") in real_crash) if IS_WINDOWS
          else ("quad-todo" in real_crash and "/tmp" not in real_crash))
    check("tk missing message has hint", "python3-tk" in _tk_missing_message())

    class _StubSelf:
        _menu_open = False

    class _FakeMenu:
        def __init__(self):
            self.calls = []

        def tk_popup(self, x, y):
            self.calls.append("popup")

        def grab_release(self):
            self.calls.append("release")

    stub = _StubSelf()
    fake = _FakeMenu()
    App._popup(stub, fake, 10, 20)
    check("popup platform seam",
          fake.calls == (["popup"] if IS_WINDOWS else [])   # P-027：Linux 侧整体禁用
          and stub._menu_open is False)

    # 10 UI 冒烟：临时数据构造 App，验证真实 tasks.json 未触碰；
    # 顺带单测 P-024 收敛哨（吞枪→重发 / 到位→撤哨 / expand→撤哨）
    import hashlib
    import re
    h_before = hashlib.sha256(h0).hexdigest() if h0 is not None else "(absent)"
    root = tk.Tk()
    app = App(root)
    sent = []
    # P-024 收敛目标随双窗机制走（M5 工单②：Linux=方案 A 的 pill_win，Windows=root）
    if IS_WINDOWS:
        tgt = root
        orig_geo = root.geometry
        root.geometry = lambda s=None: (sent.append(s), orig_geo(s))[1] if s is not None else orig_geo()
    else:
        tgt = app.pill_win
        orig_geo = app.pill_win.geometry
        app.pill_win.geometry = lambda s=None: (sent.append(s), orig_geo(s))[1] if s is not None else orig_geo()
    app.collapse()                       # 真实 collapse 路径（哨已在），模拟「吞枪」：宽度停在全窗
    tgt.winfo_width = lambda: W
    tgt.winfo_height = lambda: H
    app._converge_pill_geo()
    expect_geo = f"{int(app.pill_w)}x{PILL_H}+{root.winfo_screenwidth() - int(app.pill_w)}+{app._pos[1]}"
    check("P-024 resend on mismatch", len(sent) == 2 and sent[-1] == expect_geo
          and app._pending_pill_geo is True)          # 未到位：哨保持，下一拍再试
    tgt.winfo_width = lambda: int(app.pill_w)
    tgt.winfo_height = lambda: PILL_H
    app._converge_pill_geo()
    check("P-024 clears on converged", app._pending_pill_geo is False and len(sent) == 2)
    app._pending_pill_geo = True
    app.expand()
    check("P-024 expand disarms", app._pending_pill_geo is False)
    root.destroy()
    try:
        with open(real_data, "rb") as f:
            h_after = hashlib.sha256(f.read()).hexdigest()
    except OSError:
        h_after = "(absent)"
    check("real tasks.json untouched", h_before == h_after)

    # 13 EN 无 CJK 残留审计（P-025）：ui_lang=en 演示数据构造第二个 App，遍历全部控件/
    # 菜单条目/tooltip/标题；设置与编辑弹窗构造即审（不 show、不闪窗）。语言勾选框文案
    # "English UI（界面显示英文）" 中英同文，豁免。
    with open(DATA_FILE, "w", encoding="utf-8") as f:
        json.dump({"window": {},
                   "settings": {"ui_lang": "en", "watchdog_enabled": False},
                   "tasks": []}, f)
    cjk = re.compile(r"[\u4e00-\u9fff]")
    root2 = tk.Tk()
    app2 = App(root2)
    texts = []

    def walk(w):
        if isinstance(w, (tk.Label, tk.Checkbutton, tk.Button)):
            texts.append(str(w.cget("text")))
        elif isinstance(w, Menu):
            try:
                for i in range(w.index("end") + 1):
                    if w.type(i) != "separator":
                        texts.append(str(w.entrycget(i, "label")))
            except tk.TclError:
                pass
        for c in w.winfo_children():
            walk(c)

    walk(root2)
    texts.append(root2.title())
    dlg_s = SettingsDialog(app2)
    walk(dlg_s)
    texts.append(dlg_s.title())
    dlg_e = EditDialog(root2, tr("edit_title"), tr("edit_prompt"), "x")
    walk(dlg_e)
    texts.append(dlg_e.title())
    dlg_s.destroy()
    dlg_e.destroy()
    root2.destroy()
    exempt = {tr("set_lang")}
    check("EN audit no CJK residue", len(texts) > 20
          and not any(cjk.search(t) for t in texts if t and t not in exempt))
    globals()["_LANG"] = "zh"            # 还原，不影响同进程后续断言

    # P-029 Linux 折叠决策真值表（冻结环境：fresh=读数变化 / motion=evdev 轴运动）
    _d = _linux_fold_decision
    check("fold: fresh-outside x3 collapses", _d(True, False, False, 0, 3) == "fresh")
    check("fold: fresh-outside x2 waits", _d(True, False, False, 0, 2) == "")
    check("fold: fresh-inside never collapses", _d(True, True, False, 0, 5) == "")
    check("fold: witness fires at stale2+motion", _d(False, True, True, 2, 0) == "witness")
    check("fold: witness needs 2 stale ticks", _d(False, True, True, 1, 0) == "")
    check("fold: idle frozen waits", _d(False, True, False, 9, 0) == "")
    check("fold: fresh outranks witness", _d(True, False, True, 0, 1) == "")
    check("fold: evdev struct 24B", struct.calcsize("=2QHHi") == 24)
    check("evdev parse REL motion", _evdev_data_has_motion(
        struct.pack("=2QHHi", 0, 0, 2, 0, 5)))
    check("evdev parse EV_KEY ignored", not _evdev_data_has_motion(
        struct.pack("=2QHHi", 0, 0, 1, 30, 5)))
    check("evdev parse REL_WHEEL ignored", not _evdev_data_has_motion(
        struct.pack("=2QHHi", 0, 0, 2, 8, 1)))
    check("evdev parse partial buffer safe", not _evdev_data_has_motion(
        struct.pack("=2QHHi", 0, 0, 2, 0, 5)[:-3]))

    # 16 P-026 M4 flock 互斥 + systemd 看门狗单元（纯函数跨平台；flock 行为断言仅 Linux）
    check("flock lock path", _flock_lock_path("quad_todo_singleton", "/run/user/1000").replace("\\", "/")
          == "/run/user/1000/quad_todo_singleton.lock"
          and _flock_lock_path("quad_todo_demo_abc123", "/run/u").replace("\\", "/")
          == "/run/u/quad_todo_demo_abc123.lock")          # os.path.join 分隔符随平台，断言归一化比对
    svc = _wd_service_unit("/usr/bin/python3", "/home/u/qt/quad_todo.pyw",
                           "/home/u/.local/state/quad-todo/session.env")
    check("wd service unit shape", svc.startswith("[Unit]")
          and 'ExecStart="/usr/bin/python3" "/home/u/qt/quad_todo.pyw" --watchdog-check' in svc
          and "Type=oneshot" in svc
          and "EnvironmentFile=-/home/u/.local/state/quad-todo/session.env" in svc
          and "KillMode=none" in svc)
    tim = _wd_timer_unit(WATCHDOG_INTERVAL_MIN)
    check("wd timer unit shape", tim.startswith("[Unit]")
          and f"OnBootSec={WATCHDOG_INTERVAL_MIN}min" in tim
          and f"OnUnitActiveSec={WATCHDOG_INTERVAL_MIN}min" in tim
          and "WantedBy=timers.target" in tim)
    check("session env snapshot pure", _session_env_content({}) == ""
          and _session_env_content({"DISPLAY": ":0", "IGNORED": "x", "XAUTHORITY": "/x/.mutter"})
              == "DISPLAY=:0\nXAUTHORITY=/x/.mutter\n")
    if IS_LINUX:
        # flock 行为断言（Windows 无 fcntl）：全走 scratch 名 + 仿真 runtime 目录，
        # 绝不触碰生产锁件；占用/开放失败两条 fail 语义都要实测
        rt = os.path.join(tmp, "runtime")
        os.makedirs(rt, exist_ok=True)
        m3 = f"quad_todo_smoke_flock_{os.getpid()}"
        check("flock first", acquire_single_instance(m3, rt) is True)
        check("flock second busy", acquire_single_instance(m3, rt) is False)
        check("flock alive held", _instance_alive(m3, rt) is True)
        check("flock alive fresh", _instance_alive(m3 + "_x", rt) is False)
        check("flock file persists (no unlink)", os.path.exists(_flock_lock_path(m3, rt)))
        rt_ro = os.path.join(tmp, "runtime_ro")
        os.makedirs(rt_ro, exist_ok=True)
        os.chmod(rt_ro, 0o500)                       # 锁件开不出：acquire fail-open / alive fail-closed
        m4 = f"quad_todo_smoke_flockro_{os.getpid()}"
        check("flock open-fail fail-open", acquire_single_instance(m4, rt_ro) is True)
        check("flock open-fail fail-closed alive", _instance_alive(m4, rt_ro) is True)
        os.chmod(rt_ro, 0o700)

    # 17 P-026 M5 Linux topmost 真值解析（纯函数跨平台；xprop 探针在缺位平台优雅 None）
    check("net-wm-state parse two atoms", _parse_net_wm_state(
        "_NET_WM_STATE(ATOM) = _NET_WM_STATE_ABOVE, _NET_WM_STATE_SKIP_TASKBAR\n")
        == frozenset({"_NET_WM_STATE_ABOVE", "_NET_WM_STATE_SKIP_TASKBAR"}))
    check("net-wm-state parse empty/notfound",
          _parse_net_wm_state("_NET_WM_STATE(ATOM) =\n") == frozenset()
          and _parse_net_wm_state("_NET_WM_STATE:  not found.\n") == frozenset()
          and _parse_net_wm_state("") == frozenset()
          and _parse_net_wm_state("WM_STATE(ATOM) = _NET_WM_STATE_ABOVE\n") == frozenset())
    check("linux wm states probe fail-safe", _linux_wm_states(0x1) is None)

    passed = sum(1 for _n, ok in results if ok)
    for name, ok in results:
        print(f"  {'PASS' if ok else 'FAIL'}  {name}")
    print(f"QuadTodo smoke: {passed}/{len(results)} passed (数据目录: {tmp})")
    return 0 if passed == len(results) else 1


def main():
    if "--watchdog-check" in sys.argv:      # 短命检查模式：不写 startup 行（会污染末行判据）
        sys.exit(run_watchdog_check())
    data_path = parse_data_arg(sys.argv)
    mutex_name = SINGLE_INSTANCE_MUTEX
    if data_path:
        # 演示实例（测试/截图，P-006 数据隔离纪律）：数据文件、取证日志、互斥三件全部
        # 隔离到自己的命名空间，绝不触碰真实 tasks.json / qt_exit.log / 生产互斥。
        global DATA_FILE, CRASH_LOG
        DATA_FILE = os.path.abspath(data_path)
        CRASH_LOG = DATA_FILE + ".exit.log"
        mutex_name = demo_mutex_name(DATA_FILE)
    _crashlog("startup (revived)" if "--revived" in sys.argv else "startup")
    if not acquire_single_instance(mutex_name):
        _crashlog("exit: mutex busy (another instance already running)")
        return                   # 已有实例在跑（自启的那枚药丸就在右缘）——静默退出
    if not IS_WINDOWS:
        _write_session_env()     # M4：systemd 看门狗复活实例的环境注入源（有显示环境才写）
    try:
        root = tk.Tk()
        app = App(root)
        if "--collapsed" in sys.argv:
            root.update_idletasks()   # 先让 _restore_pos 的 geometry 落地，折叠取到的位置才真实
            app.collapse()            # 登录启动直接呈药丸态（手动双击不带此参数、仍开完整窗）
        root.mainloop()
        _crashlog("exit: clean (mainloop returned)")   # 用户主动退出（✕ / 右键菜单）走这里
    except Exception:
        _crashlog("FATAL: " + traceback.format_exc())
        raise


if __name__ == "__main__":
    if "--smoke" in sys.argv:
        sys.exit(run_smoke())
    main()
