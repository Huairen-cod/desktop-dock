# -*- coding: utf-8 -*-
"""
桌面分类栏  Desktop Dock
================================================
一个贴在桌面上的悬浮分类栏：把同类型的快捷方式/应用拖进同一个格子里。

特性
  * 横向 / 竖向 两种形态，一键切换
  * 从桌面或资源管理器直接拖拽图标到格子里归类
  * 自动提取 .lnk / .url / .exe 的真实图标
  * 开机自启（注册表 HKCU Run）、位置记忆、置顶、锁定、透明度
  * 只建立引用，不移动、不删除桌面上的任何文件

运行：pythonw desktop_dock.py   （推荐用 启动.vbs 静默启动）
依赖：Python 3.x（需带 tkinter） + Pillow
"""

import os
import sys
import json
import glob
import math
import time
import hashlib
import shutil
import re
import ctypes
import ctypes.wintypes as wt
import subprocess
from ctypes import (POINTER, byref, c_void_p, c_wchar_p, c_int, c_uint,
                    c_ubyte, c_long, c_size_t, c_ssize_t, Structure,
                    WINFUNCTYPE, cast, create_unicode_buffer, sizeof)

# ---------------------------------------------------------------- 解释器自检
# PyInstaller 打包后的 exe 自带 tkinter，不需要也无法换解释器；跳过自检。
_IS_FROZEN = bool(getattr(sys, "frozen", False))
# WorkBuddy 自带的 Python 常缺 tkinter，这里做一次自愈：换用带 tkinter 的解释器重启
try:
    import tkinter as tk
    from tkinter import filedialog, simpledialog, colorchooser, messagebox
except ImportError:
    if _IS_FROZEN:
        ctypes.windll.user32.MessageBoxW(
            0, "程序缺少 tkinter 组件，请重新安装完整版。",
            "桌面分类栏", 0x10)
        sys.exit(0)

    def _restart_with_tk():
        here = os.path.dirname(os.path.abspath(__file__))
        script = os.path.join(here, "desktop_dock.py")
        candidates = []
        try:
            out = subprocess.check_output(["py", "-0p"], text=True,
                                          creationflags=0x08000000).splitlines()
            for line in out:
                line = line.strip()
                if not line or "installed" in line.lower() or line.startswith("-"):
                    continue
                # 形如 " -3.12-64: C:\\...\\python.exe"
                if ":" in line:
                    p = line.split(":", 1)[1].strip()
                    if os.path.isfile(p):
                        candidates.append(p.replace("python.exe", "pythonw.exe"))
        except Exception:
            pass
        for base in (sys.base_prefix, r"C:\Python312", r"C:\Python311"):
            p = os.path.join(base, "pythonw.exe")
            if os.path.isfile(p):
                candidates.append(p)
        for exe in candidates:
            if not os.path.isfile(exe):
                continue
            try:
                chk = subprocess.run([exe.replace("pythonw.exe", "python.exe"),
                                      "-c", "import tkinter"],
                                     capture_output=True, creationflags=0x08000000)
                if chk.returncode == 0:
                    subprocess.Popen([exe, script], creationflags=0x08000000)
                    return True
            except Exception:
                pass
        return False
    if not _restart_with_tk():
        ctypes.windll.user32.MessageBoxW(
            0, "未找到带 tkinter 的 Python，请安装 Python 3.12 并勾选 tcl/tk。",
            "桌面分类栏", 0x10)
    sys.exit(0)

from PIL import Image, ImageDraw, ImageFont, ImageTk, ImageFilter, ImageChops

# ================================================================ 常量 / 配置
APP_NAME = "DesktopDock"
RUN_VALUE_NAME = "DesktopDock"
WINDOW_TITLE = "DesktopDockMainWindow"

# 超采样倍数：3x 绘制再缩小，中文小字和图标边缘明显更锐利（代价约 2.25 倍像素）
SS = 3

APPDATA = os.environ.get("APPDATA") or os.path.expanduser("~")
CONFIG_DIR = os.environ.get("DOCK_CONFIG_DIR") or os.path.join(APPDATA, "DesktopDock")
CONFIG_FILE = os.path.join(CONFIG_DIR, "config.json")
ICON_DIR = os.path.join(CONFIG_DIR, "icons")

# Liquid Glass 材质参数（参考 nikdelvin/liquid-glass、rizzytoday/liquid-glass、
# Meapri/liquid-glass-web、Z1Code/glass-refraction 等 MIT 开源实现）
# 材质：不做边缘放大折射 / 色散，只保留柔和放大后的实时背景与极窄高光。
# 这样没有重影，观感是清透的玻璃，而不是毛塑料。
GLASS_BLUR = 2.0      # 静态玻璃底的柔化程度（不再抓屏）
GLASS_VEIL = 0.04     # 白纱降到很低，不再发白
GLASS_TINT = 0.18     # 分类色只做淡淡染色
GLASS_SPEC = 0.16     # 高光很克制
DEFAULT_GLASS_ALPHA = 0.70
GLASS_ALPHA = DEFAULT_GLASS_ALPHA    # 玻璃真 alpha：圆角外恒为 0，可在菜单里调
# 透明度只由窗口自身的真实 alpha 决定：玻璃底板是静态浅色渐变，
# 不再抓屏、不再反算背后画面，背后内容按透明度自然透出。

# 所有动画统一 60fps：1000/60 = 16.667ms，交替 17/17/16 精确对齐节拍
ANIM_FPS = 60
_frame_tick = [0]


def frame_delay():
    """返回下一帧的毫秒间隔，三帧循环 17/17/16（平均 16.67ms = 60fps）。"""
    _frame_tick[0] = (_frame_tick[0] + 1) % 3
    return 17 if _frame_tick[0] < 2 else 16

PANEL_BG = (246, 249, 253)
PANEL_LINE = (255, 255, 255)
SHADOW_1 = (214, 220, 230)
SHADOW_2 = (233, 238, 245)
TEXT_DARK = (42, 50, 64)
TEXT_MID = (96, 108, 126)
TEXT_LIGHT = (140, 152, 170)
# 浅色玻璃底上的文字配色；auto 模式按静态玻璃底判断，字色不随背后内容翻转
TEXT_ON_DARK = (244, 248, 255)
TEXT_MID_ON_DARK = (198, 212, 234)
TEXT_LIGHT_ON_DARK = (154, 174, 204)
# 界面主题：dark=深色底白字（默认，透壁纸）；light=浅色底黑字（自动抬高玻璃底盖住壁纸）
# FONT_INK 由主题派生：dark->"light"(白字)，light->"dark"(黑字)，不再有 auto 模式
THEME = "dark"
DEFAULT_THEME = "dark"
FONT_INK = "light"
DARK_SET = (TEXT_DARK, TEXT_MID, TEXT_LIGHT)
LIGHT_SET = (TEXT_ON_DARK, TEXT_MID_ON_DARK, TEXT_LIGHT_ON_DARK)


def effective_glass_alpha():
    """主题有效玻璃遮挡：浅色主题抬高下限，保证浅底盖住深色壁纸，黑字与图标清晰。"""
    a = max(0.0, min(0.98, GLASS_ALPHA))
    if THEME == "light":
        a = max(a, 0.86)
    return a

DEFAULT_CATEGORIES = [
    {"id": "c1", "name": "社交", "color": "#91C732", "icon": "wechat", "apps": []},
    {"id": "c2", "name": "生活", "color": "#51D7B7", "icon": "leaf",   "apps": []},
    {"id": "c3", "name": "工具", "color": "#284CD6", "icon": "grid",   "apps": []},
]

ICON_STYLES = ["wechat", "leaf", "grid", "star", "folder", "game",
               "heart", "bolt", "music", "code", "spark"]
ICON_LABELS = {"wechat": "聊天气泡", "leaf": "叶子", "grid": "四宫格",
               "star": "星星", "folder": "文件夹", "game": "手柄",
               "heart": "爱心", "bolt": "闪电", "music": "音符",
               "code": "代码", "spark": "闪光"}

os.makedirs(ICON_DIR, exist_ok=True)


def cell_kind(cell):
    """格子类型：category=分类（展开面板）；app=单独图标；folder=文件夹。
    老配置没有 kind 字段，一律按分类处理，保证向后兼容。"""
    return cell.get("kind", "category")


def is_launch(cell):
    """单独图标 / 文件夹：点击直接打开，不展开面板。"""
    return cell_kind(cell) in ("app", "folder")


def cell_fingerprint(cat):
    """只取影响外观的字段做格子缓存 key，避免每次 render 序列化整个配置。"""
    return (cat.get("id"), cat.get("kind"), cat.get("name"), cat.get("color"),
            cat.get("icon"), cat.get("path"), cat.get("show_icon"),
            tuple((a.get("name"), a.get("path")) for a in cat.get("apps", [])))


def load_config():
    cfg = {
        "version": 2,
        "x": 120, "y": 120,
        "orientation": "horizontal",
        "per_row": 0,          # 0=按屏幕自动分行；>0=固定每行（竖排时为每列）数量
        "topmost": True,
        "alpha": 1.0,          # 整体不做 alpha 混合，文字/图标才锐利
        "glass_alpha": GLASS_ALPHA,  # 玻璃自身透明度，1.0-该值=透明百分比
        "theme": DEFAULT_THEME,    # 界面主题：dark=深色底白字；light=浅色底黑字
        "hover_zoom": DEFAULT_HOVER_ZOOM,   # 悬停放大增量，0=关闭动画
        "hover_speed": DEFAULT_HOVER_SPEED, # 悬停放大缓动系数，越大越快
        "locked": False,
        "categories": json.loads(json.dumps(DEFAULT_CATEGORIES)),
    }
    try:
        with open(CONFIG_FILE, "r", encoding="utf-8") as f:
            saved = json.load(f)
        if isinstance(saved, dict):
            cfg.update(saved)
        # 旧版本用了 0.97 全局半透明，会让整块界面发虚，迁移到不透明
        if int(saved.get("version", 1)) < 2:
            cfg["alpha"] = 1.0
            cfg["version"] = 2
        if not cfg.get("categories"):
            cfg["categories"] = json.loads(json.dumps(DEFAULT_CATEGORIES))
    except Exception:
        pass
    return cfg


def save_config(cfg):
    try:
        with open(CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


# ================================================================ Win32 基础
user32 = ctypes.WinDLL("user32", use_last_error=True)
shell32 = ctypes.WinDLL("shell32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
ole32 = ctypes.windll.ole32
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

# ---- 单实例互斥
kernel32.CreateMutexW.argtypes = [c_void_p, wt.BOOL, c_wchar_p]
kernel32.CreateMutexW.restype = wt.HANDLE
_mutex = kernel32.CreateMutexW(None, False, "DesktopDock_SingleInstance_Mutex")
if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
    sys.exit(0)

ole32.OleInitialize(None)


class GUID(Structure):
    _fields_ = [("Data1", wt.DWORD), ("Data2", wt.WORD),
                ("Data3", wt.WORD), ("Data4", c_ubyte * 8)]


def _guid(s):
    a = s.strip("{}").split("-")
    d4 = bytes.fromhex(a[3] + a[4])
    return GUID(int(a[0], 16), int(a[1], 16), int(a[2], 16),
                (c_ubyte * 8)(*d4))


CLSID_SHELLLINK = _guid("{00021401-0000-0000-C000-000000000046}")
IID_ISHELLLINKW = _guid("{000214F9-0000-0000-C000-000000000046}")
IID_IPERSISTFILE = _guid("{0000010B-0000-0000-C000-000000000046}")
# 高清图标：Windows 官方 IShellItemImageFactory，直接取 256px 位图，
# 不再把 32px 的系统小图标放大（那样必然糊）。
IID_ISHELLITEM = _guid("{43826D1E-E718-42EE-BC55-A1E261C37BFE}")
IID_SHELLITEMIMAGEFACTORY = _guid("{BCC18B79-BA16-442F-80C4-8A59C30C463B}")
SIIGBF_RESIZETOFIT = 0x00000000
SIIGBF_BIGGERSIZEOK = 0x00000001
SIIGBF_ICONONLY = 0x00000004

ole32.CoCreateInstance.argtypes = [POINTER(GUID), c_void_p, wt.DWORD,
                                   POINTER(GUID), POINTER(c_void_p)]
ole32.CoCreateInstance.restype = c_long


def _vfunc(obj, index, restype, *argtypes):
    """取 COM 对象 vtable 中第 index 个方法"""
    lpvtbl = cast(obj, POINTER(c_void_p)).contents.value
    vt = cast(lpvtbl, POINTER(c_void_p))
    return WINFUNCTYPE(restype, c_void_p, *argtypes)(vt[index])


def resolve_lnk(path):
    """用 IShellLinkW 解析快捷方式，返回 (target, icon_path, icon_index)"""
    p = c_void_p()
    hr = ole32.CoCreateInstance(byref(CLSID_SHELLLINK), None, 1,
                                byref(IID_ISHELLLINKW), byref(p))
    if hr != 0 or not p:
        return ("", "", 0)
    try:
        pf = c_void_p()
        qi = _vfunc(p, 0, c_long, POINTER(GUID), POINTER(c_void_p))
        if qi(p, byref(IID_IPERSISTFILE), byref(pf)) != 0 or not pf:
            return ("", "", 0)
        try:
            load = _vfunc(pf, 5, c_long, c_wchar_p, wt.DWORD)
            if load(pf, path, 0) != 0:
                return ("", "", 0)
            target = icon_path = ""
            icon_index = 0
            try:
                buf = create_unicode_buffer(1024)
                gp = _vfunc(p, 3, c_long, c_wchar_p, c_int, c_void_p, wt.DWORD)
                if gp(p, buf, 1024, None, 0) == 0:
                    target = buf.value
            except Exception:
                pass
            try:
                ib = create_unicode_buffer(1024)
                idx = c_int(0)
                gi = _vfunc(p, 16, c_long, c_wchar_p, c_int, POINTER(c_int))
                if gi(p, ib, 1024, byref(idx)) == 0:
                    icon_path, icon_index = ib.value, idx.value
            except Exception:
                pass
            return (target, icon_path, icon_index)
        finally:
            try:
                _vfunc(pf, 2, c_uint)(pf)
            except Exception:
                pass
    finally:
        try:
            _vfunc(p, 2, c_uint)(p)
        except Exception:
            pass


def create_shortcut(target, lnk_path, description=""):
    """用 IShellLinkW 创建 .lnk 快捷方式，成功返回 True。"""
    p = c_void_p()
    try:
        hr = ole32.CoCreateInstance(byref(CLSID_SHELLLINK), None, 1,
                                    byref(IID_ISHELLLINKW), byref(p))
        if hr != 0 or not p:
            return False
        try:
            # IShellLinkW vtable（IUnknown 0-2 之后）：
            # 7=SetDescription, 9=SetWorkingDirectory, 17=SetIconLocation, 20=SetPath
            sp = _vfunc(p, 20, c_long, c_wchar_p)
            if sp(p, target) != 0:
                return False
            if description:
                try:
                    sd = _vfunc(p, 7, c_long, c_wchar_p)
                    sd(p, description)
                except Exception:
                    pass
            # SetIconLocation 让快捷方式继承目标本身的图标
            try:
                si = _vfunc(p, 17, c_long, c_wchar_p, c_int)
                si(p, target, 0)
            except Exception:
                pass
            pf = c_void_p()
            qi = _vfunc(p, 0, c_long, POINTER(GUID), POINTER(c_void_p))
            if qi(p, byref(IID_IPERSISTFILE), byref(pf)) != 0 or not pf:
                return False
            try:
                save = _vfunc(pf, 6, c_long, c_wchar_p, wt.DWORD)
                return save(pf, lnk_path, 1) == 0
            finally:
                try:
                    _vfunc(pf, 2, c_uint)(pf)
                except Exception:
                    pass
        finally:
            try:
                _vfunc(p, 2, c_uint)(p)
            except Exception:
                pass
    except Exception:
        return False


# ---- HICON -> PIL Image（32bpp DIB，保留 alpha）
class BITMAPINFOHEADER(Structure):
    _fields_ = [("biSize", wt.DWORD), ("biWidth", c_long), ("biHeight", c_long),
                ("biPlanes", wt.WORD), ("biBitCount", wt.WORD),
                ("biCompression", wt.DWORD), ("biSizeImage", wt.DWORD),
                ("biXPelsPerMeter", c_long), ("biYPelsPerMeter", c_long),
                ("biClrUsed", wt.DWORD), ("biClrImportant", wt.DWORD)]


class BITMAPINFO(Structure):
    _fields_ = [("bmiHeader", BITMAPINFOHEADER), ("bmiColors", wt.DWORD * 3)]


class SHFILEINFO(Structure):
    _fields_ = [("hIcon", wt.HICON), ("iIcon", c_int),
                ("dwAttributes", wt.DWORD),
                ("szDisplayName", ctypes.c_wchar * 260),
                ("szTypeName", ctypes.c_wchar * 80)]


class BITMAP(Structure):
    _fields_ = [("bmType", c_long), ("bmWidth", c_long), ("bmHeight", c_long),
                ("bmWidthBytes", c_long), ("bmPlanes", wt.WORD),
                ("bmBitsPixel", wt.WORD), ("bmBits", c_void_p)]


shell32.SHCreateItemFromParsingName.argtypes = [wt.LPCWSTR, c_void_p,
                                                 POINTER(GUID), POINTER(c_void_p)]
shell32.SHCreateItemFromParsingName.restype = c_long
gdi32.GetObjectW.argtypes = [wt.HANDLE, c_int, c_void_p]
gdi32.GetObjectW.restype = c_int
gdi32.GetDIBits.argtypes = [wt.HDC, wt.HBITMAP, wt.UINT, wt.UINT, c_void_p,
                            POINTER(BITMAPINFO), wt.UINT]
gdi32.GetDIBits.restype = c_int

shell32.SHGetFileInfoW.argtypes = [wt.LPCWSTR, wt.DWORD,
                                  POINTER(SHFILEINFO), wt.UINT, wt.UINT]
shell32.SHGetFileInfoW.restype = c_size_t
shell32.ExtractIconExW.argtypes = [wt.LPCWSTR, c_int, POINTER(wt.HICON),
                                   POINTER(wt.HICON), wt.UINT]
shell32.ExtractIconExW.restype = wt.UINT
user32.DrawIconEx.argtypes = [wt.HDC, c_int, c_int, wt.HICON, c_int, c_int,
                              wt.UINT, wt.HBRUSH, wt.UINT]
gdi32.CreateDIBSection.argtypes = [wt.HDC, POINTER(BITMAPINFO), wt.UINT,
                                   POINTER(c_void_p), wt.HANDLE, wt.DWORD]
gdi32.CreateDIBSection.restype = wt.HBITMAP


# ---------------------------------------------------------------- 真·逐像素透明
# Tk 的 -transparentcolor 只有 1bit 抠色：圆角必然带锯齿/暗边，而且整个窗口
# 必须铺一张"桌面截图"假装透明，一拖动就露出矩形补丁。
# 这里改为 WS_EX_LAYERED + UpdateLayeredWindow，直接输出 32bpp 预乘 alpha 位图：
#   * 圆角外 alpha=0，真正透出桌面，边缘用超采样做抗锯齿
#   * 玻璃内部按 alpha 混合，背后内容按透明度自然透出（不抓屏）
#   * 拖动时不需要重绘背景，天然保持透明
WS_EX_LAYERED = 0x00080000
ULW_ALPHA = 0x00000002
AC_SRC_ALPHA = 0x00000001
GWL_EXSTYLE = -20


class BLENDFUNCTION(Structure):
    _fields_ = [("BlendOp", c_ubyte), ("BlendFlags", c_ubyte),
                ("SourceConstantAlpha", c_ubyte), ("AlphaFormat", c_ubyte)]


user32.GetParent.argtypes = [wt.HWND]
user32.GetParent.restype = wt.HWND
user32.GetWindowLongW.argtypes = [wt.HWND, c_int]
user32.GetWindowLongW.restype = c_long
user32.SetWindowLongW.argtypes = [wt.HWND, c_int, c_long]
user32.SetWindowLongW.restype = c_long
user32.UpdateLayeredWindow.argtypes = [wt.HWND, wt.HDC, c_void_p,
                                       POINTER(wt.SIZE), wt.HDC,
                                       POINTER(wt.POINT), wt.DWORD,
                                       c_void_p, wt.DWORD]
user32.UpdateLayeredWindow.restype = wt.BOOL
user32.GetDC.argtypes = [wt.HWND]
user32.GetDC.restype = wt.HDC
user32.ReleaseDC.argtypes = [wt.HWND, wt.HDC]
user32.ReleaseDC.restype = c_int
gdi32.CreateCompatibleDC.argtypes = [wt.HDC]
gdi32.CreateCompatibleDC.restype = wt.HDC
gdi32.SelectObject.argtypes = [wt.HDC, wt.HGDIOBJ]
gdi32.SelectObject.restype = wt.HGDIOBJ
gdi32.DeleteObject.argtypes = [wt.HGDIOBJ]
gdi32.DeleteObject.restype = wt.BOOL
gdi32.DeleteDC.argtypes = [wt.HDC]
gdi32.DeleteDC.restype = wt.BOOL
user32.GetWindowRect.argtypes = [wt.HWND, POINTER(wt.RECT)]
user32.GetWindowRect.restype = wt.BOOL


def _frame_hwnd(tkwin):
    """winfo_id() 返回的是内部 TkChild，真正显示的帧窗口是它的父窗口"""
    child = tkwin.winfo_id()
    if isinstance(child, str):
        child = int(child, 16)
    return user32.GetParent(wt.HWND(child)) or child


class LayeredSurface:
    """把 Tk 顶层窗口变成 WS_EX_LAYERED，用 UpdateLayeredWindow 输出 RGBA 位图"""

    def __init__(self, tkwin):
        self.tkwin = tkwin
        self.hwnd = None
        self._scale = 1.0
        # 复用同一块 DIB：每帧重建 GDI 对象会造成轻微撕裂/闪烁
        self._dib_hdc = None
        self._dib_hbmp = None
        self._bits = None
        self._dib_size = None
        self.setup()

    def setup(self):
        hwnd = _frame_hwnd(self.tkwin)
        ex = user32.GetWindowLongW(wt.HWND(hwnd), GWL_EXSTYLE)
        user32.SetWindowLongW(wt.HWND(hwnd), GWL_EXSTYLE, ex | WS_EX_LAYERED)
        self.hwnd = wt.HWND(hwnd)

    def fade(self, scale):
        """整体不透明度（作用于每个像素的 alpha，不会让文字发虚）"""
        self._scale = max(0.05, min(1.0, float(scale)))

    def push(self, rgba, scale=None):
        if self.hwnd is None or rgba is None:
            return False
        if scale is None:
            scale = self._scale
        rgba = rgba.convert("RGBA")
        if scale < 0.999:
            a = rgba.getchannel("A").point(lambda v: int(v * scale))
            rgba = rgba.copy()
            rgba.putalpha(a)
        # AC_SRC_ALPHA 要求 DIB 里是预乘 alpha 的 BGRA
        r, g, b, a = rgba.split()
        pm = Image.merge("RGBA", (ImageChops.multiply(r, a),
                                  ImageChops.multiply(g, a),
                                  ImageChops.multiply(b, a), a))
        data = pm.tobytes("raw", "BGRA", 0, 1)
        w, h = rgba.size
        if self._dib_hdc and self._dib_size != (w, h):
            gdi32.DeleteObject(self._dib_hbmp)
            gdi32.DeleteDC(self._dib_hdc)
            self._dib_hdc = None
        if not self._dib_hdc:
            hdc = gdi32.CreateCompatibleDC(None)
            bmi = BITMAPINFO()
            hd = bmi.bmiHeader
            hd.biSize = ctypes.sizeof(BITMAPINFOHEADER)
            hd.biWidth, hd.biHeight = w, -h
            hd.biPlanes, hd.biBitCount, hd.biCompression = 1, 32, 0
            bits = c_void_p()
            hbmp = gdi32.CreateDIBSection(hdc, byref(bmi), 0, byref(bits), None, 0)
            if not hbmp:
                gdi32.DeleteDC(hdc)
                return False
            gdi32.SelectObject(hdc, hbmp)
            self._dib_hdc, self._dib_hbmp = hdc, hbmp
            self._bits, self._dib_size = bits, (w, h)
        ctypes.memmove(self._bits, data, len(data))
        scr = user32.GetDC(0)
        sz, src = wt.SIZE(w, h), wt.POINT(0, 0)
        bl = BLENDFUNCTION(0, 0, 255, AC_SRC_ALPHA)
        # pptDst = NULL：沿用窗口当前位置，移动窗口时内容自动跟着走
        ok = user32.UpdateLayeredWindow(self.hwnd, scr, None, byref(sz),
                                        self._dib_hdc, byref(src), 0,
                                        ctypes.cast(byref(bl), c_void_p), ULW_ALPHA)
        user32.ReleaseDC(0, scr)
        return bool(ok)


def _hicon_to_image(hicon, size=48):
    if not hicon:
        return None
    hdc = user32.GetDC(0)
    mem = gdi32.CreateCompatibleDC(hdc)
    bmi = BITMAPINFO()
    h = bmi.bmiHeader
    h.biSize = ctypes.sizeof(BITMAPINFOHEADER)
    h.biWidth, h.biHeight = size, -size  # top-down
    h.biPlanes, h.biBitCount, h.biCompression = 1, 32, 0
    bits = c_void_p()
    hbmp = gdi32.CreateDIBSection(mem, byref(bmi), 0, byref(bits), None, 0)
    if not hbmp:
        gdi32.DeleteDC(mem)
        user32.ReleaseDC(0, hdc)
        return None
    gdi32.SelectObject(mem, hbmp)
    ctypes.memset(bits, 0, size * size * 4)
    user32.DrawIconEx(mem, 0, 0, hicon, size, size, 0, None, 0x0003)
    raw = ctypes.string_at(bits, size * size * 4)
    img = Image.frombuffer("RGBA", (size, size), raw, "raw", "BGRA", 0, 1).copy()
    gdi32.DeleteObject(hbmp)
    gdi32.DeleteDC(mem)
    user32.ReleaseDC(0, hdc)
    return img


def _hd_icon_from_path(path, size=256):
    """用 IShellItemImageFactory 取真正的高清图标（.lnk/.url/文件夹/图片）。

    Windows 会从程序内嵌资源里挑最大的一张（常见 256px），比 ExtractIconEx
    的 32px 小图标放大清晰得多。返回 RGBA，失败返回 None。
    """
    item = c_void_p()
    fac = c_void_p()
    try:
        hr = shell32.SHCreateItemFromParsingName(path, None,
                                                 byref(IID_ISHELLITEM), byref(item))
        if hr != 0 or not item:
            return None
        qi = _vfunc(item, 0, c_long, POINTER(GUID), POINTER(c_void_p))
        if qi(item, byref(IID_SHELLITEMIMAGEFACTORY), byref(fac)) != 0 or not fac:
            return None
        hbmp = wt.HBITMAP()
        get_image = _vfunc(fac, 3, c_long, wt.SIZE, c_int, POINTER(wt.HBITMAP))
        hr = get_image(fac, wt.SIZE(size, size),
                       SIIGBF_ICONONLY | SIIGBF_BIGGERSIZEOK, byref(hbmp))
        if hr != 0 or not hbmp:
            return None
        try:
            bm = BITMAP()
            if not gdi32.GetObjectW(hbmp, ctypes.sizeof(BITMAP), byref(bm)):
                return None
            w, h = int(bm.bmWidth), int(bm.bmHeight)
            if w <= 0 or h <= 0:
                return None
            bi = BITMAPINFO()
            hdr = bi.bmiHeader
            hdr.biSize = ctypes.sizeof(BITMAPINFOHEADER)
            hdr.biWidth, hdr.biHeight = w, -h   # top-down
            hdr.biPlanes, hdr.biBitCount, hdr.biCompression = 1, 32, 0
            buf = ctypes.create_string_buffer(w * h * 4)
            dc = user32.GetDC(0)
            try:
                got = gdi32.GetDIBits(dc, hbmp, 0, h, buf, byref(bi), 0)
            finally:
                user32.ReleaseDC(0, dc)
            if not got:
                return None
            return Image.frombuffer("RGBA", (w, h), buf.raw,
                                    "raw", "BGRA", 0, 1).copy()
        finally:
            gdi32.DeleteObject(hbmp)
    except Exception:
        return None
    finally:
        for obj in (fac, item):
            if obj:
                try:
                    _vfunc(obj, 2, c_uint)(obj)   # IUnknown::Release
                except Exception:
                    pass


def _icon_from_file(path, index=0, size=48):
    if not path or not os.path.exists(path):
        return None
    # .ico 用 Pillow 直接解，能保留透明通道（Steam 的 .url 常指向 .ico）
    if path.lower().endswith(".ico"):
        try:
            ico = Image.open(path)
            try:
                sizes = list(ico.ico.sizes())
                best = max(sizes, key=lambda s: s[0] * s[1])
                ico = ico.ico.getimage(best)
            except Exception:
                pass
            return ico.convert("RGBA").resize((size, size), Image.LANCZOS)
        except Exception:
            pass
    hi = wt.HICON()
    try:
        n = shell32.ExtractIconExW(path, index, byref(hi), None, 1)
        if n and hi:
            img = _hicon_to_image(hi, size)
            if img and img.getchannel("A").getextrema()[1] > 0:
                return img
    except Exception:
        pass
    finally:
        if hi:
            user32.DestroyIcon(hi)
    # 兜底：SHGetFileInfoW
    try:
        sfi = SHFILEINFO()
        r = shell32.SHGetFileInfoW(path, 0x80, byref(sfi),
                                   ctypes.sizeof(SHFILEINFO), 0x0110)
        if r and sfi.hIcon:
            img = _hicon_to_image(sfi.hIcon, size)
            user32.DestroyIcon(sfi.hIcon)
            return img
    except Exception:
        pass
    return None


def resolve_icon_source(path):
    """把任意快捷方式/文件映射为 (图标文件路径, 图标索引, 显示名, 启动路径)"""
    ext = os.path.splitext(path)[1].lower()
    name = os.path.splitext(os.path.basename(path))[0]
    launch = path
    if ext == ".lnk":
        target, ico, idx = resolve_lnk(path)
        src = ico or target or path
        return (src, idx, name, launch)
    if ext == ".url":
        try:
            with open(path, "r", encoding="utf-8", errors="ignore") as f:
                lines = f.read().splitlines()
            ico, idx = "", 0
            for ln in lines:
                low = ln.lower()
                if low.startswith("iconfile="):
                    ico = ln.split("=", 1)[1].strip().strip('"')
                elif low.startswith("iconindex="):
                    try:
                        idx = int(ln.split("=", 1)[1].strip())
                    except Exception:
                        idx = 0
            return (ico or path, idx, name, launch)
        except Exception:
            return (path, 0, name, launch)
    return (path, 0, name, launch)


def get_desktop_path():
    try:
        import winreg
        k = winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                           r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders")
        val, _ = winreg.QueryValueEx(k, "Desktop")
        winreg.CloseKey(k)
        val = os.path.expandvars(val)
        if os.path.isdir(val):
            return val
    except Exception:
        pass
    for p in (os.path.join(os.path.expanduser("~"), "Desktop"),
              os.path.join(os.path.expanduser("~"), "OneDrive", "Desktop"),
              os.path.join(os.path.expanduser("~"), "桌面")):
        if os.path.isdir(p):
            return p
    return os.path.expanduser("~")


DESKTOP = get_desktop_path()

# 图标缓存（内存 + 磁盘）
_icon_mem = {}


def _round_icon(img, px):
    """把图标裁成统一圆角方形，方形满幅图标贴进圆角卡片时四角不再溢出。"""
    if img is None:
        return img
    im = img.convert("RGBA")
    if im.size != (px, px):
        im = im.resize((px, px), Image.LANCZOS)
    mask = Image.new("L", (px, px), 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        [0, 0, px - 1, px - 1], radius=max(2, int(px * 0.20)), fill=255)
    im.putalpha(ImageChops.multiply(im.getchannel("A"), mask))
    return im


def _dist2(a, b):
    return (a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2 + (a[2] - b[2]) ** 2


def _strip_icon_background(img, tol=46):
    """抠掉真实图标自带的白色 / 浅灰方形填充底，只保留中间的矢量图形。

    只处理「白色填充」：四角必须都是不透明的近白 / 浅灰色，且与画面中心主体
    明显不同，才从四条边连通泛洪把底色抠成透明。彩底图标（VS Code、WPS 等）
    和本身四角透明的图标（Edge 漩涡）一律不动，避免误伤真实矢量图。
    """
    if img is None or img.mode != "RGBA":
        return img
    w, h = img.size
    if w < 8 or h < 8:
        return img
    px = img.load()
    # 取样点内缩 16%：Windows 取回的图标四角常自带圆角透明，(2,2) 命中透明区
    # 会误判成「无填充底」。内缩后落在填充区域内侧，才能正确识别白底。
    m = max(2, int(min(w, h) * 0.16))
    corner_pts = [(m, m), (w - 1 - m, m), (m, h - 1 - m), (w - 1 - m, h - 1 - m)]
    corners = [px[x, y] for x, y in corner_pts]
    # 四角必须几乎都是不透明的同一颜色，才认为存在方形填充底
    if any(c[3] < 200 for c in corners):
        return img
    cref = corners[0][:3]
    if max(_dist2(c[:3], cref) for c in corners) > 900:  # 容差 ~30
        return img
    # 只认近白 / 浅灰填充：三通道都要亮，且彼此接近（低饱和），彩底不动
    if min(cref) < 205 or (max(cref) - min(cref)) > 28:
        return img
    cx, cy = w // 2, h // 2
    if _dist2(px[cx, cy][:3], cref) < 1300:  # 中心和底色接近，是满幅图标，不动
        return img
    # 从内缩 m 的边框向内泛洪：图标四角/四边常自带透明圆角，最外圈命中透明
    # 会挡住泛洪。从填充区域内的边框起，才能把整片白色填充抠掉。
    tol2 = tol * tol
    seen = bytearray(w * h)
    stack = []
    for x in range(m, w - m):
        stack.append((x, m))
        stack.append((x, h - 1 - m))
    for y in range(m, h - m):
        stack.append((m, y))
        stack.append((w - 1 - m, y))
    while stack:
        x, y = stack.pop()
        if x < 0 or y < 0 or x >= w or y >= h:
            continue
        idx = y * w + x
        if seen[idx]:
            continue
        seen[idx] = 1
        r, g, b, a = px[x, y]
        if _dist2((r, g, b), cref) <= tol2:
            px[x, y] = (r, g, b, 0)
            stack.append((x + 1, y))
            stack.append((x - 1, y))
            stack.append((x, y + 1))
            stack.append((x, y - 1))
    return img


def _trim_icon_padding(img, min_ratio=0.55):
    """裁掉图标周围大面积透明留白，让真实图案填满卡片。

    Windows 对 .url 快捷方式走系统图标接口时，会把原图标缩进一张 256x256 画布的
    正中间（内容常只有几十像素，四周全是近透明像素）。不裁的话，整张缩到卡片尺寸
    后真实图标就只剩一个小点。内容已占满画布的正常图标原样返回，避免误裁。
    """
    if img is None or img.mode != "RGBA":
        return img
    a = img.getchannel("A")
    mask = a.point(lambda v: 255 if v >= 96 else 0)
    bb = mask.getbbox()
    if not bb:
        return img
    w, h = img.size
    bw, bh = bb[2] - bb[0], bb[3] - bb[1]
    # 图案本身占满（宽或高达阈值）说明是正常图标，不动
    if bw >= w * min_ratio or bh >= h * min_ratio:
        return img
    pad = max(2, int(max(bw, bh) * 0.06))
    crop = img.crop((max(0, bb[0] - pad), max(0, bb[1] - pad),
                     min(w, bb[2] + pad), min(h, bb[3] + pad)))
    cw, ch = crop.size
    side = max(cw, ch)
    canvas = Image.new("RGBA", (side, side), (0, 0, 0, 0))
    canvas.alpha_composite(crop, ((side - cw) // 2, (side - ch) // 2))
    return canvas


def get_real_icon(path, size=48):
    """返回 size*SS 物理像素的 RGBA 图标（配合超采样画布，避免二次插值）"""
    try:
        mt = os.path.getmtime(path)
    except Exception:
        mt = 0
    px = size * SS
    # v8：废弃「去填充」开关，始终使用真实图标原样（仅统一裁圆角）。
    # 升版本号强制旧缓存失效，回到未经抠图的原始图标。
    key = hashlib.md5(("v8|" + path + "|" + str(mt) + "|" + str(px)
                       ).encode("utf-8")).hexdigest()
    if key in _icon_mem:
        return _icon_mem[key]
    cache_file = os.path.join(ICON_DIR, key + ".png")
    if os.path.isfile(cache_file):
        try:
            im = Image.open(cache_file).convert("RGBA")
            _icon_mem[key] = im
            return im
        except Exception:
            pass

    # 缓存命中时不再解析 .lnk（同步了几十个图标后，这里原本每帧要花 20ms）
    src, idx, name, launch = resolve_icon_source(path)
    img = None
    # 文件夹统一用矢量绘制的高清图标，不再显示系统那个空白文档图标
    if os.path.isdir(path):
        img = folder_icon(size)
    else:
        # 快捷方式优先从它指向的真实图标源取（.url 的 IconFile / .lnk 的目标），
        # 系统直接给快捷方式的图标常被缩进大画布中心，缩到卡片里就只剩一个小点。
        use_src = src if src and os.path.isfile(src) and src.lower() != path.lower() else path
        hd = _hd_icon_from_path(use_src, 256)
        if hd is not None and hd.getchannel("A").getextrema()[1] > 0:
            img = hd
        if img is None:
            img = _icon_from_file(src, idx, px)
        if img is None and src.lower().endswith(".ico"):
            try:
                img = Image.open(src).convert("RGBA").resize((px, px), Image.LANCZOS)
            except Exception:
                img = None
        # 兜底：若取回的图案被塞在大透明画布中间，裁掉留白再放大填满
        if img is not None:
            img = _trim_icon_padding(img)
    if img is None:
        img = placeholder_icon(name, (120, 140, 200), size)
    else:
        if img.size != (px, px):
            img = img.resize((px, px), Image.LANCZOS)
        # 256px 源图缩到 48*SS 仍是降采样，本身已清晰；只补极轻的边缘锐度
        img = img.filter(ImageFilter.UnsharpMask(radius=0.7 * SS,
                                                 percent=60, threshold=3))
    # 统一裁成圆角：方形满幅图标（如 CS2 蓝方块）贴进圆角玻璃卡片时，
    # 直角四角会盖过卡片圆角、看起来"溢出容器"。圆形图标本身四角透明不受影响。
    img = _round_icon(img, px)
    try:
        img.save(cache_file)
    except Exception:
        pass
    _icon_mem[key] = img
    return img


# ================================================================ 绘图工具
_FONT_CACHE = {}
FONT_CANDIDATES = [r"C:\Windows\Fonts\msyh.ttc",
                   r"C:\Windows\Fonts\msyhl.ttc",
                   r"C:\Windows\Fonts\simhei.ttf",
                   r"C:\Windows\Fonts\simsun.ttc",
                   r"C:\Windows\Fonts\arial.ttf"]
BOLD_CANDIDATES = [r"C:\Windows\Fonts\msyhbd.ttc",
                   r"C:\Windows\Fonts\simhei.ttf",
                   r"C:\Windows\Fonts\arial.ttf"]


def font(size, bold=False):
    """微软雅黑 / 雅黑粗体；以前 bold 参数被忽略，细字在玻璃上发虚。"""
    k = (size, bold)
    if k in _FONT_CACHE:
        return _FONT_CACHE[k]
    f = None
    for p in (BOLD_CANDIDATES if bold else FONT_CANDIDATES):
        if os.path.isfile(p):
            try:
                f = ImageFont.truetype(p, size)
                break
            except Exception:
                continue
    if f is None:
        f = ImageFont.load_default()
    setattr(f, "_dock_bold", bool(bold))
    _FONT_CACHE[k] = f
    return f


def hex2rgb(s):
    s = (s or "#888888").lstrip("#")
    if len(s) == 3:
        s = "".join(c * 2 for c in s)
    try:
        return tuple(int(s[i:i + 2], 16) for i in (0, 2, 4))
    except Exception:
        return (136, 136, 136)


def rgb2hex(c):
    return "#%02X%02X%02X" % tuple(max(0, min(255, int(v))) for v in c)


def mix(c1, c2, t):
    return tuple(int(a + (b - a) * t) for a, b in zip(c1, c2))


def item_name(path):
    """文件夹保留完整名字（含点），快捷方式/程序去掉扩展名。"""
    base = os.path.basename(os.path.normpath(path))
    return base if os.path.isdir(path) else os.path.splitext(base)[0]


def safe_filename(name):
    """去掉 Windows 文件名非法字符，供拖出到桌面时命名。"""
    s = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", name or "").strip()
    return s[:80] or "快捷方式"


def shorten(text, fnt, max_w):
    if not text:
        return ""
    try:
        if fnt.getlength(text) <= max_w:
            return text
    except Exception:
        pass
    out = ""
    for ch in text:
        if fnt.getlength(out + ch + "…") > max_w:
            break
        out += ch
    return out + "…"


def folder_icon(size):
    """统一的高清文件夹图标：矢量绘制、渐变、高光，所有文件夹外观一致。

    在 size*SS 的分辨率上直接绘制，边缘永远锐利，且不会带系统那个
    "空白文档"图标；柔和的蓝金配色在任何玻璃底色上都好看。
    """
    px = size * SS

    def make():
        img = Image.new("RGBA", (px, px), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        u = px / 48.0

        def box(a, b, c, dd):
            return [a * u, b * u, c * u, dd * u]

        # 文件夹后片（略暗，做出叠层厚度）
        d.rounded_rectangle(box(6, 12, 42, 40), radius=4 * u, fill=(176, 186, 208, 255))
        # 标签凸起
        d.polygon([(6 * u, 15 * u), (6 * u, 10 * u), (20 * u, 10 * u),
                   (23 * u, 14 * u)], fill=(255, 199, 92, 255))
        # 前片主体：竖向渐变（顶部浅金 → 底部暖橙）
        grad = Image.new("RGB", (1, px))
        gp = grad.load()
        for y in range(px):
            t = y / max(1, px - 1)
            gp[0, y] = mix((255, 224, 150), (243, 168, 58), t)
        grad = grad.resize((px, px))
        front_mask = Image.new("L", (px, px), 0)
        ImageDraw.Draw(front_mask).rounded_rectangle(
            box(6, 14, 42, 40), radius=4 * u, fill=255)
        front = grad.convert("RGBA")
        front.putalpha(front_mask)
        img = Image.alpha_composite(img, front)
        d = ImageDraw.Draw(img)
        # 顶部高光带
        d.rounded_rectangle(box(8, 16, 40, 20), radius=2 * u, fill=(255, 255, 255, 70))
        # 前沿勾边，增强立体感
        d.rounded_rectangle(box(6, 14, 42, 40), radius=4 * u,
                            outline=(176, 120, 34, 150), width=max(1, int(1.1 * u)))
        return img

    return _cached(("folder_icon", size), make)


def placeholder_icon(name, color, size):
    """超采样绘制的玻璃质感首字母图标（提取不到真实图标时使用）"""
    px = size * SS
    img = Image.new("RGBA", (px, px), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    c = hex2rgb(color) if isinstance(color, str) else color
    for y in range(px):
        t = y / max(1, px - 1)
        d.line([(0, y), (px, y)],
               fill=mix(mix(c, (255, 255, 255), 0.28), c, t) + (255,))
    mask = Image.new("L", (px, px), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, px - 1, px - 1],
                                           radius=int(px * 0.24), fill=255)
    img.putalpha(mask)
    gloss = Image.new("RGBA", (px, px), (0, 0, 0, 0))
    gd = ImageDraw.Draw(gloss)
    gd.ellipse([-px * 0.3, -px * 0.95, px * 1.3, px * 0.45],
               fill=(255, 255, 255, 110))
    img = Image.alpha_composite(img, gloss.filter(ImageFilter.GaussianBlur(4 * SS)))
    ch = (name or "?").strip()[0].upper()
    f = font(int(size * 0.46) * SS)
    d = ImageDraw.Draw(img)
    try:
        bb = d.textbbox((0, 0), ch, font=f)
        tw, th = bb[2] - bb[0], bb[3] - bb[1]
        d.text((px / 2 - tw / 2 - bb[0], px / 2 - th / 2 - bb[1]),
               ch, font=f, fill=(255, 255, 255, 255))
    except Exception:
        d.text((px * 0.3, px * 0.2), ch, font=f, fill=(255, 255, 255, 255))
    return img


def draw_glyph(d, cx, cy, s, style, fill=(255, 255, 255)):
    """在彩色格子上画白色矢量图标，s 为图标外接尺寸"""
    u = s / 24.0

    def P(*pts):
        return [(cx + x * u, cy + y * u) for x, y in pts]

    def rr(box, r, **kw):
        d.rounded_rectangle([cx + box[0] * u, cy + box[1] * u,
                             cx + box[2] * u, cy + box[3] * u],
                            radius=max(1, int(r * u)), **kw)

    def el(box, **kw):
        d.ellipse([cx + box[0] * u, cy + box[1] * u,
                   cx + box[2] * u, cy + box[3] * u], **kw)

    W = 2.2 * u
    if style == "wechat":
        # 两个叠加的聊天气泡
        el([-11, -9, 3, 5], fill=fill)
        d.polygon(P((-6, 3), (-8, 9), (-1, 4)), fill=fill)
        el([-1, -2, 11, 9], outline=fill, width=max(1, int(1.6 * u)))
        d.polygon(P((7, 7), (9, 12), (3, 8)), fill=fill)
        hole = (214, 221, 233)
        el([-7, -4, -5.4, -2.4], fill=hole)
        el([-2.6, -4, -1, -2.4], fill=hole)
        el([2, 1.4, 3.2, 2.6], fill=hole)
        el([6.4, 1.4, 7.6, 2.6], fill=hole)
    elif style == "leaf":
        d.line(P((0, 10), (0, -8)), fill=fill, width=max(1, int(W)))
        d.polygon(P((0, 2), (-8, -2), (-9, -9), (-2, -8)), fill=fill)
        d.polygon(P((0, -2), (8, -6), (9, -11), (2, -10)), fill=fill)
        d.polygon(P((0, 7), (-6, 5), (-7, 0), (-1, 1)), fill=fill)
        d.polygon(P((0, 5), (6, 3), (7, -1), (1, 0)), fill=fill)
    elif style == "grid":
        for a, b in ((-9, -9), (1, -9), (-9, 1), (1, 1)):
            rr([a, b, a + 8, b + 8], 2, fill=fill)
    elif style == "star":
        pts = []
        for i in range(10):
            ang = -math.pi / 2 + i * math.pi / 5
            r = 10 if i % 2 == 0 else 4.3
            pts.append((math.cos(ang) * r, math.sin(ang) * r))
        d.polygon(P(*pts), fill=fill)
    elif style == "folder":
        rr([-10, -6, -2, 0], 1.2, fill=fill)
        rr([-11, -4, 11, 8], 2, fill=fill)
    elif style == "game":
        rr([-10, -5, 10, 6], 4, fill=fill)
        d.line(P((-6, -1), (-2, -1)), fill=(120, 120, 120), width=max(1, int(W)))
        d.line(P((-4, -3), (-4, 1)), fill=(120, 120, 120), width=max(1, int(W)))
        el([3, -2, 5, 0], fill=(120, 120, 120))
        el([6, -3, 8, -1], fill=(120, 120, 120))
    elif style == "heart":
        el([-9, -7, -0.5, 2], fill=fill)
        el([0.5, -7, 9, 2], fill=fill)
        d.polygon(P((-8.4, 0), (8.4, 0), (0, 10)), fill=fill)
    elif style == "bolt":
        d.polygon(P((2, -11), (-8, 2), (-1, 2), (-3, 11), (8, -3), (1, -3)), fill=fill)
    elif style == "music":
        d.polygon(P((2, -9), (9, -11), (9, 2)), fill=fill)
        d.polygon(P((-2, -7), (5, -9), (5, 4)), fill=fill)
        d.line(P((-2, -7), (5, -9)), fill=fill, width=max(1, int(W)))
        d.line(P((-2, 4), (5, 2)), fill=fill, width=max(1, int(W)))
        el([-6, 1, 0, 7], fill=fill)
        el([1, -1, 7, 5], fill=fill)
    elif style == "code":
        d.line(P((-4, -7), (-10, 0), (-4, 7)), fill=fill, width=max(1, int(W)), joint="curve")
        d.line(P((4, -7), (10, 0), (4, 7)), fill=fill, width=max(1, int(W)), joint="curve")
        d.line(P((2, -9), (-2, 9)), fill=fill, width=max(1, int(1.6 * u)))
    elif style == "spark":
        d.polygon(P((0, -11), (2.6, -2.6), (11, 0), (2.6, 2.6),
                    (0, 11), (-2.6, 2.6), (-11, 0), (-2.6, -2.6)), fill=fill)
    else:
        el([-8, -8, 8, 8], outline=fill, width=max(1, int(W)))


# ---------------------------------------------------------------- 超采样绘制
def _scaled_font(fnt):
    return font(max(6, int(getattr(fnt, "size", 12) * SS)),
                bold=getattr(fnt, "_dock_bold", False))


class ScaledDraw:
    """逻辑坐标 -> SS 倍物理像素的绘制代理；圆角、文字、线条全部抗锯齿"""

    def __init__(self, img):
        self.img = img
        self.d = ImageDraw.Draw(img)

    @staticmethod
    def _p(xy):
        return [(x * SS, y * SS) for x, y in xy]

    @staticmethod
    def _b(box):
        return tuple(v * SS for v in box)

    def rounded_rectangle(self, box, radius=0, fill=None, outline=None, width=1, **kw):
        return self.d.rounded_rectangle(self._b(box),
                                        radius=max(1, int(radius * SS)),
                                        fill=fill, outline=outline,
                                        width=max(1, int(width * SS)), **kw)

    def rectangle(self, box, fill=None, outline=None, width=1, **kw):
        return self.d.rectangle(self._b(box), fill=fill, outline=outline,
                                width=max(1, int(width * SS)), **kw)

    def ellipse(self, box, fill=None, outline=None, width=1, **kw):
        return self.d.ellipse(self._b(box), fill=fill, outline=outline,
                              width=max(1, int(width * SS)), **kw)

    def polygon(self, xy, fill=None, **kw):
        return self.d.polygon(self._p(xy), fill=fill, **kw)

    def line(self, xy, fill=None, width=1, joint=None, **kw):
        kw2 = dict(fill=fill, width=max(1, int(width * SS)))
        if joint:
            kw2["joint"] = joint
        return self.d.line(self._p(xy), **kw2)

    def text(self, xy, text, fill=None, font=None, anchor=None, **kw):
        f = _scaled_font(font) if font is not None else None
        return self.d.text((xy[0] * SS, xy[1] * SS), text, fill=fill,
                           font=f, anchor=anchor, **kw)

    def textbbox(self, xy, text, font=None, anchor=None, **kw):
        f = _scaled_font(font) if font is not None else None
        bb = self.d.textbbox((xy[0] * SS, xy[1] * SS), text, font=f,
                             anchor=anchor, **kw)
        return tuple(v / SS for v in bb)


def make_canvas(w, h):
    """全透明 RGBA 画布：圆角外 alpha=0，交给分层窗口真正透出桌面"""
    img = Image.new("RGBA", (w * SS, h * SS), (0, 0, 0, 0))
    return img, ScaledDraw(img)


def finalize(img, w, h):
    """超采样 -> 物理像素；轻微 USM 把文字边缘收紧，避免小字发糊。"""
    small = img.resize((w, h), Image.LANCZOS)
    return small.filter(ImageFilter.UnsharpMask(radius=0.9, percent=38, threshold=3))


def ink_for(base):
    """根据玻璃底图亮度选一套文字色：亮玻璃用深字，暗玻璃用浅字。
    设置里选了统一黑/白字时，直接返回指定配色。"""
    if FONT_INK == "dark":
        return DARK_SET
    if FONT_INK == "light":
        return LIGHT_SET
    try:
        r, g, b = base.resize((1, 1), Image.BOX).convert("RGB").getpixel((0, 0))
        lum = 0.299 * r + 0.587 * g + 0.114 * b
    except Exception:
        lum = 255
    if lum >= 140:
        return (TEXT_DARK, TEXT_MID, TEXT_LIGHT)
    return (TEXT_ON_DARK, TEXT_MID_ON_DARK, TEXT_LIGHT_ON_DARK)


def ink_on(base, box, threshold=140):
    """只按某段文字所在的那一小块玻璃取色，避免整块平均导致局部对比不足"""
    if FONT_INK in ("dark", "light"):
        return DARK_SET[0] if FONT_INK == "dark" else LIGHT_SET[0]
    try:
        x0, y0, x1, y1 = [int(v * SS) for v in box]
        x0 = max(0, min(base.width - 1, x0))
        y0 = max(0, min(base.height - 1, y0))
        x1 = max(x0 + 1, min(base.width, x1))
        y1 = max(y0 + 1, min(base.height, y1))
        r, g, b = base.crop((x0, y0, x1, y1)).resize(
            (1, 1), Image.BOX).convert("RGB").getpixel((0, 0))
        lum = 0.299 * r + 0.587 * g + 0.114 * b
    except Exception:
        lum = 255
    return TEXT_ON_DARK if lum < threshold else TEXT_DARK


_LAYER_CACHE = {}
_CELL_TILE_CACHE = {}     # 格子外观（玻璃+图标+文字）缓存：hover/排序动画不再整栏重画
_CELL_TILE_MAX = 160
_PANE_CACHE = {}          # 整栏玻璃底板缓存（只随背景/尺寸变化）
_PANE_MAX = 8
_SMALL_TILE_CACHE = {}    # 格子外观的物理像素版：排序滑动帧直接拼图，跳过超采样缩放大开销
_PANE_SMALL_CACHE = {}    # 底板的物理像素版
_BUTTON_LAYER_CACHE = {}       # 按钮层 SS 画布版（完整 render 用）
_BUTTON_LAYER_SMALL_CACHE = {} # 按钮层物理像素版（排序快路径直接拼）
_PANEL_CHROME_CACHE = {}  # 面板「玻璃底+标题」SS 画布版（完整 render 用）
_PANEL_ROW_CACHE = {}     # 面板条目 SS 画布版
_PANEL_CHROME_SMALL_CACHE = {}  # 面板标题板物理像素版（排序快路径直接拼）
_PANEL_ROW_SMALL_CACHE = {}     # 面板条目物理像素版（排序快路径直接拼）


def ink_for_cat(cat):
    """前景颜色只由分类自身颜色决定，不跟着实时背景变。
    旧版按抓屏亮度切换黑/白字，阈值附近会逐帧翻转，这正是图标闪烁的来源。
    设置里选了统一黑/白字时，直接返回指定配色。"""
    if FONT_INK == "dark":
        return DARK_SET
    if FONT_INK == "light":
        return LIGHT_SET
    try:
        r, g, b = hex2rgb(cat.get("color", "#7C86E8"))
        lum = 0.299 * r + 0.587 * g + 0.114 * b
    except Exception:
        lum = 200
    if lum < 118:
        return TEXT_ON_DARK, TEXT_MID_ON_DARK, TEXT_LIGHT_ON_DARK
    return TEXT_DARK, TEXT_MID, TEXT_LIGHT


def _cached(key, make):
    """按尺寸缓存静态图层（mask / 渐变 / 投影 / 中性底），实时刷新才跑得动"""
    v = _LAYER_CACHE.get(key)
    if v is None:
        v = make()
        if len(_LAYER_CACHE) > 96:
            _LAYER_CACHE.clear()
        _LAYER_CACHE[key] = v
    return v


def draw_label(d, xy, text, fnt, fill, anchor="mm"):
    """玻璃上的文字：只加一层极淡错位阴影，不再四向描边（那会让小字糊成一团）。"""
    light_ink = sum(fill[:3]) < 420
    shadow = (255, 255, 255, 78) if light_ink else (8, 14, 26, 96)
    d.text((xy[0] + 0.7, xy[1] + 0.8), text, font=fnt,
           fill=shadow, anchor=anchor)
    d.text(xy, text, font=fnt, fill=fill, anchor=anchor)


def rounded_mask(size, radius):
    """硬边圆角 mask：抗锯齿交给 SS 超采样，不再额外 GaussianBlur。
    旧版在 mask 上再糊 0.5px，会让半透明像素跑到圆角外，形成一圈灰边。"""
    def make():
        m = Image.new("L", size, 0)
        ImageDraw.Draw(m).rounded_rectangle([0, 0, size[0] - 1, size[1] - 1],
                                            radius=max(1, int(radius)), fill=255)
        return m
    return _cached(("rr", size, int(radius)), make)


def ring_mask(size, radius, thickness):
    """只保留圆角内侧的一圈，绝不越过 rounded_mask 的边界。"""
    def make():
        outer = rounded_mask(size, radius)
        inner = rounded_mask(size, max(1, radius - thickness))
        return ImageChops.multiply(ImageChops.subtract(outer, inner), outer)
    return _cached(("ring", size, int(radius), int(thickness)), make)


def _sheen_overlay(tw, th):
    """极淡的顶部反光，替代旧版大片白色椭圆（那会让玻璃看起来像毛塑料）"""
    def make():
        s = Image.new("RGBA", (tw, th), (255, 255, 255, 0))
        sd = ImageDraw.Draw(s)
        for y in range(th):
            t = y / max(1, th - 1)
            a = int(52 * GLASS_SPEC * (1 - t) ** 2)
            sd.line([(0, y), (tw, y)], fill=(255, 255, 255, a))
        return s
    return _cached(("sheen", tw, th), make)


_BLURRED_ID = None
_BLURRED_IMG = None


def _blurred_base(base):
    """整张背景只模糊一次，所有格子从结果里裁剪。

    旧版每个格子各自 GaussianBlur，51 格要跑 59 次模糊（约 217ms/帧），
    这是同步后卡顿的主因。模糊结果按背景对象 id 缓存，静态底只算一次，
    实时底每帧算一次。视觉效果不变（格子都在同一张模糊图上取样）。
    """
    global _BLURRED_ID, _BLURRED_IMG
    if base is None or GLASS_BLUR <= 0.2:
        return base
    if _BLURRED_ID == id(base) and _BLURRED_IMG is not None:
        return _BLURRED_IMG
    _BLURRED_IMG = base.filter(ImageFilter.GaussianBlur(GLASS_BLUR))
    _BLURRED_ID = id(base)
    return _BLURRED_IMG


def glass_surface(img, box, radius, base_full, tint=None, strength=0.0,
                  hover=False, veil=None, opacity=None, base_box=None):
    """清透玻璃：静态浅色玻璃底 + 极窄内缘高光，圆角外 alpha=0。

    base_full 是 build_glass_base 生成的静态底板（SS 倍分辨率），不抓屏。
    base_box 用于把格子画在独立小画布时，仍从主画布对应位置取底色。
    透明度只由 opacity（窗口真实 alpha）决定，不做折射/色散/重影。
    """
    if veil is None:
        veil = GLASS_VEIL
    if opacity is None:
        opacity = GLASS_ALPHA
    x0, y0, x1, y1 = [int(v * SS) for v in box]
    tw, th = max(1, x1 - x0), max(1, y1 - y0)
    # 折射 / 色散已按用户要求取消：不再做边缘放大，也不再错开 RGB 通道。
    crop = (x0, y0, x1, y1) if base_box is None else tuple(
        int(v * SS) for v in base_box)
    tile = _blurred_base(base_full).crop(crop).convert("RGB")
    if tile.size != (tw, th):
        tile = tile.resize((tw, th))
    if tint:
        tile = Image.blend(tile, Image.new("RGB", (tw, th), tint), strength)
    tile = Image.blend(tile, Image.new("RGB", (tw, th), (255, 255, 255)),
                       veil + (0.04 if hover else 0.0))

    out = Image.alpha_composite(tile.convert("RGBA"), _sheen_overlay(tw, th))
    out.putalpha(rounded_mask((tw, th), radius * SS)
                 .point(lambda v: int(v * opacity)))
    img.alpha_composite(out, (x0, y0))

    # 一条干净的内描边，不再做外圈渐变/阴影，避免圆角外的灰色毛边
    border = Image.new("RGBA", (tw, th), (255, 255, 255, 0))
    border.putalpha(ring_mask((tw, th), radius * SS, 1.0 * SS)
                    .point(lambda v: int(v * 44)))
    img.alpha_composite(border, (x0, y0))


def glass_shadow(img, box, radius):
    """玻璃外缘的柔和投影：真 alpha，圆角外不会留下任何矩形色块"""
    W, H = img.size

    def make():
        layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        ld = ImageDraw.Draw(layer)
        b = [int(v * SS) for v in box]
        ld.rounded_rectangle([b[0] + 2 * SS, b[1] + 4 * SS,
                              b[2] + 2 * SS, b[3] + 5 * SS],
                             radius=int(radius * SS), fill=(16, 26, 46, 105))
        return layer.filter(ImageFilter.GaussianBlur(5 * SS))
    img.alpha_composite(_cached(("shadow", W, H, tuple(box), int(radius)), make))


def build_glass_base(w, h):
    """玻璃底板：冷白渐变 + 斜向柔光（静态，按尺寸缓存）。

    不抓屏、不反算背后画面；背后内容仅在圆角内按窗口真实 alpha 自然透出。
    """
    def make():
        W, H = w * SS, h * SS
        base = Image.new("RGB", (W, H))
        d = ImageDraw.Draw(base)
        for y in range(H):
            t = y / max(1, H - 1)
            d.line([(0, y), (W, y)],
                   fill=(int(238 - 10 * t), int(244 - 8 * t), int(250 - 5 * t)))
        bloom = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        bd = ImageDraw.Draw(bloom)
        bd.ellipse([-W * 0.20, -H * 0.55, W * 0.85, H * 0.30],
                   fill=(255, 255, 255, 52))
        bd.ellipse([W * 0.45, H * 0.55, W * 1.25, H * 1.30],
                   fill=(214, 232, 255, 34))
        bloom = bloom.filter(ImageFilter.GaussianBlur(16 * SS))
        return Image.alpha_composite(base.convert("RGBA"), bloom).convert("RGB")
    return _cached(("base", w, h), make)


# ================================================================ 开机自启
def _pythonw_executable():
    # 打包成 exe 后，sys.executable 就是程序本体，自启直接指向它
    if _IS_FROZEN:
        return sys.executable or ""
    exe = sys.executable or ""
    if exe.lower().endswith("python.exe"):
        cand = exe[:-10] + "pythonw.exe"
        if os.path.isfile(cand):
            return cand
    if exe.lower().endswith("pythonw.exe"):
        return exe
    # 兜底：在当前用户的常见安装位置查找 pythonw.exe（适配任意用户名/版本）
    local = os.environ.get("LOCALAPPDATA")
    if local:
        for pat in (r"Programs\Python\Python*\pythonw.exe",
                    r"Programs\Python\pythonw.exe"):
            found = sorted(glob.glob(os.path.join(local, pat)))
            if found:
                return found[-1]
    return exe


def _autostart_command():
    exe = _pythonw_executable()
    if _IS_FROZEN:
        # __file__ 指向临时解压目录，不能写进注册表；exe 自己就是完整程序
        return '"%s"' % exe
    script = os.path.abspath(__file__)
    return '"%s" "%s"' % (exe, script)


def is_autostart():
    try:
        import winreg
        k = winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                           r"Software\Microsoft\Windows\CurrentVersion\Run",
                           0, winreg.KEY_READ)
        try:
            val, _ = winreg.QueryValueEx(k, RUN_VALUE_NAME)
            return bool(val)
        finally:
            winreg.CloseKey(k)
    except Exception:
        return False


def set_autostart(enable):
    import winreg
    k = winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER,
                           r"Software\Microsoft\Windows\CurrentVersion\Run",
                           0, winreg.KEY_SET_VALUE)
    try:
        if enable:
            winreg.SetValueEx(k, RUN_VALUE_NAME, 0, winreg.REG_SZ,
                              _autostart_command())
        else:
            try:
                winreg.DeleteValue(k, RUN_VALUE_NAME)
            except FileNotFoundError:
                pass
    finally:
        winreg.CloseKey(k)


# ================================================================ 拖放消息钩子
WM_DROPFILES = 0x0233
GWLP_WNDPROC = -4
WNDPROC = WINFUNCTYPE(c_ssize_t, wt.HWND, wt.UINT, c_size_t, c_ssize_t)


def install_drop_hook(root, on_drop, hwnd=None):
    """接管窗口消息，接收从资源管理器/桌面拖进来的文件。

    hwnd 指定要接收拖放的窗口；主栏用默认（按标题查找），面板传入自己的帧句柄。
    """
    try:
        shell32.DragAcceptFiles.argtypes = [wt.HWND, wt.BOOL]
        shell32.DragQueryFileW.argtypes = [c_void_p, wt.UINT, c_wchar_p, wt.UINT]
        shell32.DragQueryFileW.restype = wt.UINT
        shell32.DragFinish.argtypes = [c_void_p]
        user32.GetCursorPos.argtypes = [POINTER(wt.POINT)]
        user32.ScreenToClient.argtypes = [wt.HWND, POINTER(wt.POINT)]
        user32.FindWindowW.argtypes = [c_wchar_p, c_wchar_p]
        user32.FindWindowW.restype = wt.HWND
        if hasattr(user32, "SetWindowLongPtrW"):
            user32.SetWindowLongPtrW.argtypes = [wt.HWND, c_int, c_void_p]
            user32.SetWindowLongPtrW.restype = c_void_p
            _set_long = user32.SetWindowLongPtrW
        else:
            user32.SetWindowLongW.argtypes = [wt.HWND, c_int, c_void_p]
            user32.SetWindowLongW.restype = c_void_p
            _set_long = user32.SetWindowLongW
        user32.CallWindowProcW.argtypes = [c_void_p, wt.HWND, wt.UINT,
                                          c_size_t, c_ssize_t]
        user32.CallWindowProcW.restype = c_ssize_t

        if hwnd is None:
            hwnd = user32.FindWindowW(None, WINDOW_TITLE)
        if not hwnd:
            hwnd = wt.HWND(_frame_hwnd(root))
        shell32.DragAcceptFiles(hwnd, True)

        state = {"old": None}

        def handler(h, msg, wp, lp):
            if msg == WM_DROPFILES:
                try:
                    hdrop = c_void_p(wp)
                    n = shell32.DragQueryFileW(hdrop, 0xFFFFFFFF, None, 0)
                    paths = []
                    for i in range(n):
                        buf = create_unicode_buffer(1024)
                        shell32.DragQueryFileW(hdrop, i, buf, 1024)
                        paths.append(buf.value)
                    shell32.DragFinish(hdrop)
                    pt = wt.POINT()
                    user32.GetCursorPos(byref(pt))
                    user32.ScreenToClient(h, byref(pt))
                    root.after(0, lambda: on_drop(paths, pt.x, pt.y))
                except Exception:
                    pass
                return 0
            if msg == WM_TRAYICON and wp == TRAY_UID:
                # 关键：ctypes 窗口过程回调里绝不能调用任何 tkinter 方法
                # （root.after 等会重入 Tcl 事件循环，在 Python 3.12 下触发
                #  Fatal error: PyEval_RestoreThread ... GIL 崩溃 / 0xC0000409）。
                # 这里只做纯 Python 赋值记录，由 Tk 自己的 after 轮询取走处理。
                state["tray_pending"] = lp
                return 0
            return user32.CallWindowProcW(state["old"], h, msg, wp, lp)

        proc = WNDPROC(handler)
        state["old"] = _set_long(hwnd, GWLP_WNDPROC, cast(proc, c_void_p))
        root._drop_proc = proc          # 防止被 GC
        root._drop_state = state
        return True
    except Exception as e:
        print("drop hook unavailable:", e)
        return False


# ================================================================ 系统托盘图标
# 让程序像微信/B站那样驻留在任务栏「显示隐藏图标」面板里。
# 复用窗口过程 hook 接收托盘回调消息（WM_TRAYICON），无需额外隐藏窗口。
WM_TRAYICON = 0x0800            # WM_APP + 0，自定义托盘消息
TRAY_UID = 0x4444               # 托盘图标 ID
NIM_ADD = 0x00
NIM_MODIFY = 0x01
NIM_DELETE = 0x02
NIF_MESSAGE = 0x01
NIF_ICON = 0x02
NIF_TIP = 0x04


class NOTIFYICONDATAW(Structure):
    _fields_ = [
        ("cbSize", wt.DWORD),
        ("hWnd", wt.HWND),
        ("uID", wt.UINT),
        ("uFlags", wt.UINT),
        ("uCallbackMessage", wt.UINT),
        ("hIcon", wt.HICON),
        ("szTip", wt.WCHAR * 128),
        ("dwState", wt.DWORD),
        ("dwStateMask", wt.DWORD),
        ("szInfo", wt.WCHAR * 256),
        ("uTimeoutOrVersion", wt.UINT),
        ("szInfoTitle", wt.WCHAR * 64),
        ("dwInfoFlags", wt.DWORD),
        ("guidItem", c_ubyte * 16),
        ("hBalloonIcon", wt.HICON),
    ]


def _tray_icon_path():
    """icon.ico：源码运行在项目目录，打包后在 exe 同级 / _internal / _MEIPASS。"""
    here = os.path.dirname(os.path.abspath(sys.executable if _IS_FROZEN else __file__))
    cands = [
        os.path.join(here, "icon.ico"),
        os.path.join(here, "_internal", "icon.ico"),
    ]
    base = getattr(sys, "_MEIPASS", None)
    if base:
        cands.append(os.path.join(base, "icon.ico"))
    for p in cands:
        if os.path.isfile(p):
            return p
    return None


def _load_tray_hicon():
    """从 ico 文件加载 16x16/32x32 图标；失败则回退到系统默认应用图标。"""
    IMAGE_ICON = 1
    LR_LOADFROMFILE = 0x10
    try:
        user32.LoadImageW.argtypes = [wt.HINSTANCE, c_wchar_p, wt.UINT,
                                      c_int, c_int, wt.UINT]
        user32.LoadImageW.restype = wt.HICON
        p = _tray_icon_path()
        if p:
            for size in (16, 32):
                h = user32.LoadImageW(None, p, IMAGE_ICON, size, size,
                                      LR_LOADFROMFILE)
                if h:
                    return h
    except Exception:
        pass
    try:
        return user32.LoadIconW(None, wt.LPCWSTR(32512))   # IDI_APPLICATION
    except Exception:
        return None


def install_tray(root, hwnd):
    """添加托盘图标并把 WM_TRAYICON 接入现有窗口过程 hook。"""
    try:
        shell32.Shell_NotifyIconW.argtypes = [wt.DWORD, POINTER(NOTIFYICONDATAW)]
        shell32.Shell_NotifyIconW.restype = wt.BOOL

        nid = NOTIFYICONDATAW()
        nid.cbSize = sizeof(NOTIFYICONDATAW)
        nid.hWnd = wt.HWND(hwnd)
        nid.uID = TRAY_UID
        nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
        nid.uCallbackMessage = WM_TRAYICON
        nid.hIcon = _load_tray_hicon()
        root._tray_hicon = nid.hIcon       # 保持 HICON 引用，避免句柄提前失效
        nid.szTip = "桌面分类栏"
        # 先删再加：清理上次强杀进程残留的僵尸图标，避免新图标被系统折叠/隐藏
        shell32.Shell_NotifyIconW(NIM_DELETE, byref(nid))
        ok = bool(shell32.Shell_NotifyIconW(NIM_ADD, byref(nid)))
        if not ok:
            # 极端情况下再删一次重试
            shell32.Shell_NotifyIconW(NIM_DELETE, byref(nid))
            ok = bool(shell32.Shell_NotifyIconW(NIM_ADD, byref(nid)))

        root._tray_ok = ok
        return ok
    except Exception as e:
        print("tray install failed:", e)
        root._tray_ok = False
        return False


def set_tray_callback(root, cb):
    state = getattr(root, "_drop_state", None)
    if state is not None:
        state["tray_cb"] = cb


def remove_tray(root, hwnd):
    try:
        shell32.Shell_NotifyIconW.argtypes = [wt.DWORD, POINTER(NOTIFYICONDATAW)]
        shell32.Shell_NotifyIconW.restype = wt.BOOL
        nid = NOTIFYICONDATAW()
        nid.cbSize = sizeof(NOTIFYICONDATAW)
        nid.hWnd = wt.HWND(hwnd)
        nid.uID = TRAY_UID
        shell32.Shell_NotifyIconW(NIM_DELETE, byref(nid))
    except Exception:
        pass


# ================================================================ 分类应用面板
PANEL_ROWH = 38   # 面板条目行高
PANEL_HEAD = 44   # 面板标题区高度（给「＋ / 关闭」按钮留出完整命中区）
DRAG_THRESHOLD = 6  # 按住后移动超过这个像素数才进入拖动排序；避免普通点击的几像素手抖误触发换位
BUTTON_GAP = 6      # 主栏「＋ / 设置」按钮间距
REORDER_EASE = 0.55 # 手机桌面式让位：换位后快速滑到目标槽位
POP_SEC = 0.32      # 添加成功的弹出反馈时长（秒）；time.perf_counter() 是秒，之前误用毫秒常量导致动画残留 320 倍时长
# 悬停放大：横竖共用。倍率 / 速度由设置菜单可调，这两个是默认值（_DEFAULT 供「恢复默认」用）
DEFAULT_HOVER_ZOOM = 0.28      # 停留放大增量（0=关闭动画，0.28=放大到 1.28 倍）
DEFAULT_HOVER_SPEED = 0.25     # 放大 / 缩回缓动系数，越大越快到位（0.25 约 270ms）
HOVER_ZOOM_MAX = DEFAULT_HOVER_ZOOM   # 运行时值，__init__ 从配置载入
HOVER_ZOOM_EASE = DEFAULT_HOVER_SPEED # 运行时值，__init__ 从配置载入
HOVER_ZOOM_STEPS = 18      # 放大档位数：预烘焙每档图，帧循环只切图不 resize，杜绝抖动


class CategoryPanel:
    W = 248

    def __init__(self, app, idx):
        self.app = app
        self.idx = idx
        self.hover = None
        self.hits = []
        self.top = tk.Toplevel(app.root)
        # 先隐藏：Toplevel 默认落在 (0,0)，若不隐藏会先在那里画出完整一帧，
        # 等 place() 移到栏侧后才看到第二帧，表现为左上角闪一下 + 面板闪烁。
        self.top.withdraw()
        self.top.overrideredirect(True)
        # 面板跟随主栏的置顶设置：主栏取消置顶时，面板也不能压在窗口上面
        self.top.attributes("-topmost", bool(app.cfg.get("topmost", True)))
        self.top.configure(bg="#ffffff")
        self.top.update_idletasks()
        self.surface = LayeredSurface(self.top)
        # 面板也接收拖放：文件拖到面板即加入本分类
        install_drop_hook(self.top, self.on_drop, self.surface.hwnd)
        self._rgba = None
        # 拖动排序状态：按下即待命，移动即排序
        self._press_app = None
        self._press_item = None
        self._dragged_out = False
        self._reorder = None      # [起始索引, 当前索引]
        self._app_slots = None    # 条目视觉槽位（换位时平滑滑动）
        self._app_slot_job = None
        self._static_base = None  # 静态玻璃底：正文颜色只按它算一次，不逐帧翻转
        self._gbase = None
        self._pop_apps = {}       # 新条目弹出反馈：idx -> 起始时间
        self._panel_fast_job = None
        self._panel_pop_job = None
        self._drag_off = 0.0      # 被按住条目相对按下点的垂直偏移（跟手拖动）
        self._drag_base_slot = None  # 抓取时的原始槽位：被拖条目只跟手，不叠加让位缓动
        # 分层窗口没有子控件，事件直接绑在顶层窗口上
        self.top.bind("<Motion>", self.on_motion)
        self.top.bind("<B1-Motion>", self.on_drag_motion)
        self.top.bind("<Button-1>", self.on_press)
        self.top.bind("<ButtonRelease-1>", self.on_release)
        self.top.bind("<Button-3>", self.on_right)
        self.top.bind("<Leave>", lambda e: (setattr(self, "hover", None),
                                            self._schedule_panel_fast_frame())
                      if self._reorder is None else None)
        self.top.bind("<Escape>", lambda e: self.close())
        # 全程隐藏完成「定尺寸 → 移到栏侧 → 生成位图」，最后一次性显示，
        # 用户只会看到最终那一帧，不会看到 (0,0) 或中间态。
        self.render()
        self.place()
        self.top.deiconify()
        self.top.update_idletasks()

    @property
    def cat(self):
        return self.app.cfg["categories"][self.idx]

    def place(self):
        r = self.app.root
        rx, ry = self.app.window_pos()
        rw = self.app._W or r.winfo_width()
        rh = self.app._H or r.winfo_height()
        sw, sh = r.winfo_screenwidth(), r.winfo_screenheight()
        anchor = getattr(self.app, "_panel_anchor", None)
        ph = max(self.top.winfo_height(),
                 PANEL_HEAD + max(1, len(self.cat.get("apps", []))) * PANEL_ROWH + 12)

        # 面板固定贴在整条栏的左 / 右外侧，绝不落进主栏网格内部
        # （多行 / 多列时按格子右侧偏移会把面板压在别的格子上，被遮挡）
        x = rx + rw + 8
        if x + self.W > sw - 8:
            x = rx - self.W - 8
        x = max(8, min(x, max(8, sw - self.W - 8)))

        # 垂直方向对齐被点的那一行 / 那一格，仍完整留在屏幕内
        if anchor:
            y = ry + anchor[1] - 24
        else:
            y = ry
        y = max(8, min(y, max(8, sh - ph - 8)))
        self.top.geometry("+%d+%d" % (x, y))

    def close(self):
        for job_name in ("_app_slot_job", "_panel_pop_job", "_panel_fast_job"):
            job = getattr(self, job_name, None)
            if job is not None:
                try:
                    self.top.after_cancel(job)
                except Exception:
                    pass
                setattr(self, job_name, None)
        try:
            self.top.grab_release()
        except Exception:
            pass
        try:
            self.top.destroy()
        except Exception:
            pass
        if getattr(self.app, "panel", None) is self:
            self.app.panel = None

    def _panel_row(self, item, hot, w, rowh, ink_row, accent):
        """条目外观缓存：排序时只移动现成小图，不再逐行解析图标 / 画玻璃。"""
        key = (item.get("path"), item.get("name"), hot, w, rowh,
               ink_row, accent)
        row = _PANEL_ROW_CACHE.get(key)
        if row is not None:
            if key not in _PANEL_ROW_SMALL_CACHE:
                if len(_PANEL_ROW_SMALL_CACHE) > 240:
                    _PANEL_ROW_SMALL_CACHE.clear()
                _PANEL_ROW_SMALL_CACHE[key] = finalize(row, rw, rowh - 2)
            return row
        rw = w - 16
        img, d = make_canvas(rw, rowh - 2)
        if hot:
            fill = ((255, 255, 255, 64) if ink_row == TEXT_ON_DARK
                    else (224, 235, 249, 242))
            d.rounded_rectangle((0, 0, rw, rowh - 3), radius=9, fill=fill)
            d.rounded_rectangle((2, 8, 5, rowh - 10), radius=2, fill=accent)
        ic = get_real_icon(item.get("path", ""), 28)
        if ic is not None:
            img.alpha_composite(ic.convert("RGBA"), (int(6 * SS), int(2 * SS)))
        draw_label(d, (42, rowh / 2.0 - 1),
                   shorten(item.get("name", ""), font(13), w - 100),
                   font(13), ink_row, anchor="lm")
        # 细分隔线 + 右侧拖动手柄：条目更像可重排的列表项
        sep = (255, 255, 255, 34) if ink_row == TEXT_ON_DARK else (40, 55, 80, 28)
        d.line([(10, rowh - 1), (rw - 8, rowh - 1)], fill=sep, width=1)
        handle = ink_row[:3] + (110,)
        for dy in (-4, 0, 4):
            for dx in (-2, 2):
                px = rw - 15 + dx
                py = rowh / 2.0 + dy
                d.ellipse((px - 0.8, py - 0.8, px + 0.8, py + 0.8), fill=handle)
        if len(_PANEL_ROW_CACHE) > 240:
            _PANEL_ROW_CACHE.clear()
        _PANEL_ROW_CACHE[key] = img
        # 同时烘一份物理像素版：拖动帧直接拼它，跳过 SS 缩放 + 锐化
        if len(_PANEL_ROW_SMALL_CACHE) > 240:
            _PANEL_ROW_SMALL_CACHE.clear()
        _PANEL_ROW_SMALL_CACHE[key] = finalize(img, rw, rowh - 2)
        return img

    def render(self, light=False):
        """light=True：排序滑动帧，复用标题板 / 条目缓存，只做拼图。"""
        cat = self.cat
        apps = cat.get("apps", [])
        rowh = PANEL_ROWH
        head = PANEL_HEAD
        w = self.W
        h = head + max(1, len(apps)) * rowh + 12
        g = build_glass_base(w, h)
        self._gbase = g
        if self._static_base is None or self._static_base.size != (w * SS, h * SS):
            self._static_base = build_glass_base(w, h)
        _, ink_mid, _ = ink_for(self._static_base)
        accent = hex2rgb(cat["color"])
        ink_head, _, _ = ink_for_cat(cat)
        header_hover = self.hover in (("add", 0), ("close", 0))
        # 透明度由窗口真实 alpha 决定；浅色主题会抬高下限保证浅底盖住壁纸
        popacity = effective_glass_alpha()
        chkey = (w, h, self.idx, cat.get("name"), cat.get("color"),
                 id(g), header_hover, FONT_INK, popacity)
        chrome = _PANEL_CHROME_CACHE.get(chkey)
        if chrome is None:
            chrome, cd = make_canvas(w, h)
            glass_surface(chrome, (3, 3, w - 4, h - 4), 16, g,
                          tint=(226, 237, 250), strength=0.12, veil=0.03,
                          opacity=popacity)
            cd.rounded_rectangle([12, 13, 16, 30], radius=2, fill=accent)
            cd.text((24, 11), shorten(cat["name"], font(15, True), 136),
                    font=font(15, True), fill=ink_head)
            # 按钮底色与主题相反：白色主题（深色面板）→ 黑底白字；
            # 黑色配色（浅色面板）→ 白底黑字。字形用 ink_head 已随主题派生。
            dark_ui = THEME == "dark"
            btn_tint = (18, 24, 36) if dark_ui else (255, 255, 255)
            btn_strength = 0.94 if dark_ui else 0.32
            btn_veil = 0.0 if dark_ui else 0.05
            btn_opacity = 0.98 if dark_ui else 0.94
            btn_edge = ((255, 255, 255, 225) if dark_ui
                        else (110, 130, 160, 150))
            for kind, rect in (("add", (w - 70, 8, w - 40, 36)),
                               ("close", (w - 34, 8, w - 6, 36))):
                glass_surface(chrome, rect, 9, g, tint=btn_tint,
                              strength=btn_strength, hover=header_hover,
                              veil=btn_veil, opacity=btn_opacity)
                cd.rounded_rectangle((rect[0] + 0.5, rect[1] + 0.5,
                                      rect[2] - 0.5, rect[3] - 0.5),
                                     radius=9, outline=btn_edge, width=1)
                cx, cy = (rect[0] + rect[2]) / 2.0, (rect[1] + rect[3]) / 2.0
                if kind == "add":
                    cd.line([(cx - 6, cy), (cx + 6, cy)],
                            fill=ink_head, width=2)
                    cd.line([(cx, cy - 6), (cx, cy + 6)],
                            fill=ink_head, width=2)
                else:
                    cd.line([(cx - 5, cy - 5), (cx + 5, cy + 5)],
                            fill=ink_head, width=2)
                    cd.line([(cx + 5, cy - 5), (cx - 5, cy + 5)],
                            fill=ink_head, width=2)
            if len(_PANEL_CHROME_CACHE) > 24:
                _PANEL_CHROME_CACHE.clear()
            _PANEL_CHROME_CACHE[chkey] = chrome
        # 物理像素版必须在缓存命中时也补齐：否则 SMALL 缓存被淘汰后
        # 快路径会一直 fallback 到完整渲染，拖动又变卡。
        if chkey not in _PANEL_CHROME_SMALL_CACHE:
            if len(_PANEL_CHROME_SMALL_CACHE) > 24:
                _PANEL_CHROME_SMALL_CACHE.clear()
            _PANEL_CHROME_SMALL_CACHE[chkey] = finalize(chrome, w, h)
        img = chrome.copy()
        d = ImageDraw.Draw(img)
        self.hits = [("add", 0, w - 70, 8, w - 40, 36),
                     ("close", 0, w - 34, 8, w - 6, 36)]
        if not apps:
            d.text((w / 2 * SS, (head + 23) * SS), "把桌面图标拖到这个格子里",
                   font=_scaled_font(font(12)),
                   fill=(ink_head if ink_head == TEXT_ON_DARK
                         else TEXT_LIGHT), anchor="mm")
        slots = self._app_slots
        if slots is None or len(slots) != len(apps):
            slots = [float(i) for i in range(len(apps))]
        now_perf = time.perf_counter()
        for i, item in enumerate(apps):
            hot = (self.hover == ("app", i)
                   or (self._reorder is not None and i == self._reorder[1])
                   or i in self._pop_apps)
            row = self._panel_row(item, hot, w, rowh, ink_mid, accent)
            y0 = head + slots[i] * rowh
            if i in self._pop_apps:
                pt = (now_perf - self._pop_apps[i]) / POP_SEC
                if pt >= 1.0:
                    del self._pop_apps[i]
                    pt = None
                else:
                    scale = 1.0 + 0.10 * math.sin(math.pi * pt)
                    nw, nh = max(1, int(row.width * scale)), max(1, int(row.height * scale))
                    row = row.resize((nw, nh), Image.LANCZOS)
                    y0 -= (nh // SS - (rowh - 2)) / 2.0
            img.alpha_composite(row, (int(8 * SS), int(y0 * SS)))
            if i in self._pop_apps:
                d.rounded_rectangle(
                    (int(8 * SS), int(y0 * SS),
                     int((w - 8) * SS), int((y0 + rowh - 2) * SS)),
                    radius=10, outline=accent + (int(190 * (1 - pt)),), width=2)
            fy = head + i * rowh
            self.hits.append(("app", i, 8, fy, w - 8, fy + rowh - 2))
        if light:
            self._rgba = img.resize((w, h), Image.LANCZOS)
        else:
            self._rgba = finalize(img, w, h)
        self.top.geometry("%dx%d" % (w, h))
        self.surface.push(self._rgba)

    def pop_apps(self, indices):
        """面板内新条目的弹出反馈：和主栏共用一个 60fps 帧循环。"""
        now = time.perf_counter()
        for i in indices:
            self._pop_apps[i] = now
        self._schedule_panel_fast_frame()

    def _step_pop_apps(self):
        """兼容旧调用。"""
        self._panel_pop_job = None
        self._schedule_panel_fast_frame()

    @staticmethod
    def _paste(img, ic, x, y):
        if ic is None:
            return
        img.alpha_composite(ic.convert("RGBA"),
                            (int(x * SS), int(y * SS)))

    def hit(self, x, y):
        for kind, i, x0, y0, x1, y1 in self.hits:
            if x0 <= x <= x1 and y0 <= y <= y1:
                return (kind, i)
        return None

    def on_motion(self, e):
        if self._reorder is not None:   # 排序中不改 hover，避免和拖动指示打架
            return
        h = self.hit(e.x, e.y)
        if h != self.hover:
            self.hover = h
            self._schedule_panel_fast_frame()

    def _begin_reorder(self):
        """按住条目后一移动就进入排序：条目高亮并跟随鼠标上下移动。"""
        if self._press_app is None or self._reorder is not None:
            return
        self._reorder = [self._press_app, self._press_app]
        self.hover = ("app", self._press_app)
        self._drag_off = 0.0
        # 记住抓取瞬间的槽位：被拖条目只跟指针走，不能再叠加让位缓动，
        # 否则换位后它会飘离指针一行以上（之前拖动发飘的根因）。
        self._drag_base_slot = float(self._press_app)
        try:
            self.top.grab_set()   # 拖动中捕获指针，移出窗口也不丢事件
        except Exception:
            pass
        self._schedule_panel_fast_frame()

    def _animate_app_slots(self):
        """条目换位后由统一 60fps 帧循环快速滑到新槽位（与主栏一致）。"""
        apps = self.cat.get("apps", [])
        if self._app_slots is None or len(self._app_slots) != len(apps):
            self._app_slots = [float(i) for i in range(len(apps))]
        self._schedule_panel_fast_frame()

    def _schedule_panel_fast_frame(self):
        """高频鼠标事件合并成最多 60fps 的一次轻量重绘（与主栏同构）。"""
        if self._panel_fast_job is not None:
            return
        self._panel_fast_job = self.top.after(frame_delay(), self._panel_fast_frame)

    def _panel_fast_frame(self):
        self._panel_fast_job = None
        slots = self._app_slots
        moving = False
        if slots:
            for i in range(len(slots)):
                d = i - slots[i]
                if abs(d) > 0.01:
                    slots[i] += d * REORDER_EASE
                    moving = True
                else:
                    slots[i] = float(i)
        # 过期的弹出反馈统一在这里回收，避免动画结束后还占着 hot 状态
        now = time.perf_counter()
        for i in [k for k, t in self._pop_apps.items()
                  if (now - t) / POP_SEC >= 1.0]:
            del self._pop_apps[i]
        if not self._render_panel_fast():
            self.render(light=True)
        if moving or self._pop_apps:
            self._schedule_panel_fast_frame()
        elif slots is not None:
            self._app_slots = None
            if not self._render_panel_fast():
                self.render(light=True)

    def _render_panel_fast(self):
        """面板排序 / 悬停专用：只拼物理像素缓存块，不重建画布、不缩放整图。

        旧实现每帧走 render(light=True)：复制 3 倍画布 + 逐行合成 + 整张 LANCZOS
        缩小，条目一多就发涩。这里与主栏 render_fast 同构，实测每次仅几次拼图。
        """
        cat = self.cat
        apps = cat.get("apps", [])
        if not apps:
            return False                      # 空面板交给完整 render 画提示
        rowh, head, w = PANEL_ROWH, PANEL_HEAD, self.W
        h = head + len(apps) * rowh + 12
        g = self._gbase
        chkey = (w, h, self.idx, cat.get("name"), cat.get("color"),
                 id(g), self.hover in (("add", 0), ("close", 0)),
                 FONT_INK, effective_glass_alpha())
        base = _PANEL_CHROME_SMALL_CACHE.get(chkey)
        if base is None:
            return False                      # 缓存未预热，退回完整渲染一次
        out = base.copy()
        self.hits = [("add", 0, w - 70, 8, w - 40, 36),
                     ("close", 0, w - 34, 8, w - 6, 36)]
        slots = self._app_slots
        if slots is None or len(slots) != len(apps):
            slots = [float(i) for i in range(len(apps))]
        accent = hex2rgb(cat["color"])
        _, ink_row, _ = ink_for(self._static_base)
        drag_idx = self._reorder[1] if self._reorder is not None else None
        now = time.perf_counter()
        for i, item in enumerate(apps):
            hot = (self.hover == ("app", i) or i == drag_idx
                   or i in self._pop_apps)
            key = (item.get("path"), item.get("name"), hot, w, rowh,
                   ink_row, accent)
            row = _PANEL_ROW_SMALL_CACHE.get(key)
            if row is None:
                return False
            # 被拖条目固定在「抓取槽位 + 指针位移」，其余条目才做让位缓动；
            # 若也用缓动槽位，被拖条目会跟着让位一起飘，离指针越来越远。
            if i == drag_idx and self._drag_base_slot is not None:
                y0 = head + (self._drag_base_slot * rowh + self._drag_off)
            else:
                y0 = head + slots[i] * rowh
            pop_t = None
            if i in self._pop_apps:
                pop_t = (now - self._pop_apps[i]) / POP_SEC
                scale = 1.0 + 0.10 * math.sin(math.pi * pop_t)
                nw = max(1, int(row.width * scale))
                nh = max(1, int(row.height * scale))
                row = row.resize((nw, nh), Image.LANCZOS)
                y0 -= (nh - (rowh - 2)) / 2.0
            out.alpha_composite(row, (8, int(y0)))
            if pop_t is not None:
                rd = ImageDraw.Draw(out)
                rd.rounded_rectangle(
                    (8, int(y0), w - 8, int(y0 + rowh - 2)),
                    radius=10, outline=accent + (int(190 * (1 - pop_t)),),
                    width=2)
            fy = head + i * rowh
            self.hits.append(("app", i, 8, fy, w - 8, fy + rowh - 2))
        self._rgba = out
        self.surface.push(out)
        return True

    def _step_app_slots(self):
        """兼容旧调用。"""
        self._app_slot_job = None
        self._schedule_panel_fast_frame()

    def _pointer_in_panel(self, x_root, y_root):
        x, y = self.top.winfo_x(), self.top.winfo_y()
        return (x - 8 <= x_root <= x + self.W + 8 and
                y - 8 <= y_root <= y + self.top.winfo_height() + 8)

    def on_press(self, e):
        # 用屏幕绝对坐标记起点（与主栏一致），拖动阈值和跟手偏移统一在一个坐标系
        self._press = (e.x_root, e.y_root)
        self._press_root = self._press
        self._dragged_out = False
        self._drag_off = 0.0
        self._drag_base_slot = None
        h = self.hit(e.x, e.y)
        self._press_app = h[1] if (h and h[0] == "app") else None
        # 按下时就记住条目本体：排序会改变索引，拖出时按对象导出才不会导错
        apps = self.cat.get("apps", [])
        self._press_item = (apps[self._press_app]
                            if self._press_app is not None
                            and 0 <= self._press_app < len(apps) else None)
        if self._press_app is not None:
            self.hover = ("app", self._press_app)
            self._schedule_panel_fast_frame()  # 按住即高亮，但不等整图重绘

    def on_drag_motion(self, e):
        if getattr(self, "_press", None) is None:
            return
        dx = e.x_root - self._press[0]
        dy = e.y_root - self._press[1]
        # 拖出面板外：标记为"导出到桌面"，不再做面板内排序
        if self._press_app is not None and not self._pointer_in_panel(e.x_root, e.y_root):
            self._dragged_out = True
            return
        # 按住条目后只要移动就进入排序，不用长按等待
        if (self._reorder is None and self._press_app is not None
                and abs(dx) + abs(dy) > DRAG_THRESHOLD):
            self._begin_reorder()
        if self._reorder is not None:
            apps = self.cat.get("apps", [])
            if not apps:
                return
            # 鼠标事件每秒上百次：只记录状态与偏移，重绘合并到 60fps 帧循环
            self._drag_off = dy
            target = int((e.y - PANEL_HEAD) // PANEL_ROWH)
            target = max(0, min(len(apps) - 1, target))
            cur = self._reorder[1]
            if target != cur:
                if self._app_slots is None or len(self._app_slots) != len(apps):
                    self._app_slots = [float(i) for i in range(len(apps))]
                item = apps.pop(cur)
                old_slot = self._app_slots.pop(cur)
                apps.insert(target, item)
                self._app_slots.insert(target, old_slot)
                self._reorder[1] = target
                self.hover = ("app", target)
                self._animate_app_slots()
            self._schedule_panel_fast_frame()
            return

    def on_release(self, e):
        # 拖出面板：把条目导出为桌面快捷方式，原条目保留
        if self._dragged_out and self._press_item is not None:
            self.app.export_item_to_desktop(self._press_item)
            self._dragged_out = False
            self._drag_off = 0.0
            self._drag_base_slot = None
            self._press = None
            self._press_root = None
            self._press_app = None
            self._press_item = None
            if self._reorder is not None:
                self._reorder = None
                self._app_slots = None
                save_config(self.app.cfg)
            try:
                self.top.grab_release()
            except Exception:
                pass
            self.hover = None
            self.render()
            return
        if self._reorder is not None:
            self._reorder = None
            self._press = None
            self._press_app = None
            self._drag_off = 0.0
            self._drag_base_slot = None
            self._app_slots = None
            try:
                self.top.grab_release()
            except Exception:
                pass
            save_config(self.app.cfg)
            if not self._render_panel_fast():
                self.render()
            return
        if getattr(self, "_press", None) and abs(e.x_root - self._press[0]) + abs(e.y_root - self._press[1]) > 8:
            return
        h = self.hit(e.x, e.y)
        if not h:
            return
        kind, i = h
        if kind == "close":
            self.close()
        elif kind == "add":
            self.app.show_add_menu(self.idx, e.x_root, e.y_root, self.top)
        elif kind == "app":
            self.app.launch(i, self.idx)

    def on_drop(self, paths, x, y):
        """文件 / 快捷方式拖到面板：加入本分类。"""
        paths = [p for p in paths if p and os.path.exists(p)]
        if paths:
            self.app.add_files(paths, self.idx)

    def on_right(self, e):
        h = self.hit(e.x, e.y)
        if not h or h[0] != "app":
            return
        i = h[1]
        item = self.app.cfg["categories"][self.idx]["apps"][i]
        is_dir = os.path.isdir(item.get("path", ""))
        m = tk.Menu(self.top, tearoff=0)
        m.add_command(label="打开文件夹" if is_dir else "启动",
                      command=lambda: self.app.launch(i, self.idx))
        m.add_command(label="在资源管理器中显示",
                      command=lambda: self.app.reveal(i, self.idx))
        m.add_command(label="重命名", command=lambda: self.app.rename_app(i, self.idx))
        m.add_separator()
        m.add_command(label="从分类移除",
                      command=lambda: self.app.remove_app(i, self.idx))
        try:
            m.tk_popup(e.x_root, e.y_root)
        finally:
            m.grab_release()


# ================================================================ 主程序
class Dock:
    def __init__(self):
        global GLASS_ALPHA, FONT_INK, THEME, HOVER_ZOOM_MAX, HOVER_ZOOM_EASE
        first_run = not os.path.exists(CONFIG_FILE)
        self.cfg = load_config()
        GLASS_ALPHA = max(0.0, min(0.98,
                                    float(self.cfg.get("glass_alpha", GLASS_ALPHA))))
        THEME = self.cfg.get("theme", DEFAULT_THEME)
        if THEME not in ("dark", "light"):
            THEME = DEFAULT_THEME
        # 字色由主题派生：深色主题配白字，浅色主题配黑字
        FONT_INK = "light" if THEME == "dark" else "dark"
        try:
            HOVER_ZOOM_MAX = max(0.0, min(0.60,
                                float(self.cfg.get("hover_zoom", DEFAULT_HOVER_ZOOM))))
        except Exception:
            HOVER_ZOOM_MAX = DEFAULT_HOVER_ZOOM
        try:
            HOVER_ZOOM_EASE = max(0.08, min(0.70,
                                float(self.cfg.get("hover_speed", DEFAULT_HOVER_SPEED))))
        except Exception:
            HOVER_ZOOM_EASE = DEFAULT_HOVER_SPEED
        self.hover = None
        self.hits = []
        self.panel = None
        self._press = None
        self._drag = False
        # 分类格拖动排序状态：按住格子移动即排序
        self._press_cat = None
        self._cat_reorder = None     # [起始索引, 当前索引]
        self._sort_layout = (True, 9, 83)
        self._grid = None                 # 当前网格参数，排序/命中共用
        # 拖动动画状态
        self._lift = 0.0            # 提起程度 0..1，驱动缩放 + 投影 + 淡出
        self._lift_from = 0.0
        self._lift_target = 0.0
        self._lift_job = None
        self._glass_a = GLASS_ALPHA  # 当前有效玻璃遮挡（多行时自动抬高）
        self._lift_cache = {}       # 量化 lift 帧缓存：拖动中 lift 稳定，直接复用
        self._lift_t0 = 0.0         # 动画起始时间，用于固定 0.3s 时长
        self._cat_slots = None      # 分类格排序的视觉槽位（逐帧缓动到新位置）
        self._cat_slot_job = None
        self._fast_job = None       # 60fps 轻量帧调度（拖动 / 添加动画共用）
        self._drag_off = (0, 0)     # 排序时被按住的格子跟随指针的偏移
        self._drag_base_slot = None # 抓取时的原始槽位：被拖格子只跟手，不叠加让位缓动
        self._pop_cells = {}        # 新添加格子的弹出动画：idx -> 起始时间
        self._hover_zoom = {}       # 悬停放大（横竖共用）：idx -> 当前放大进度 0..1
        self._zoom_tiles = {}       # 悬停放大预烘焙帧：cell key -> [各档放大 tile]
        self._btn_pulse = None      # 按钮按压反馈：(kind, 起始时间)
        self._rgba = None
        self._W = self._H = 0

        self.root = tk.Tk()
        self.root.title(WINDOW_TITLE)
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", bool(self.cfg.get("topmost", True)))
        self.root.configure(bg="#ffffff")
        self.root.resizable(False, False)
        self.root.update_idletasks()
        # 逐像素 alpha 分层窗口：圆角真透明、边缘抗锯齿、拖动实时透视桌面
        self.surface = LayeredSurface(self.root)
        self._base_alpha = float(self.cfg.get("alpha", 1.0))
        self.surface.fade(self._base_alpha)

        # 分层窗口没有子控件，事件全部绑在顶层窗口上
        self.root.bind("<Button-1>", self.on_press)
        self.root.bind("<B1-Motion>", self.on_motion_drag)
        self.root.bind("<Motion>", self.on_motion)
        self.root.bind("<ButtonRelease-1>", self.on_release)
        self.root.bind("<Button-3>", self.on_right)
        self.root.bind("<Leave>", self.on_leave)

        self.render()
        self.clamp_position()
        self.root.update_idletasks()
        self.render()
        install_drop_hook(self.root, self.on_drop)
        # 系统托盘图标：驻留在任务栏「显示隐藏图标」面板里
        self._tray_menu_open = False
        self._tray_last_popup = 0.0
        install_tray(self.root, _frame_hwnd(self.root))
        # 托盘点击在 WNDPROC 里只记标志，由 Tk 主线程轮询处理（避免在 ctypes
        # 回调里重入 tkinter 导致 GIL 崩溃）。
        self._tray_poll()
        # 自动同步桌面：轮询桌面目录，增删对应单独格子
        self._sync_on = bool(self.cfg.get("sync_desktop", False))
        self._sync_seen = None
        self._sync_pending = False
        self.root.after(1200, self._sync_tick)
        if first_run:
            # 首次运行即写入开机自启，之后完全尊重菜单里的开关
            save_config(self.cfg)
            if not os.environ.get("DOCK_SELFTEST"):
                try:
                    set_autostart(True)
                except Exception:
                    pass

    # ---------------------------------------------------------- 渲染
    def _effective_glass_alpha(self, grid=None):
        """透明度由窗口真实 alpha 决定；浅色主题抬高下限保证浅底盖住壁纸。"""
        return effective_glass_alpha()

    def _grid_layout(self):
        """横竖统一按网格排布：默认按屏幕可用空间自动分行/列，也可固定每行数量。"""
        cats = self.cfg["categories"]
        n = max(1, len(cats))
        vertical = self.cfg.get("orientation") == "vertical"
        sw = self.root.winfo_screenwidth() or 1920
        sh = self.root.winfo_screenheight() or 1080
        try:
            per = max(0, int(self.cfg.get("per_row", 0) or 0))
        except Exception:
            per = 0
        if vertical:
            cw, ch, gap, px, py = 72, 78, 5, 7, 9
            btn, btnh = 36, 30
            avail = sh - py * 2 - 8 - btnh
            auto = max(1, (avail + gap) // (ch + gap))
            per_line = max(1, min(per if per > 0 else auto, n))
            lines = max(1, (len(cats) + per_line - 1) // per_line)
            step_x, step_y = cw + gap, ch + gap
            w = px * 2 + lines * cw + (lines - 1) * gap
            h = py * 2 + per_line * ch + (per_line - 1) * gap + 8 + btnh
            bx, by = px + 2, py + (per_line - 1) * step_y + ch + 6
        else:
            cell, gap, px, py, btn = 48, 9, 10, 10, 34
            reserve = btn * 2 + BUTTON_GAP + 12 + 8
            avail = sw - px * 2 - reserve
            auto = max(1, (avail + gap) // (cell + gap))
            per_line = max(1, min(per if per > 0 else auto, n))
            lines = max(1, (len(cats) + per_line - 1) // per_line)
            step_x = step_y = cell + gap
            w = px * 2 + per_line * cell + (per_line - 1) * gap + reserve
            h = py * 2 + lines * cell + (lines - 1) * gap
            bx = px + per_line * cell + (per_line - 1) * gap + 12
            by = py + 8
        return {"vertical": vertical, "per_line": per_line, "lines": lines,
                "step_x": step_x, "step_y": step_y, "px": px, "py": py,
                "cw": ch if vertical else cell, "ch": ch if vertical else cell,
                "w": w, "h": h, "bx": bx, "by": by, "btn": btn,
                "btn_h": btnh if vertical else btn}

    def _button_rects(self, g):
        """按钮位置只从这里取，横竖 / 排序快路径 / 命中区保持完全一致。"""
        bw, bh = g["btn"], g["btn_h"]
        x, y = g["bx"], g["by"]
        add = (x, y, x + bw, y + bh)
        menu = (x + bw + BUTTON_GAP, y, x + bw * 2 + BUTTON_GAP, y + bh)
        return {"add": add, "menu": menu}

    def _slot_xy(self, slot, g):
        """槽位（可为小数，用于排序滑动）→ 画布内的左上角坐标。"""
        n = len(self.cfg["categories"])
        if n <= 0 or g is None:
            return (g["px"], g["py"]) if g else (0, 0)
        i = max(0, min(n - 1, int(slot)))
        frac = max(0.0, min(1.0, slot - int(slot)))
        def pos(k):
            k = max(0, min(n - 1, k))
            if g["vertical"]:
                col, row = divmod(k, g["per_line"])
            else:
                row, col = divmod(k, g["per_line"])
            return (g["px"] + col * g["step_x"], g["py"] + row * g["step_y"])
        x0, y0 = pos(i)
        x1, y1 = pos(i + 1)
        return (x0 + (x1 - x0) * frac, y0 + (y1 - y0) * frac)

    def _slot_index_at(self, x, y):
        """窗口内坐标 → 最近的槽位索引（网格排序用）。"""
        g = getattr(self, "_grid", None)
        n = len(self.cfg["categories"])
        if not g or n == 0:
            return 0
        best, bd = 0, None
        for i in range(n):
            sx, sy = self._slot_xy(float(i), g)
            d = (x - sx - g["cw"] / 2.0) ** 2 + (y - sy - g["ch"] / 2.0) ** 2
            if bd is None or d < bd:
                bd, best = d, i
        return best

    def render(self):
        cats = self.cfg["categories"]
        vertical = self.cfg.get("orientation") == "vertical"
        hover = self.hover
        self.hits = []
        grid = self._grid_layout()
        self._grid = grid
        self._glass_a = self._effective_glass_alpha(grid)
        w, h = grid["w"], grid["h"]
        cw, ch = grid["cw"], grid["ch"]
        px, py = grid["px"], grid["py"]

        self._W, self._H = w, h
        img, d = make_canvas(w, h)
        g = build_glass_base(w, h)
        self._gbase = g
        self._static_base = g
        self.ink, self.ink_mid, self.ink_light = ink_for(self._static_base)
        panel_box = (3, 3, w - 4, h - 4)
        pr = 18 if vertical else 16
        # 不再画外阴影：圆形外的模糊投影会被窗口矩形裁掉，正是脏边来源
        # 底板与 hover 无关，缓存后鼠标移动不再逐帧合成整张 3.3M 像素玻璃
        pkey = (vertical, w, h, self._glass_a, id(g))
        pane = _PANE_CACHE.get(pkey)
        if pane is None:
            pane = Image.new("RGBA", (w * SS, h * SS), (0, 0, 0, 0))
            glass_surface(pane, panel_box, pr, g, tint=(226, 237, 250),
                          strength=0.10, veil=0.03, opacity=self._glass_a)
            if len(_PANE_CACHE) >= _PANE_MAX:
                _PANE_CACHE.clear()
                _PANE_SMALL_CACHE.clear()
            _PANE_CACHE[pkey] = pane
            _PANE_SMALL_CACHE[pkey] = finalize(pane, w, h)
        img.alpha_composite(pane)

        slots = self._cat_slots
        if slots is None or len(slots) != len(cats):
            slots = [float(i) for i in range(len(cats))]
        for i, cat in enumerate(cats):
            slot = slots[i]
            x0, y0 = self._slot_xy(slot, grid)
            tw, th = cw, ch
            x1, y1 = x0 + tw, y0 + th
            cell_box = (x0, y0, x1, y1)
            hot = hover == ("cat", i)
            # 外观只随内容 / hover / 玻璃底变化；排序动画只改位置，直接复用格子图
            key = (vertical, cell_fingerprint(cat), hot, FONT_INK,
                   self._glass_a, GLASS_TINT, id(g))
            tile = _CELL_TILE_CACHE.get(key)
            if tile is None:
                tile_img, tile_d = make_canvas(tw, th)
                tile_hover = ("cat", i) if hot else None
                if vertical:
                    self._draw_v_cell(tile_d, tile_img, cat, i,
                                      (0, 0, tw, th), tile_hover, cell_box)
                else:
                    self._draw_h_cell(tile_d, tile_img, cat, i,
                                      (0, 0, tw, th), tile_hover, cell_box)
                tile = tile_img
                if len(_CELL_TILE_CACHE) >= _CELL_TILE_MAX:
                    _CELL_TILE_CACHE.clear()
                    _SMALL_TILE_CACHE.clear()
                _CELL_TILE_CACHE[key] = tile
                # 同步烘一份物理像素版：排序滑动帧直接拼小图，不再做 SS 缩放+锐化
                if key not in _SMALL_TILE_CACHE:
                    _SMALL_TILE_CACHE[key] = finalize(tile, tw, th)
                # 预烘 hover 版：此后按下 / 悬停 / 拖动只拼小图，不再整栏重绘
                hk = (vertical, cell_fingerprint(cat), True, FONT_INK,
                      self._glass_a, GLASS_TINT, id(g))
                if hk not in _SMALL_TILE_CACHE:
                    himg, hd = make_canvas(tw, th)
                    if vertical:
                        self._draw_v_cell(hd, himg, cat, i,
                                          (0, 0, tw, th), ("cat", i), cell_box)
                    else:
                        self._draw_h_cell(hd, himg, cat, i,
                                          (0, 0, tw, th), ("cat", i), cell_box)
                    _CELL_TILE_CACHE[hk] = himg
                    _SMALL_TILE_CACHE[hk] = finalize(himg, tw, th)
            img.alpha_composite(tile, (int(x0 * SS), int(y0 * SS)))
            # 命中区固定在最终槽位：动画期间点哪个格子对应的就是最终顺序
            fx, fy = self._slot_xy(float(i), grid)
            self.hits.append(("cat", i, fx, fy, fx + cw, fy + ch))

        # 底部 / 右侧按钮：添加图标 + 主菜单（横竖切换在菜单里）
        rects = self._button_rects(grid)
        bkey = (vertical, w, h, self._glass_a, id(g), bool(getattr(self, "ink", None)))
        blayer = _BUTTON_LAYER_CACHE.get(bkey)
        if blayer is None:
            bimg, bd = make_canvas(w, h)
            self._draw_button(bd, bimg, rects["add"], "add", False)
            self._draw_button(bd, bimg, rects["menu"], "menu", False)
            blayer = bimg
            if len(_BUTTON_LAYER_CACHE) >= _PANE_MAX:
                _BUTTON_LAYER_CACHE.clear()
                _BUTTON_LAYER_SMALL_CACHE.clear()
            _BUTTON_LAYER_CACHE[bkey] = blayer
            _BUTTON_LAYER_SMALL_CACHE[bkey] = finalize(bimg, w, h)
        # hover 时单独画一层清晰按钮；其余帧直接叠缓存层
        img.alpha_composite(blayer, (0, 0))
        if hover in (("add", 0), ("menu", 0)):
            self._draw_button(d, img, rects[hover[0]], hover[0], True)
        self.hits.append(("add", 0, *rects["add"]))
        self.hits.append(("menu", 0, *rects["menu"]))

        self._rgba = finalize(img, w, h)
        self._lift_cache.clear()      # 底图变了，旧的浮起帧失效
        self.root.geometry("%dx%d" % (w, h))
        self._apply_lift()

    def _cell_glass(self, img, subbox, box, base_box, radius, **kw):
        """格子画在独立小画布时，把子区域映射回主画布取背景。"""
        if base_box is None:
            bb = None
        else:
            bb = (base_box[0] + subbox[0] - box[0],
                  base_box[1] + subbox[1] - box[1],
                  base_box[0] + subbox[2] - box[0],
                  base_box[1] + subbox[3] - box[1])
        glass_surface(img, subbox, radius, self._gbase, base_box=bb, **kw)

    def _draw_h_cell(self, d, img, cat, i, box, hover, base_box=None):
        x0, y0, x1, y1 = box
        c = hex2rgb(cat["color"])
        hot = hover == ("cat", i)
        self._cell_glass(img, box, box, base_box, 14, tint=c,
                         strength=GLASS_TINT * (0.78 if hot else 1.0),
                         hover=hot, veil=0.05, opacity=self._glass_a + 0.10)
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        if is_launch(cat):
            # 单独图标 / 文件夹：显示真实图标，点开即启动
            ic = get_real_icon(cat.get("path", ""), 30)
            if ic is not None:
                # cx/cy 是逻辑坐标，偏移必须同样换算到物理像素，否则图标
                # 会被画到卡片左上角并裁切（横向图标错位 / 发糊的根因）。
                img.alpha_composite(ic.convert("RGBA"),
                                    (int((cx - 15) * SS), int((cy - 15) * SS)))
            return
        apps = cat.get("apps", [])
        show_icon = cat.get("show_icon", True)
        if show_icon:
            style = cat.get("icon", "star")
            g_shadow, g_main = self._glyph_colors(cat)
            draw_glyph(d, cx + 0.8, cy + 1.4, 25, style, fill=g_shadow)
            draw_glyph(d, cx, cy - 0.4, 25, style, fill=g_main)
        elif apps:
            # 关掉默认图标后，改显示分类里第一个应用的真实图标
            ic = get_real_icon(apps[0]["path"], 30)
            if ic is not None:
                img.alpha_composite(ic.convert("RGBA"),
                                    (int((cx - 15) * SS), int((cy - 15) * SS)))
        n = len(apps)
        if n:
            bx0, by0, bx1, by1 = x1 - 18, y1 - 18, x1 - 1, y1 - 1
            self._cell_glass(img, (bx0, by0, bx1, by1), box, base_box, 9,
                             tint=(255, 255, 255), strength=0.72, veil=0.07,
                             opacity=0.94)
            d.text(((bx0 + bx1) / 2, (by0 + by1) / 2), str(min(n, 99)),
                   font=font(10, True), fill=TEXT_DARK, anchor="mm")

    def _draw_v_cell(self, d, img, cat, i, box, hover, base_box=None):
        x0, y0, x1, y1 = box
        c = hex2rgb(cat["color"])
        hot = hover == ("cat", i)
        if hot:
            self._cell_glass(img, box, box, base_box, 14, tint=(214, 230, 248),
                             strength=0.20, hover=True, veil=0.05,
                             opacity=self._glass_a)
        # 图标卡片与下方文字共用格子中心轴：此前写死 x0+12（按 72 宽算），
        # 而竖向格子实际绘制宽度是 78，导致卡片比文字偏左 3px。
        isz = 48
        ix = x0 + ((x1 - x0) - isz) / 2.0
        iy = y0 + 3
        # 真实图标直接贴出（自身已被 _round_icon 裁成圆角），与分类条目面板
        # 一致，不再垫一层浅色圆角玻璃卡片——那层卡片就是图标旁"填充"的来源。
        # 矢量字形分类的卡片保留在下方 else 分支里。
        apps = cat.get("apps", [])
        show_icon = cat.get("show_icon", True)
        if is_launch(cat):
            # 单独图标 / 文件夹：真实图标，无数量角标
            ic = get_real_icon(cat.get("path", ""), isz)
            if ic is not None:
                img.alpha_composite(ic.convert("RGBA"),
                                    (int(ix * SS), int(iy * SS)))
        elif apps and not show_icon:
            # 关掉默认图标后，改显示分类里第一个应用的真实图标
            ic = get_real_icon(apps[0]["path"], isz)
            if ic is not None:
                img.alpha_composite(ic.convert("RGBA"),
                                    (int(ix * SS), int(iy * SS)))
        else:
            self._cell_glass(img, (ix, iy, ix + isz, iy + isz), box, base_box,
                             12, tint=c, strength=GLASS_TINT + 0.10, veil=0.06,
                             opacity=self._glass_a + 0.16)
            if show_icon:
                g_shadow, g_main = self._glyph_colors(cat)
                draw_glyph(d, ix + isz / 2 + 0.6, iy + isz / 2 + 1.0, 26,
                           cat.get("icon", "star"), fill=g_shadow)
                draw_glyph(d, ix + isz / 2, iy + isz / 2, 26,
                           cat.get("icon", "star"), fill=g_main)
        n = 0 if is_launch(cat) else len(apps)
        if n:
            bx0, by0, bx1, by1 = ix + isz - 13, iy + isz - 13, ix + isz + 2, iy + isz + 2
            self._cell_glass(img, (bx0, by0, bx1, by1), box, base_box, 8,
                             tint=(255, 255, 255), strength=0.72, veil=0.07,
                             opacity=0.94)
            d.text(((bx0 + bx1) / 2, (by0 + by1) / 2), str(min(n, 99)),
                   font=font(10, True), fill=TEXT_DARK, anchor="mm")
        f = font(13, True)
        name_ink = ink_for_cat(cat)[0]
        draw_label(d, ((x0 + x1) / 2, y1 - 9), shorten(cat["name"], f, 66),
                   f, name_ink)

    def _glyph_colors(self, cat):
        """分类默认图标配色跟随主题，不再按分类自身颜色猜明暗。
        白色主题（深色底白字）→ 白色图标；黑色配色（浅色底黑字）→ 黑色图标。
        阴影永远与主色反相，保证在彩色卡片上边缘清晰、不抖。"""
        if THEME == "dark":
            return (18, 24, 38), (246, 249, 255)   # 深影 + 白图标
        return (255, 255, 255), (36, 48, 70)       # 浅影 + 黑图标

    def _draw_button(self, d, img, rect, kind, hovered):
        """清晰的圆角按钮：加号是等臂粗线，设置是三条横线（旧版竖点像字母 i）。"""
        x, y, x1, y1 = rect
        w, h = x1 - x, y1 - y
        dark = getattr(self, "ink", TEXT_DARK) == TEXT_ON_DARK
        glass_surface(img, rect, 10, self._gbase,
                      tint=(255, 255, 255) if dark else (198, 214, 238),
                      strength=0.30 if dark else 0.34,
                      hover=hovered, veil=0.05,
                      opacity=min(0.98, self._glass_a + 0.24))
        # 细描边让按钮在浅 / 深背景上都有完整轮廓，不再糊成一小块
        edge = (255, 255, 255, 190) if dark else (255, 255, 255, 225)
        d.rounded_rectangle((x + 0.6, y + 0.6, x1 - 0.6, y1 - 0.6),
                            radius=10, outline=edge, width=1)
        ink = TEXT_ON_DARK if dark else TEXT_DARK
        cx, cy = x + w / 2.0, y + h / 2.0
        arm = min(8.0, max(5.0, (min(w, h) - 10) / 2.0))
        if kind == "add":
            d.line([(cx - arm, cy), (cx + arm, cy)], fill=ink, width=2)
            d.line([(cx, cy - arm), (cx, cy + arm)], fill=ink, width=2)
            for px, py in ((cx - arm, cy), (cx + arm, cy),
                           (cx, cy - arm), (cx, cy + arm)):
                d.ellipse((px - 1, py - 1, px + 1, py + 1), fill=ink)
        else:
            half = min(8.0, max(5.0, (w - 12) / 2.0))
            for dy in (-5.5, 0, 5.5):
                d.line([(cx - half, cy + dy), (cx + half, cy + dy)],
                       fill=ink, width=2)
                d.ellipse((cx - half - 0.8, cy + dy - 0.8,
                           cx - half + 0.8, cy + dy + 0.8), fill=ink)
                d.ellipse((cx + half - 0.8, cy + dy - 0.8,
                           cx + half + 0.8, cy + dy + 0.8), fill=ink)

    # ---------------------------------------------------------- 交互
    def hit(self, x, y):
        for kind, i, x0, y0, x1, y1 in self.hits:
            if x0 <= x <= x1 and y0 <= y <= y1:
                return (kind, i)
        return None

    def clamp_position(self):
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        w = self._W or 200
        h = self._H or 70
        x = max(0, min(int(self.cfg.get("x", 120)), max(0, sw - w - 4)))
        y = max(0, min(int(self.cfg.get("y", 120)), max(0, sh - h - 4)))
        self.root.geometry("+%d+%d" % (x, y))

    def window_pos(self):
        """真实屏幕坐标：Tk 的 winfo_x/y 在无边框分层窗口上会偏几个像素，
        用 GetWindowRect 才能让拖动严丝合缝地跟手"""
        r = wt.RECT()
        if self.surface.hwnd and user32.GetWindowRect(self.surface.hwnd, byref(r)):
            return int(r.left), int(r.top)
        return self.root.winfo_x(), self.root.winfo_y()

    # ---------------------------------------------------------- 拖动动画
    LIFT_MS = 300                  # 浮起 / 放下动画固定 0.3s
    LIFT_STEPS = 10                # lift 量化档位，预生成后拖动中直接复用

    def _animate_lift(self, target):
        """把"提起程度"在 0.3s 内缓动到目标值（缓出曲线，收尾更自然）。"""
        self._lift_from = self._lift
        self._lift_target = target
        self._lift_t0 = time.perf_counter()
        if self._lift_job is not None:
            try:
                self.root.after_cancel(self._lift_job)
            except Exception:
                pass
        self._step_lift()

    def _step_lift(self):
        elapsed = (time.perf_counter() - self._lift_t0) * 1000.0
        t = min(1.0, elapsed / self.LIFT_MS)
        ease = 1.0 - (1.0 - t) ** 3       # easeOutCubic
        self._lift = self._lift_from + (self._lift_target - self._lift_from) * ease
        if t >= 1.0:
            self._lift = self._lift_target
            self._lift_job = None
        else:
            self._lift_job = self.root.after(frame_delay(), self._step_lift)
        self._apply_lift()

    def _make_lift_frame(self, lift):
        """生成某一档浮起位图（缩放 + 投影），只在首次用到该档时计算。"""
        W, H = self._rgba.size
        s = 1.0 - 0.055 * lift
        nw, nh = max(1, int(W * s)), max(1, int(H * s))
        inner = self._rgba.resize((nw, nh), Image.LANCZOS)
        ox, oy = (W - nw) // 2, (H - nh) // 2
        shadow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        sd = ImageDraw.Draw(shadow)
        off = max(2, int(4 * lift))
        sd.rounded_rectangle([ox + off, oy + off + 3, ox + nw + off, oy + nh + off],
                             radius=int(18 * s), fill=(18, 28, 48, int(115 * lift)))
        shadow = shadow.filter(ImageFilter.GaussianBlur(max(1.0, 4 * lift)))
        out = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        out.alpha_composite(shadow)
        out.alpha_composite(inner, (ox, oy))
        return out

    def _apply_lift(self):
        """基于当前 _rgba 叠加浮起效果推给分层窗口；浮起帧量化缓存避免每帧重算。"""
        if self._rgba is None:
            return
        lift = self._lift
        # 淡出：提起时更透一点，像把玻璃拿离桌面
        self.surface.fade(self._base_alpha * (1.0 - 0.12 * lift))
        if lift < 0.008:
            self.surface.push(self._rgba)
            return
        q = max(1, min(self.LIFT_STEPS, int(round(lift * self.LIFT_STEPS))))
        frame = self._lift_cache.get(q)
        if frame is None:
            frame = self._make_lift_frame(q / float(self.LIFT_STEPS))
            self._lift_cache[q] = frame
        self.surface.push(frame)

    def pulse_button(self, kind):
        """点击加号 / 设置时的按压涟漪，菜单弹出前先给一帧反馈。"""
        self._btn_pulse = (kind, time.perf_counter())
        self._schedule_fast_frame()

    def pop_cells(self, indices):
        """新格子从小弹到大并亮一圈，替代旧版只会 hover 360ms 的弱反馈。"""
        now = time.perf_counter()
        for i in indices:
            self._pop_cells[i] = now
        self._schedule_fast_frame()

    def _animate_cat_slots(self):
        """换位后由统一帧循环让格子快速滑到新槽位（手机桌面式让位）。"""
        cats = self.cfg["categories"]
        if self._cat_slots is None or len(self._cat_slots) != len(cats):
            self._cat_slots = [float(i) for i in range(len(cats))]
        self._schedule_fast_frame()

    def _schedule_fast_frame(self):
        """把高频鼠标事件合并成最多 60fps 的一次轻量重绘。"""
        if self._fast_job is not None:
            return
        self._fast_job = self.root.after(frame_delay(), self._fast_frame)

    def _fast_frame(self):
        self._fast_job = None
        slots = self._cat_slots
        moving = False
        if slots:
            for i in range(len(slots)):
                d = i - slots[i]
                if abs(d) > 0.01:
                    slots[i] += d * REORDER_EASE
                    moving = True
                else:
                    slots[i] = float(i)
        zooming = self._step_hover_zoom()
        self.render_fast()
        if moving or self._pop_cells or self._btn_pulse or zooming:
            self._schedule_fast_frame()
        elif slots is not None:
            self._cat_slots = None
            self.render_fast()

    def _step_hover_zoom(self):
        """悬停放大的缓动推进：每个有记录的格子朝目标（悬停=1，其余=0）逼近。

        横竖排都运行（放大倍率设为 0 时等于关闭动画）；返回是否仍有格子未收敛，
        用于决定要不要继续 60fps 帧循环。
        """
        g = getattr(self, "_grid", None)
        if not g or HOVER_ZOOM_MAX <= 0.001:
            if self._hover_zoom:
                self._hover_zoom.clear()
            return False
        hover = self.hover
        target_idx = hover[1] if (hover and hover[0] == "cat") else None
        if target_idx is not None and target_idx not in self._hover_zoom:
            self._hover_zoom[target_idx] = 0.0
        active = False
        for idx in list(self._hover_zoom.keys()):
            target = 1.0 if idx == target_idx else 0.0
            cur = self._hover_zoom[idx]
            d = target - cur
            if abs(d) > 0.01:
                self._hover_zoom[idx] = cur + d * HOVER_ZOOM_EASE
                active = True
            else:
                if target == 0.0:
                    del self._hover_zoom[idx]
                else:
                    self._hover_zoom[idx] = 1.0
        return active

    def _zoom_tile(self, key, base, step, grid):
        """取某格第 step 档的预烘焙放大图，返回 (放大块, 锚点左偏移, 锚点上移)。

        所有档位都画进同一张固定尺寸的画布（按最大档预留边距），放大锚点恒定，
        绘制坐标用整数——避免逐帧 resize + 浮点取整造成的抖动。首次用到才烘焙。
        """
        cw, ch = grid["cw"], grid["ch"]
        # 倍率进 key：设置里改倍率后自动重新烘焙，不会命中旧倍率的旧图
        zkey = key + (round(HOVER_ZOOM_MAX, 4),)
        max_pad = int(math.ceil(max(cw, ch) * HOVER_ZOOM_MAX / 2.0)) + 2
        frames = self._zoom_tiles.get(zkey)
        if frames is None:
            side_w, side_h = cw + 2 * max_pad, ch + 2 * max_pad
            frames = []
            for s in range(1, HOVER_ZOOM_STEPS + 1):
                scale = 1.0 + HOVER_ZOOM_MAX * (s / float(HOVER_ZOOM_STEPS))
                nw = max(1, int(round(cw * scale)))
                nh = max(1, int(round(ch * scale)))
                pad_x = (side_w - nw) // 2
                pad_y = (side_h - nh) // 2
                canvas = Image.new("RGBA", (side_w, side_h), (0, 0, 0, 0))
                canvas.alpha_composite(
                    base.resize((nw, nh), Image.LANCZOS), (pad_x, pad_y))
                # 放大块始终居中于固定画布，画布中心恒等于原格子中心，
                # 故画布左上角相对原格子左上角的偏移恒为 max_pad（各档一致，不抖）
                frames.append(canvas)
            if len(self._zoom_tiles) > 48:
                self._zoom_tiles.clear()
            self._zoom_tiles[zkey] = frames
        frame = frames[min(len(frames), max(1, step)) - 1]
        return frame, max_pad, max_pad

    def render_fast(self):
        """排序 / 悬停 / 添加动画专用：直接拼物理像素缓存块，不重建玻璃。

        鼠标移动每秒上百次，任何一次完整 render（建 3 倍画布 + 玻璃 + 锐化）
        都会让拖动明显发涩。这里只做几次 alpha_composite，实测 50 格 < 2ms。
        """
        grid = getattr(self, "_grid", None)
        if not grid or not getattr(self, "_W", 0):
            return self.render()
        cats = self.cfg["categories"]
        base = self._gbase
        w, h = self._W, self._H
        vertical = grid["vertical"]
        pkey = (vertical, w, h, self._glass_a, id(base))
        bkey = (vertical, w, h, self._glass_a, id(base),
                bool(getattr(self, "ink", None)))
        pane = _PANE_SMALL_CACHE.get(pkey)
        blayer = _BUTTON_LAYER_SMALL_CACHE.get(bkey)
        if pane is None or blayer is None:
            return self.render()
        out = pane.copy()
        slots = self._cat_slots
        if slots is None or len(slots) != len(cats):
            slots = [float(i) for i in range(len(cats))]
        # 用「当前索引」而不是起始索引：换位后真正被抓住的是 current 位置的格子。
        # 用 [0] 会把指针位移套到已被挤走的原格子，看起来像图标互相乱跳。
        drag_idx = self._cat_reorder[1] if self._cat_reorder else None
        now = time.perf_counter()
        raised = []   # 正在放大的格子：主循环后叠到最上层，像 dock 一样压住邻格边缘
        for i, cat in enumerate(cats):
            hot = (self.hover == ("cat", i) or i == drag_idx
                   or i in self._pop_cells)
            key = (vertical, cell_fingerprint(cat), hot, FONT_INK,
                   self._glass_a, GLASS_TINT, id(base))
            tile = _SMALL_TILE_CACHE.get(key)
            if tile is None:
                return self.render()      # 缓存未预热，退回完整渲染一次
            # 被拖格子固定在「抓取槽位 + 指针位移」，其他格子才做让位缓动；
            # 若被拖格子也跟着缓动槽位走，会越飘越远（拖不动的手感根因）。
            if i == drag_idx and self._drag_base_slot is not None:
                x0, y0 = self._slot_xy(self._drag_base_slot, grid)
                x0 += self._drag_off[0]
                y0 += self._drag_off[1]
            else:
                x0, y0 = self._slot_xy(slots[i], grid)
            pop_t = None
            if i in self._pop_cells:
                pop_t = (now - self._pop_cells[i]) / POP_SEC
                if pop_t >= 1.0:
                    del self._pop_cells[i]
                    pop_t = None
            # 鼠标停留放大（横竖都用）：档位化预烘焙帧，帧循环只切现成图、整数定位，
            # 不再逐帧 resize + 取整（那正是放大过程抖动的根源）。
            zoom = self._hover_zoom.get(i, 0.0)
            if zoom > 0.01:
                step = max(1, min(HOVER_ZOOM_STEPS,
                                  int(round(zoom * HOVER_ZOOM_STEPS))))
                ztile, ox, oy = self._zoom_tile(key, tile, step, grid)
                raised.append((zoom, ztile, int(x0) - ox, int(y0) - oy, cat))
            else:
                out.alpha_composite(tile, (int(x0), int(y0)))
                if pop_t is not None:
                    ring = ImageDraw.Draw(out)
                    a = int(190 * (1.0 - pop_t))
                    col = hex2rgb(cat.get("color", "#7C86E8")) + (a,)
                    ring.rounded_rectangle(
                        (int(x0), int(y0), int(x0 + grid["cw"]),
                         int(y0 + grid["ch"])),
                        radius=12, outline=col, width=2)
        # 放大格子最后画：进度大的压在上面，边缘盖住相邻格子，观感自然
        for zoom, ztile, ix0, iy0, cat in sorted(raised, key=lambda r: r[0]):
            out.alpha_composite(ztile, (ix0, iy0))
        out.alpha_composite(blayer, (0, 0))
        # 按钮按压涟漪：短暂外扩的细框，给出"选中了"的即时反馈
        pulse = getattr(self, "_btn_pulse", None)
        if pulse:
            kind, t0 = pulse
            pt = (now - t0) / 0.18   # 180ms 涟漪；perf_counter 是秒，不能除以 180
            if pt >= 1.0:
                self._btn_pulse = None
            else:
                r = self._button_rects(grid)[kind]
                pd = ImageDraw.Draw(out)
                grow = int(5 * pt)
                ring_ink = ((255, 255, 255) if self.ink == TEXT_ON_DARK
                            else (72, 108, 176))
                pd.rounded_rectangle(
                    (r[0] - grow, r[1] - grow, r[2] + grow, r[3] + grow),
                    radius=12, outline=ring_ink + (int(210 * (1 - pt)),),
                    width=2)
        self._rgba = out
        self.surface.push(out)
        # 命中区始终按最终槽位，动画期间点击落到正确格子
        self.hits = []
        for i in range(len(cats)):
            fx, fy = self._slot_xy(float(i), grid)
            self.hits.append(("cat", i, fx, fy,
                              fx + grid["cw"], fy + grid["ch"]))
        rects = self._button_rects(grid)
        self.hits.append(("add", 0, *rects["add"]))
        self.hits.append(("menu", 0, *rects["menu"]))
        return True

    def _render_sort_frame(self):
        """兼容旧调用：排序帧走统一轻量合成。"""
        return self.render_fast()

    def _step_cat_slots(self):
        self._cat_slot_job = None
        self._schedule_fast_frame()

    def _begin_cat_reorder(self):
        """按住分类格后一移动就进入排序：格子高亮并跟随鼠标。"""
        if self._press_cat is None or self._cat_reorder is not None:
            return
        self._cat_reorder = [self._press_cat, self._press_cat]
        self.hover = ("cat", self._press_cat)
        self._drag_off = (0, 0)
        self._drag_base_slot = float(self._press_cat)
        self._pop_cells.clear()
        if self.panel:
            self.panel.close()
        try:
            self.root.grab_set()
        except Exception:
            pass
        self.render_fast()

    def _panel_matches(self, idx):
        """按分类 id 判断面板是否属于该格；排序后索引变了也不会误开新面板。"""
        if self.panel is None or idx is None or not (0 <= idx < len(self.cfg["categories"])):
            return False
        return (self.panel.cat.get("id")
                == self.cfg["categories"][idx].get("id"))

    def on_press(self, e):
        # 用屏幕绝对坐标记起点：窗口跟随鼠标移动时，窗口内相对坐标几乎不变，
        # 用 e.x/e.y 会让拖动"黏住"，这是之前拖动有问题的根因
        wx, wy = self.window_pos()
        self._press = (e.x_root, e.y_root, wx, wy)
        self._drag = False
        h = self.hit(e.x, e.y)
        self._press_cat = h[1] if (h and h[0] == "cat") else None
        if self._press_cat is not None:
            self.hover = ("cat", self._press_cat)
            self.render_fast()  # 按住即高亮，但不做整栏重绘（拖动流畅的关键）
        # 按在别的格子才立即收起面板；按在当前分类格先保留，交给 on_release 做开关
        if self.panel and not self._panel_matches(self._press_cat):
            self.panel.close()

    def on_motion_drag(self, e):
        dx = e.x_root - self._press[0] if self._press else 0
        dy = e.y_root - self._press[1] if self._press else 0
        shift = bool(e.state & 0x0001)
        # 按住分类格后一移动就进入排序；Shift+拖动始终表示移动整条栏。
        # 排序不受"锁定位置"影响——那个开关只锁窗口位置。
        if (self._cat_reorder is None and self._press_cat is not None
                and not shift and abs(dx) + abs(dy) > DRAG_THRESHOLD):
            self._begin_cat_reorder()
        # 分类格排序模式：按鼠标所在位置换算目标格并实时重排
        if self._cat_reorder is not None:
            # 鼠标事件可能每秒上百次：只记录状态，真正重绘合并到 60fps 帧循环
            self._drag_off = (dx, dy)
            target = self._slot_index_at(e.x, e.y)
            cur = self._cat_reorder[1]
            if target != cur:
                cats = self.cfg["categories"]
                if self._cat_slots is None or len(self._cat_slots) != len(cats):
                    self._cat_slots = [float(i) for i in range(len(cats))]
                moving = cats.pop(cur)
                moved_slot = self._cat_slots.pop(cur)
                cats.insert(target, moving)
                self._cat_slots.insert(target, moved_slot)
                self._cat_reorder[1] = target
                self.hover = ("cat", target)
            self._schedule_fast_frame()
            return
        if not self._press or self.cfg.get("locked"):
            return
        if abs(dx) + abs(dy) > DRAG_THRESHOLD and not self._drag:
            self._press_cat = None
            self._drag = True
            self.hover = None
            if self.panel:
                self.panel.close()
            # 拖起：浮起动画（平滑淡出 + 轻微缩放 + 投影），像把玻璃"拿起来"
            self._animate_lift(1.0)
        if self._drag:
            self.root.geometry("+%d+%d" % (self._press[2] + dx, self._press[3] + dy))
            # UpdateLayeredWindow 的 pptDst=NULL：内容自动跟随窗口，无需每帧重推位图。
            # 每帧 push 要对整张图做 split/预乘/tobytes（实测 3.3ms），是拖动掉帧主因。
            # lift 动画由 _step_lift 自己 push；只有动画已结束、位置变化时才跳到这里，
            # 此时位图内容没变，直接不 push。
            if self._lift_job is not None or abs(self._lift - self._lift_target) > 0.008:
                self._apply_lift()

    def on_motion(self, e):
        if self._drag or self._cat_reorder is not None:  # 拖动/排序中不改 hover
            return
        h = self.hit(e.x, e.y)
        if h != self.hover:
            self.hover = h
            # 悬停放大（横竖共用）交给帧循环缓动驱动；倍率为 0 时帧循环空转一帧即停
            self._schedule_fast_frame()

    def on_leave(self, e):
        if self._drag or self._cat_reorder is not None:
            return
        self.hover = None
        # 有正在放大的格子时交给帧循环缓动缩回
        self._schedule_fast_frame()

    # ---------------------------------------------------------- 桌面自动同步
    SYNC_INTERVAL = 2500   # ms

    def _desktop_paths(self):
        """桌面上的快捷方式 / 文件夹 / 文件（排除系统隐藏项）。"""
        try:
            names = set(os.listdir(DESKTOP))
        except Exception:
            return {}
        out = {}
        for name in names:
            if name.startswith("~$") or name in ("desktop.ini", ".DS_Store"):
                continue
            p = os.path.join(DESKTOP, name)
            if os.path.isdir(p):
                out[p.lower()] = (p, "folder")
            else:
                ext = os.path.splitext(name)[1].lower()
                if ext in (".lnk", ".url", ".exe") or ext == "":
                    out[p.lower()] = (p, "app")
        return out

    def _sync_tick(self):
        interval = self.SYNC_INTERVAL
        if self._sync_on and not (self._drag or self._cat_reorder is not None):
            try:
                self.sync_desktop(quiet=True)
                if self._sync_pending:      # 还有没加完的，快速补完
                    interval = 400
            except Exception:
                pass
        try:
            self.root.after(interval, self._sync_tick)
        except Exception:
            pass

    SYNC_BATCH = 6

    def sync_desktop(self, quiet=False):
        """把桌面新增项加为单独格子、已删除项从主栏移除（只管带 sync 标记的）。

        新增分批进行：桌面一次多出几十个图标时，旧版一次性添加并重绘会卡 200ms，
        现在每轮最多加 6 个，剩余的在下一轮（400ms 后）继续。
        """
        current = self._desktop_paths()
        cats = self.cfg["categories"]
        synced = {c.get("path", "").lower(): c for c in cats
                  if c.get("sync") and is_launch(c)}
        changed = False
        # 桌面已不存在的同步项 -> 移除
        for key in [k for k in synced if k not in current]:
            cats.remove(synced[key])
            changed = True
        # 桌面新增项 -> 加为单独格子（每轮限量，避免一次性重绘几十个图标）
        existing = {c.get("path", "").lower() for c in cats}
        added = 0
        for key, (p, kind) in current.items():
            if key in existing:
                continue
            if added >= self.SYNC_BATCH:
                break
            cats.append({
                "id": "%s%d" % (kind, int(time.time() * 1000) + added),
                "kind": kind,
                "name": item_name(p),
                "path": p,
                "color": "#51D7B7" if kind == "folder" else "#7C86E8",
                "apps": [],
                "sync": True,
            })
            existing.add(key)
            added += 1
            changed = True
        self._sync_pending = any(k not in existing for k in current)
        self._sync_seen = set(current)
        if changed:
            save_config(self.cfg)
            self.render()
        return changed

    def toggle_sync(self):
        self._sync_on = bool(self._v_sync.get())
        self.cfg["sync_desktop"] = self._sync_on
        save_config(self.cfg)
        if self._sync_on:
            self.sync_desktop()

    def on_release(self, e):
        if self._cat_reorder is not None:
            self._cat_reorder = None
            self._press = None
            self._press_cat = None
            self._drag_off = (0, 0)
            self._drag_base_slot = None
            self._cat_slots = None
            self.hover = None
            try:
                self.root.grab_release()
            except Exception:
                pass
            save_config(self.cfg)
            self.render_fast()
            return
        if self._drag:
            self.cfg["x"], self.cfg["y"] = self.window_pos()
            save_config(self.cfg)
            self._press = None
            self._drag = False
            self._press_cat = None
            # 放下：平滑回弹到原尺寸/透明度
            self._animate_lift(0.0)
            self.render_fast()
            return
        self._press = None
        self._press_cat = None
        h = self.hit(e.x, e.y)
        if not h:
            return
        kind, i = h
        if kind == "add":
            self.pulse_button("add")
            self.show_add_dock_menu(e.x_root, e.y_root)
        elif kind == "menu":
            self.pulse_button("menu")
            self.show_main_menu(e.x_root, e.y_root)
        elif kind == "cat":
            if is_launch(self.cfg["categories"][i]):
                self.open_launch(i)
            elif self._panel_matches(i):
                # 再次点击当前分类：收起它的面板条目（按 id 判定，换位后也不会失效）
                self.panel.close()
            else:
                self.open_panel(i, (e.x, e.y))

    # 不再绑定 <Double-Button-1>：单击 on_release 已经完整实现"展开/收起"。
    # 若再叠加双击处理，快速第二次点击会先被 on_release 关闭面板，
    # 紧接着双击事件又把它打开，出现关不掉 / 闪一下的假象。

    def on_right(self, e):
        h = self.hit(e.x, e.y)
        if h and h[0] == "cat":
            if is_launch(self.cfg["categories"][h[1]]):
                self.show_launch_menu(h[1], e.x_root, e.y_root)
            else:
                self.show_cat_menu(h[1], e.x_root, e.y_root)
        else:
            self.show_main_menu(e.x_root, e.y_root)

    # ---------------------------------------------------------- 拖入归类
    def on_drop(self, paths, x, y):
        paths = [p for p in paths if p and os.path.exists(p)]
        if not paths:
            return
        h = self.hit(x, y)
        if h and h[0] == "cat" and not is_launch(self.cfg["categories"][h[1]]):
            self.add_files(paths, h[1])
        else:
            self.choose_category_for(paths)

    def choose_category_for(self, paths):
        cats = self.cfg["categories"]
        if not any(not is_launch(c) for c in cats):
            # 没有分类可放，直接作为单独图标加入主栏
            self.add_launch_items(paths, "app")
            return
        m = tk.Menu(self.root, tearoff=0)
        m.add_command(label="放入：", state="disabled")
        for i, c in enumerate(cats):
            if is_launch(c):
                continue
            m.add_command(label="  " + c["name"],
                          command=lambda i=i: self.add_files(paths, i))
        m.add_command(label="作为单独图标放到主栏",
                      command=lambda: self.add_launch_items(paths, "app"))
        m.add_separator()
        m.add_command(label="＋ 新建分类并放入",
                      command=lambda: self.new_category(paths=paths))
        try:
            m.tk_popup(self.root.winfo_pointerx(), self.root.winfo_pointery())
        finally:
            m.grab_release()

    def export_item_to_desktop(self, item):
        """把面板条目拖出到桌面：生成同名 .lnk 快捷方式（或复制已有快捷方式）。"""
        src = item.get("path", "")
        if not src or not os.path.exists(src):
            return False
        name = item.get("name") or item_name(src)
        # 已是快捷方式 / URL：直接复制，图标与跳转都原样保留
        if src.lower().endswith((".lnk", ".url")):
            dst = os.path.join(DESKTOP, os.path.basename(src))
            if os.path.abspath(dst) == os.path.abspath(src):
                return False
            try:
                shutil.copy2(src, dst)
                return True
            except Exception:
                return False
        # 真实文件 / 文件夹：创建指向它的快捷方式
        dst = os.path.join(DESKTOP, safe_filename(name) + ".lnk")
        if os.path.exists(dst):
            stem = safe_filename(name)
            k = 2
            while os.path.exists(os.path.join(DESKTOP, "%s (%d).lnk" % (stem, k))):
                k += 1
            dst = os.path.join(DESKTOP, "%s (%d).lnk" % (stem, k))
        return create_shortcut(src, dst, name)

    def add_files(self, paths, cat_index):
        cat = self.cfg["categories"][cat_index]
        exist = {a["path"].lower() for a in cat.get("apps", [])}
        added = 0
        start = len(cat.get("apps", []))
        for p in paths:
            if p.lower() in exist:
                continue
            cat.setdefault("apps", []).append({
                "name": item_name(p),
                "path": p,
            })
            exist.add(p.lower())
            added += 1
        save_config(self.cfg)
        self.render()
        if added:
            self.pop_cells([cat_index])
            if self.panel is not None and self.panel.idx == cat_index:
                self.panel.pop_apps(list(range(start, start + added)))
        return added

    def flash(self, idx):
        # 简单的加入反馈：hover 一下该格子
        self.hover = ("cat", idx)
        self.render()
        self.root.after(360, lambda: (setattr(self, "hover", None), self.render()))

    def add_files_dialog(self, cat_index, parent=None):
        self.root.attributes("-topmost", False)
        try:
            files = filedialog.askopenfilenames(
                parent=parent or self.root, title="选择要放入的图标 / 程序",
                initialdir=DESKTOP,
                filetypes=[("快捷方式与程序", "*.lnk;*.url;*.exe"),
                           ("所有文件", "*.*")])
        finally:
            self.root.attributes("-topmost", bool(self.cfg.get("topmost", True)))
        if files:
            self.add_files(list(files), cat_index)
            if self.panel:
                self.panel.render()

    def add_folder_dialog(self, cat_index=None, parent=None):
        """选择一个文件夹并加入分类；点击时用资源管理器打开。"""
        self.root.attributes("-topmost", False)
        try:
            folder = filedialog.askdirectory(
                parent=parent or self.root, title="选择要添加的文件夹",
                initialdir=DESKTOP)
        finally:
            self.root.attributes("-topmost", bool(self.cfg.get("topmost", True)))
        if not folder:
            return
        if cat_index is None:
            self.choose_category_for([folder])
        else:
            self.add_files([folder], cat_index)
            if self.panel:
                self.panel.render()

    def show_add_menu(self, idx, x, y, parent=None):
        """分类面板上的「＋」：图标 / 程序 与 文件夹 二选一。"""
        m = tk.Menu(parent or self.root, tearoff=0)
        m.add_command(label="添加图标 / 程序…",
                      command=lambda: self.add_files_dialog(idx, parent=parent))
        m.add_command(label="添加文件夹…",
                      command=lambda: self.add_folder_dialog(idx, parent=parent))
        try:
            m.tk_popup(x, y)
        finally:
            m.grab_release()

    # ---------------------------------------------------------- 主栏「＋」：单独项 / 分类
    def show_add_dock_menu(self, x, y):
        """主栏加号：直接添加单独图标 / 文件夹，或新建一个分类。"""
        m = tk.Menu(self.root, tearoff=0)
        m.add_command(label="添加图标 / 程序…",
                      command=self.add_launch_files_dialog)
        m.add_command(label="添加文件夹…",
                      command=self.add_launch_folder_dialog)
        m.add_separator()
        m.add_command(label="＋ 新建分类…", command=self.new_category)
        m.add_command(label="批量导入桌面图标…", command=self.import_desktop)
        try:
            m.tk_popup(x, y)
        finally:
            m.grab_release()

    def add_launch_items(self, paths, kind):
        """把路径作为独立格子加入主栏：kind=app（图标）或 folder（文件夹）。"""
        added = 0
        start = len(self.cfg["categories"])
        exist = {c.get("path", "").lower() for c in self.cfg["categories"]}
        for p in paths:
            if not p or not os.path.exists(p) or p.lower() in exist:
                continue
            self.cfg["categories"].append({
                "id": "%s%d" % (kind, int(time.time() * 1000) + added),
                "kind": kind,
                "name": item_name(p),
                "path": p,
                "color": "#51D7B7" if kind == "folder" else "#7C86E8",
                "apps": [],
            })
            exist.add(p.lower())
            added += 1
        if added:
            save_config(self.cfg)
            self.render()
            self.pop_cells(list(range(start, start + added)))
        return added

    def add_launch_files_dialog(self):
        self.root.attributes("-topmost", False)
        try:
            files = filedialog.askopenfilenames(
                parent=self.root, title="选择要放到主栏的图标 / 程序",
                initialdir=DESKTOP,
                filetypes=[("快捷方式与程序", "*.lnk;*.url;*.exe"),
                           ("所有文件", "*.*")])
        finally:
            self.root.attributes("-topmost", bool(self.cfg.get("topmost", True)))
        if files:
            self.add_launch_items(list(files), "app")

    def add_launch_folder_dialog(self):
        self.root.attributes("-topmost", False)
        try:
            folder = filedialog.askdirectory(
                parent=self.root, title="选择要放到主栏的文件夹",
                initialdir=DESKTOP)
        finally:
            self.root.attributes("-topmost", bool(self.cfg.get("topmost", True)))
        if folder:
            self.add_launch_items([folder], "folder")

    def open_launch(self, idx):
        """单独图标 / 文件夹：点击立即打开，不展开面板。"""
        cell = self.cfg["categories"][idx]
        try:
            os.startfile(cell["path"])
        except Exception as e:
            messagebox.showerror("无法打开", str(e), parent=self.root)

    def show_launch_menu(self, idx, x, y):
        cell = self.cfg["categories"][idx]
        m = tk.Menu(self.root, tearoff=0)
        m.add_command(label="打开「%s」" % cell["name"],
                      command=lambda: self.open_launch(idx))
        m.add_command(label="定位文件",
                      command=lambda: self.reveal_launch(idx))
        m.add_separator()
        m.add_command(label="重命名", command=lambda: self.rename_launch(idx))
        m.add_command(label="移除", command=lambda: self.remove_launch(idx))
        try:
            m.tk_popup(x, y)
        finally:
            m.grab_release()

    def reveal_launch(self, idx):
        p = self.cfg["categories"][idx].get("path", "")
        try:
            subprocess.Popen(["explorer", "/select,", os.path.normpath(p)])
        except Exception:
            pass

    def rename_launch(self, idx):
        cell = self.cfg["categories"][idx]
        self.root.attributes("-topmost", False)
        try:
            v = simpledialog.askstring("重命名", "显示名称：",
                                       initialvalue=cell["name"], parent=self.root)
        finally:
            self.root.attributes("-topmost", bool(self.cfg.get("topmost", True)))
        if v and v.strip():
            cell["name"] = v.strip()
            save_config(self.cfg)
            self.render()

    def remove_launch(self, idx):
        cell = self.cfg["categories"][idx]
        if not messagebox.askyesno("移除", "从主栏移除「%s」？\n原文件不会被删除。" %
                                   cell["name"], parent=self.root):
            return
        self.cfg["categories"].pop(idx)
        save_config(self.cfg)
        self.render()

    def import_desktop(self):
        files = [p for p in glob.glob(os.path.join(DESKTOP, "*"))
                 if os.path.splitext(p)[1].lower() in (".lnk", ".url", ".exe")]
        self.root.attributes("-topmost", False)
        try:
            picked = filedialog.askopenfilenames(
                parent=self.root, title="勾选要导入的桌面图标（可多选）",
                initialdir=DESKTOP,
                filetypes=[("快捷方式与程序", "*.lnk;*.url;*.exe")])
        finally:
            self.root.attributes("-topmost", bool(self.cfg.get("topmost", True)))
        if picked:
            self.choose_category_for(list(picked))

    # ---------------------------------------------------------- 应用操作
    def launch(self, i, cat_index):
        item = self.cfg["categories"][cat_index]["apps"][i]
        try:
            os.startfile(item["path"])
        except Exception as e:
            messagebox.showerror("无法启动", str(e), parent=self.root)

    def reveal(self, i, cat_index):
        item = self.cfg["categories"][cat_index]["apps"][i]
        try:
            subprocess.Popen(["explorer", "/select,", os.path.normpath(item["path"])])
        except Exception:
            pass

    def remove_app(self, i, cat_index):
        cat = self.cfg["categories"][cat_index]
        if 0 <= i < len(cat.get("apps", [])):
            cat["apps"].pop(i)
            save_config(self.cfg)
            self.render()
            if self.panel:
                self.panel.render()

    def rename_app(self, i, cat_index):
        cat = self.cfg["categories"][cat_index]
        item = cat["apps"][i]
        self.root.attributes("-topmost", False)
        try:
            v = simpledialog.askstring("重命名", "显示名称：", initialvalue=item["name"],
                                       parent=self.root)
        finally:
            self.root.attributes("-topmost", bool(self.cfg.get("topmost", True)))
        if v:
            item["name"] = v.strip() or item["name"]
            save_config(self.cfg)
            if self.panel:
                self.panel.render()

    # ---------------------------------------------------------- 分类管理
    def open_panel(self, idx, anchor=None):
        self._panel_anchor = anchor
        if self.panel:
            self.panel.close()
        self.panel = CategoryPanel(self, idx)

    def toggle_orientation(self):
        self.cfg["orientation"] = ("vertical" if self.cfg.get("orientation") == "horizontal"
                                   else "horizontal")
        save_config(self.cfg)
        self.hover = None
        self._hover_zoom.clear()   # 切布局时清掉放大进度，避免切回跳变
        self._zoom_tiles.clear()
        self.render()
        self.clamp_position()
        if self.panel:
            self.panel.close()

    def set_per_row(self, n):
        """固定每行（竖排时每列）数量；0 恢复按屏幕自动分行。"""
        self.cfg["per_row"] = max(0, int(n))
        save_config(self.cfg)
        self.hover = None
        self._cat_slots = None
        self.render()
        self.clamp_position()
        if self.panel:
            self.panel.close()

    def new_category(self, paths=None):
        self.root.attributes("-topmost", False)
        try:
            name = simpledialog.askstring("新建分类", "分类名称：", parent=self.root,
                                          initialvalue="新分类")
        finally:
            self.root.attributes("-topmost", bool(self.cfg.get("topmost", True)))
        if not name:
            return
        name = name.strip() or "新分类"
        color = "#7C86E8"
        self.root.attributes("-topmost", False)
        try:
            picked = colorchooser.askcolor(color=color, parent=self.root,
                                           title="选择分类颜色")
        finally:
            self.root.attributes("-topmost", bool(self.cfg.get("topmost", True)))
        if picked and picked[1]:
            color = rgb2hex(picked[0])
        cat = {"id": "c%d" % int(time.time() * 1000), "name": name,
               "color": color, "icon": "star", "apps": []}
        self.cfg["categories"].append(cat)
        if paths:
            for p in paths:
                cat["apps"].append({"name": item_name(p), "path": p})
        save_config(self.cfg)
        self.render()
        self.pop_cells([len(self.cfg["categories"]) - 1])
        self.show_icon_picker(len(self.cfg["categories"]) - 1)

    def show_cat_menu(self, idx, x, y):
        cat = self.cfg["categories"][idx]
        m = tk.Menu(self.root, tearoff=0)
        m.add_command(label="打开「%s」（%d）" % (cat["name"], len(cat.get("apps", []))),
                      command=lambda: self.open_panel(idx))
        m.add_command(label="添加图标 / 程序…",
                      command=lambda: self.add_files_dialog(idx))
        m.add_command(label="添加文件夹…",
                      command=lambda: self.add_folder_dialog(idx))
        m.add_separator()
        m.add_command(label="重命名", command=lambda: self.rename_category(idx))
        m.add_command(label="更换颜色", command=lambda: self.recolor_category(idx))
        icon_menu = tk.Menu(m, tearoff=0)
        for st in ICON_STYLES:
            icon_menu.add_command(label=ICON_LABELS[st],
                                  command=lambda st=st: self.set_icon(idx, st))
        m.add_cascade(label="更换图标", menu=icon_menu)
        self._v_show_icon = tk.BooleanVar(value=bool(cat.get("show_icon", True)))
        m.add_checkbutton(label="显示默认图标", variable=self._v_show_icon,
                          command=lambda: self.toggle_show_icon(idx))
        m.add_separator()
        m.add_command(label="删除该分类", command=lambda: self.delete_category(idx))
        try:
            m.tk_popup(x, y)
        finally:
            m.grab_release()

    def show_icon_picker(self, idx):
        m = tk.Menu(self.root, tearoff=0)
        m.add_command(label="选个图标：", state="disabled")
        for st in ICON_STYLES:
            m.add_command(label="  " + ICON_LABELS[st],
                          command=lambda st=st: self.set_icon(idx, st))
        try:
            m.tk_popup(self.root.winfo_pointerx(), self.root.winfo_pointery())
        finally:
            m.grab_release()

    def set_icon(self, idx, style):
        self.cfg["categories"][idx]["icon"] = style
        save_config(self.cfg)
        self.render()

    def toggle_show_icon(self, idx):
        """是否在该分类格上显示分类自带的默认图标（关掉后显示首个应用图标或纯色）。"""
        cat = self.cfg["categories"][idx]
        cat["show_icon"] = bool(self._v_show_icon.get())
        save_config(self.cfg)
        self.render()

    def rename_category(self, idx):
        cat = self.cfg["categories"][idx]
        self.root.attributes("-topmost", False)
        try:
            v = simpledialog.askstring("重命名分类", "分类名称：",
                                       initialvalue=cat["name"], parent=self.root)
        finally:
            self.root.attributes("-topmost", bool(self.cfg.get("topmost", True)))
        if v and v.strip():
            cat["name"] = v.strip()
            save_config(self.cfg)
            self.render()

    def recolor_category(self, idx):
        cat = self.cfg["categories"][idx]
        self.root.attributes("-topmost", False)
        try:
            picked = colorchooser.askcolor(color=cat["color"], parent=self.root,
                                           title="选择分类颜色")
        finally:
            self.root.attributes("-topmost", bool(self.cfg.get("topmost", True)))
        if picked and picked[1]:
            cat["color"] = rgb2hex(picked[0])
            save_config(self.cfg)
            self.render()

    def delete_category(self, idx):
        cat = self.cfg["categories"][idx]
        if not messagebox.askyesno("删除分类",
                                   "删除「%s」？\n分类里的 %d 个引用会被移除，"
                                   "桌面上的原文件不会受影响。" %
                                   (cat["name"], len(cat.get("apps", []))),
                                   parent=self.root):
            return
        self.cfg["categories"].pop(idx)
        save_config(self.cfg)
        self.render()
        if self.panel:
            self.panel.close()

    # ---------------------------------------------------------- 系统托盘交互
    def _tray_poll(self):
        """在主线程轮询 WNDPROC 记录的托盘点击，安全派发到 _on_tray。"""
        try:
            state = getattr(self.root, "_drop_state", None)
            if state is not None:
                lp = state.pop("tray_pending", None)
                if lp is not None:
                    self._on_tray(0, lp)
        except Exception:
            pass
        try:
            self.root.after(60, self._tray_poll)
        except Exception:
            pass

    def _on_tray(self, wp, lp):
        """托盘回调（主线程）：左键 / 右键都打开设置菜单，绝不隐藏或退出。"""
        import time as _t
        # 托盘回调的鼠标消息可能在 lParam 低位，也可能在高位，两者都认可
        lo = lp & 0xFFFF
        hi = (lp >> 16) & 0xFFFF
        WM_LBUTTONUP = 0x0202
        WM_RBUTTONUP = 0x0205
        known = (WM_LBUTTONUP, WM_RBUTTONUP)
        msg = lo if lo in known else hi
        if msg not in known:
            return
        # 双击会连发两次 UP，节流避免菜单被弹出两次
        now = _t.perf_counter()
        if getattr(self, "_tray_last_popup", 0.0) and now - self._tray_last_popup < 0.35:
            return
        self._tray_last_popup = now
        self._tray_open_settings()

    def _tray_open_settings(self):
        """托盘点击统一入口：必要时恢复主栏显示，置前后弹出设置菜单。"""
        # 若主栏此前被隐藏，先恢复显示，避免"点了没反应"的错觉
        try:
            if not self.root.winfo_viewable():
                self.tray_show()
        except Exception:
            pass
        # 不置前的话 Tk 菜单弹出后容易被紧接着的点击直接关掉
        try:
            user32.SetForegroundWindow.argtypes = [wt.HWND]
            user32.SetForegroundWindow.restype = wt.BOOL
            user32.SetForegroundWindow(wt.HWND(_frame_hwnd(self.root)))
        except Exception:
            pass
        try:
            x, y = self.root.winfo_pointerx(), self.root.winfo_pointery()
            self.show_main_menu(x, y)
        except Exception:
            pass

    def tray_show(self):
        if not self.root.winfo_viewable():
            self.root.deiconify()
            self.root.update_idletasks()
            self.clamp_position()
            self.root.attributes("-topmost", bool(self.cfg.get("topmost", True)))
            self.root.lift()
        else:
            self.root.attributes("-topmost", bool(self.cfg.get("topmost", True)))
            self.root.lift()

    def tray_hide(self):
        if self.panel:
            self.panel.close()
        self.root.withdraw()

    def tray_toggle_visible(self):
        if self.root.winfo_viewable():
            self.tray_hide()
        else:
            self.tray_show()

    def tray_popup_menu(self):
        if self._tray_menu_open:
            return
        self._tray_menu_open = True
        m = tk.Menu(self.root, tearoff=0)
        m.add_command(label="显示 / 隐藏桌面栏", command=self.tray_toggle_visible)
        m.add_separator()
        m.add_command(label="设置…", command=lambda: self.root.after(
            80, lambda: self.show_main_menu(self.root.winfo_pointerx(),
                                            self.root.winfo_pointery())))
        m.add_command(label="打开配置目录",
                      command=lambda: os.startfile(CONFIG_DIR))
        m.add_separator()
        m.add_command(label="退出", command=self.shutdown)

        def _close():
            self._tray_menu_open = False

        # 必须 SetForegroundWindow 才能点外面关闭菜单（Windows 托盘菜单惯例）
        try:
            user32.SetForegroundWindow.argtypes = [wt.HWND]
            user32.SetForegroundWindow.restype = wt.BOOL
            user32.SetForegroundWindow(wt.HWND(_frame_hwnd(self.root)))
        except Exception:
            pass
        x, y = self.root.winfo_pointerx(), self.root.winfo_pointery()
        try:
            m.tk_popup(x, y)
        finally:
            m.grab_release()
            self.root.after(120, _close)

    # ---------------------------------------------------------- 主菜单
    def show_main_menu(self, x, y):
        """设置菜单只放真正的设置；添加 / 新建等操作统一收进主栏「＋」。"""
        m = tk.Menu(self.root, tearoff=0)
        # 1. 布局
        m.add_command(label="切换为竖向" if self.cfg.get("orientation") == "horizontal"
                      else "切换为横向", command=self.toggle_orientation)
        count_menu = tk.Menu(m, tearoff=0)
        vertical_now = self.cfg.get("orientation") == "vertical"
        self._v_per_row = tk.IntVar(value=int(self.cfg.get("per_row", 0) or 0))
        count_menu.add_radiobutton(
            label="自动（跟随屏幕）", variable=self._v_per_row, value=0,
            command=lambda: self.set_per_row(0))
        for num in (4, 6, 8, 10, 12, 15, 20, 30):
            count_menu.add_radiobutton(
                label="%d 个 / %s" % (num, "列" if vertical_now else "行"),
                variable=self._v_per_row, value=num,
                command=lambda num=num: self.set_per_row(num))
        m.add_cascade(label="每列数量" if vertical_now else "每行数量",
                      menu=count_menu)

        # 2. 桌面与窗口行为
        m.add_separator()
        self._v_topmost = tk.BooleanVar(value=bool(self.cfg.get("topmost", True)))
        self._v_lock = tk.BooleanVar(value=bool(self.cfg.get("locked", False)))
        self._v_auto = tk.BooleanVar(value=is_autostart())
        self._v_sync = tk.BooleanVar(value=bool(self.cfg.get("sync_desktop", False)))
        m.add_checkbutton(label="自动同步桌面图标 / 文件夹 / 文件",
                          variable=self._v_sync, command=self.toggle_sync)
        m.add_checkbutton(label="总在最前", variable=self._v_topmost,
                          command=self.toggle_topmost)
        m.add_checkbutton(label="锁定位置", variable=self._v_lock,
                          command=self.toggle_lock)
        m.add_checkbutton(label="开机自启", variable=self._v_auto,
                          command=self.toggle_autostart)

        # 3. 外观
        m.add_separator()
        glass_menu = tk.Menu(m, tearoff=0)
        self._v_glass = tk.DoubleVar(value=round(1.0 - GLASS_ALPHA, 2))
        for t in (0.10, 0.30, 0.50, 0.70, 0.85, 1.00):
            label = "%d%% 透明%s" % (int(t * 100),
                                    "（标准）" if abs(t - 0.30) < 1e-6 else "")
            glass_menu.add_radiobutton(
                label=label, variable=self._v_glass, value=t,
                command=lambda t=t: self.set_glass_alpha(1.0 - t))
        m.add_cascade(label="背景透明度", menu=glass_menu)

        alpha_menu = tk.Menu(m, tearoff=0)
        for a in (1.0, 0.97, 0.92, 0.86, 0.78, 0.65, 0.50):
            alpha_menu.add_command(label="%d%%" % int(a * 100),
                                   command=lambda a=a: self.set_alpha(a))
        m.add_cascade(label="整体不透明度", menu=alpha_menu)

        theme_menu = tk.Menu(m, tearoff=0)
        self._v_theme = tk.StringVar(value=THEME)
        for mode, label in (("dark", "深色（黑底白字·默认）"),
                            ("light", "浅色（白底黑字）")):
            theme_menu.add_radiobutton(label=label, variable=self._v_theme,
                                       value=mode, command=self.set_theme)
        m.add_cascade(label="界面主题", menu=theme_menu)

        zoom_menu = tk.Menu(m, tearoff=0)
        self._v_zoom = tk.DoubleVar(value=round(HOVER_ZOOM_MAX, 3))
        for z, label in ((0.0, "关闭"), (0.15, "115%"),
                         (0.28, "128%（标准）"), (0.40, "140%"), (0.60, "160%")):
            zoom_menu.add_radiobutton(
                label=label, variable=self._v_zoom, value=z,
                command=lambda z=z: self.set_hover_zoom(z))
        m.add_cascade(label="悬停放大倍率", menu=zoom_menu)

        speed_menu = tk.Menu(m, tearoff=0)
        self._v_speed = tk.DoubleVar(value=round(HOVER_ZOOM_EASE, 3))
        for s, label in ((0.12, "慢"), (0.25, "标准"),
                         (0.42, "快"), (0.65, "极快")):
            speed_menu.add_radiobutton(
                label=label, variable=self._v_speed, value=s,
                command=lambda s=s: self.set_hover_speed(s))
        m.add_cascade(label="悬停动画速度", menu=speed_menu)

        # 4. 维护
        m.add_separator()
        m.add_command(label="恢复默认设置…", command=self.restore_defaults)
        m.add_command(label="使用说明", command=self.show_help)
        m.add_command(label="打开配置目录", command=lambda: os.startfile(CONFIG_DIR))
        m.add_command(label="退出", command=self.shutdown)
        try:
            m.tk_popup(x, y)
        finally:
            m.grab_release()

    def toggle_topmost(self):
        self.cfg["topmost"] = bool(self._v_topmost.get())
        self.root.attributes("-topmost", self.cfg["topmost"])
        # 分类面板与主栏状态同步：置顶 / 取消置顶同时作用于面板
        if self.panel:
            self.panel.top.attributes("-topmost", self.cfg["topmost"])
        save_config(self.cfg)

    def toggle_lock(self):
        self.cfg["locked"] = bool(self._v_lock.get())
        # 锁定只锁窗口位置，不影响分类格 / 面板条目的排序（和主栏一致）
        save_config(self.cfg)
        if self.panel:
            self.panel._schedule_panel_fast_frame()

    def toggle_autostart(self):
        try:
            set_autostart(bool(self._v_auto.get()))
        except Exception as e:
            messagebox.showerror("设置失败", str(e), parent=self.root)
            self._v_auto.set(is_autostart())

    def set_alpha(self, a):
        self.cfg["alpha"] = a
        self._base_alpha = a
        self._apply_lift()
        save_config(self.cfg)

    def set_glass_alpha(self, a):
        """调玻璃自身的透明度（不是整体窗口透明度），前景文字/图标保持锐利。"""
        global GLASS_ALPHA
        GLASS_ALPHA = max(0.0, min(0.98, float(a)))
        self.cfg["glass_alpha"] = GLASS_ALPHA
        save_config(self.cfg)
        self.render()
        if self.panel:
            self.panel.render()

    def set_theme(self):
        """切换界面主题：深色(黑底白字) / 浅色(白底黑字、浅底保证图标清晰)。"""
        global THEME, FONT_INK
        THEME = self._v_theme.get()
        if THEME not in ("dark", "light"):
            THEME = DEFAULT_THEME
        self.cfg["theme"] = THEME
        # 字色由主题派生；缓存 key 已含 FONT_INK / 有效玻璃 alpha，切换自动失效
        FONT_INK = "light" if THEME == "dark" else "dark"
        _LAYER_CACHE.clear()       # 玻璃底板/遮罩等静态层按主题重取
        save_config(self.cfg)
        self.render()
        if self.panel:
            self.panel.render()

    def set_hover_zoom(self, z):
        """悬停放大倍率：0=关闭动画。倍率进烘焙 key，切换后自动重新生成档位图。"""
        global HOVER_ZOOM_MAX
        z = max(0.0, min(0.60, float(z)))
        if abs(z - HOVER_ZOOM_MAX) < 1e-6:
            return
        HOVER_ZOOM_MAX = z
        self.cfg["hover_zoom"] = z
        self._hover_zoom.clear()
        self._zoom_tiles.clear()
        save_config(self.cfg)
        self.render()

    def set_hover_speed(self, s):
        """悬停动画速度：缓动系数，越大越快到位；下一次动画立即按新速度推进。"""
        global HOVER_ZOOM_EASE
        s = max(0.08, min(0.70, float(s)))
        if abs(s - HOVER_ZOOM_EASE) < 1e-6:
            return
        HOVER_ZOOM_EASE = s
        self.cfg["hover_speed"] = s
        save_config(self.cfg)

    def restore_defaults(self):
        """一键恢复外观与行为设置；分类内容和图标保留，不会误删。"""
        ok = messagebox.askyesno(
            "恢复默认设置",
            "将恢复：横向布局、按屏幕自动分行、默认位置、玻璃/整体透明度、"
            "自动字体配色、自动同步关闭、置顶开启、不锁定位置、开机自启开启。\n\n"
            "已添加的分类、图标和条目会全部保留，不会被删除。\n\n确定继续吗？",
            parent=self.root)
        if not ok:
            return
        global GLASS_ALPHA, FONT_INK, THEME, HOVER_ZOOM_MAX, HOVER_ZOOM_EASE
        self.cfg.update({
            "orientation": "horizontal",
            "per_row": 0,
            "topmost": True,
            "alpha": 1.0,
            "glass_alpha": DEFAULT_GLASS_ALPHA,
            "theme": DEFAULT_THEME,
            "hover_zoom": DEFAULT_HOVER_ZOOM,
            "hover_speed": DEFAULT_HOVER_SPEED,
            "locked": False,
            "sync_desktop": False,
            "x": 120, "y": 120,
        })
        GLASS_ALPHA = DEFAULT_GLASS_ALPHA
        THEME = DEFAULT_THEME
        FONT_INK = "light"
        HOVER_ZOOM_MAX = DEFAULT_HOVER_ZOOM
        HOVER_ZOOM_EASE = DEFAULT_HOVER_SPEED
        self._hover_zoom.clear()
        self._zoom_tiles.clear()
        _icon_mem.clear()
        self._base_alpha = 1.0
        self._sync_on = False
        self._sync_pending = False
        self.hover = None
        self.root.attributes("-topmost", True)
        _CELL_TILE_CACHE.clear()
        _PANE_CACHE.clear()
        if self.panel:
            self.panel.close()
        self.render()
        self.clamp_position()
        self._apply_lift()
        save_config(self.cfg)
        try:
            set_autostart(True)
        except Exception as e:
            messagebox.showwarning("开机自启", str(e), parent=self.root)

    def show_help(self):
        messagebox.showinfo(
            "桌面分类栏 · 使用说明",
            "1. 拖桌面 / 资源管理器里的图标到分类格子里，即可按类型放一起。\n"
            "2. 单击分类格子展开面板，再次单击该格可收起；点击条目启动，右键条目可重命名、移除、定位文件。\n"
            "3. 栏尾「＋」可添加单独图标 / 文件夹（点击即打开，不展开面板）、新建分类、批量导入桌面图标；第二个按钮打开设置菜单。\n"
            "4. 右键分类格可改名、换颜色、换图标、开关默认图标、添加文件夹、删除分类；右键单独项可打开、定位、重命名、移除。横竖切换在菜单里。\n"
            "5. 格子超出屏幕会自动分行（竖排时分列）；菜单 → 每行数量可选自动或固定每行 / 每列个数。\n"
            "6. 菜单 → 自动同步桌面：桌面新增 / 删除的快捷方式、文件夹、文件会自动出现在主栏或从中移除。\n"
            "7. 菜单 → 背景透明度 / 整体不透明度，分别调背景通透与窗口透明（背景可选 100% 全透明）；界面主题可选深色（黑底白字，默认）或浅色（白底黑字，自动抬高浅底保证图标清晰）。\n"
            "   悬停放大倍率 / 动画速度控制鼠标停留时格子放大的幅度与快慢，横排竖排都生效；倍率选「关闭」即停用动画。\n"
            "8. 菜单 → 开机自启，可设为登录时自动运行；「恢复默认设置」只重置外观与行为，分类内容会保留。\n"
            "9. 按住分类格直接拖动即可改变分类顺序（多行 / 多列同样生效）；按住面板里的条目拖动即可改变条目顺序，松手自动保存。\n"
            "10. 把文件拖到已展开的面板里，会加入该分类；把面板里的条目拖到面板外，会在桌面生成它的快捷方式（原条目保留）。\n"
            "11. 按住栏体空白处拖动可移动位置，也可以 Shift + 按住任意位置拖动；位置会自动记住。\n\n"
            "只会记录引用，不会移动或删除桌面上的任何文件。",
            parent=self.root)

    def shutdown(self):
        for job in (self._lift_job, self._cat_slot_job):
            if job is not None:
                try:
                    self.root.after_cancel(job)
                except Exception:
                    pass
        self.cfg["x"], self.cfg["y"] = self.root.winfo_x(), self.root.winfo_y()
        save_config(self.cfg)
        try:
            remove_tray(self.root, _frame_hwnd(self.root))
        except Exception:
            pass
        if self.panel:
            self.panel.close()
        self.root.quit()
        try:
            self.root.destroy()
        except Exception:
            pass


# ================================================================ 入口
def main():
    app = Dock()
    if os.environ.get("DOCK_SELFTEST"):
        def snap(tag):
            shot = os.environ.get("DOCK_SCREENSHOT")
            if not shot:
                return
            try:
                from PIL import ImageGrab
                app.root.update_idletasks()
                app.root.update()
                x, y = app.root.winfo_x(), app.root.winfo_y()
                w, h = app.root.winfo_width(), app.root.winfo_height()
                ImageGrab.grab(bbox=(max(0, x - 24), max(0, y - 24),
                                     x + w + 24, y + h + 24)).save(
                    os.path.join(shot, "dock_%s.png" % tag))
            except Exception as e:
                print("screenshot failed:", e)

        def selftest():
            lnk = sorted(glob.glob(os.path.join(DESKTOP, "*.lnk")))
            if lnk:
                app.add_files(lnk[:2], 0)
            snap("horizontal")
            app.toggle_orientation()
            app.render()
            snap("vertical")
            app.toggle_orientation()
            app.render()
            print("SELFTEST OK: cats=%d apps=%d hook=%s" %
                  (len(app.cfg["categories"]),
                   sum(len(c.get("apps", [])) for c in app.cfg["categories"]),
                   bool(getattr(app.root, "_drop_proc", None))))
        app.root.after(400, selftest)
        app.root.after(2600, app.root.destroy)
    app.root.mainloop()


if __name__ == "__main__":
    main()
