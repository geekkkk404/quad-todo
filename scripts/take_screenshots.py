"""QuadTodo 双语宣发截图工具（维护者 dev 专用，零第三方依赖 + PowerShell 截屏）。
用法：python scripts\\take_screenshots.py
输出：assets/shot-{main,archive,edit,settings,pill}-{zh,en}.png
纪律（P-006）：演示数据全部临时目录，绝不触碰真实 tasks.json；in-process 驱动不经
main()，互斥/自启/看门狗全部零触碰，正在运行的生产实例不受任何影响。
摆拍稳定性（首版实测三坑）：①auto 默认开，pump 750ms 恰好触发自动折叠拍空——全程
auto.set(False)；②_poll 的 topmost 重申在主窗/弹窗间抢带顶造成遮挡错位——摆拍期间置
_menu_open 哨令整条 poll 停机（app 自己的交互暂停机制）；③alpha 0.94 半透明把底层
桌面渗进截图——摆拍窗口一律 alpha 1.0。
"""
import ctypes
import importlib.machinery
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import time
import tkinter as tk

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "quad_todo.pyw")
OUT = os.path.join(ROOT, "assets")

DEMO_TASKS = {
    "zh": [
        {"id": 1, "title": "交房租", "quad": 1, "done": False},
        {"id": 2, "title": "修 RDP 断连问题", "quad": 1, "done": False},
        {"id": 3, "title": "读完《奇特的一生》第三章", "quad": 2, "done": False},
        {"id": 4, "title": "每周跑步三次", "quad": 2, "done": False},
        {"id": 5, "title": "预约体检", "quad": 2, "done": True},
        {"id": 6, "title": "回复运维工单", "quad": 3, "done": False},
        {"id": 7, "title": "取快递", "quad": 3, "done": False},
        {"id": 8, "title": "整理桌面文件", "quad": 4, "done": False},
        {"id": 9, "title": "迁移部署脚本", "quad": 2, "done": True, "archived": True,
         "archived_at": "2026-11-28 21:04"},
        {"id": 10, "title": "续费域名", "quad": 3, "done": True, "archived": True,
         "archived_at": "2026-11-25 09:40"},
    ],
    "en": [
        {"id": 1, "title": "Pay the rent", "quad": 1, "done": False},
        {"id": 2, "title": "Fix RDP disconnects", "quad": 1, "done": False},
        {"id": 3, "title": "Finish chapter 3 of the book", "quad": 2, "done": False},
        {"id": 4, "title": "Run three times a week", "quad": 2, "done": False},
        {"id": 5, "title": "Book a health checkup", "quad": 2, "done": True},
        {"id": 6, "title": "Reply to the ops ticket", "quad": 3, "done": False},
        {"id": 7, "title": "Pick up the package", "quad": 3, "done": False},
        {"id": 8, "title": "Clean up desktop files", "quad": 4, "done": False},
        {"id": 9, "title": "Migrate deploy scripts", "quad": 2, "done": True, "archived": True,
         "archived_at": "2026-11-28 21:04"},
        {"id": 10, "title": "Renew the domain", "quad": 3, "done": True, "archived": True,
         "archived_at": "2026-11-25 09:40"},
    ],
}
EDIT_SAMPLE = {"zh": "周五前回复运维工单", "en": "Reply to the ops ticket by Friday"}

u32 = ctypes.WinDLL("user32")
u32.SetProcessDPIAware()          # 截屏坐标系一：Tk 坐标、GetWindowRect、CopyFromScreen 全物理像素
u32.GetAncestor.argtypes = [ctypes.c_void_p, ctypes.c_uint]
u32.GetAncestor.restype = ctypes.c_void_p
u32.GetWindowRect.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_long * 4)]
dwm = ctypes.WinDLL("dwmapi")
dwm.DwmGetWindowAttribute.argtypes = [ctypes.c_void_p, ctypes.c_uint,
                                      ctypes.c_void_p, ctypes.c_ulong]
DWMWA_EXTENDED_FRAME_BOUNDS = 9   # 可见边界：GetWindowRect 含 DWM 阴影边距（不可见），拍出来会渗桌面


def window_rect(hwnd):
    r = ctypes.c_long * 4
    rect = r()
    for fn, args in ((dwm.DwmGetWindowAttribute,
                      (hwnd, DWMWA_EXTENDED_FRAME_BOUNDS, ctypes.pointer(rect),
                       ctypes.sizeof(rect))),
                     (u32.GetWindowRect, (hwnd, ctypes.pointer(rect)))):
        if fn(*args) == 0:
            return rect[0], rect[1], rect[2] - rect[0], rect[3] - rect[1]
    raise RuntimeError("GetWindowRect/DwmGetWindowAttribute failed")


def top_hwnd(widget):
    return u32.GetAncestor(widget.winfo_id(), 2) or widget.winfo_id()   # GA_ROOT


def capture(widget, path, tmp):
    x, y, w, h = window_rect(top_hwnd(widget))
    subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
                    "-File", os.path.join(tmp, "cap.ps1"),
                    str(x), str(y), str(w), str(h), path], check=True)


def pump(root, beats=3, dt=0.25):
    for _ in range(beats):
        time.sleep(dt)
        root.update()


def quiesce(root):
    """清掉排队的 after 回调再销毁，免 _poll 打在已销毁 root 上刷 invalid command 噪音。"""
    try:
        for aid in root.tk.call("after", "info"):
            root.after_cancel(aid)
    except tk.TclError:
        pass
    root.destroy()


def pose_state(app, root, tmp, name, lang):
    """alpha 拉满 + poll 停机（_menu_open 哨）后拍主窗。"""
    root.attributes("-alpha", 1.0)
    app._menu_open = True
    pump(root, 2)
    capture(root, os.path.join(OUT, f"shot-{name}-{lang}.png"), tmp)


def main():
    loader = importlib.machinery.SourceFileLoader("qtmod_shots", SRC)
    spec = importlib.util.spec_from_loader("qtmod_shots", loader)
    M = importlib.util.module_from_spec(spec)
    loader.exec_module(M)

    tmp = tempfile.mkdtemp(prefix="qt_shots_")
    with open(os.path.join(tmp, "cap.ps1"), "w", encoding="ascii") as f:
        f.write("param($x,$y,$w,$h,$out)\n"
                "Add-Type -AssemblyName System.Drawing\n"
                "$b = New-Object System.Drawing.Bitmap([int]$w,[int]$h)\n"
                "$g = [System.Drawing.Graphics]::FromImage($b)\n"
                "$g.CopyFromScreen([int]$x,[int]$y,0,0,$b.Size)\n"
                "$b.Save($out,[System.Drawing.Imaging.ImageFormat]::Png)\n")
    # 预热 PowerShell + Add-Type（冷启动 ~1s，预热后 ~200ms，避免读 rect 与拍像素之间窗口异动）
    subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
                    "-File", os.path.join(tmp, "cap.ps1"),
                    "0", "0", "2", "2", os.path.join(tmp, "warmup.png")], check=True)

    os.makedirs(OUT, exist_ok=True)
    shots = []
    for lang in ("en", "zh"):                    # en 先出：中断也先拿到宣发主图
        M.DATA_FILE = os.path.join(tmp, f"demo_{lang}.json")
        M.CRASH_LOG = M.DATA_FILE + ".exit.log"
        with open(M.DATA_FILE, "w", encoding="utf-8") as f:
            json.dump({"window": {},
                       "settings": {"ui_lang": lang, "watchdog_enabled": False},
                       "tasks": DEMO_TASKS[lang]}, f)

        root = tk.Tk()
        app = M.App(root)
        app.auto.set(False)                      # 摆拍全程禁自动折叠/展开，时序确定性
        root.geometry("+120+90")                 # 演示窗摆左区，远离右缘生产实例，避免同框
        pump(root, 3)
        pose_state(app, root, tmp, "main", lang)
        shots.append(f"shot-main-{lang}.png")

        app._toggle_arch()
        pose_state(app, root, tmp, "archive", lang)
        shots.append(f"shot-archive-{lang}.png")
        app._toggle_arch()

        dlg = M.EditDialog(root, M.tr("edit_title"), M.tr("edit_prompt"), EDIT_SAMPLE[lang])
        dlg.show()
        dlg.wm_geometry("+860+150")              # 摆主窗外（主窗占 120..800），零重叠零遮挡
        dlg.attributes("-alpha", 1.0)
        pump(root, 2)
        app._menu_open = True
        capture(dlg, os.path.join(OUT, f"shot-edit-{lang}.png"), tmp)
        shots.append(f"shot-edit-{lang}.png")
        app._menu_open = False
        dlg.destroy()
        pump(root, 1)

        dlg = M.SettingsDialog(app)
        dlg.show()
        dlg.wm_geometry("+860+120")
        dlg.attributes("-alpha", 1.0)
        pump(root, 3)                            # 等 schtasks 查询后的状态行渲染完成
        app._menu_open = True
        capture(dlg, os.path.join(OUT, f"shot-settings-{lang}.png"), tmp)
        shots.append(f"shot-settings-{lang}.png")
        app._menu_open = False
        dlg.destroy()
        pump(root, 1)

        app.collapse()                           # 收敛哨落位后再拍药丸（贴右缘，y 不与生产实例重叠）
        pump(root, 6, 0.3)
        root.attributes("-alpha", 1.0)
        app._menu_open = True
        capture(root, os.path.join(OUT, f"shot-pill-{lang}.png"), tmp)
        shots.append(f"shot-pill-{lang}.png")
        app._menu_open = False

        quiesce(root)

    print("shots written:")
    for s in shots:
        p = os.path.join(OUT, s)
        print(f"  {s}  {os.path.getsize(p)} bytes")
    print("TMP:", tmp)


if __name__ == "__main__":
    main()
