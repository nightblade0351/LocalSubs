"""LocalSubs - 纯本地字幕生成工具（无登录、无联网）

后端：标准库 HTTP 服务 + 后台转写线程；前端：ui/ 下的静态页面。
"""

import ctypes
import json
import mimetypes
import os
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import uuid
import webbrowser
import urllib.request
import urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs, unquote, quote

# 打包成 exe 后：资源在 _MEIPASS（只读），数据放在 exe 同级目录（可写）
FROZEN = bool(getattr(sys, "frozen", False))
APP_DIR = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
BASE = os.path.dirname(sys.executable) if FROZEN else os.path.dirname(os.path.abspath(__file__))

UI_DIR = os.path.join(APP_DIR, "ui")
DATA_DIR = os.path.join(BASE, "data")
TASK_DIR = os.path.join(DATA_DIR, "tasks")
CONFIG_PATH = os.path.join(DATA_DIR, "config.json")
TMP_DIR = os.path.join(DATA_DIR, "tmp")

os.makedirs(TASK_DIR, exist_ok=True)
os.makedirs(TMP_DIR, exist_ok=True)

IS_WIN = os.name == "nt"
NO_WINDOW = 0x08000000 if IS_WIN else 0  # CREATE_NO_WINDOW
APP_VERSION = "1.1"

# 打包成 --windowed 后没有控制台，stdout/stderr 为 None，print 会报错
if sys.stdout is None:
    sys.stdout = open(os.devnull, "w", encoding="utf-8")
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w", encoding="utf-8")


def write_log(msg):
    """打包后没有控制台，把启动/异常信息写到 exe 同级的 crash.log。"""
    try:
        path = os.path.join(BASE, "crash.log")
        with open(path, "a", encoding="utf-8") as f:
            f.write(msg.rstrip() + "\n")
    except Exception:
        pass

DEFAULT_CONFIG = {
    "modelDirs": [],
    "ffmpeg": "",
    "device": "auto",       # auto | cuda | cpu
    "computeType": "auto",  # auto | float16 | int8_float16 | int8
    "dllDirs": [],          # 额外的 CUDA/cuDNN dll 目录
    "vadMode": "auto",      # auto | on | off   排除歌词检测（VAD）
    "chunkSec": 600,        # 长音频分段秒数
    "notify": True,         # 完成后弹 Windows 通知
    "ollamaBase": "http://127.0.0.1:11434",  # 本地大模型服务
    "translateModel": "",   # 默认翻译模型，空则用列表第一个
    "translateBatch": 12,   # 每次送给模型的字幕条数
    "volume": 0.5,          # 播放器音量（0~1），默认一半，改了会记忆
    "darkMode": False,      # 深色模式
    "viewLang": "src",      # 字幕显示/导出用哪一版：src 原文 | tr 译文 | both 双语
    "subScale": "1.3",      # 播放器里字幕大小：off 关 | 1 小 | 1.3 中 | 1.7 大
    "exportFmt": "srt",     # 导出格式：srt | vtt | ass | txt | lrc | embed
    "ffmpegPromptDismissed": False,  # 用户选了"取消"不再主动提示装 ffmpeg
    "modelPromptDismissed": False,   # 用户选了"取消"不再主动提示下模型
    "winW": 0, "winH": 0,   # 窗口尺寸/位置（0 表示没记录过）
    "winX": None, "winY": None,
    "winMax": False,        # 上次是否最大化
}


# ---------------------------------------------------------------- 基础工具

def set_dpi_aware():
    """让 tkinter 的文件对话框在高 DPI 下不糊。"""
    if not IS_WIN:
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
        return
    except Exception:
        pass
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


def load_config():
    cfg = dict(DEFAULT_CONFIG)
    if os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                cfg.update(data)
        except Exception:
            pass
    return cfg


def save_config(cfg):
    tmp = CONFIG_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
    os.replace(tmp, CONFIG_PATH)


CFG = load_config()

FFMPEG_CANDIDATES = [
    os.path.join(BASE, "ffmpeg", "ffmpeg.exe"),
    os.path.join(BASE, "bin", "ffmpeg.exe"),
    os.path.join(BASE, "ffmpeg.exe"),
]


def detect_ffmpeg():
    """找本机已有的 ffmpeg（程序自带 -> PATH），找不到返回空串。"""
    for p in FFMPEG_CANDIDATES:
        if os.path.isfile(p):
            return p
    return shutil.which("ffmpeg") or ""


def find_ffmpeg():
    """按 配置 -> 程序自带 -> PATH -> 常见插件目录 的顺序找 ffmpeg。"""
    cfg_path = (CFG.get("ffmpeg") or "").strip().strip('"')
    if cfg_path and os.path.isfile(cfg_path):
        return cfg_path
    found = detect_ffmpeg()
    if found:
        return found
    return cfg_path or "ffmpeg"


_MODEL_CACHE_INFO = {"time": 0, "data": []}
_MODEL_SCAN_INFO = {"time": 0, "dirs": []}


def _norm_dir(p):
    """规范化用户填的目录：去引号/空白，展开环境变量，统一斜杠，转绝对路径。"""
    p = (p or "").strip().strip('"').strip("'").strip()
    if not p:
        return ""
    try:
        p = os.path.expandvars(os.path.expanduser(p))
        p = os.path.normpath(os.path.abspath(p))
    except Exception:
        pass
    return p


def list_models():
    """扫描 modelDirs 下所有 CTranslate2 模型目录（含 model.bin）。结果缓存 10 秒。"""
    now = time.time()
    if now - _MODEL_CACHE_INFO["time"] < 10 and _MODEL_CACHE_INFO["data"]:
        return _MODEL_CACHE_INFO["data"]

    models = []
    seen = set()
    scan = []
    roots = CFG.get("modelDirs") or []
    if isinstance(roots, str):
        roots = roots.splitlines()
    default_models = _norm_dir(os.path.join(BASE, "models"))   # 软件自己下载的模型目录
    roots = list(roots)
    roots.append(default_models)
    seen_roots = set()
    for raw in roots:
        root = _norm_dir(raw)
        if not root or root.lower() in seen_roots:
            continue
        seen_roots.add(root.lower())
        item = {"dir": root, "exists": os.path.isdir(root), "found": 0,
                "default": root.lower() == default_models.lower()}
        scan.append(item)
        if not item["exists"]:
            continue
        # 目录本身、以及往下最多 4 层里含有 model.bin 的都算模型
        # （兼容用户把模型多套了一层目录，或者 huggingface 缓存那种 snapshots 结构）
        base_depth = root.rstrip("\\/").count(os.sep)
        for d, dirs, files in os.walk(root):
            depth = d.rstrip("\\/").count(os.sep) - base_depth
            if depth > 4 or d in seen:
                dirs[:] = []
                continue
            dirs[:] = sorted(x for x in dirs if not x.startswith("."))
            if not any(fn.lower() == "model.bin" for fn in files):
                continue
            seen.add(d)
            dirs[:] = []                 # 已经是模型目录，不用再往下找
            size = 0
            for dp, _, fns in os.walk(d):
                for fn in fns:
                    try:
                        size += os.path.getsize(os.path.join(dp, fn))
                    except OSError:
                        pass
            models.append({"name": os.path.basename(d.rstrip("\\/")) or d,
                           "path": d, "size": size})
            item["found"] += 1

    models.sort(key=lambda m: -m["size"])
    _MODEL_CACHE_INFO["time"] = now
    _MODEL_CACHE_INFO["data"] = models
    _MODEL_SCAN_INFO["time"] = now
    _MODEL_SCAN_INFO["dirs"] = scan
    return models


# ---------------------------------------------------------------- 媒体处理

def media_duration(path):
    try:
        p = subprocess.run([find_ffmpeg(), "-hide_banner", "-i", path],
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           creationflags=NO_WINDOW)
        out = p.stderr.decode("utf-8", "replace")
        m = re.search(r"Duration: (\d+):(\d+):(\d+)(?:\.(\d+))?", out)
        if m:
            h, mi, s, frac = m.groups()
            dur = int(h) * 3600 + int(mi) * 60 + int(s)
            if frac:
                dur += float("0." + frac)
            return float(dur)
    except Exception:
        pass
    return 0.0


def decode_audio(path, start=None, duration=None):
    """用 ffmpeg 解码成 16k 单声道 float32（绕开 PyAV 版本差异）。"""
    import numpy as np

    cmd = [find_ffmpeg(), "-hide_banner", "-loglevel", "error", "-nostdin"]
    if start is not None:
        cmd += ["-ss", "%.3f" % max(0.0, start)]
    if duration is not None:
        cmd += ["-t", "%.3f" % max(0.1, duration)]
    cmd += ["-i", path, "-f", "f32le", "-acodec", "pcm_f32le",
            "-ac", "1", "-ar", "16000", "pipe:1"]
    try:
        p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           creationflags=NO_WINDOW,
                           # 别让 ffmpeg 卡死整个任务（网络盘/坏文件都可能卡住）
                           timeout=900)
    except subprocess.TimeoutExpired:
        raise RuntimeError("音频解码超时（ffmpeg 900 秒没有返回），文件可能有问题")
    if p.returncode != 0 or not p.stdout:
        err = p.stderr.decode("utf-8", "replace").strip()
        raise RuntimeError("音频解码失败（ffmpeg 返回 %d）%s" % (
            p.returncode, ("：" + err[-400:]) if err else "，这个文件里可能没有音频轨道"))
    return np.frombuffer(p.stdout, dtype=np.float32)


TOAST_APP_ID = "Sylinko.LocalSubs"
# 兜底：PowerShell 自己的 AppID（一定能弹出来，只是名称显示成 Windows PowerShell）
TOAST_FALLBACK_ID = "{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\WindowsPowerShell\\v1.0\\powershell.exe"
_TOAST_READY = {"done": False}


def ensure_toast_appid():
    """注册通知用的 AppID。

    Windows 只认"注册过"的 AppID，没注册的话 CreateToastNotifier/Show 不报错但
    什么都不会弹出来（就是之前通知失效的原因）。写进 HKCU 即可，重复执行无害。
    """
    if not IS_WIN:
        return False
    try:
        import winreg
        path = r"Software\Classes\AppUserModelId\%s" % TOAST_APP_ID
        key = winreg.CreateKey(winreg.HKEY_CURRENT_USER, path)
        winreg.SetValueEx(key, "DisplayName", 0, winreg.REG_SZ, "LocalSubs")
        ico = os.path.join(BASE, "assets", "icon.ico")
        exe = sys.executable or ""
        if getattr(sys, "frozen", False) and os.path.isfile(exe):
            icon = exe
        elif os.path.isfile(ico):
            icon = ico
        else:
            icon = exe
        if icon:
            winreg.SetValueEx(key, "IconUri", 0, winreg.REG_SZ, icon)
        winreg.SetValueEx(key, "IconBackgroundColor", 0, winreg.REG_SZ, "FF2B7FFF")
        winreg.CloseKey(key)
        return True
    except Exception:
        dlog("注册通知 AppID 失败：%s" % traceback.format_exc()[-200:])
        return False


def notify(title, message):
    """Windows 右下角通知。失败就静默（不打扰主流程）。"""
    if not CFG.get("notify", True) or not IS_WIN:
        return False

    if not _TOAST_READY["done"]:
        _TOAST_READY["done"] = True      # 只注册一次
        ensure_toast_appid()

    def esc(s):
        return (str(s).replace("&", "&amp;").replace("<", "&lt;")
                .replace(">", "&gt;").replace('"', "&quot;"))

    def build(app_id):
        return (
            # 两个 WinRT 类型都要显式声明程序集，否则 New-Object 会报"找不到类型"
            "$null = [Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType=WindowsRuntime]\n"
            "$null = [Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType=WindowsRuntime]\n"
            "$xml = '<toast><visual><binding template=\"ToastGeneric\">"
            "<text>%s</text><text>%s</text>"
            "</binding></visual></toast>'\n"
            "$doc = New-Object Windows.Data.Xml.Dom.XmlDocument\n"
            "$doc.LoadXml($xml)\n"
            "$toast = New-Object Windows.UI.Notifications.ToastNotification $doc\n"
            "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('%s').Show($toast)\n"
            "Write-Output 'toast-ok'\n"
        ) % (esc(title), esc(message), app_id)

    for app_id in (TOAST_APP_ID, TOAST_FALLBACK_ID):
        try:
            p = subprocess.run(
                ["powershell", "-NoProfile", "-NonInteractive", "-Command", build(app_id)],
                capture_output=True, timeout=25, creationflags=NO_WINDOW)
            out = (p.stdout or b"").decode("utf-8", "replace")
            err = (p.stderr or b"").decode("utf-8", "replace")
            if p.returncode == 0 and "toast-ok" in out:
                return True
            dlog("通知失败（%s）：%s" % (app_id, (err or out)[-200:]))
        except Exception:
            dlog("通知异常：%s" % traceback.format_exc()[-200:])
    return False


# ---------------------------------------------------------------- 任务

class Task:
    def __init__(self, tid, path, model, language, max_len, prompt):
        self.id = tid
        self.path = path or ""
        self.name = os.path.basename(path) if path else "未命名"
        self.model = model
        self.language = language
        self.max_len = max_len
        self.prompt = prompt
        self.vad_mode = ""
        self.kind = "asr"
        self.status = "waiting"
        self.progress = 0.0
        self.message = ""
        self.duration = 0.0
        self.create_time = time.strftime("%Y-%m-%d %H:%M:%S")
        self.subs = []
        self.cancelled = False
        # 翻译状态
        self.tr_status = "idle"     # idle | running | complete | fail
        self.tr_progress = 0.0
        self.tr_message = ""
        self.tr_target = ""
        self.tr_model = ""
        self.tr_cancelled = False
        self.tr_run_id = 0       # 每次开始翻译自增，用来区分"上一次被取消的翻译"

    def to_dict(self):
        return {
            "id": self.id, "name": self.name, "path": self.path,
            "kind": self.kind, "status": self.status,
            "progress": round(self.progress, 1), "message": self.message,
            "duration": self.duration, "model": self.model,
            "language": self.language, "createTime": self.create_time,
            "count": len(self.subs),
            "maxLen": self.max_len,
            "vadMode": self.vad_mode,
            "trStatus": self.tr_status,
            "trProgress": round(self.tr_progress, 1),
            "trMessage": self.tr_message,
            "trTarget": self.tr_target,
            "trModel": self.tr_model,
            "translated": sum(1 for s in self.subs if (s.get("transText") or "").strip()),
        }

    def save(self, force=False):
        if self.cancelled and not force:
            return
        d = os.path.join(TASK_DIR, self.id)
        try:
            os.makedirs(d, exist_ok=True)
            with open(os.path.join(d, "meta.json"), "w", encoding="utf-8") as f:
                json.dump(self.to_dict(), f, ensure_ascii=False, indent=2)
            with open(os.path.join(d, "subs.json"), "w", encoding="utf-8") as f:
                json.dump(self.subs, f, ensure_ascii=False, indent=2)
        except Exception:
            traceback.print_exc()


TASKS = {}


def load_task(tid):
    """从磁盘读取一条任务，成功返回 Task。"""
    meta_path = os.path.join(TASK_DIR, tid, "meta.json")
    if not os.path.isfile(meta_path):
        return None
    try:
        with open(meta_path, "r", encoding="utf-8") as f:
            meta = json.load(f)
        t = Task(tid, meta.get("path", ""), meta.get("model", ""),
                 meta.get("language", "auto"), meta.get("maxLen", 20) or 20, "")
        t.name = meta.get("name") or t.name
        t.kind = meta.get("kind") or "asr"
        t.status = meta.get("status", "complete")
        t.message = meta.get("message", "")          # 先恢复上次的原因/进度文字
        if t.status in ("waiting", "processing"):
            t.status = "fail"
            t.message = "进度终止"
        elif t.status == "fail" and (t.message or "").startswith("正在"):
            # 老版本留下的：失败但消息还是进度文字，统一换成可读的原因
            t.message = "进度终止"
        t.progress = meta.get("progress", 100)
        t.duration = meta.get("duration", 0)
        t.create_time = meta.get("createTime", t.create_time)
        t.vad_mode = meta.get("vadMode", "")
        t.tr_status = meta.get("trStatus", "idle")
        if t.tr_status == "running":
            t.tr_status = "fail"
            t.tr_message = "上次翻译被中断"
        t.tr_progress = meta.get("trProgress", 0)
        t.tr_message = meta.get("trMessage", t.tr_message)
        t.tr_target = meta.get("trTarget", "")
        t.tr_model = meta.get("trModel", "")
        subs_path = os.path.join(TASK_DIR, tid, "subs.json")
        if os.path.isfile(subs_path):
            with open(subs_path, "r", encoding="utf-8") as f:
                t.subs = json.load(f)
        return t
    except Exception:
        traceback.print_exc()
        return None


def load_tasks():
    try:
        names = os.listdir(TASK_DIR)
    except OSError:
        return
    for tid in names:
        if tid in TASKS:
            continue
        t = load_task(tid)
        if t:
            TASKS[tid] = t


def sync_tasks_from_disk():
    """把磁盘上新增（例如另一个实例写的）任务补进内存，避免列表"丢任务"。"""
    now = time.time()
    if now - _SYNC_INFO["time"] < 1.0:
        return
    _SYNC_INFO["time"] = now
    load_tasks()


_SYNC_INFO = {"time": 0.0}


WORK_QUEUE = queue.Queue()
TR_QUEUE = queue.Queue()
MODEL_LOCK = threading.Lock()
MODEL_CACHE = {}
_DLL_READY = False


def prepare_dll_dirs():
    global _DLL_READY
    if _DLL_READY or not IS_WIN:
        _DLL_READY = True
        return
    _DLL_READY = True
    dirs = []
    for d in CFG.get("dllDirs") or []:
        d = (d or "").strip().strip('"')
        if d:
            dirs.append(d)
    # 除了用户配置，再把"程序目录 / ctranslate2 自带库 / pip 装的 nvidia 运行库"
    # 都加进来，免得 exe 里找不到 cublas64_12.dll 之类。
    here = os.path.dirname(os.path.abspath(__file__))
    roots = [BASE, os.path.join(BASE, "_internal"),
             here, os.path.dirname(here)]
    for root in roots:
        dirs.append(root)
        dirs.append(os.path.join(root, "ctranslate2"))
        # 随程序一起带的 CUDA 运行库（cublas/cudnn），见 tools\get_cuda_runtime.py
        dirs.append(os.path.join(root, "cuda"))
        dirs.append(os.path.join(root, "cuda", "bin"))
        try:
            for sub in os.listdir(os.path.join(root, "nvidia")):
                dirs.append(os.path.join(root, "nvidia", sub, "bin"))
        except OSError:
            pass
    for d in dirs:
        if d and os.path.isdir(d):
            try:
                os.add_dll_directory(d)
                os.environ["PATH"] = d + os.pathsep + os.environ.get("PATH", "")
            except Exception:
                pass


def reset_dll_state():
    """配置修改了 dllDirs 之后需要重新注册一次。"""
    global _DLL_READY
    _DLL_READY = False


def get_model(model_path, device, compute_type):
    key = (model_path, device, compute_type)
    with MODEL_LOCK:
        if key in MODEL_CACHE:
            return MODEL_CACHE[key], key
        from faster_whisper import WhisperModel
        prepare_dll_dirs()
        MODEL_CACHE.clear()

        def load(dev, ct):
            return WhisperModel(model_path, device=dev, compute_type=ct)

        def fallback(reason):
            dlog("改用 CPU：%s" % reason)
            _CUDA_DOWNGRADED["on"] = True
            _CUDA_DOWNGRADED["reason"] = reason
            cpu_key = (model_path, "cpu", "int8")
            MODEL_CACHE[cpu_key] = load("cpu", "int8")
            return MODEL_CACHE[cpu_key], cpu_key

        try:
            model = load(device, compute_type)
        except Exception as e:
            msg = str(e)
            if device == "cuda" and re.search(r"cublas|cudnn|cuda", msg, re.I):
                return fallback(msg[:160])
            raise
        if device == "cuda":
            # 加载得进显存 ≠ 能算：缺 cuBLAS/cuDNN 时 CT2 要到推理才炸，甚至卡住
            probe = gpu_self_test(model)
            if not probe["ok"]:
                MODEL_CACHE[key] = model    # 留着引用，自检线程可能还在用它
                return fallback(probe["err"])
        MODEL_CACHE[key] = model
        return model, key


_CUDA_DOWNGRADED = {"on": False, "reason": ""}


def gpu_self_test(model, timeout=90):
    """真的跑一次推理，确认这块显卡能用。

    cuBLAS/cuDNN 缺失时 ctranslate2 不一定会痛快报错——有时会卡在核心里，
    所以这里带超时跑一次语言检测，用结果当"这台机器到底能不能用 GPU"的依据。
    """
    import numpy as np
    result = {"ok": False, "err": ""}

    def run():
        try:
            model.detect_language(np.zeros(16000, dtype=np.float32))
            result["ok"] = True
        except Exception as e:
            result["err"] = str(e)[:200]

    th = threading.Thread(target=run, daemon=True)
    th.start()
    th.join(timeout)
    if th.is_alive():
        result["ok"] = False
        result["err"] = "GPU 自检超时（%d 秒没有响应）" % timeout
    return result


def cuda_missing_libs():
    """返回缺的 CUDA 运行库（空列表 = 可以跑 GPU）。

    光"有显卡"不够：cuBLAS/cuDNN 缺失时 ctranslate2 要等真正推理才报错，
    甚至会卡在内核里出不来，所以提前把运行库试着加载一遍。
    """
    if not IS_WIN:
        return []
    import ctypes

    def loadable(names):
        for n in names:
            try:
                ctypes.WinDLL(n)
                return True
            except OSError:
                continue
        return False

    missing = []
    if not loadable(("cublas64_12.dll", "cublas64_11.dll", "cublasLt64_12.dll")):
        missing.append("cuBLAS(cublas64_12.dll)")
    # cuDNN 不做硬性判断：ctranslate2 自己会带一个 cudnn 加载器，
    # 到底能不能用，等模型加载完跑一次自检最准（见 gpu_self_test）。
    return missing


def cuda_runtime_ok():
    return not cuda_missing_libs()


# ---------------------------------------------------------------- CUDA 下载安装
# 目标机器只有驱动、没有 CUDA 运行库时，界面上可以一键下载安装到 cuda\ 目录。
CUDA_DL = {"state": "idle", "message": "", "got": 0, "total": 0, "error": ""}
CUDA_PKG = "nvidia-cublas-cu12"      # whisper 只需要 cuBLAS（实测 cudnn 可不装）


def _cuda_dir():
    """运行库放哪：程序旁边的 cuda\\（源码和 exe 都一样）。"""
    return os.path.join(BASE, "cuda")


def cuda_status():
    """CUDA 运行库状态。任何异常都转成 error 字段返回，别让界面只看到"请求失败"。"""
    info = {
        "ok": False, "missing": [], "hasGpu": False, "dir": _cuda_dir(),
        "installed": False, "dismissed": bool(CFG.get("cudaPromptDismissed")),
        "state": CUDA_DL["state"], "message": CUDA_DL["message"],
        "got": CUDA_DL["got"], "total": CUDA_DL["total"],
        "error": CUDA_DL["error"],
    }
    try:
        prepare_dll_dirs()      # 把 cuda\ 之类挂上再看，否则刚装好的库会显示"仍然缺"
        missing = cuda_missing_libs()
        try:
            import ctranslate2
            info["hasGpu"] = ctranslate2.get_cuda_device_count() > 0
        except Exception:
            info["hasGpu"] = False
        d = _cuda_dir()
        info["missing"] = missing
        info["ok"] = not missing
        try:
            info["installed"] = bool(os.path.isdir(d) and [
                f for f in os.listdir(d) if f.lower().startswith("cublas")])
        except OSError:
            info["installed"] = False
    except Exception as e:
        traceback.print_exc()
        info["error"] = str(e)[:200]
    return info


def _pypi_wheel_url(pkg):
    """从 PyPI 拿 win_amd64 的 wheel 地址。"""
    import json as _json
    url = "https://pypi.org/pypi/%s/json" % pkg
    with _http_open(url, None, timeout=30) as r:
        info = _json.loads(r.read().decode("utf-8"))
    files = info.get("urls") or []
    cands = [f for f in files
             if f.get("filename", "").lower().endswith(".whl")
             and "win_amd64" in f.get("filename", "").lower()]
    if not cands:
        # 退一步：从 release 里找
        for ver in (info.get("releases") or {}).values():
            for f in ver:
                if f.get("filename", "").lower().endswith(".whl") \
                        and "win_amd64" in f.get("filename", "").lower():
                    cands.append(f)
    if not cands:
        raise RuntimeError("PyPI 上没找到 Windows 版 %s" % pkg)
    cands.sort(key=lambda f: f.get("upload_time") or "")
    return cands[-1]["url"], cands[-1].get("size") or 0


# ---------------------------------------------------------------- 下载（多源 / 代理 / 多线程）

_PROXY_CACHE = {"ts": 0, "url": ""}
_PROXY_PORTS = (7890, 7897, 7891, 10809, 10808, 1080, 7899)


def _proxy_url():
    """找可用的本机代理（环境变量 / Windows 系统代理 / 常见 Clash 端口），60 秒内复用结果。"""
    now = time.time()
    if now - _PROXY_CACHE["ts"] < 60:
        return _PROXY_CACHE["url"]
    url = ""
    try:
        for k in ("LOCALSUBS_PROXY", "HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy"):
            v = (os.environ.get(k) or "").strip()
            if v:
                url = v if "://" in v else "http://" + v
                break
        if not url:
            try:
                p = urllib.request.getproxies()
                v = (p.get("https") or p.get("http") or "").strip()
                if v:
                    url = v if "://" in v else "http://" + v
            except Exception:
                pass
        if not url:
            import socket
            for port in _PROXY_PORTS:
                try:
                    s = socket.socket()
                    s.settimeout(0.25)
                    s.connect(("127.0.0.1", port))
                    s.close()
                    url = "http://127.0.0.1:%d" % port
                    break
                except OSError:
                    continue
    except Exception:
        url = ""
    _PROXY_CACHE["ts"] = now
    _PROXY_CACHE["url"] = url
    return url


def _http_open(url, proxy=None, headers=None, timeout=10):
    """打开 HTTP(S) 请求。proxy 为空则强制直连（不走系统里的代理）。"""
    hdrs = {"User-Agent": "LocalSubs"}
    hdrs.update(headers or {})
    req = urllib.request.Request(url, headers=hdrs)
    if proxy:
        handler = urllib.request.ProxyHandler({"http": proxy, "https": proxy})
    else:
        handler = urllib.request.ProxyHandler({})
    return urllib.request.build_opener(handler).open(req, timeout=timeout)


def _simple_cands(urls):
    """直连优先，有本机代理时再加代理候选。"""
    proxy = _proxy_url()
    out = [(u, None) for u in urls]
    if proxy:
        out += [(u, proxy) for u in urls]
    return out


class _NoRangeError(Exception):
    pass


_LAST_GOOD = {"cand": None}


def _probe_candidates(cands, total_hint=0):
    """探测候选源，返回 (可用候选, 总大小, 是否支持 Range 分段)。

    刚下完大文件后镜像站常会短时间拒绝新连接，所以探测失败会间隔几秒重试几轮，
    并且优先尝试上一次成功的那个源。
    """
    last = None
    lg = _LAST_GOOD.get("cand")
    if lg and lg in cands:
        cands = [lg] + [c for c in cands if c != lg]
    for rnd, delay in enumerate((0, 4, 10, 20)):
        if delay:
            time.sleep(delay)
        for url, proxy in cands:
            try:
                with _http_open(url, proxy, {"Range": "bytes=0-0"}, timeout=8) as r:
                    if r.status == 206:
                        cr = r.headers.get("Content-Range") or ""
                        m = re.match(r"bytes\s+\d+-\d+/(\d+)", cr)
                        total = int(m.group(1)) if m else int(total_hint or 0)
                        _LAST_GOOD["cand"] = (url, proxy)
                        return [(url, proxy)] + [c for c in cands if c != (url, proxy)], total, True
                    size = int(r.headers.get("Content-Length") or 0) or int(total_hint or 0)
                    _LAST_GOOD["cand"] = (url, proxy)
                    return [(url, proxy)] + [c for c in cands if c != (url, proxy)], size, False
            except urllib.error.HTTPError as e:
                last = e
                if e.code in (401, 403, 404):
                    raise
                continue
            except Exception as e:
                last = e
                continue
    if isinstance(last, urllib.error.HTTPError):
        raise last
    msg = ""
    if last is not None:
        msg = str(last) or type(last).__name__
        low = msg.lower()
        if isinstance(last, (OSError, urllib.error.URLError)) or "timed out" in low \
                or "reset" in low or "closed" in low or "no such file" in low:
            msg = "下载源无响应：请检查网络或稍后重试"
    raise RuntimeError(msg or "下载源无响应：请检查网络或稍后重试")


def _download_single(cands, tmp, total_hint, st):
    """单线程流式下载（不支持 Range 的源用）。中途断了会换源、隔几秒重试。"""
    last = None
    for rnd in range(3):
        for url, proxy in cands:
            got = 0
            st["got"] = 0
            size = 0
            try:
                with _http_open(url, proxy, {}, timeout=10) as r, open(tmp, "wb") as f:
                    size = int(total_hint or r.headers.get("Content-Length") or 0)
                    if size:
                        st["total"] = size
                    win_t, win_b = time.time(), 0
                    speed = 0.0
                    while True:
                        try:
                            chunk = r.read(1024 * 256)
                        except Exception:
                            raise RuntimeError("断开连接：请检查网络状态")
                        if not chunk:
                            break
                        f.write(chunk)
                        got += len(chunk)
                        st["got"] = got
                        now = time.time()
                        if now - win_t >= 3:
                            speed = (got - win_b) / (now - win_t)
                            win_t, win_b = now, got
                        if size:
                            st["message"] = "正在下载（%d%%）· %.0f KB/s" % (
                                got * 100 / size, speed / 1024.0)
                        else:
                            st["message"] = "正在下载（%.0f MB）· %.0f KB/s" % (
                                got / 1048576.0, speed / 1024.0)
                if size and got < size * 0.98:
                    raise RuntimeError("下载不完整或下载内容出错（%.0f/%.0f MB）" % (
                        got / 1048576.0, size / 1048576.0))
                return got
            except urllib.error.HTTPError as e:
                last = e
                if e.code == 404:
                    raise
                continue
            except Exception as e:
                last = e
                continue
        time.sleep(1.0 + rnd)
    if last is not None:
        raise last
    raise RuntimeError("下载源无响应：请检查网络或稍后重试")


def _download_ranges(cands, tmp, total, st, threads):
    """多线程分段下载：分块 + 4 个连接并行拉，自动挑最快源，断线从断点续传。"""
    import http.client
    lock = threading.Lock()
    outcome = {"err": ""}
    with open(tmp, "wb") as f:
        f.truncate(total)
    st["total"] = total
    st["got"] = 0
    block = max(2 * 1048576, min(6 * 1048576, (total // 32) or 1))
    jobs = {"next": 0, "n": (total + block - 1) // block}
    score = {i: None for i in range(len(cands))}      # 各源实测速度（字节/秒），None = 还没试过
    stop_evt = threading.Event()

    def pick_source():
        """有还没测过的源先各试一下，之后都用当前最快的。"""
        with lock:
            for i, s in score.items():
                if s is None:
                    score[i] = 0.0      # 先标记成"测试中"，避免所有线程都选同一个
                    return i
            best = max(score, key=lambda k: score[k])
            return best

    def worker(wid):
        while not outcome["err"]:
            with lock:
                b = jobs["next"]
                if b >= jobs["n"]:
                    return
                jobs["next"] = b + 1
            bstart = b * block
            bend = min(total - 1, bstart + block - 1)
            pos = bstart
            fails = 0
            ci = wid % len(cands)
            last_ok = time.time()
            first_try = True
            while pos <= bend:
                if outcome["err"]:
                    return
                if fails == 0 and not first_try:
                    ci = pick_source()
                first_try = False
                url, proxy = cands[ci % len(cands)]
                t0 = time.time()
                try:
                    hdr = {"Range": "bytes=%d-%d" % (pos, bend)}
                    with _http_open(url, proxy, hdr, timeout=10) as r:
                        if r.status == 200:
                            raise _NoRangeError()
                        if r.status != 206:
                            raise RuntimeError("HTTP %s" % r.status)
                        with open(tmp, "r+b") as f:
                            f.seek(pos)
                            while pos <= bend:
                                c = r.read(1024 * 256)
                                if not c:
                                    break
                                f.write(c)
                                pos += len(c)
                                last_ok = time.time()
                                with lock:
                                    st["got"] += len(c)
                    if pos <= bend:
                        raise RuntimeError("提前断开")
                    if pos == bend + 1:
                        sp = (bend - bstart + 1) / max(time.time() - t0, 0.05)
                        with lock:
                            old = score.get(ci)
                            score[ci] = sp if old is None else (old * 0.5 + sp * 0.5)
                except _NoRangeError:
                    outcome["err"] = "@norange"
                    return
                except Exception as e:
                    fails += 1
                    s_err = str(e) or ""
                    # 502/503 多半是被限流，过一会儿再试；其它错误把该源降权
                    limited = ("HTTP 5" in s_err) or ("HTTP 429" in s_err)
                    if not limited:
                        with lock:
                            score[ci] = 0.0
                    # 只有这一块持续 90 秒一个字节都没新收到才放弃
                    if time.time() - last_ok > 90:
                        msg = s_err
                        low = msg.lower()
                        if isinstance(e, (OSError, http.client.HTTPException)) or "timed out" in low \
                                or "reset" in low or "closed" in low or "http" in low:
                            msg = "断开连接：请检查网络状态"
                        outcome["err"] = msg or "断开连接：请检查网络状态"
                        write_log("[download] 放弃 %s: %r" % (url, e))
                        return
                    if len(cands) > 1:
                        with lock:
                            try:
                                ci = max(score, key=lambda k: score[k] if k != ci else -1)
                            except Exception:
                                ci = (ci + 1) % len(cands)
                    time.sleep(min(0.5 * fails, 3.0))

    def progress():
        win_t, win_b = time.time(), 0
        while not stop_evt.wait(1.0):
            now = time.time()
            with lock:
                got = st["got"]
            speed = (got - win_b) / max(now - win_t, 0.01)
            win_t, win_b = now, got
            st["message"] = "正在下载（%d%%）· %.0f KB/s" % (
                got * 100 / total if total else 0, speed / 1024.0)

    pt = threading.Thread(target=progress, daemon=True)
    pt.start()
    ths = [threading.Thread(target=worker, args=(i,), daemon=True) for i in range(threads)]
    for t in ths:
        t.start()
    for t in ths:
        t.join()
    stop_evt.set()

    if outcome["err"] == "@norange":
        raise _NoRangeError()
    if outcome["err"]:
        raise RuntimeError(outcome["err"])
    with lock:
        got = st["got"]
    if got < total * 0.98:
        raise RuntimeError("下载不完整或下载内容出错（%.0f/%.0f MB）" % (
            got / 1048576.0, total / 1048576.0))


def _download(cands, dest, total_hint=0, state=None, threads=4):
    """下载入口：支持多源、代理、4 线程分段；只有"连续 10 秒没收到数据"才算失败。"""
    st = state if state is not None else CUDA_DL
    if isinstance(cands, str):
        cands = _simple_cands([cands])
    st["got"] = 0
    st["total"] = total_hint
    tmp = dest + ".part"
    cands, total, ranges_ok = _probe_candidates(cands, total_hint)
    if total:
        st["total"] = total
    use_ranges = bool(ranges_ok and total)
    if use_ranges:
        try:
            nthreads = threads if total >= 4 * 1048576 else 1
            _download_ranges(cands, tmp, total, st, max(1, nthreads))
        except _NoRangeError:
            use_ranges = False
    if not use_ranges:
        _download_single(cands, tmp, total or total_hint, st)
    expect = total or total_hint
    if expect:
        try:
            fsize = os.path.getsize(tmp)
        except OSError:
            fsize = 0
        if fsize < expect * 0.98:
            raise RuntimeError("下载不完整或下载内容出错（%.0f/%.0f MB）" % (
                fsize / 1048576.0, expect / 1048576.0))
    os.replace(tmp, dest)
    return os.path.getsize(dest)


def _extract_cuda_dlls(whl, out):
    import zipfile
    n = 0
    os.makedirs(out, exist_ok=True)
    with zipfile.ZipFile(whl) as z:
        for name in z.namelist():
            low = name.replace("\\", "/").lower()
            if not low.endswith(".dll") or "/bin/" not in low:
                continue
            target = os.path.join(out, os.path.basename(low))
            try:
                with z.open(name) as src, open(target, "wb") as dst:
                    shutil.copyfileobj(src, dst)
                n += 1
            except PermissionError:
                # 文件正被占用（之前已经加载过），跳过就行，能用的那份还在
                dlog("跳过被占用的 %s" % os.path.basename(low))
                continue
    return n


def cuda_install_worker():
    """后台线程：下载 -> 解包 -> 挂上 DLL 目录 -> 复检。失败会写进 CUDA_DL。"""
    tmpdir = None
    try:
        CUDA_DL.update({"state": "downloading", "error": "",
                        "message": "正在查询下载地址…", "got": 0, "total": 0})
        prepare_dll_dirs()
        if not cuda_missing_libs():
            CUDA_DL.update({"state": "done",
                            "message": "CUDA 运行库已经就绪，不需要重复安装"})
            return
        # 环境变量可指定离线包 / 镜像地址（file:// 也行），方便内网机器
        override = (os.environ.get("LOCALSUBS_CUDA_URL") or "").strip()
        if override:
            url, size = override, 0
        else:
            url, size = _pypi_wheel_url(CUDA_PKG)
        dlog("cuda wheel", url, size)
        tmpdir = tempfile.mkdtemp(prefix="localsubs_cuda_")
        whl = os.path.join(tmpdir, os.path.basename(url.split("?")[0]) or "cublas.whl")
        _download(_simple_cands([url]), whl, size)

        CUDA_DL.update({"state": "extracting", "message": "正在解包…"})
        n = _extract_cuda_dlls(whl, _cuda_dir())
        if not n:
            raise RuntimeError("包内未发现对应 dll")

        # 重新挂 DLL 目录并复检
        reset_dll_state()
        prepare_dll_dirs()
        missing = cuda_missing_libs()
        if missing:
            raise RuntimeError("装好了但加载不了：可能缺少%s" % "、".join(missing))

        CFG["cudaPromptDismissed"] = False
        save_config(CFG)
        CUDA_DL.update({"state": "done",
                        "message": "已安装 %d 个运行库文件，现在可以用显卡转写了" % n,
                        "error": ""})
    except Exception as e:
        CUDA_DL.update({"state": "error", "error": str(e)[:300],
                        "message": "下载/安装失败"})
        dlog("cuda install failed: %s" % str(e)[:300])
        write_log("[%s] cuda install failed: %r" % (time.strftime("%Y-%m-%d %H:%M:%S"), e))
    finally:
        if tmpdir:
            shutil.rmtree(tmpdir, ignore_errors=True)


# ---------------------------------------------------------------- ffmpeg 下载安装
# 目标机器没有 ffmpeg 时，界面上可以一键下载静态包，解出 ffmpeg.exe 放到 ffmpeg\ 目录。
FFMPEG_DL = {"state": "idle", "message": "", "got": 0, "total": 0, "error": ""}
FFMPEG_URLS = [
    "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip",
    "https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/ffmpeg-master-latest-win64-gpl.zip",
]


def _same_file_cands(url):
    """同一个文件的候选下载方式：直连 + 有本机代理时再加代理。

    注意：只有内容完全相同的地址才能放进同一个候选列表里混着分块下；
    像 gyan.dev 和 GitHub 是两份不同的 ffmpeg 压缩包，只能整包换源，不能混。
    """
    cands = [(url, None)]
    proxy = _proxy_url()
    if proxy:
        cands.append((url, proxy))
    return cands


def _ffmpeg_groups():
    """ffmpeg 压缩包的下载组，按顺序整包尝试。"""
    return [_same_file_cands(u) for u in FFMPEG_URLS]


def _ffmpeg_dir():
    """ffmpeg 放哪：程序旁边的 ffmpeg\\（源码和 exe 都一样）。"""
    return os.path.join(BASE, "ffmpeg")


def ffmpeg_runtime_ok():
    ff = find_ffmpeg()
    return bool(ff) and os.path.isfile(ff)


def ffmpeg_status():
    info = {
        "ok": False, "ffmpeg": find_ffmpeg(), "dir": _ffmpeg_dir(),
        "dismissed": bool(CFG.get("ffmpegPromptDismissed")),
        "state": FFMPEG_DL["state"], "message": FFMPEG_DL["message"],
        "got": FFMPEG_DL["got"], "total": FFMPEG_DL["total"],
        "error": FFMPEG_DL["error"],
    }
    try:
        info["ok"] = ffmpeg_runtime_ok()
    except Exception as e:
        info["error"] = str(e)[:200]
    return info


def _extract_ffmpeg_exes(zip_path, out):
    """从官方静态包 zip 里取出 bin/ffmpeg.exe、bin/ffprobe.exe。"""
    import zipfile
    n = 0
    os.makedirs(out, exist_ok=True)
    want = {"ffmpeg.exe", "ffprobe.exe"}
    with zipfile.ZipFile(zip_path) as z:
        for name in z.namelist():
            low = name.replace("\\", "/").lower()
            base = os.path.basename(low)
            if "/bin/" not in low or base not in want:
                continue
            target = os.path.join(out, base)
            if os.path.isfile(target):
                n += 1
                continue
            try:
                with z.open(name) as src, open(target, "wb") as dst:
                    shutil.copyfileobj(src, dst)
                n += 1
            except OSError:
                traceback.print_exc()
    return n


def ffmpeg_install_worker():
    """后台线程：下载静态包 -> 取出 ffmpeg.exe -> 完成。失败写进 FFMPEG_DL。"""
    tmpdir = None
    try:
        FFMPEG_DL.update({"state": "downloading", "error": "",
                          "message": "正在查询下载地址…", "got": 0, "total": 0})
        if ffmpeg_runtime_ok():
            FFMPEG_DL.update({"state": "done", "message": ""})
            return
        override = (os.environ.get("LOCALSUBS_FFMPEG_URL") or "").strip()
        groups = [_same_file_cands(override)] if override else _ffmpeg_groups()
        tmpdir = tempfile.mkdtemp(prefix="localsubs_ffmpeg_")
        zip_path = os.path.join(tmpdir, "ffmpeg.zip")
        last_err = None
        for cands in groups:
            try:
                dlog("ffmpeg download", cands[0][0])
                _download(cands, zip_path, 0, state=FFMPEG_DL)
                last_err = None
                break
            except urllib.error.HTTPError as e:
                last_err = e
                write_log("[%s] ffmpeg source failed %s: %r" % (
                    time.strftime("%Y-%m-%d %H:%M:%S"), cands[0][0], e))
            except Exception as e:
                last_err = e
                write_log("[%s] ffmpeg source failed %s: %r" % (
                    time.strftime("%Y-%m-%d %H:%M:%S"), cands[0][0], e))
            try:
                for p in (zip_path, zip_path + ".part"):
                    if os.path.exists(p):
                        os.remove(p)
            except OSError:
                pass
        if last_err is not None:
            msg = str(last_err)[:200]
            low = msg.lower()
            if isinstance(last_err, urllib.error.URLError) or "timed out" in low \
                    or "getaddrinfo" in low or "refused" in low:
                msg = "下载源无响应：请检查网络或稍后重试"
            raise RuntimeError(msg)

        FFMPEG_DL.update({"state": "extracting", "message": "正在解压…"})
        import zipfile
        try:
            _extract_ffmpeg_exes(zip_path, _ffmpeg_dir())
        except zipfile.BadZipFile:
            raise RuntimeError("下载不完整或下载内容出错（%.0f/%.0f MB）" % (
                os.path.getsize(zip_path) / 1048576.0,
                (FFMPEG_DL.get("total") or os.path.getsize(zip_path)) / 1048576.0))
        if not os.path.isfile(os.path.join(_ffmpeg_dir(), "ffmpeg.exe")):
            raise RuntimeError("压缩包里没有找到 ffmpeg.exe")

        CFG["ffmpegPromptDismissed"] = False
        save_config(CFG)
        FFMPEG_DL.update({"state": "done", "message": "", "error": ""})
    except Exception as e:
        FFMPEG_DL.update({"state": "error", "error": str(e)[:300],
                          "message": "下载/安装失败"})
        dlog("ffmpeg install failed: %s" % str(e)[:300])
        write_log("[%s] ffmpeg install failed: %r" % (time.strftime("%Y-%m-%d %H:%M:%S"), e))
    finally:
        if tmpdir:
            shutil.rmtree(tmpdir, ignore_errors=True)


# ---------------------------------------------------------------- 模型下载
# 目标机器没有模型时，可以在界面上下载 Systran/faster-whisper-* 到 models\<名字>\。
MODEL_DL = {"state": "idle", "message": "", "got": 0, "total": 0, "error": "",
            "model": "", "done": [], "queue": []}
MODEL_CATALOG = [
    {"name": "tiny", "size": "约 75MB"},
    {"name": "base", "size": "约 145MB"},
    {"name": "small", "size": "约 480MB"},
    {"name": "medium", "size": "约 1.5GB"},
    {"name": "large-v3", "size": "约 3.1GB"},
]
MODEL_FILES = ["config.json", "model.bin", "tokenizer.json", "vocabulary.txt",
               "vocabulary.json", "preprocessor_config.json"]
MODEL_BASES = ["https://hf-mirror.com", "https://huggingface.co"]
MODEL_REMOTE_TTL = 6 * 3600

_REMOTE_CACHE_PATH = os.path.join(DATA_DIR, "model_remote.json")
_HASH_CACHE_PATH = os.path.join(DATA_DIR, "model_hash_cache.json")


def _load_json_file(path, default):
    try:
        with open(path, "r", encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else default
    except Exception:
        return default


def _save_json_file(path, data):
    try:
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        os.replace(tmp, path)
    except Exception:
        pass


_MODEL_REMOTE_CACHE = {"data": _load_json_file(_REMOTE_CACHE_PATH, {})}
_MODEL_HASH_CACHE = _load_json_file(_HASH_CACHE_PATH, {})
MODEL_CHECK = {"running": False, "ts": 0, "items": {}, "pending": False}


def _models_dir():
    """软件下载的模型放哪：程序旁边的 models\\。"""
    return os.path.join(BASE, "models")


def _fmt_size(n):
    try:
        n = int(n or 0)
    except Exception:
        n = 0
    if n <= 0:
        return ""
    if n >= 1024 * 1024 * 1024:
        return "约 %.1fGB" % (n / 1073741824.0)
    return "约 %.0fMB" % (n / 1048576.0)


def _fetch_model_remote(name):
    """向上游（hf-mirror / huggingface）查该模型最新各文件的大小和 model.bin 的 sha256。"""
    repo = "Systran/faster-whisper-%s" % name
    last = None
    for base in _model_bases():
        proxy = _proxy_url() if "huggingface.co" in base else None
        try:
            url = "%s/api/models/%s/tree/main?recursive=true" % (base, repo)
            with _http_open(url, proxy, timeout=15) as r:
                arr = json.loads(r.read().decode("utf-8"))
            files = {}
            for it in arr:
                p = it.get("path") or ""
                if p not in MODEL_FILES:
                    continue
                files[p] = {"size": int(it.get("size") or 0),
                            "sha256": ((it.get("lfs") or {}).get("oid") or "")}
            if "model.bin" in files:
                return {"files": files, "sha256": files["model.bin"]["sha256"],
                        "size": files["model.bin"]["size"],
                        "total": sum(f["size"] for f in files.values())}
        except Exception as e:
            write_log("[model fetch] %s %r" % (base, e))
            last = e
            continue
    raise RuntimeError(str(last)[:200] if last else "no remote")


def _model_remote_info(name, refresh=False):
    now = time.time()
    entry = _MODEL_REMOTE_CACHE["data"].get(name)
    if entry and not refresh and now - float(entry.get("ts") or 0) < MODEL_REMOTE_TTL:
        return entry
    try:
        info = _fetch_model_remote(name)
        info["ts"] = now
        _MODEL_REMOTE_CACHE["data"][name] = info
        _save_json_file(_REMOTE_CACHE_PATH, _MODEL_REMOTE_CACHE["data"])
        return info
    except Exception:
        return entry


def _file_sha256(path):
    import hashlib
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            chunk = f.read(8 * 1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _local_model_sha(name):
    """models\\<name>\\model.bin 的 sha256（带缓存，按大小+修改时间判断是否重算）。"""
    path = os.path.join(_models_dir(), name, "model.bin")
    if not os.path.isfile(path):
        return "", 0
    st = os.stat(path)
    c = _MODEL_HASH_CACHE.get(path.lower())
    if c and c.get("size") == st.st_size and abs(float(c.get("mtime") or 0) - st.st_mtime) < 1:
        return c.get("sha256") or "", st.st_size
    sha = _file_sha256(path)
    _MODEL_HASH_CACHE[path.lower()] = {"size": st.st_size, "mtime": st.st_mtime, "sha256": sha}
    _save_json_file(_HASH_CACHE_PATH, _MODEL_HASH_CACHE)
    return sha, st.st_size


def start_model_check(force=False):
    """后台校验 models\\ 下已有的模型与上游最新 model.bin 是否一致（节流）。"""
    now = time.time()
    if MODEL_CHECK["running"]:
        if force:
            MODEL_CHECK["pending"] = True
        return
    if not force and now - MODEL_CHECK["ts"] < 60:
        return
    MODEL_CHECK["running"] = True
    threading.Thread(target=_model_check_worker, daemon=True).start()


def _model_check_worker():
    MODEL_CHECK["error"] = ""
    try:
        for m in MODEL_CATALOG:
            name = m["name"]
            remote = _model_remote_info(name)     # 顺便把上游最新大小/哈希拉下来
            path = os.path.join(_models_dir(), name, "model.bin")
            if not os.path.isfile(path):
                MODEL_CHECK["items"][name] = {"state": "none"}
                continue
            MODEL_CHECK["items"][name] = {"state": "checking"}
            try:
                sha, _size = _local_model_sha(name)
            except Exception:
                sha = ""
            if not remote or not remote.get("sha256") or not sha:
                MODEL_CHECK["items"][name] = {"state": "unknown"}
            elif sha == remote.get("sha256"):
                MODEL_CHECK["items"][name] = {"state": "latest"}
            else:
                MODEL_CHECK["items"][name] = {"state": "outdated"}
    except Exception as e:
        MODEL_CHECK["error"] = "%s: %s" % (type(e).__name__, str(e)[:200])
        write_log("[model check] " + traceback.format_exc()[-1500:])
    finally:
        MODEL_CHECK["ts"] = time.time()
        MODEL_CHECK["running"] = False
        if MODEL_CHECK.get("pending"):
            MODEL_CHECK["pending"] = False
            start_model_check(force=True)


def model_dl_status():
    start_model_check()
    catalog = []
    has_update = False
    for m in MODEL_CATALOG:
        name = m["name"]
        local_exists = os.path.isfile(os.path.join(_models_dir(), name, "model.bin"))
        it = MODEL_CHECK["items"].get(name) or {}
        st = it.get("state")
        if not st:
            st = "checking" if local_exists else "none"
        remote = _MODEL_REMOTE_CACHE["data"].get(name) or {}
        size_text = _fmt_size(remote.get("total")) or m["size"]
        catalog.append({"name": name, "size": size_text, "state": st})
        if st == "outdated":
            has_update = True
    return {
        "ok": bool(list_models()),
        "state": MODEL_DL["state"], "message": MODEL_DL["message"],
        "got": MODEL_DL["got"], "total": MODEL_DL["total"],
        "error": MODEL_DL["error"], "model": MODEL_DL["model"],
        "done": list(MODEL_DL["done"]),
        "dismissed": bool(CFG.get("modelPromptDismissed")),
        "catalog": catalog,
        "hasUpdate": has_update,
        "checkError": MODEL_CHECK.get("error") or "",
        "dir": _models_dir(),
    }


def _model_bases():
    """有本机代理时优先 huggingface，否则优先国内镜像。"""
    if _proxy_url():
        return ["https://huggingface.co", "https://hf-mirror.com"]
    return ["https://hf-mirror.com", "https://huggingface.co"]


def _model_candidates(name, fname):
    """模型文件的候选下载源：(url, proxy) 列表。"""
    repo = "Systran/faster-whisper-%s" % name
    mirror = "https://hf-mirror.com/%s/resolve/main/%s" % (repo, fname)
    hf = "https://huggingface.co/%s/resolve/main/%s" % (repo, fname)
    proxy = _proxy_url()
    cands = []
    if proxy:
        cands.append((hf, proxy))
    cands.append((mirror, None))
    if proxy:
        cands.append((mirror, proxy))
        cands.append((hf, None))
    return cands


def model_install_worker(names):
    """后台线程：逐个模型、逐个文件下载到 models\\<名字>\\。失败写进 MODEL_DL。"""
    try:
        MODEL_DL.update({"state": "downloading", "error": "", "message": "",
                         "got": 0, "total": 0, "model": "", "done": [],
                         "queue": list(names)})
        for name in names:
            MODEL_DL["model"] = name
            out = os.path.join(_models_dir(), name)
            os.makedirs(out, exist_ok=True)
            remote = _model_remote_info(name) or {}
            rfiles = remote.get("files") or {}
            for fname in MODEL_FILES:
                target = os.path.join(out, fname)
                rinfo = rfiles.get(fname) or {}
                want_size = int(rinfo.get("size") or 0)
                if os.path.isfile(target) and os.path.getsize(target) > 0:
                    lsize = os.path.getsize(target)
                    if fname == "model.bin":
                        if remote.get("sha256"):
                            try:
                                lsha, _n = _local_model_sha(name)
                            except Exception:
                                lsha = ""
                            if lsha == remote.get("sha256"):
                                continue    # 本地 model.bin 就是最新的
                        elif not want_size or lsize == want_size:
                            continue
                    elif not want_size or lsize == want_size:
                        continue
                try:
                    _download(_model_candidates(name, fname), target, 0, state=MODEL_DL)
                except urllib.error.HTTPError as e:
                    if e.code != 404:
                        raise RuntimeError(str(e)[:120])
                    # 404：这个模型没有这个文件，跳过
                except Exception as e:
                    msg = str(e)[:120]
                    low = msg.lower()
                    if isinstance(e, urllib.error.URLError) or "timed out" in low \
                            or "getaddrinfo" in low or "refused" in low \
                            or "reset" in low:
                        msg = "下载源无响应：请检查网络或稍后重试"
                    raise RuntimeError(msg)
                # 大文件下完后稍等一下再请求下一个文件，避免被镜像站当成刷请求限流
                try:
                    if os.path.isfile(target) and os.path.getsize(target) > 32 * 1048576:
                        time.sleep(2.0)
                except OSError:
                    pass
            mb = os.path.join(out, "model.bin")
            if not os.path.isfile(mb) or os.path.getsize(mb) <= 0:
                raise RuntimeError("模型文件不完整，缺少 model.bin")
            rsha = remote.get("sha256") or ""
            if rsha:
                try:
                    lsha = _file_sha256(mb)
                except Exception:
                    lsha = ""
                if lsha and lsha != rsha:
                    lsz = os.path.getsize(mb) / 1048576.0
                    exsz = (remote.get("size") or 0) / 1048576.0
                    try:
                        os.remove(mb)      # 内容不对，删掉，下次点下载会重新拉
                    except OSError:
                        pass
                    raise RuntimeError("下载不完整或下载内容出错（%.0f/%.0f MB）" % (lsz, exsz))
                if lsha:
                    try:
                        stt = os.stat(mb)
                        _MODEL_HASH_CACHE[mb.lower()] = {
                            "size": stt.st_size, "mtime": stt.st_mtime, "sha256": lsha}
                        _save_json_file(_HASH_CACHE_PATH, _MODEL_HASH_CACHE)
                    except Exception:
                        pass
            MODEL_DL["done"].append(name)

        CFG["modelPromptDismissed"] = False
        save_config(CFG)
        MODEL_DL.update({"state": "done", "message": "", "error": ""})
        _MODEL_CACHE_INFO["time"] = 0
        MODEL_CHECK["items"] = {}
        MODEL_CHECK["ts"] = 0
        start_model_check(force=True)
    except Exception as e:
        MODEL_DL.update({"state": "error", "error": str(e)[:300],
                         "message": "下载/安装失败"})
        dlog("model install failed: %s" % str(e)[:300])
        write_log("[%s] model install failed: %r" % (time.strftime("%Y-%m-%d %H:%M:%S"), e))


def resolve_device():
    prepare_dll_dirs()          # 先把 cuda\ / nvidia\*\bin 之类挂上去再探测
    want = (CFG.get("device") or "auto").lower()
    if want in ("cpu", "cuda"):
        device = want
    else:
        device = "cpu"
        try:
            import ctranslate2
            if ctranslate2.get_cuda_device_count() > 0:
                device = "cuda"
        except Exception:
            pass
    if device == "cuda":
        missing = cuda_missing_libs()
        if missing:
            if want == "cuda":
                # 用户明确要求用显卡，就别偷偷降级，直接说清楚怎么办
                raise RuntimeError(
                    "缺少 CUDA 运行库：%s。\n"
                    "若仍想使用 GPU：可将 CUDA 12 的 cublas/cudnn 放到程序旁 cuda\\ 目录"
                    "（可用 tools\\get_cuda_runtime.py 自动下载），"
                    "或在设置里将设备改成“自动/CPU”。" % "、".join(missing))
            dlog("CUDA 运行库不可用（%s），改用 CPU" % "、".join(missing))
            _CUDA_DOWNGRADED["on"] = True
            device = "cpu"
    ct = (CFG.get("computeType") or "auto").lower()
    if ct == "auto":
        ct = "int8" if device == "cpu" else "float16"
    return device, ct


VAD_PARAMS = {"min_silence_duration_ms": 500, "speech_pad_ms": 200}


_TAG_WORDS_EN = {
    "music", "outro", "intro", "instrumental", "bgm", "silence", "applause", "laughter",
    "singing", "cheering", "sigh", "cough", "inaudible", "sound", "sounds", "sfx",
    "noise", "effects", "effect",
}
_TAG_WORDS_ZH = {
    "音乐", "音乐声", "音乐尾声", "音乐结束", "背景音乐", "配乐", "伴奏", "纯音乐", "器乐",
    "间奏", "尾奏", "前奏", "掌声", "笑声", "静音", "无声音", "无声音乐",
}


def is_non_speech_tag(text):
    """Whisper 对纯音乐/静音段会写出"描述声音"的字幕（如 ♪ Music Outro ♪、[音乐]），
    这类不是台词/歌词，过滤掉；带正常文字的歌词不受影响。"""
    t = (text or "").strip()
    if not t:
        return True
    core = re.sub(r"[♪♫♬♩()（）\[\]【】<>《》「」『』\"'“”‘’.,，。!！?？:：;；\-—_/\\|~～·]+", " ", t)
    core = re.sub(r"\s+", " ", core).strip().lower()
    if not core:
        return True
    if any("\u4e00" <= ch <= "\u9fff" for ch in core):
        return core.replace(" ", "") in _TAG_WORDS_ZH
    words = core.split()
    if words and all(w in _TAG_WORDS_EN for w in words):
        return True
    return False


# 超长字幕修复：超过这个秒数的字幕段会被单独重转
LONG_SEG_REPAIR = 8.0
LONG_SEG_MAX_SPAN = 180.0      # 跨度太离谱的（整段静音被吞）跳过，避免太慢
LONG_SEG_MAX_COUNT = 12        # 单个任务最多修这么多段


DEBUG = os.environ.get("LOCALSUBS_DEBUG") == "1"


def dlog(*args):
    """排查用日志：设置环境变量 LOCALSUBS_DEBUG=1 才会输出。"""
    if not DEBUG:
        return
    try:
        print("[%s]" % time.strftime("%H:%M:%S"), *args, flush=True)
    except Exception:
        # 控制台是 GBK 时，字幕里的 emoji/特殊符号会编码失败，别让它把任务打断
        try:
            print("[%s]" % time.strftime("%H:%M:%S"),
                  " ".join(repr(a) for a in args), flush=True)
        except Exception:
            pass


def speech_segments(samples):
    """返回 VAD 检测到的人声片段列表（采样点为单位），失败返回 None。"""
    try:
        from faster_whisper.vad import VadOptions, get_speech_timestamps
        opts = VadOptions(min_silence_duration_ms=VAD_PARAMS["min_silence_duration_ms"],
                          speech_pad_ms=VAD_PARAMS["speech_pad_ms"])
        return get_speech_timestamps(samples, opts)
    except Exception:
        return None


def build_detect_sample(samples, ts, max_sec=30, sr=16000):
    """拼一段"有人声"的样本来做语种检测，避免用纯音乐开头误判。"""
    import numpy as np

    limit = max_sec * sr
    if ts:
        parts, total = [], 0
        for item in ts:
            a, b = int(item["start"]), int(item["end"])
            if b <= a:
                continue
            parts.append(samples[a:b])
            total += b - a
            if total >= limit:
                break
        if parts:
            cat = np.concatenate(parts)
            if len(cat) >= sr * 3:      # 太短就退回原始音频
                return cat[:limit]
    return samples[:limit]


def worker():
    while True:
        tid = WORK_QUEUE.get()
        task = TASKS.get(tid)
        if not task or task.cancelled:
            continue
        try:
            run_task(task)
        except Exception as e:
            if not task.cancelled:
                task.status = "fail"
                task.message = str(e)[-300:]
                traceback.print_exc()
                notify("转写失败", "%s：%s" % (task.name, task.message[:120]))
        finally:
            task.save()
        if not task.cancelled and task.status == "complete":
            notify("字幕已生成", "%s（%d 条）" % (task.name, len(task.subs)))


def translate_worker():
    while True:
        tid = TR_QUEUE.get()
        task = TASKS.get(tid)
        if not task:
            continue
        rid = getattr(task, "tr_run_id", 0)

        def _stale():
            return rid != getattr(task, "tr_run_id", 0)

        try:
            if task.tr_status != "running" or task.tr_cancelled:
                continue                      # 排队期间被取消了
            try:
                batch = int(CFG.get("translateBatch") or 12)
            except Exception:
                batch = 12
            batch = max(1, min(batch, 50))
            translate_subs(task, task.tr_model, task.tr_target, batch, rid)
        except Exception as e:
            if not task.tr_cancelled and not _stale():
                task.tr_status = "fail"
                task.tr_message = str(e)[-300:]
                traceback.print_exc()
                notify("翻译失败", "%s：%s" % (task.name, task.tr_message[:100]))
        finally:
            if not _stale():
                task.save()
        if (not _stale()) and task.tr_status == "complete" and not task.tr_cancelled:
            notify("翻译完成", "%s：%s" % (task.name, task.tr_message[:80]))


def run_task(task):
    task.status = "processing"
    task.progress = 0
    task.message = "正在分析媒体"
    task.save()
    dlog("run_task start", task.id, os.path.basename(task.path))

    ff = find_ffmpeg()
    if not ff or not (os.path.isfile(ff) or shutil.which(ff)):
        raise RuntimeError("找不到 ffmpeg，请在设置里填写 ffmpeg.exe 的完整路径")

    duration = media_duration(task.path)
    task.duration = duration
    dlog("duration", duration)
    if duration <= 0:
        raise RuntimeError("无法读取媒体信息，文件可能损坏或不是音视频")

    device, compute_type = resolve_device()
    dlog("device", device, compute_type)
    task.message = "正在加载模型（%s / %s）" % (device, compute_type)
    task.save()
    model, real_key = get_model(task.model, device, compute_type)
    if (real_key[1], real_key[2]) != (device, compute_type):
        # 显卡跑不起来、回退成了 CPU：界面上说清楚，免得以为卡住了
        dlog("模型实际跑在", real_key[1], real_key[2])
        reason = _CUDA_DOWNGRADED.get("reason") or "CUDA 运行库不可用"
        task.message = "显卡无法使用（%s），已改用 CPU 转写" % reason[:80]
        task.save()
    else:
        dlog("model ready", task.model, real_key[1], real_key[2])
    if task.cancelled:
        return

    lang = None if str(task.language).lower() in ("", "auto", "none") else task.language
    vad_mode = (getattr(task, "vad_mode", "") or CFG.get("vadMode") or "auto").lower()
    chunk_sec = float(CFG.get("chunkSec") or 600)
    chunk_sec = max(30.0, min(chunk_sec, 1800.0))

    subs = []
    pos = 0.0
    while pos < duration - 0.2:
        if task.cancelled:
            return
        length = min(chunk_sec, duration - pos)
        task.message = "正在转写 %s / %s" % (fmt_hms(pos), fmt_hms(duration))
        task.save()

        dlog("decode_audio", pos, length)
        samples = decode_audio(task.path, pos, length)
        dlog("decoded samples", len(samples))
        if len(samples) == 0:
            pos += length
            continue

        ts = speech_segments(samples)
        dlog("vad", None if ts is None else len(ts))
        speech_sec = (sum(t["end"] - t["start"] for t in ts) / 16000.0) if ts else None
        chunk_len = len(samples) / 16000.0
        if vad_mode == "on":
            use_vad = True
        elif vad_mode == "off":
            use_vad = False
        else:
            # 自动：VAD 只在"确实有大段人声"时才用。
            # 音乐/歌声/持续背景音会被 silero 判成静音，强行开 VAD 会导致整段被跳过。
            use_vad = speech_sec is not None and speech_sec >= max(2.0, chunk_len * 0.12)

        if lang is None:
            try:
                sample = build_detect_sample(samples, ts)
                detected = model.detect_language(sample)
                lang = detected[0] if isinstance(detected, tuple) else detected
                dlog("lang", lang)
            except Exception:
                dlog("detect_language 失败：%s" % traceback.format_exc()[-400:])
                lang = None
        if lang is None:
            # 别把 None 交给 transcribe：它内部会再检测一次，
            # 后端（cuBLAS 之类）有问题时会一直卡住出不来。
            lang = "en"
            dlog("语种检测失败，退回", lang)

        dlog("transcribe start use_vad=%s lang=%s" % (use_vad, lang))

        def _consume(seg_iter):
            """边出结果边更新进度，长音频才能看到数字一点点涨。"""
            n = 0
            for seg in seg_iter:
                if task.cancelled:
                    return -1
                text = (seg.text or "").strip()
                if not text:
                    continue
                if is_non_speech_tag(text):
                    dlog("skip non-speech tag", text[:40])
                    continue
                if len(subs) == 0:
                    dlog("first segment", round(seg.end, 2), text[:40])
                n += 1
                subs.append({
                    "index": len(subs) + 1,
                    "start": round(pos + seg.start, 2),
                    "end": round(min(pos + seg.end, duration), 2),
                    "text": text,
                    "transText": "",
                })
                task.subs = subs
                task.progress = min(99.0, (pos + seg.end) / duration * 100)
                if n % 10 == 0:
                    task.save()
            return n

        def _start_transcribe(vad_on):
            segs, inf = model.transcribe(
                samples,
                language=lang,
                beam_size=5,
                vad_filter=vad_on,
                vad_parameters=VAD_PARAMS,
                initial_prompt=task.prompt or None,
                condition_on_previous_text=False,
            )
            return segs, inf

        seg_iter, info = _start_transcribe(use_vad)
        n_segs = _consume(seg_iter)
        if n_segs < 0:
            return
        dlog("transcribe done segs=%d" % n_segs)
        if n_segs == 0 and use_vad:
            # VAD 把整段都当"非人声"过滤掉了（演唱/纯音乐常见），退回不过滤重来
            dlog("VAD 过滤后没有任何内容，改用不过滤重试")
            task.message = "排除歌词检测把内容全过滤了，正在不过滤重试…"
            task.save()
            seg_iter, info = _start_transcribe(False)
            n_segs = _consume(seg_iter)
            if n_segs < 0:
                return
            dlog("重试结果 segs=%d" % n_segs)
        if lang is None:
            lang = info.language

        pos += length
        task.progress = min(99.0, pos / duration * 100)
        task.save()
        dlog("chunk done, subs", len(subs), "progress", round(task.progress, 1))

    # 先把"一条挂十几秒"的段单独重转，再按长句切分
    subs = repair_long_segments(subs, task.path, model, lang, duration, task)
    if task.cancelled:
        return
    task.subs = split_long(subs, task.max_len)
    if not task.subs:
        # 别把"什么都没识别出来"报成成功，用户会以为是软件坏了
        raise RuntimeError(
            "没有识别到语音内容：这条音轨可能是纯音乐/纯音乐伴奏，"
            "或者设置里的“排除歌词检测”把内容全过滤掉了。"
            "可以先把“排除歌词检测”改成“关闭”再试一次。")
    task.status = "complete"
    task.progress = 100
    task.message = "完成，共 %d 条（%s）" % (len(task.subs), lang or "auto")


def fmt_hms(t):
    t = int(max(0, t))
    return "%d:%02d:%02d" % (t // 3600, t % 3600 // 60, t % 60)


PUNCT = "，。！？；：、,.!?;:）)」』”"


def repair_long_segments(subs, path, model, lang, duration, task=None):
    """把"一条字幕挂十几秒"的段落单独重转一遍。

    VAD 会把配乐/和声当成静音删掉，于是模型的一条输出可能横跨好几个被保留的
    人声块：起点取第一块、终点取最后一块，于是出现 65 秒这种离谱字幕，文字还
    是别处的歌词。这里对这类段重新解码对应音频，用"不删静音 + 词级时间戳"
    重转，换成若干条时间正确的短句。
    """
    if not subs:
        return subs

    def span(x):
        return x["end"] - x["start"]

    targets = [s for s in subs if span(s) > LONG_SEG_REPAIR]
    todo = [s for s in targets if span(s) <= LONG_SEG_MAX_SPAN][:LONG_SEG_MAX_COUNT]
    if not todo:
        return subs
    dlog("需要修复的超长字幕 %d 条（本次处理 %d 条）" % (len(targets), len(todo)))

    replaced = {}
    for i, s in enumerate(todo, 1):
        if task is not None:
            if getattr(task, "cancelled", False):
                return subs
            task.message = "正在修复超长字幕 %d/%d…" % (i, len(todo))
            task.save()
        a = max(0.0, s["start"] - 0.3)
        b = min(duration, s["end"] + 0.3)
        try:
            samples = decode_audio(path, a, b - a)
            if len(samples) < 8000:
                continue
            segs, _info = model.transcribe(
                samples, language=lang, beam_size=5, vad_filter=False,
                word_timestamps=True, condition_on_previous_text=False)
            pieces = []
            for sg in segs:
                text = (sg.text or "").strip()
                if not text:
                    continue
                # 时间钳在原来那一段的范围里，避免和相邻字幕重叠
                st = min(max(a + sg.start, s["start"]), s["end"])
                en = min(max(a + sg.end, st + 0.2), s["end"])
                pieces.append({"index": 0, "start": round(st, 2),
                               "end": round(en, 2), "text": text, "transText": ""})
            if pieces:
                replaced[id(s)] = pieces
                dlog("  修复 [%.1f-%.1f] %.0fs -> %d 条"
                     % (s["start"], s["end"], span(s), len(pieces)))
        except Exception:
            traceback.print_exc()
    if not replaced:
        return subs
    out = []
    for s in subs:
        out.extend(replaced.get(id(s), [s]))
    out.sort(key=lambda x: x["start"])
    return out


def split_long(subs, max_len):
    """超长句切成多条：有空格按词切，中日韩按字数切，时间按长度比例分配。"""
    if not max_len or max_len <= 0:
        return subs
    out = []
    for s in subs:
        text = s["text"]
        span = max(0.1, s["end"] - s["start"])
        has_space = " " in text
        if has_space:
            pieces = []
            cur = []
            for w in text.split():
                cur.append(w)
                if len(cur) >= max_len or w[-1] in PUNCT:
                    pieces.append(" ".join(cur))
                    cur = []
            if cur:
                pieces.append(" ".join(cur))
        else:
            pieces = []
            cur = ""
            for ch in text:
                cur += ch
                if len(cur) >= max_len or ch in PUNCT:
                    pieces.append(cur)
                    cur = ""
            if cur:
                pieces.append(cur)

        pieces = [p.strip() for p in pieces if p.strip()]
        if len(pieces) <= 1:
            out.append(dict(s, index=len(out) + 1))
            continue

        total = sum(len(p) for p in pieces) or 1
        cursor = s["start"]
        for i, p in enumerate(pieces):
            seg_len = span * len(p) / total if i < len(pieces) - 1 else s["end"] - cursor
            out.append({
                "index": len(out) + 1,
                "start": round(cursor, 2),
                "end": round(min(cursor + seg_len, s["end"]), 2),
                "text": p,
                "transText": "",
            })
            cursor += seg_len
    return out


# ---------------------------------------------------------------- 字幕格式

def ts_srt(t):
    t = max(0.0, float(t))
    h = int(t // 3600)
    m = int(t % 3600 // 60)
    s = int(t % 60)
    ms = int(round((t - int(t)) * 1000))
    if ms >= 1000:
        ms = 999
    return "%02d:%02d:%02d,%03d" % (h, m, s, ms)


def ts_vtt(t):
    return ts_srt(t).replace(",", ".")


def ts_ass(t):
    t = max(0.0, float(t))
    h = int(t // 3600)
    m = int(t % 3600 // 60)
    s = t % 60
    return "%d:%02d:%05.2f" % (h, m, s)


def sub_text(s, lang="src"):
    """按 lang 取字幕文本：src 原文 / tr 译文 / both 双语（原文在上）。"""
    src = (s.get("text") or "").strip()
    tr = (s.get("transText") or "").strip()
    if lang == "tr":
        return tr or src
    if lang == "both":
        return (src + "\n" + tr).strip() if tr else src
    return src


def export_subs(subs, fmt, lang="src"):
    fmt = (fmt or "srt").lower()
    if fmt == "srt":
        blocks = ["%d\n%s --> %s\n%s\n" % (i, ts_srt(s["start"]), ts_srt(s["end"]), sub_text(s, lang))
                  for i, s in enumerate(subs, 1)]
        return "\n".join(blocks), "srt"
    if fmt == "vtt":
        lines = ["WEBVTT", ""]
        for s in subs:
            lines.append("%s --> %s\n%s\n" % (ts_vtt(s["start"]), ts_vtt(s["end"]), sub_text(s, lang)))
        return "\n".join(lines), "vtt"
    if fmt == "ass":
        head = (
            "[Script Info]\nScriptType: v4.00+\nPlayResX: 1920\nPlayResY: 1080\n\n"
            "[V4+ Styles]\n"
            "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour,"
            " BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle,"
            " BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
            "Style: Default,Microsoft YaHei,64,&H00FFFFFF,&H000000FF,&H00000000,&H00000000,"
            "0,0,0,0,100,100,0,0,1,3,1,2,20,20,40,1\n\n"
            "[Events]\n"
            "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
        )
        lines = ["Dialogue: 0,%s,%s,Default,,0,0,0,,%s" % (
            ts_ass(s["start"]), ts_ass(s["end"]), sub_text(s, lang).replace("\n", "\\N"))
            for s in subs]
        return head + "\n".join(lines) + "\n", "ass"
    if fmt == "lrc":
        # LRC 歌词格式：[mm:ss.xx]歌词；双语就同一时间戳写两行
        out = []
        for s in subs:
            start = float(s.get("start") or 0)
            stamp = "[%02d:%05.2f]" % (int(start) // 60, start % 60)
            src = (s.get("text") or "").strip()
            tr = (s.get("transText") or "").strip()
            if lang == "tr":
                out.append(stamp + (tr or src).replace("\n", " "))
            elif lang == "both" and tr:
                out.append(stamp + src.replace("\n", " "))
                out.append(stamp + tr.replace("\n", " "))
            else:
                out.append(stamp + src.replace("\n", " "))
        return "\n".join(out) + "\n", "lrc"
    return "\n".join(sub_text(s, lang) for s in subs), "txt"


_TIME_RE = re.compile(r"(\d+):(\d{1,2}):(\d{1,2})[,.](\d{1,3})\s*-->\s*(\d+):(\d{1,2}):(\d{1,2})[,.](\d{1,3})")


_LRC_RE = re.compile(r"^\[(\d+):(\d{1,2})(?:[.:](\d{1,3}))?\]\s*(.*)$")


def parse_lrc(content):
    """LRC 歌词：[mm:ss.xx]歌词。同一时间戳的多行会并成一条（两行→ 原文+译文）。"""
    rows = []
    for line in content.splitlines():
        m = _LRC_RE.match(line.strip())
        if not m:
            continue
        mm = int(m.group(1))
        ss = int(m.group(2))
        frac = m.group(3) or ""
        ms = int((frac + "000")[:3]) if frac else 0
        text = (m.group(4) or "").strip()
        rows.append((mm * 60 + ss + ms / 1000.0, text))
    if not rows:
        return []
    # 按时间戳分组（保持出现顺序）
    groups = []
    for t, text in rows:
        if groups and abs(groups[-1][0] - t) < 0.01:
            if text:
                groups[-1][1].append(text)
        else:
            groups.append((t, [text] if text else []))
    subs = []
    for i, (t, texts) in enumerate(groups):
        end = groups[i + 1][0] if i + 1 < len(groups) else t + 4.0
        if end <= t:
            end = t + 1.0
        body = "\n".join(texts).strip()
        if not body:
            continue
        subs.append({"index": len(subs) + 1, "start": round(t, 2),
                     "end": round(end, 2), "text": body, "transText": ""})
    return subs


def parse_subtitle(content):
    """同时支持 SRT / VTT / ASS 的简单解析。"""
    if "-->" not in content:
        for line in content.splitlines():
            if _LRC_RE.match(line.strip()):
                lrc = parse_lrc(content)
                if lrc:
                    return lrc
                break
    if "[Events]" in content and "Dialogue:" in content:
        subs = []
        for line in content.splitlines():
            if not line.startswith("Dialogue:"):
                continue
            parts = line.split(",", 9)
            if len(parts) < 10:
                continue
            start = ass_time(parts[1])
            end = ass_time(parts[2])
            text = parts[9].replace("\\N", "\n").replace("\\n", "\n").strip()
            text = re.sub(r"\{[^}]*\}", "", text).strip()
            if not text:
                continue
            subs.append({"index": len(subs) + 1, "start": round(start, 2),
                         "end": round(end, 2), "text": text, "transText": ""})
        return subs

    subs = []
    for block in re.split(r"\r?\n\r?\n+", content.strip()):
        lines = [l for l in block.splitlines() if l.strip()]
        if not lines:
            continue
        m = None
        idx = 0
        for i, line in enumerate(lines[:3]):
            m = _TIME_RE.search(line)
            if m:
                idx = i
                break
        if not m:
            continue
        g = [int(x) for x in m.groups()]
        start = g[0] * 3600 + g[1] * 60 + g[2] + g[3] / 1000.0
        end = g[4] * 3600 + g[5] * 60 + g[6] + g[7] / 1000.0
        text = "\n".join(lines[idx + 1:]).strip()
        if not text:
            continue
        subs.append({"index": len(subs) + 1, "start": round(start, 2),
                     "end": round(end, 2), "text": text, "transText": ""})
    return subs


_CJK_RE = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af]")
_LATIN_RE = re.compile(r"[A-Za-z]")


def _script_kind(text):
    """粗略判断一句字幕用的文字体系：cjk / latin / other。"""
    text = text or ""
    cjk = len(_CJK_RE.findall(text))
    latin = len(_LATIN_RE.findall(text))
    if cjk >= 2 and cjk >= latin:
        return "cjk"
    if latin >= 2 and latin > cjk:
        return "latin"
    return "other"


def split_bilingual(subs):
    """导入时区分原文 / 译文，规则：

    1) 几条字幕共用同一个时间轴（起止时间相同）→ 合成一条，前面的当原文、后面的当译文；
    2) 一条字幕里有且只有两行 → 第 1 行原文、第 2 行译文。

    和本程序导出双语字幕的顺序一致，导出的文件再导入能还原。
    返回（合并的组数 + 拆分的条数）。
    """
    if not subs:
        return 0

    # 1) 合并共用同一时间轴的字幕
    merged = []
    merged_n = 0
    i = 0
    while i < len(subs):
        cur = subs[i]
        group = [cur]
        j = i + 1
        while j < len(subs):
            nxt = subs[j]
            try:
                same_start = abs(float(nxt.get("start") or 0) - float(cur.get("start") or 0)) < 0.05
                same_end = abs(float(nxt.get("end") or 0) - float(cur.get("end") or 0)) < 0.05
            except Exception:
                same_start = same_end = False
            if not (same_start and same_end):
                break
            group.append(nxt)
            j += 1
        if len(group) > 1:
            first = group[0]
            rest = [(g.get("text") or "").strip() for g in group[1:]]
            rest = [x for x in rest if x]
            first["text"] = (first.get("text") or "").strip()
            first["transText"] = "\n".join(rest)
            merged_n += 1
        merged.append(group[0])
        i = j
    if merged_n:
        subs[:] = merged

    # 2) 一条两行：第 1 行原文、第 2 行译文
    split_n = 0
    for s in subs:
        lines = [l.strip() for l in (s.get("text") or "").split("\n") if l.strip()]
        if len(lines) != 2:
            continue
        if (s.get("transText") or "").strip():
            continue
        s["text"] = lines[0]
        s["transText"] = lines[1]
        split_n += 1

    for k, s in enumerate(subs, 1):
        s["index"] = k
    return merged_n + split_n


def ass_time(s):
    try:
        h, m, sec = s.strip().split(":")
        return int(h) * 3600 + int(m) * 60 + float(sec)
    except Exception:
        return 0.0


def build_embedded_video(task):
    """把字幕作为软字幕轨封装进视频（视频/音频流直接复制，不重新编码）。"""
    if not task.path or not os.path.isfile(task.path):
        raise RuntimeError("这个任务没有对应的视频文件（例如导入的字幕）")
    if not task.subs:
        raise RuntimeError("没有字幕内容")

    token = uuid.uuid4().hex[:10]
    srt_path = os.path.join(TMP_DIR, token + ".srt")
    with open(srt_path, "w", encoding="utf-8") as f:
        f.write(export_subs(task.subs, "srt")[0])

    src_ext = os.path.splitext(task.path)[1].lower()
    if src_ext in (".mp4", ".m4v", ".mov"):
        out_path = os.path.join(TMP_DIR, token + ".mp4")
        sub_args = ["-c:s", "mov_text", "-metadata:s:s:0", "language=chi"]
    elif src_ext == ".webm":
        out_path = os.path.join(TMP_DIR, token + ".webm")
        sub_args = ["-c:s", "webvtt"]
    else:
        out_path = os.path.join(TMP_DIR, token + ".mkv")
        sub_args = ["-c:s", "srt", "-metadata:s:s:0", "language=chi"]

    cmd = [find_ffmpeg(), "-y", "-hide_banner", "-loglevel", "error",
           "-i", task.path, "-i", srt_path,
           "-map", "0", "-map", "1", "-c", "copy"] + sub_args + [out_path]
    p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                       creationflags=NO_WINDOW)
    try:
        os.remove(srt_path)
    except OSError:
        pass
    if p.returncode != 0 or not os.path.isfile(out_path):
        raise RuntimeError(p.stderr.decode("utf-8", "replace")[-500:])
    return out_path


def export_to_file(task, fmt="srt", lang="src"):
    """弹“另存为”，把字幕 / 内嵌字幕的视频写到用户选的位置。取消时返回空串。"""
    base = os.path.splitext(task.name or "字幕")[0]
    if fmt == "embed":
        if not task.path or not os.path.isfile(task.path):
            raise RuntimeError("这个任务没有对应的视频文件（例如导入的字幕）")
        src_ext = os.path.splitext(task.path)[1].lower()
        if src_ext in (".mp4", ".m4v", ".mov"):
            ext = ".mp4"
        elif src_ext == ".webm":
            ext = ".webm"
        else:
            ext = ".mkv"
        default_name = base + ext
        filters = [("视频文件", "*" + ext), ("所有文件", "*.*")]
        content = None
    else:
        content, ext = export_subs(task.subs, fmt, lang)
        if lang == "both":
            base += ".bilingual"
        elif lang == "tr":
            base += "." + (getattr(task, "tr_target", "") or "tr")
        default_name = base + "." + ext
        filters = [(ext.upper() + " 字幕", "*." + ext), ("所有文件", "*.*")]

    target = _native_save(default_name, filters, "导出")
    if not target:
        return ""                      # 用户取消
    if not os.path.splitext(target)[1]:
        target += ext if ext.startswith(".") else ("." + ext)
    folder = os.path.dirname(target)
    if folder:
        os.makedirs(folder, exist_ok=True)

    if fmt == "embed":
        tmp = build_embedded_video(task)
        try:
            shutil.copyfile(tmp, target)
        finally:
            try:
                os.remove(tmp)
            except OSError:
                pass
    else:
        with open(target, "w", encoding="utf-8") as f:
            f.write(content)
    return target


def clean_tmp(max_age=3600):
    now = time.time()
    try:
        names = os.listdir(TMP_DIR)
    except OSError:
        return
    for name in names:
        p = os.path.join(TMP_DIR, name)
        try:
            if os.path.isfile(p) and now - os.path.getmtime(p) > max_age:
                os.remove(p)
        except OSError:
            pass


# ---------------------------------------------------------------- 本地大模型翻译

LANG_NAMES = {
    "zh": "简体中文", "zh-tw": "繁体中文", "en": "英语", "ja": "日语",
    "ko": "韩语", "ru": "俄语", "fr": "法语", "de": "德语", "es": "西班牙语",
    "pt": "葡萄牙语", "it": "意大利语", "ar": "阿拉伯语", "th": "泰语", "vi": "越南语",
}

TR_SYSTEM = (
    "你是专业的影视字幕翻译。你只输出 JSON，不输出任何解释、前后缀或代码块标记。"
)


def ollama_base():
    return (CFG.get("ollamaBase") or "http://127.0.0.1:11434").rstrip("/")


def _ollama_unload(model):
    """让 Ollama 立刻把该模型从内存/显存卸掉（取消翻译后尽快释放内存）。"""
    if not model:
        return
    try:
        payload = json.dumps({"model": model, "keep_alive": 0}).encode("utf-8")
        req = urllib.request.Request(
            ollama_base() + "/api/generate", data=payload, method="POST",
            headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=8) as r:
            r.read()
    except Exception:
        pass


def _ollama_unload_later(model):
    threading.Thread(target=_ollama_unload, args=(model,), daemon=True).start()


_CAPS_CACHE = {"time": 0.0, "data": {}}


def model_capabilities(name):
    """查模型能力（是否 thinking），结果缓存 60 秒。"""
    now = time.time()
    if now - _CAPS_CACHE["time"] > 60:
        _CAPS_CACHE["time"] = now
        _CAPS_CACHE["data"] = {}
    if name in _CAPS_CACHE["data"]:
        return _CAPS_CACHE["data"][name]
    caps = []
    try:
        req = urllib.request.Request(
            ollama_base() + "/api/show",
            data=json.dumps({"model": name}).encode("utf-8"),
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=4) as r:
            caps = json.loads(r.read().decode("utf-8", "replace")).get("capabilities") or []
    except Exception:
        caps = []
    _CAPS_CACHE["data"][name] = caps
    return caps


def ollama_models(timeout=8):
    try:
        with urllib.request.urlopen(ollama_base() + "/api/tags", timeout=timeout) as r:
            data = json.loads(r.read().decode("utf-8", "replace"))
    except Exception as e:
        return {"ok": False, "error": str(e), "models": [], "base": ollama_base()}

    raw = data.get("models") or []
    names = [(m.get("name") or m.get("model") or "") for m in raw]
    # "是否思考模型"要一个个问 Ollama，串行问 13 个能卡几十秒，
    # 表现就是"刷新了也没变化"。这里并发问，并且最多等 2.5 秒。
    caps_map = {}
    todo = [n for n in names if n and n not in _CAPS_CACHE["data"]]
    if todo:
        ex = None
        try:
            from concurrent.futures import ThreadPoolExecutor
            ex = ThreadPoolExecutor(max_workers=8)
            futs = {ex.submit(model_capabilities, n): n for n in todo}
            deadline = time.time() + 2.5
            for fut, n in futs.items():
                left = deadline - time.time()
                if left <= 0:
                    break
                try:
                    caps_map[n] = fut.result(timeout=left)
                except Exception:
                    caps_map[n] = None
        except Exception:
            caps_map = {}
        finally:
            if ex is not None:
                try:
                    ex.shutdown(wait=False, cancel_futures=True)
                except TypeError:
                    ex.shutdown(wait=False)

    models = []
    for m in raw:
        name = m.get("name") or m.get("model") or ""
        caps = caps_map.get(name)
        if caps is None:
            caps = _CAPS_CACHE["data"].get(name) or []
        models.append({
            "name": name,
            "size": m.get("size") or 0,
            "family": (m.get("details") or {}).get("family", ""),
            "params": (m.get("details") or {}).get("parameter_size", ""),
            "thinking": "thinking" in caps,
        })

    # 普通模型排前面；再按常见程度排
    preferred = ("qwen3", "qwen2.5", "gemma3", "deepseek", "llama3", "glm4", "phi4")

    def rank(m):
        name = (m["name"] or "").lower()
        return (1 if m["thinking"] else 0,
                0 if any(p in name for p in preferred) else 1,
                len(name), name)

    models.sort(key=rank)
    return {"ok": True, "models": models, "base": ollama_base(),
            "count": len(models), "ts": time.time()}


def ollama_chat(model, messages, timeout=600, temperature=0.2, num_predict=2048,
                cancel_check=None):
    """调用本机 Ollama，返回 (正文, 思考内容)。

    思考型模型（qwen3 等）把推理写在 thinking 里，正文末尾才是答案，
    所以两段都返回，让调用方两处都试着解析。
    这里用流式接收：每来一小段就检查 cancel_check()，一旦取消马上断开连接，
    Ollama 检测到客户端断开也会停止生成，不会继续占着内存空转。
    """
    payload = {
        "model": model,
        "messages": messages,
        "stream": True,
        "options": {"temperature": temperature, "num_ctx": 8192,
                    "num_predict": num_predict},
    }
    req = urllib.request.Request(
        ollama_base() + "/api/chat",
        data=json.dumps(payload).encode("utf-8"),
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    content, thinking = [], []
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            while True:
                if cancel_check and cancel_check():
                    raise RuntimeError("已取消")
                raw = r.readline()
                if not raw:
                    break
                line = raw.decode("utf-8", "replace").strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except Exception:
                    continue
                msg = obj.get("message") or {}
                c = msg.get("content")
                th = msg.get("thinking")
                if c:
                    content.append(c)
                if th:
                    thinking.append(th)
                if obj.get("done"):
                    break
    except RuntimeError:
        raise
    except urllib.error.HTTPError as e:
        body = ""
        try:
            body = e.read().decode("utf-8", "replace")
        except Exception:
            pass
        raise RuntimeError("Ollama 返回 %s：%s" % (e.code, body[-300:]))
    except urllib.error.URLError as e:
        raise RuntimeError("连不上 Ollama（%s）：%s" % (ollama_base(), e))
    return ("".join(content).strip(), "".join(thinking).strip())


def _strip_fences(text):
    t = (text or "").strip()
    # 推理模型（qwen3 等）可能把思考过程写进正文
    t = re.sub(r"(?is) thinking.*?<｜end▁of▁thinking｜>", "", t)
    t = re.sub(r"(?is)^\s*thinking\s*", "", t)
    t = re.sub(r"^```[a-zA-Z0-9_-]*\s*", "", t)
    t = re.sub(r"\s*```$", "", t)
    return t.strip()


def _looks_like_reasoning(s):
    """识别模型思考过程里漏出来的"标题/步骤行"，这些不能当成译文。"""
    t = (s or "").strip()
    if not t:
        return True
    if "**" in t or "```" in t:
        return True
    if t.endswith(":") or t.endswith("："):
        return True
    low = t.lower()
    for key in ("construct json", "final review", "against constraints",
                "here is the json", "here's the json", "json array", "let me "):
        if key in low:
            return True
    return False


def parse_translation(text, wanted_ids, json_only=False):
    """把模型输出解析成 {序号: 译文}。优先按 JSON，失败再按行解析（json_only=True 时只认 JSON）。"""
    wanted = set(wanted_ids)
    raw = _strip_fences(text)
    result = {}

    i, j = raw.find("["), raw.rfind("]")
    if i >= 0 and j > i:
        frag = raw[i:j + 1]
        for candidate in (frag, frag.replace("，", ",").replace("：", ":")):
            try:
                arr = json.loads(candidate)
            except Exception:
                continue
            if not isinstance(arr, list):
                continue
            for item in arr:
                if isinstance(item, dict):
                    idx = item.get("i", item.get("index", item.get("id")))
                    txt = item.get("t", item.get("text", item.get("translation", "")))
                elif isinstance(item, (list, tuple)) and len(item) >= 2:
                    idx, txt = item[0], item[1]
                else:
                    continue
                try:
                    idx = int(idx)
                except Exception:
                    continue
                txt = str(txt or "").strip()
                if idx in wanted and txt:
                    result[idx] = txt
            if result:
                return result

    if json_only:
        return result
    # 兜底：逐行 "1. 译文" / "1|译文" / "1：译文"
    for line in raw.splitlines():
        m = re.match(r"^\s*(\d{1,4})\s*[\.\)、:|：]\s*(.+?)\s*$", line)
        if not m:
            continue
        idx = int(m.group(1))
        txt = m.group(2).strip().strip('"').strip()
        if idx in wanted and txt and not _looks_like_reasoning(txt):
            result[idx] = txt
    return result


def translate_subs(task, model, target, batch_size, run_id=0):
    """按批把字幕翻译成 target 语言，结果写入 subs[].transText。"""
    lang_name = LANG_NAMES.get(target, target)
    # 锁定的条目（原文或译文任一边锁了都算）根本不发给 AI，也不写回
    def _locked(s):
        return bool(s.get("lockedTr") or s.get("lockedSrc"))

    def _cancelled():
        return bool(task.tr_cancelled) or (run_id and getattr(task, "tr_run_id", 0) != run_id)

    items = [s for s in task.subs
             if (s.get("text") or "").strip() and not _locked(s)]
    total = len(items)
    if total == 0:
        locked = [s for s in task.subs
                  if (s.get("text") or "").strip() and _locked(s)]
        if locked:
            # 全部锁定：不当作失败，直接按已完成收尾
            task.tr_progress = 100
            task.tr_status = "complete"
            task.tr_message = "已完成：字幕已全部锁定，无可翻译内容"
            task.save()
            return
        raise RuntimeError("没有可翻译的字幕内容")

    done = 0
    failed = 0
    task.tr_progress = 0
    task.tr_message = "开始翻译…"
    task.save()

    for start in range(0, total, batch_size):
        if _cancelled():
            raise RuntimeError("已取消")
        chunk = items[start:start + batch_size]
        payload = [{"i": s["index"], "t": s["text"]} for s in chunk]
        user = (
            "把下面每一条字幕翻译成%s。\n"
            "要求：\n"
            "1. 只输出 JSON 数组，格式 [{\"i\": 序号, \"t\": \"译文\"}]，不要代码块、不要解释。\n"
            "2. 序号必须与输入一一对应，不要合并、不要拆分、不要漏掉。\n"
            "3. 译文简洁自然，适合作为字幕阅读；不要添加原文没有的内容。\n"
            "4. 人名、品牌名、代码等专有名词保持原样。\n\n"
            "待翻译字幕：\n%s"
        ) % (lang_name, json.dumps(payload, ensure_ascii=False))

        got = {}
        last_err = ""
        wanted = [s["index"] for s in chunk]
        for attempt in (1, 2, 3):
            if _cancelled():
                raise RuntimeError("已取消")
            try:
                content, thinking = ollama_chat(model, [
                    {"role": "system", "content": TR_SYSTEM},
                    {"role": "user", "content": user},
                ], cancel_check=_cancelled)
                # 先看正文；正文解析不出来（思考型模型常把答案放最后）再看 thinking
                got = parse_translation(content, wanted)
                if len(got) < max(1, int(len(chunk) * 0.6)) and thinking:
                    # thinking 里只认完整 JSON 结果，不能逐行拿来当译文（会混进思考过程的标题行）
                    got2 = parse_translation(thinking, wanted, json_only=True)
                    if len(got2) > len(got):
                        got = got2
                if len(got) >= max(1, int(len(chunk) * 0.6)):
                    break
                last_err = "返回条目不足（%d/%d）" % (len(got), len(chunk))
            except Exception as e:
                if _cancelled():
                    raise RuntimeError("已取消")
                last_err = str(e)[-200:]
            time.sleep(0.5)

        if _cancelled():
            raise RuntimeError("已取消")
        for s in chunk:
            txt = got.get(s["index"])
            if txt and not _locked(s) and not _looks_like_reasoning(txt):
                s["transText"] = txt
            elif _locked(s):
                pass
            else:
                # 这一条没拿到可用译文：直接留空，宁可空也不要留旧内容/串行的内容
                s["transText"] = ""
                failed += 1

        done += len(chunk)
        task.tr_progress = min(99.0, done / total * 100)
        task.tr_message = "已翻译 %d/%d 条%s" % (
            done, total, ("，%d 条未成功" % failed) if failed else "")
        task.save()
        if failed and done < total:
            print("[translate] %s" % last_err, flush=True)

    if _cancelled():
        raise RuntimeError("已取消")
    task.subs = task.subs
    task.tr_progress = 100
    task.tr_status = "complete"
    skipped = sum(1 for s in task.subs
                  if (s.get("text") or "").strip() and _locked(s))
    tail = ("，跳过 %d 条已锁定" % skipped) if skipped else ""
    if failed:
        task.tr_message = "完成，%d 条成功，%d 条未翻译%s" % (total - failed, failed, tail)
    else:
        task.tr_message = "完成，共翻译 %d 条%s" % (total, tail)


# ---------------------------------------------------------------- HTTP

class Handler(BaseHTTPRequestHandler):
    server_version = "LocalSubs/1.0"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass

    def _read_body_bytes(self):
        """把请求体读干净并缓存。

        重要：HTTP/1.1 keep-alive 下如果没读完请求体，残留的字节会被当成
        下一个请求的请求行（例如 "{}POST /api/..."），服务器就会回
        501 Unsupported method ('{}POST')，前端表现为「无法连接本地服务」
        或者「HTTP 501」。所以每个请求都必须把 body 消费掉。
        """
        got = getattr(self, "_body_bytes", None)
        if got is not None:
            return got
        n = 0
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except Exception:
            n = 0
        data = b""
        if n > 0:
            try:
                data = self.rfile.read(n) or b""
            except Exception:
                data = b""
        self._body_bytes = data
        return data

    def handle_one_request(self):
        # 同一个 keep-alive 连接会复用这个 Handler 实例，每次请求都要重置缓存，
        # 否则第二个请求会继续用上一个请求的 body，导致上一个包里的残留字节
        # 串到下一个请求行（501 Unsupported method）。
        self._body_bytes = None
        return super().handle_one_request()

    def _drain_body(self):
        try:
            self._read_body_bytes()
        except Exception:
            pass

    def _send(self, code, body=b"", ctype="application/json", extra=None):
        self._drain_body()
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False).encode("utf-8")
        elif isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            try:
                self.wfile.write(body)
            except Exception:
                pass

    def _json_body(self):
        data = self._read_body_bytes()
        if not data:
            return {}
        try:
            parsed = json.loads(data.decode("utf-8"))
            return parsed if isinstance(parsed, dict) else {}
        except Exception:
            return {}

    def do_OPTIONS(self):
        self._drain_body()
        return self._send(204, b"", "text/plain", {
            "Allow": "GET, HEAD, POST, PUT, DELETE, OPTIONS",
        })

    # ---------- GET ----------
    def do_GET(self):
        self._drain_body()
        u = urlparse(self.path)
        p = unquote(u.path)
        q = parse_qs(u.query)

        if p in ("/", "/index.html"):
            return self._static("index.html")
        if p.startswith("/ui/"):
            return self._static(p[4:])
        if p == "/media":
            return self._stream(q.get("path", [""])[0])
        if p == "/api/config":
            ff = find_ffmpeg()
            ms = list_models()
            return self._send(200, {
                "config": CFG,
                "models": ms,
                "modelScan": _MODEL_SCAN_INFO.get("dirs") or [],
                "ffmpeg": ff,
                "ffmpegOk": bool(ff) and os.path.isfile(ff),
                "pid": os.getpid(),
                "version": APP_VERSION,
            })
        if p == "/api/ping":
            return self._send(200, {"app": "LocalSubs", "pid": os.getpid(),
                                    "version": APP_VERSION, "base": BASE})
        if p == "/api/tasks":
            sync_tasks_from_disk()
            lst = sorted(TASKS.values(), key=lambda t: t.create_time, reverse=True)
            return self._send(200, [t.to_dict() for t in lst])

        if p == "/api/llm/models":
            return self._send(200, ollama_models())

        m = re.match(r"^/api/tasks/([\w-]+)$", p)
        if m:
            t = TASKS.get(m.group(1))
            return self._send(200, t.to_dict()) if t else self._send(404, {"error": "任务不存在"})

        m = re.match(r"^/api/tasks/([\w-]+)/subs$", p)
        if m:
            t = TASKS.get(m.group(1))
            if not t:
                return self._send(404, {"error": "任务不存在"})
            return self._send(200, {"subs": t.subs, "task": t.to_dict()})

        m = re.match(r"^/api/tasks/([\w-]+)/export$", p)
        if m:
            t = TASKS.get(m.group(1))
            if not t:
                return self._send(404, {"error": "任务不存在"})
            lang = q.get("lang", ["src"])[0]
            content, ext = export_subs(t.subs, q.get("fmt", ["srt"])[0], lang)
            name = os.path.splitext(t.name)[0] + "." + ext
            if lang == "both":
                name = os.path.splitext(t.name)[0] + ".bilingual." + ext
            elif lang == "tr":
                name = os.path.splitext(t.name)[0] + "." + (t.tr_target or "tr") + "." + ext
            disp = "attachment; filename*=UTF-8''%s" % quote(name)
            return self._send(200, content, "text/plain", {"Content-Disposition": disp})

        m = re.match(r"^/api/tasks/([\w-]+)/embed$", p)
        if m:
            t = TASKS.get(m.group(1))
            if not t:
                return self._send(404, {"error": "任务不存在"})
            try:
                out = build_embedded_video(t)
            except Exception as e:
                return self._send(400, {"error": str(e)[-300:]})
            name = os.path.splitext(t.name)[0] + os.path.splitext(out)[1]
            return self._stream(out, download=name, delete_after=True)

        return self._send(404, {"error": "not found"})

    # ---------- POST ----------
    def do_POST(self):
        self._drain_body()
        p = unquote(urlparse(self.path).path)

        if p == "/api/config":
            body = self._json_body()
            for k in ("modelDirs", "ffmpeg", "device", "computeType", "dllDirs",
                      "chunkSec", "notify", "darkMode", "viewLang",
                      "subScale", "exportFmt",
                      "ollamaBase", "translateModel", "translateBatch", "volume"):
                if k in body:
                    CFG[k] = body[k]
            # 模型目录先规范化（去引号/空格、统一斜杠）再存，避免扫描不到
            dirs = CFG.get("modelDirs")
            if isinstance(dirs, str):
                dirs = dirs.splitlines()
            if isinstance(dirs, list):
                norm = []
                for d in (_norm_dir(x) for x in dirs):
                    if d and d not in norm:
                        norm.append(d)
                CFG["modelDirs"] = norm
            # ffmpeg 留空保存时：本机已有 ffmpeg 就把实际路径记下来，重启后自动填入设置
            if not (CFG.get("ffmpeg") or "").strip():
                found_ff = detect_ffmpeg()
                if found_ff:
                    CFG["ffmpeg"] = found_ff
            try:
                save_config(CFG)
            except Exception as e:
                return self._send(500, {"error": "保存设置失败：%s（请检查程序目录能否写入：%s）"
                                        % (e, DATA_DIR)})
            _MODEL_CACHE_INFO["time"] = 0
            reset_dll_state()
            return self._send(200, {"ok": True})

        if p == "/api/pick":
            body = self._json_body()
            return self._send(200, {"path": pick_file(body.get("kind", "media"))})

        if p == "/api/cuda/status":
            return self._send(200, cuda_status())

        if p == "/api/notify/test":
            ok = notify("LocalSubs", "通知测试：收到这条说明通知正常")
            return self._send(200, {"ok": bool(ok)})

        if p == "/api/cuda/install":
            if CUDA_DL["state"] in ("downloading", "extracting"):
                return self._send(200, {"ok": True, "state": CUDA_DL["state"]})
            CUDA_DL.update({"state": "downloading", "error": "", "got": 0, "total": 0,
                            "message": "准备下载…"})
            threading.Thread(target=cuda_install_worker, daemon=True).start()
            return self._send(200, {"ok": True, "state": "downloading"})

        if p == "/api/cuda/dismiss":
            CFG["cudaPromptDismissed"] = True
            save_config(CFG)
            return self._send(200, {"ok": True})

        if p == "/api/ffmpeg/status":
            return self._send(200, ffmpeg_status())

        if p == "/api/ffmpeg/install":
            if FFMPEG_DL["state"] in ("downloading", "extracting"):
                return self._send(200, {"ok": True, "state": FFMPEG_DL["state"]})
            FFMPEG_DL.update({"state": "downloading", "error": "", "got": 0, "total": 0,
                              "message": "正在查询下载地址…"})
            threading.Thread(target=ffmpeg_install_worker, daemon=True).start()
            return self._send(200, {"ok": True, "state": "downloading"})

        if p == "/api/ffmpeg/dismiss":
            CFG["ffmpegPromptDismissed"] = True
            save_config(CFG)
            return self._send(200, {"ok": True})

        if p == "/api/models/status":
            return self._send(200, model_dl_status())

        if p == "/api/models/install":
            body = self._json_body()
            names = body.get("names") or []
            if isinstance(names, str):
                names = [names]
            valid = [m["name"] for m in MODEL_CATALOG if m["name"] in names]
            if not valid:
                return self._send(400, {"error": "未选择模型"})
            if MODEL_DL["state"] in ("downloading", "extracting"):
                return self._send(200, {"ok": True, "state": MODEL_DL["state"]})
            threading.Thread(target=model_install_worker, args=(valid,), daemon=True).start()
            return self._send(200, {"ok": True, "state": "downloading"})

        if p == "/api/models/dismiss":
            CFG["modelPromptDismissed"] = True
            save_config(CFG)
            return self._send(200, {"ok": True})

        if p == "/api/export":
            body = self._json_body()
            t = TASKS.get(str(body.get("id") or ""))
            if not t:
                return self._send(404, {"error": "任务不存在"})
            try:
                target = export_to_file(t, body.get("fmt") or "srt",
                                        body.get("lang") or "src")
            except Exception as e:
                traceback.print_exc()
                return self._send(500, {"error": str(e)[-300:] or "导出失败"})
            if not target:
                return self._send(200, {"ok": True, "cancelled": True})
            return self._send(200, {"ok": True, "path": target})

        if p == "/api/stack":
            # 排查卡死：把所有线程的 Python 调用栈写到 stack.log
            try:
                import faulthandler
                with open(os.path.join(BASE, "stack.log"), "a", encoding="utf-8") as f:
                    f.write("\n==== %s ====\n" % time.strftime("%Y-%m-%d %H:%M:%S"))
                    f.flush()
                    faulthandler.dump_traceback(file=f, all_threads=True)
            except Exception:
                traceback.print_exc()
            return self._send(200, {"ok": True})

        if p == "/api/win":
            body = self._json_body()
            action = (body.get("action") or "").strip()
            if action == "set":
                try:
                    ok = desktop_set_rect(body.get("x"), body.get("y"),
                                          body.get("w"), body.get("h"))
                except Exception:
                    ok = False
                return self._send(200, {"ok": ok})
            if action == "dragzone":
                rects = body.get("rects") or []
                hwnd = _find_our_hwnd()
                scale = (_dpi_scale(hwnd) or 1.0) if hwnd else 1.0
                zones = []
                for r in rects:
                    try:
                        zones.append((int(r[0] * scale), int(r[1] * scale),
                                      int(r[2] * scale), int(r[3] * scale)))
                    except Exception:
                        continue
                HOOK["drag"] = zones
                _hooklog("zones", len(zones), body.get("vw"), body.get("vh"))
                hwnd_now = _find_our_hwnd()
                zoomed = False
                if hwnd_now:
                    try:
                        import ctypes
                        zoomed = bool(ctypes.windll.user32.IsZoomed(hwnd_now))
                    except Exception:
                        zoomed = False
                return self._send(200, {"ok": True, "count": len(zones),
                                        # 动画过程中窗口正处于"半途"，状态不可信，先不报
                                        "zoomed": None if DESKTOP.get("animating") else zoomed})
            if action == "dropped_files":
                files = DESKTOP.get("dropped_files") or []
                DESKTOP["dropped_files"] = []
                return self._send(200, {"ok": True, "files": files,
                                        "dragging": bool(DESKTOP.get("file_drag_active"))})
            if action == "hookinfo":
                hwnd = _find_our_hwnd()
                zoomed = False
                if hwnd:
                    try:
                        import ctypes
                        zoomed = bool(ctypes.windll.user32.IsZoomed(hwnd))
                    except Exception:
                        zoomed = False
                return self._send(200, {
                    "ok": True,
                    "hooked": HOOK["ok"],
                    "hwnd": int(hwnd) if hwnd else 0,
                    "zoomed": zoomed,
                    "scale": (_dpi_scale(hwnd) or 1.0) if hwnd else 1.0,
                    "zones": HOOK["drag"],
                    "log": HOOK["log"][-24:],
                })
            if action == "drag":
                _hooklog("drag")
                threading.Thread(target=native_drag, daemon=True).start()
                return self._send(200, {"ok": True})
            if action == "resize":
                try:
                    ht = int(body.get("ht") or 0)
                except Exception:
                    ht = 0
                hwnd = _find_our_hwnd()
                _hooklog("resize", ht)
                if hwnd and 10 <= ht <= 17:
                    import ctypes
                    ctypes.windll.user32.PostMessageW(hwnd, 0x8000 + 22, ht, 0)
                return self._send(200, {"ok": bool(hwnd)})
            try:
                return self._send(200, {"ok": desktop_window_action(action, body)})
            except Exception as e:
                return self._send(500, {"error": str(e)[-200:]})

        if p == "/api/tasks":
            body = self._json_body()
            path = (body.get("path") or "").strip().strip('"')
            if not path or not os.path.isfile(path):
                return self._send(400, {"error": "文件不存在：%s" % path})
            model = (body.get("model") or "").strip()
            if not model or not os.path.isdir(model):
                models = list_models()
                if not models:
                    return self._send(400, {"error": "没有找到可用的模型，请在设置里指定模型目录"})
                model = models[0]["path"]
            try:
                max_len = int(body.get("maxLen") or 0)
            except Exception:
                max_len = 0
            tid = uuid.uuid4().hex[:12]
            t = Task(tid, path, model, body.get("language") or "auto", max_len,
                     body.get("prompt") or "")
            t.vad_mode = (body.get("vadMode") or "auto").strip().lower()
            if t.vad_mode not in ("auto", "on", "off"):
                t.vad_mode = "auto"
            TASKS[tid] = t
            t.save()
            WORK_QUEUE.put(tid)
            return self._send(200, {"id": tid})

        if p == "/api/import":
            body = self._json_body()
            sub_path = (body.get("path") or "").strip().strip('"')
            if not sub_path or not os.path.isfile(sub_path):
                return self._send(400, {"error": "文件不存在"})
            try:
                with open(sub_path, "r", encoding="utf-8-sig", errors="replace") as f:
                    subs = parse_subtitle(f.read())
            except Exception as e:
                return self._send(400, {"error": "读取失败：%s" % e})
            if not subs:
                return self._send(400, {"error": "没有解析到字幕内容"})
            split = split_bilingual(subs)      # 双语字幕：第 1 行原文、第 2 行译文
            tid = uuid.uuid4().hex[:12]
            t = Task(tid, sub_path, "", "auto", 0, "")
            t.kind = "import"
            t.subs = subs
            t.duration = subs[-1]["end"] if subs else 0
            t.status = "complete"
            t.progress = 100
            t.message = ("已导入 %d 条（识别为双语字幕，%d 条拆成原文+译文）"
                         % (len(subs), split)) if split else ("已导入 %d 条" % len(subs))
            TASKS[tid] = t
            t.save()
            return self._send(200, {"id": tid})

        m = re.match(r"^/api/tasks/([\w-]+)/cancel$", p)
        if m:
            t = TASKS.get(m.group(1))
            if not t:
                return self._send(404, {"error": "任务不存在"})
            if t.status in ("waiting", "processing"):
                t.cancelled = True
                t.status = "stopped"
                t.message = "已停止"
            if t.tr_status == "running":
                t.tr_cancelled = True
                t.tr_status = "idle"
                t.tr_message = "已停止"
                _ollama_unload_later(t.tr_model)
            t.save(force=True)
            return self._send(200, {"ok": True})

        m = re.match(r"^/api/tasks/([\w-]+)/retry$", p)
        if m:
            t = TASKS.get(m.group(1))
            if not t:
                return self._send(404, {"error": "任务不存在"})
            if t.kind == "import":
                return self._send(400, {"error": "导入的字幕没有生成流程，不能重新生成"})
            if t.status in ("waiting", "processing"):
                return self._send(400, {"error": "任务正在生成中"})
            if not t.path or not os.path.isfile(t.path):
                return self._send(400, {"error": "原始文件不存在：%s" % (t.path or "")})
            t.status = "waiting"
            t.progress = 0.0
            t.message = "排队中"
            t.cancelled = False
            t.subs = []
            t.tr_status = "idle"
            t.tr_progress = 0.0
            t.tr_message = ""
            t.tr_cancelled = False
            t.tr_run_id = int(getattr(t, "tr_run_id", 0)) + 1
            t.save()
            WORK_QUEUE.put(t.id)
            return self._send(200, {"ok": True})

        m = re.match(r"^/api/tasks/([\w-]+)/translate$", p)
        if m:
            t = TASKS.get(m.group(1))
            if not t:
                return self._send(404, {"error": "任务不存在"})
            if not t.subs:
                return self._send(400, {"error": "这条任务还没有字幕"})
            if t.tr_status == "running":
                return self._send(400, {"error": "已经在翻译了"})
            body = self._json_body()
            target = (body.get("target") or "zh").strip()
            model = (body.get("model") or CFG.get("translateModel") or "").strip()
            if not model:
                info = ollama_models()
                if not info.get("ok"):
                    return self._send(400, {"error": "连不上本地大模型服务：%s" % info.get("error", "")})
                if not info["models"]:
                    return self._send(400, {"error": "本地大模型服务里没有可用模型"})
                model = info["models"][0]["name"]

            t.tr_status = "running"
            t.tr_progress = 0
            t.tr_message = "排队中…"
            t.tr_target = target
            t.tr_model = model
            t.tr_cancelled = False
            t.tr_run_id = int(getattr(t, "tr_run_id", 0)) + 1
            t.save()
            TR_QUEUE.put(t.id)
            return self._send(200, {"ok": True, "model": model, "target": target})

        m = re.match(r"^/api/tasks/([\w-]+)/translate/cancel$", p)
        if m:
            t = TASKS.get(m.group(1))
            if not t:
                return self._send(404, {"error": "任务不存在"})
            t.tr_cancelled = True
            if t.tr_status == "running":
                t.tr_status = "idle"
            t.tr_message = "已取消"
            t.save(force=True)
            _ollama_unload_later(t.tr_model)
            return self._send(200, {"ok": True})

        return self._send(404, {"error": "not found"})

    # ---------- PUT / DELETE ----------
    def do_PUT(self):
        self._drain_body()
        p = unquote(urlparse(self.path).path)
        m = re.match(r"^/api/tasks/([\w-]+)/subs$", p)
        if not m:
            return self._send(404, {"error": "not found"})
        t = TASKS.get(m.group(1))
        if not t:
            return self._send(404, {"error": "任务不存在"})
        if t.status != "complete":
            return self._send(409, {"error": "任务还在生成中，暂时不能保存，等它完成再改"})
        subs = self._json_body().get("subs")
        if isinstance(subs, list):
            if t.tr_status == "running":
                # 翻译进行中：只就地更新原文/时间轴，译文以翻译线程写的为准。
                # 否则"改完原文立刻点翻译"时，晚到的保存会把新译文冲回旧的，
                # 而且整体替换 list 会让翻译线程写到旧的 dict 上，结果丢失。
                by_idx = {}
                for s in t.subs:
                    by_idx[s.get("index")] = s
                for s in subs:
                    cur = by_idx.get(s.get("index"))
                    if cur is None:
                        continue
                    for k in ("start", "end", "text"):
                        if k in s:
                            cur[k] = s[k]
            else:
                t.subs = subs
            t.save()
        return self._send(200, {"ok": True})

    def do_DELETE(self):
        self._drain_body()
        m = re.match(r"^/api/tasks/([\w-]+)$", unquote(urlparse(self.path).path))
        if not m:
            return self._send(404, {"error": "not found"})
        tid = m.group(1)
        t = TASKS.pop(tid, None)
        if t:
            t.cancelled = True
            t.tr_cancelled = True        # 正在翻译的也一起停掉
            if t.status in ("waiting", "processing"):
                t.status = "fail"
                t.message = "任务已删除"
        shutil.rmtree(os.path.join(TASK_DIR, tid), ignore_errors=True)
        return self._send(200, {"ok": True})

    # ---------- 静态与媒体 ----------
    def _static(self, rel):
        fp = os.path.normpath(os.path.join(UI_DIR, rel))
        if not fp.startswith(UI_DIR) or not os.path.isfile(fp):
            return self._send(404, {"error": "not found"})
        ctype = mimetypes.guess_type(fp)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype.endswith("javascript"):
            ctype += "; charset=utf-8"
        with open(fp, "rb") as f:
            data = f.read()
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if self.command == "HEAD":
            return
        try:
            self.wfile.write(data)
        except Exception:
            pass

    def _stream(self, path, download=None, delete_after=False):
        path = (path or "").strip()
        if not path or not os.path.isfile(path):
            return self._send(404, {"error": "文件不存在"})
        size = os.path.getsize(path)
        ctype = mimetypes.guess_type(path)[0] or "application/octet-stream"
        start, end, code = 0, size - 1, 200
        rng = self.headers.get("Range")
        if rng:
            m = re.match(r"bytes=(\d*)-(\d*)", rng)
            if m and (m.group(1) or m.group(2)):
                if m.group(1):
                    start = int(m.group(1))
                if m.group(2):
                    end = min(int(m.group(2)), size - 1)
                if start > end:
                    start, end = 0, size - 1
                code = 206
        length = max(0, end - start + 1)
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(length))
        if download:
            self.send_header("Content-Disposition",
                             "attachment; filename*=UTF-8''%s" % quote(download))
        if code == 206:
            self.send_header("Content-Range", "bytes %d-%d/%d" % (start, end, size))
        self.end_headers()
        if self.command == "HEAD":
            return
        try:
            with open(path, "rb") as f:
                f.seek(start)
                left = length
                while left > 0:
                    chunk = f.read(min(262144, left))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    left -= len(chunk)
        except Exception:
            pass
        finally:
            if delete_after and download:
                try:
                    os.remove(path)
                except OSError:
                    pass

    def do_HEAD(self):
        self._drain_body()
        self.do_GET()


def _guid(text):
    """把 '{...}' 字符串转成 ctypes 的 GUID。"""
    import uuid
    from ctypes import wintypes

    class GUID(ctypes.Structure):
        _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD),
                    ("Data3", wintypes.WORD), ("Data4", ctypes.c_ubyte * 8)]

    u = uuid.UUID(text)
    g = GUID()
    g.Data1, g.Data2, g.Data3 = u.fields[0], u.fields[1], u.fields[2]
    for i, b in enumerate(u.bytes[8:]):
        g.Data4[i] = b
    return g


def _native_pick(kind="media"):
    """用 Windows 自己的 IFileOpenDialog 选文件/目录。

    好处：图标跟本程序一致（不是 Python 的羽毛）、不会多出一个任务栏图标、
    DPI 下也不糊。返回 (是否正常结束, 路径)；第二个为空表示用户取消了。
    """
    from ctypes import wintypes

    class FILTERSPEC(ctypes.Structure):
        _fields_ = [("pszName", wintypes.LPCWSTR), ("pszSpec", wintypes.LPCWSTR)]

    ole32 = ctypes.windll.ole32
    user32 = ctypes.windll.user32
    try:
        ole32.CoInitializeEx(None, 2)          # STA
    except Exception:
        pass
    hwnd = _find_our_hwnd()
    p = ctypes.c_void_p()
    try:
        clsid = _guid("{DC1C5A9C-E88A-4DDE-A5A1-60F82A20AEF7}")   # FileOpenDialog
        iid = _guid("{D57C7288-D4AD-4768-BE02-9D969532D960}")     # IFileOpenDialog
        ole32.CoCreateInstance.argtypes = [ctypes.POINTER(type(clsid)), ctypes.c_void_p,
                                           wintypes.DWORD, ctypes.POINTER(type(iid)),
                                           ctypes.POINTER(ctypes.c_void_p)]
        hr = ole32.CoCreateInstance(ctypes.byref(clsid), None, 1,
                                    ctypes.byref(iid), ctypes.byref(p))
        if hr < 0 or not p:
            return False, ""
        vt = ctypes.cast(p, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents

        def fn(idx, restype, *argtypes):
            proto = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)
            raw = proto(vt[idx])
            return lambda *args: raw(p, *args)     # 第一个参数固定是 this 指针

        Release = fn(2, ctypes.c_long)
        Show = fn(3, ctypes.c_long, wintypes.HWND)
        SetFileTypes = fn(4, ctypes.c_long, ctypes.c_uint, ctypes.POINTER(FILTERSPEC))
        SetOptions = fn(9, ctypes.c_long, ctypes.c_uint)
        GetOptions = fn(10, ctypes.c_long, ctypes.POINTER(ctypes.c_uint))
        SetTitle = fn(17, ctypes.c_long, wintypes.LPCWSTR)
        SetOkButtonLabel = fn(18, ctypes.c_long, wintypes.LPCWSTR)
        GetResult = fn(20, ctypes.c_long, ctypes.POINTER(ctypes.c_void_p))

        FOS_FORCEFILESYSTEM = 0x40
        FOS_PATHMUSTEXIST = 0x800
        FOS_FILEMUSTEXIST = 0x1000
        FOS_PICKFOLDERS = 0x20

        opts = ctypes.c_uint(0)
        if GetOptions(ctypes.byref(opts)) >= 0:
            want = opts.value | FOS_FORCEFILESYSTEM | FOS_PATHMUSTEXIST
            want |= FOS_PICKFOLDERS if kind == "dir" else FOS_FILEMUSTEXIST
            SetOptions(want)

        if kind == "sub":
            SetTitle("选择字幕文件")
            specs = [("字幕文件", "*.srt;*.vtt;*.ass;*.lrc"), ("所有文件", "*.*")]
        elif kind == "dir":
            SetTitle("选择目录")
            SetOkButtonLabel("选择文件夹")
            specs = []
        else:
            SetTitle("选择音视频文件")
            specs = [("音视频", "*.mp4;*.mkv;*.mov;*.avi;*.flv;*.webm;*.ts;*.m4v;*.wmv;"
                              "*.mp3;*.wav;*.m4a;*.aac;*.flac;*.ogg;*.opus"),
                     ("所有文件", "*.*")]
        if specs:
            arr = (FILTERSPEC * len(specs))(*(FILTERSPEC(n, s) for n, s in specs))
            SetFileTypes(len(specs), arr)

        # 选择框是别的线程弹的，手动把主窗口禁掉，保证是模态的
        if hwnd:
            user32.EnableWindow(hwnd, False)
        try:
            hr = Show(hwnd)
        finally:
            if hwnd:
                user32.EnableWindow(hwnd, True)
                user32.SetForegroundWindow(hwnd)
        if hr < 0:                       # 取消
            Release()
            return True, ""

        item = ctypes.c_void_p()
        path = ""
        if GetResult(ctypes.byref(item)) >= 0 and item:
            ivt = ctypes.cast(item, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
            IRelease = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p)(ivt[2])
            GetDisplayName = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.c_uint,
                                                ctypes.POINTER(ctypes.c_void_p))(ivt[5])
            name = ctypes.c_void_p()
            SIGDN_FILESYSPATH = 0x80058000
            if GetDisplayName(item, SIGDN_FILESYSPATH, ctypes.byref(name)) >= 0 and name:
                path = ctypes.wstring_at(name.value)
                ole32.CoTaskMemFree(name)
            IRelease(item)
        Release()
        return True, (path or "").replace("/", "\\")
    finally:
        try:
            ole32.CoUninitialize()
        except Exception:
            pass


def _native_save(default_name="", filters=None, title="导出"):
    """原生“另存为”对话框（IFileSaveDialog）。返回路径，取消返回空串。"""
    from ctypes import wintypes

    class FILTERSPEC(ctypes.Structure):
        _fields_ = [("pszName", wintypes.LPCWSTR), ("pszSpec", wintypes.LPCWSTR)]

    ole32 = ctypes.windll.ole32
    user32 = ctypes.windll.user32
    try:
        ole32.CoInitializeEx(None, 2)          # STA
    except Exception:
        pass
    hwnd = _find_our_hwnd()
    p = ctypes.c_void_p()
    try:
        clsid = _guid("{C0B4E2F3-BA21-4773-8DBA-335EC946EB8B}")   # FileSaveDialog
        iid = _guid("{84BCCD23-5FDE-4CDB-AEA4-AF64B83D78AB}")     # IFileSaveDialog
        ole32.CoCreateInstance.argtypes = [ctypes.POINTER(type(clsid)), ctypes.c_void_p,
                                           wintypes.DWORD, ctypes.POINTER(type(iid)),
                                           ctypes.POINTER(ctypes.c_void_p)]
        hr = ole32.CoCreateInstance(ctypes.byref(clsid), None, 1,
                                    ctypes.byref(iid), ctypes.byref(p))
        if hr < 0 or not p:
            return ""
        vt = ctypes.cast(p, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents

        def fn(idx, restype, *argtypes):
            proto = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)
            raw = proto(vt[idx])
            return lambda *args: raw(p, *args)

        Release = fn(2, ctypes.c_long)
        Show = fn(3, ctypes.c_long, wintypes.HWND)
        SetFileTypes = fn(4, ctypes.c_long, ctypes.c_uint, ctypes.POINTER(FILTERSPEC))
        SetOptions = fn(9, ctypes.c_long, ctypes.c_uint)
        GetOptions = fn(10, ctypes.c_long, ctypes.POINTER(ctypes.c_uint))
        SetFileName = fn(15, ctypes.c_long, wintypes.LPCWSTR)
        SetTitle = fn(17, ctypes.c_long, wintypes.LPCWSTR)
        SetOkButtonLabel = fn(18, ctypes.c_long, wintypes.LPCWSTR)
        GetResult = fn(20, ctypes.c_long, ctypes.POINTER(ctypes.c_void_p))
        SetDefaultExtension = fn(22, ctypes.c_long, wintypes.LPCWSTR)

        FOS_OVERWRITEPROMPT = 0x2
        FOS_FORCEFILESYSTEM = 0x40
        FOS_PATHMUSTEXIST = 0x800

        opts = ctypes.c_uint(0)
        if GetOptions(ctypes.byref(opts)) >= 0:
            SetOptions(opts.value | FOS_OVERWRITEPROMPT | FOS_FORCEFILESYSTEM
                       | FOS_PATHMUSTEXIST)

        try:
            SetTitle(title)
            SetOkButtonLabel("保存")
            if default_name:
                SetFileName(default_name)
                ext = os.path.splitext(default_name)[1].lstrip(".")
                if ext:
                    SetDefaultExtension(ext)
            filters = filters or [("所有文件", "*.*")]
            arr = (FILTERSPEC * len(filters))(*(FILTERSPEC(n, s) for n, s in filters))
            SetFileTypes(len(filters), arr)
        except Exception:
            pass

        if hwnd:
            user32.EnableWindow(hwnd, False)
        try:
            hr = Show(hwnd)
        finally:
            if hwnd:
                user32.EnableWindow(hwnd, True)
                user32.SetForegroundWindow(hwnd)
        if hr < 0:                       # 取消
            Release()
            return ""

        item = ctypes.c_void_p()
        path = ""
        if GetResult(ctypes.byref(item)) >= 0 and item:
            ivt = ctypes.cast(item, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
            IRelease = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p)(ivt[2])
            GetDisplayName = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.c_uint,
                                                ctypes.POINTER(ctypes.c_void_p))(ivt[5])
            name = ctypes.c_void_p()
            SIGDN_FILESYSPATH = 0x80058000
            if GetDisplayName(item, SIGDN_FILESYSPATH, ctypes.byref(name)) >= 0 and name:
                path = ctypes.wstring_at(name.value)
                ole32.CoTaskMemFree(name)
            IRelease(item)
        Release()
        return (path or "").replace("/", "\\")
    finally:
        try:
            ole32.CoUninitialize()
        except Exception:
            pass


def _tk_pick(kind="media"):
    """兜底用的 Tk 选择框（原生对话框不可用时）。"""
    import tkinter as tk
    from tkinter import filedialog
    root = tk.Tk()
    root.withdraw()
    root.attributes("-topmost", True)
    try:
        root.tk.call("tk", "scaling", 1.0)
    except Exception:
        pass
    if kind == "sub":
        path = filedialog.askopenfilename(
            title="选择字幕文件",
            filetypes=[("字幕文件", "*.srt *.vtt *.ass *.lrc"), ("所有文件", "*.*")])
    elif kind == "dir":
        path = filedialog.askdirectory(title="选择目录")
    else:
        path = filedialog.askopenfilename(
            title="选择音视频文件",
            filetypes=[
                ("音视频", "*.mp4 *.mkv *.mov *.avi *.flv *.webm *.ts *.m4v *.wmv "
                          "*.mp3 *.wav *.m4a *.aac *.flac *.ogg *.opus"),
                ("所有文件", "*.*")])
    root.destroy()
    return path or ""


def pick_file(kind="media"):
    """选文件/目录；返回绝对路径或空串。"""
    set_dpi_aware()
    if IS_WIN:
        try:
            ok, path = _native_pick(kind)
            if ok:
                return path
            dlog("原生选择框不可用，退回 Tk")
        except Exception:
            traceback.print_exc()
    try:
        return _tk_pick(kind)
    except Exception:
        traceback.print_exc()
        return ""


class LocalServer(ThreadingHTTPServer):
    # Windows 下 SO_REUSEADDR 会允许两个进程绑定同一端口，必须关掉
    allow_reuse_address = os.name != "nt"
    daemon_threads = True

    def handle_error(self, request, client_address):
        exc = sys.exc_info()[1]
        if isinstance(exc, (ConnectionResetError, ConnectionAbortedError,
                            BrokenPipeError, TimeoutError)):
            return  # 浏览器提前断开连接，属于正常现象
        traceback.print_exc()


def serve(port=8770):
    for candidate in [port] + list(range(port + 1, port + 12)):
        try:
            return LocalServer(("127.0.0.1", candidate), Handler), candidate
        except OSError:
            continue
    raise SystemExit("没有可用端口（%d~%d 都被占用）" % (port, port + 11))


def instance_running(port):
    """检测该端口上是不是已经有一个 LocalSubs 在跑。"""
    try:
        with urllib.request.urlopen("http://127.0.0.1:%d/api/ping" % port, timeout=1.5) as r:
            data = json.loads(r.read().decode("utf-8", "replace"))
        return data.get("app") == "LocalSubs"
    except Exception:
        return False


def instance_stable(port, probes=4, delay=0.3):
    """连续几次都能 ping 通才算"确实在跑"。

    否则快速关闭再打开时，会误判上一个正在退出的实例还活着，
    从而复用一个马上就会消失的地址（表现为窗口里显示"拒绝连接"）。
    """
    for _ in range(probes):
        if not instance_running(port):
            return False
        time.sleep(delay)
    return instance_running(port)


def instance_same_base(port):
    """端口上的 LocalSubs 是不是同一个程序目录启动的。

    电脑上同时存在两份 LocalSubs（比如旧版没退干净）时，不能复用它的服务，
    否则设置会存进另一个目录的 config.json，重启自己的程序还是读不到。
    """
    try:
        with urllib.request.urlopen("http://127.0.0.1:%d/api/ping" % port, timeout=1.5) as r:
            data = json.loads(r.read().decode("utf-8", "replace"))
        if data.get("app") != "LocalSubs":
            return False
        base = data.get("base")
        if not base:
            return False  # 老版本没有 base 字段，认不出是哪份安装，不复用
        return os.path.normcase(os.path.normpath(base)) == \
            os.path.normcase(os.path.normpath(BASE))
    except Exception:
        return False


DESKTOP = {"window": None, "maxed": False, "animating": False,
           "dropped_files": [], "file_drag_active": False, "drop_handlers": []}

def _setup_native_drop(window):
    """用 WinForms/WebView2 的拖放事件拿文件完整路径。

    WebView2 里 JS 的 File 对象只有文件名、拿不到完整路径，所以把 WebView2
    自带的 HTML5 外部拖放关掉，改由 WinForms 的 DragDrop 事件接收（能拿到路径）。
    注意：这些属性必须在 UI 线程设置（form.Invoke），否则会抛
    "can only be accessed from the UI thread"，设置不生效。
    """
    try:
        import clr  # noqa: F401  (pythonnet 已由 webview 加载)
        from System.Windows.Forms import DragDropEffects, DataFormats
        from System import Func, Type
    except Exception:
        return False
    form = getattr(window, "native", None)
    if form is None:
        return False
    ctrl = getattr(form, "webview", None)
    if ctrl is None:
        return False

    def on_enter(sender, e):
        try:
            if e.Data.GetDataPresent(DataFormats.FileDrop):
                e.Effect = DragDropEffects.Copy
                DESKTOP["file_drag_active"] = True
        except Exception:
            pass

    def on_over(sender, e):
        try:
            if e.Data.GetDataPresent(DataFormats.FileDrop):
                e.Effect = DragDropEffects.Copy
        except Exception:
            pass

    def on_leave(sender, e):
        DESKTOP["file_drag_active"] = False

    def on_drop(sender, e):
        try:
            data = e.Data.GetData(DataFormats.FileDrop)
            files = [str(x) for x in data] if data else []
            DESKTOP["dropped_files"] = files
            DESKTOP["file_drag_active"] = False
        except Exception:
            traceback.print_exc()

    result = {"ok": False}

    def apply():
        try:
            ctrl.AllowExternalDrop = False
        except Exception:
            write_log("[drop] AllowExternalDrop: " + traceback.format_exc()[-300:])
        try:
            ctrl.AllowDrop = True
        except Exception:
            write_log("[drop] AllowDrop: " + traceback.format_exc()[-300:])
        try:
            ctrl.DragEnter += on_enter
            ctrl.DragOver += on_over
            ctrl.DragLeave += on_leave
            ctrl.DragDrop += on_drop
            DESKTOP["drop_handlers"] = [on_enter, on_over, on_leave, on_drop]
            write_log("[%s] native file drop ready ext=%s allow=%s" % (
                time.strftime("%Y-%m-%d %H:%M:%S"),
                getattr(ctrl, "AllowExternalDrop", "?"), getattr(ctrl, "AllowDrop", "?")))
            result["ok"] = True
        except Exception:
            write_log("[drop] subscribe: " + traceback.format_exc()[-300:])

    try:
        form.Invoke(Func[Type](apply))
        return result["ok"]
    except Exception:
        write_log("[drop] Invoke: " + traceback.format_exc()[-300:])
        return False


# 窗口允许的最小尺寸（CSS/逻辑像素）。再小内容就会挤成竖排文字：
# 字幕列表那一行“打开/停止/翻译/导出/删除”加上文件名、状态、时间大约要 900 宽。
MIN_WIN_W = 900
MIN_WIN_H = 540


# ---------------------------------------------------------------- 原生窗口行为
# 无边框窗口要"像普通窗口"（缩放、贴边吸附、拖动还原、系统动画），
# 关键是别自己算位置，而是让系统跑它自己的移动/缩放循环：
#   1. 保留 WS_THICKFRAME，用 WM_NCCALCSIZE 把非客户区裁掉 —— 外观无边框；
#   2. WebView2 的子窗口铺满了整个客户区，WM_NCHITTEST 根本到不了顶层窗口，
#      所以命中测试交给前端做，前端判断"标题栏 / 哪条边"后告诉后端；
#   3. 后端 Post 一条自定义消息，由窗口过程在 UI 线程里补发
#      WM_NCLBUTTONDOWN(HTCAPTION / HTLEFT...)，剩下的系统全包。

HOOK = {"proc": None, "old": None, "drag": [], "ok": False, "log": []}


def _hooklog(*item):
    """留一小段窗口行为的记录，方便排查（不会无限增长）。"""
    HOOK["log"].append(list(item))
    if len(HOOK["log"]) > 40:
        del HOOK["log"][:-40]


def _wndproc_setup(hwnd):
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    ctypes.windll.shell32.DragAcceptFiles.argtypes = [wintypes.HWND, wintypes.BOOL]
    ctypes.windll.shell32.DragAcceptFiles(hwnd, True)
    GWL_STYLE = -16
    WS_THICKFRAME = 0x00040000
    WS_MAXIMIZEBOX = 0x00010000
    WS_MINIMIZEBOX = 0x00020000
    WS_CAPTION = 0x00C00000
    WS_POPUP = 0x80000000
    GWLP_WNDPROC = -4

    style = user32.GetWindowLongW(hwnd, GWL_STYLE)
    # WS_THICKFRAME：让系统提供边框缩放/贴边等行为；
    # WS_CAPTION：带上它 DWM 才会给最小化/还原/关闭做和普通窗口一样的动画。
    # 非客户区由 WM_NCCALCSIZE 全部裁掉（返回 0），所以外观仍然是无边框的。
    style = (style | WS_THICKFRAME | WS_MAXIMIZEBOX | WS_MINIMIZEBOX | WS_CAPTION) & ~WS_POPUP
    user32.SetWindowLongW(hwnd, GWL_STYLE, style)
    # 样式变了要重新算一次框架
    user32.SetWindowPos(hwnd, 0, 0, 0, 0, 0,
                        0x0001 | 0x0002 | 0x0004 | 0x0020 | 0x0400)  # NOSIZE|NOMOVE|NOZORDER|FRAMECHANGED|NOACTIVATE

    WM_NCCALCSIZE = 0x0083
    WM_NCHITTEST = 0x0084
    WM_GETMINMAXINFO = 0x0024
    WM_ENTERSIZEMOVE = 0x0231
    WM_EXITSIZEMOVE = 0x0232
    WM_NCLBUTTONDOWN = 0x00A1
    WM_DROPFILES = 0x0233
    WM_APP_DRAG = 0x8000 + 21          # 自定义消息：在 UI 线程里发起拖动
    WM_APP_RESIZE = 0x8000 + 22        # 同上，wParam 是要缩放的方向
    HTCAPTION = 2
    HTLEFT, HTRIGHT, HTTOP, HTTOPLEFT, HTTOPRIGHT = 10, 11, 12, 13, 14
    HTBOTTOM, HTBOTTOMLEFT, HTBOTTOMRIGHT = 15, 16, 17

    class MINMAXINFO(ctypes.Structure):
        _fields_ = [("ptReserved", wintypes.POINT), ("ptMaxSize", wintypes.POINT),
                    ("ptMaxPosition", wintypes.POINT), ("ptMinTrackSize", wintypes.POINT),
                    ("ptMaxTrackSize", wintypes.POINT)]

    class MONITORINFO(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT),
                    ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]

    class NCCALCSIZE_PARAMS(ctypes.Structure):
        _fields_ = [("rgrc", wintypes.RECT * 3), ("lppos", ctypes.c_void_p)]

    WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT,
                                 wintypes.WPARAM, wintypes.LPARAM)
    user32.CallWindowProcW.restype = ctypes.c_ssize_t
    user32.CallWindowProcW.argtypes = [ctypes.c_void_p, wintypes.HWND, wintypes.UINT,
                                       wintypes.WPARAM, wintypes.LPARAM]
    # 64 位下必须声明成指针，否则返回值被截断成 32 位，调用就崩
    user32.SetWindowLongPtrW.restype = ctypes.c_void_p
    user32.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_void_p]
    user32.GetWindowLongPtrW.restype = ctypes.c_void_p
    user32.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.GetWindowLongW.restype = wintypes.LONG
    user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.SetWindowLongW.restype = wintypes.LONG
    user32.SetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.LONG]

    def proc(h, msg, wp, lp):
        try:
            if msg == WM_DROPFILES:
                count = ctypes.windll.shell32.DragQueryFileW(wp, 0xFFFFFFFF, None, 0)
                files = []
                for i in range(count):
                    n = ctypes.windll.shell32.DragQueryFileW(wp, i, None, 0) + 1
                    buf = ctypes.create_unicode_buffer(n)
                    ctypes.windll.shell32.DragQueryFileW(wp, i, buf, n)
                    files.append(buf.value)
                ctypes.windll.shell32.DragFinish(wp)
                DESKTOP["dropped_files"] = files
                DESKTOP["file_drag_active"] = False
                return 0
            if msg in (0x0010, WM_EXITSIZEMOVE) or (msg == 0x0112 and (wp & 0xfff0) in (0xf020, 0xf030)):
                # WM_CLOSE 包括 Alt+F4 和任务栏关闭；系统缩放前也记住普通尺寸。
                _remember_window(h)
            if msg == 0x0005 and wp in (0, 2) and not DESKTOP.get("animating"):
                DESKTOP["maxed"] = wp == 2
            if msg == WM_NCCALCSIZE:
                if wp and user32.IsZoomed(h):
                    # 最大化时系统会把窗口矩形向外扩一圈边框；客户区要收回工作区大小，
                    # 不然内容会多出一圈盖住任务栏
                    params = ctypes.cast(lp, ctypes.POINTER(NCCALCSIZE_PARAMS)).contents
                    mon = user32.MonitorFromWindow(h, 2)   # NEAREST
                    mi = MONITORINFO()
                    mi.cbSize = ctypes.sizeof(MONITORINFO)
                    if user32.GetMonitorInfoW(mon, ctypes.byref(mi)):
                        params.rgrc[0].left = mi.rcWork.left
                        params.rgrc[0].top = mi.rcWork.top
                        params.rgrc[0].right = mi.rcWork.right
                        params.rgrc[0].bottom = mi.rcWork.bottom
                return 0                       # 不留非客户区（等于无边框）
            if msg == WM_APP_DRAG:
                # 必须在这个（UI）线程里发起，系统才会认为鼠标确实按着，
                # 从而进入它自己的窗口移动循环。
                user32.ReleaseCapture()
                user32.SendMessageW(h, WM_NCLBUTTONDOWN, HTCAPTION, 0)
                return 0
            if msg == WM_APP_RESIZE:
                user32.ReleaseCapture()
                user32.SendMessageW(h, WM_NCLBUTTONDOWN, wp, 0)
                return 0
            if msg == WM_ENTERSIZEMOVE:
                # 用户正在拖边框/拖窗口，这期间不要把客户区"修正"掉（会打断拖动）
                DESKTOP["sizing"] = True
            elif msg == WM_EXITSIZEMOVE:
                DESKTOP["sizing"] = False
            if msg == WM_NCHITTEST:
                x = ctypes.c_short(lp & 0xFFFF).value
                y = ctypes.c_short((lp >> 16) & 0xFFFF).value
                pt = wintypes.POINT(x, y)
                user32.ScreenToClient(h, ctypes.byref(pt))
                rc = wintypes.RECT()
                user32.GetClientRect(h, ctypes.byref(rc))
                scale = _dpi_scale(h) or 1.0
                b = max(5, int(round(5 * scale)))
                left = pt.x < b
                right = pt.x >= rc.right - b
                top = pt.y < b
                bottom = pt.y >= rc.bottom - b
                if top and left:
                    return HTTOPLEFT
                if top and right:
                    return HTTOPRIGHT
                if bottom and left:
                    return HTBOTTOMLEFT
                if bottom and right:
                    return HTBOTTOMRIGHT
                if left:
                    return HTLEFT
                if right:
                    return HTRIGHT
                if top:
                    return HTTOP
                if bottom:
                    return HTBOTTOM
                for (rx, ry, rw, rh) in HOOK["drag"]:
                    if rx <= pt.x < rx + rw and ry <= pt.y < ry + rh:
                        return HTCAPTION
                return 1                       # HTCLIENT
            if msg == WM_GETMINMAXINFO:
                mmi = ctypes.cast(lp, ctypes.POINTER(MINMAXINFO)).contents
                mon = user32.MonitorFromWindow(h, 2)   # NEAREST
                mi = MONITORINFO()
                mi.cbSize = ctypes.sizeof(MONITORINFO)
                if user32.GetMonitorInfoW(mon, ctypes.byref(mi)):
                    w = mi.rcWork
                    m = mi.rcMonitor
                    mmi.ptMaxPosition.x = w.left - m.left
                    mmi.ptMaxPosition.y = w.top - m.top
                    mmi.ptMaxSize.x = w.right - w.left
                    mmi.ptMaxSize.y = w.bottom - w.top
                    mmi.ptMaxTrackSize.x = w.right - w.left
                    mmi.ptMaxTrackSize.y = w.bottom - w.top
                    # 最小尺寸：再小文字就会被挤成竖排
                    scale = _dpi_scale(h) or 1.0
                    mmi.ptMinTrackSize.x = int(round(MIN_WIN_W * scale))
                    mmi.ptMinTrackSize.y = int(round(MIN_WIN_H * scale))
                return 0
        except Exception:
            pass
        return user32.CallWindowProcW(HOOK["old"], h, msg, wp, lp)

    cproc = WNDPROC(proc)
    old = user32.SetWindowLongPtrW(hwnd, GWLP_WNDPROC, ctypes.cast(cproc, ctypes.c_void_p))
    if not old:
        return False
    HOOK["proc"] = cproc        # 必须留住引用，否则回调会被回收
    HOOK["old"] = old
    HOOK["ok"] = True
    return True


def hook_window():
    hwnd = _find_our_hwnd()
    if not hwnd:
        return False
    try:
        ok = _wndproc_setup(hwnd)
        return ok
    except Exception:
        traceback.print_exc()
        return False


def native_drag():
    """由前端在标题栏按下时调用：交给系统自己的窗口移动循环。

    WebView2 的子窗口铺满客户区，WM_NCHITTEST 到不了顶层窗口，
    所以不能靠命中测试。这里给窗口 Post 一条自定义消息，由窗口过程
    在 UI 线程里补一次 WM_NCLBUTTONDOWN/HTCAPTION——贴边吸附、移动动画、
    最大化后拖动自动还原都由 Windows 原生完成。
    """
    if not IS_WIN:
        return False
    import ctypes
    user32 = ctypes.windll.user32
    hwnd = _find_our_hwnd()
    if not hwnd:
        return False
    try:
        user32.PostMessageW(hwnd, 0x8000 + 21, 0, 0)
    except Exception:
        return False
    return True


def _find_our_hwnd():
    """找到本进程的主窗口句柄。"""
    if not IS_WIN:
        return None
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    pid = os.getpid()
    found = []
    proto = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def cb(hwnd, _lparam):
        wpid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(wpid))
        if wpid.value != pid or not user32.IsWindowVisible(hwnd):
            return True
        n = user32.GetWindowTextLengthW(hwnd)
        if n <= 0:
            return True
        buf = ctypes.create_unicode_buffer(n + 2)
        user32.GetWindowTextW(hwnd, buf, n + 1)
        if buf.value.startswith("LocalSubs"):
            found.append(hwnd)
            return False
        return True

    user32.EnumWindows(proto(cb), 0)
    return found[0] if found else None


def _work_area(hwnd):
    """取窗口所在显示器的工作区（已排除任务栏）。"""
    import ctypes
    from ctypes import wintypes

    class MONITORINFO(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT),
                    ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]

    user32 = ctypes.windll.user32
    MONITOR_DEFAULTTONEAREST = 2
    mon = user32.MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST)
    mi = MONITORINFO()
    mi.cbSize = ctypes.sizeof(MONITORINFO)
    if not user32.GetMonitorInfoW(mon, ctypes.byref(mi)):
        return None
    r = mi.rcWork
    return (r.left, r.top, r.right - r.left, r.bottom - r.top)


def _dpi_scale(hwnd):
    try:
        import ctypes
        dpi = ctypes.windll.user32.GetDpiForWindow(hwnd)
        return (dpi / 96.0) if dpi else 1.0
    except Exception:
        return 1.0


def system_dpi_scale():
    try:
        import ctypes
        dpi = ctypes.windll.user32.GetDpiForSystem()
        return (dpi / 96.0) if dpi else 1.0
    except Exception:
        return 1.0


def center_position(w_css, h_css):
    """没有历史位置时，按主屏工作区居中（逻辑像素）。"""
    if not IS_WIN:
        return None
    try:
        import ctypes
        from ctypes import wintypes
        r = wintypes.RECT()
        # SPI_GETWORKAREA = 0x0030
        if not ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(r), 0):
            return None
        scale = system_dpi_scale()
        work_w = r.right - r.left
        work_h = r.bottom - r.top
        x = r.left + int((work_w - w_css * scale) / 2)
        y = r.top + int((work_h - h_css * scale) / 2)
        return (int(x / scale), int(y / scale))
    except Exception:
        return None


def desktop_center():
    """按窗口的"真实尺寸"在工作区居中（首次启动用）。"""
    hwnd = _find_our_hwnd()
    if not hwnd:
        return False
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    rect = wintypes.RECT()
    if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
        return False
    w = rect.right - rect.left
    h = rect.bottom - rect.top
    area = _work_area(hwnd)
    if not area:
        return False
    ax, ay, aw, ah = area
    x = ax + (aw - w) // 2
    y = ay + (ah - h) // 2
    # 只移动，不改尺寸（SWP_NOSIZE = 0x0001）
    user32.SetWindowPos(hwnd, 0, x, y, 0, 0, 0x0001 | 0x0040)
    return True


def desktop_set_rect(x=None, y=None, w=None, h=None):
    """按 CSS 像素设置窗口矩形；None 表示该维度不变。"""
    hwnd = _find_our_hwnd()
    if not hwnd:
        return False
    import ctypes
    user32 = ctypes.windll.user32
    SWP_NOSIZE = 0x0001
    SWP_NOMOVE = 0x0002
    SWP_NOZORDER = 0x0004
    SWP_SHOWWINDOW = 0x0040

    scale = _dpi_scale(hwnd)
    flags = SWP_NOZORDER | SWP_SHOWWINDOW
    px = py = pw = ph = 0
    if x is None or y is None:
        flags |= SWP_NOMOVE
    else:
        px = int(round(x * scale))
        py = int(round(y * scale))
    if w is None or h is None:
        flags |= SWP_NOSIZE
    else:
        pw = max(int(round(MIN_WIN_W * scale)), int(round(w * scale)))
        ph = max(int(round(MIN_WIN_H * scale)), int(round(h * scale)))

    user32.SetWindowPos(hwnd, 0, px, py, pw, ph, flags)
    sync_client_area(hwnd)
    return True


def desktop_set_geometry(maximized):
    """无边框窗口的"最大化"：铺满工作区（不遮任务栏）；还原时回到记住的位置。"""
    hwnd = _find_our_hwnd()
    if not hwnd:
        return False
    import ctypes
    user32 = ctypes.windll.user32
    SWP_FRAMECHANGED = 0x0020
    SWP_SHOWWINDOW = 0x0040
    HWND_TOP = 0

    if maximized:
        area = _work_area(hwnd)
        if not area:
            return False
        x, y, w, h = area
    else:
        scale = _dpi_scale(hwnd)
        x = int((CFG.get("winX") or 0) * scale)
        y = int((CFG.get("winY") or 0) * scale)
        w = int((CFG.get("winW") or 1240) * scale)
        h = int((CFG.get("winH") or 820) * scale)

    user32.SetWindowPos(hwnd, HWND_TOP, x, y, w, h,
                        SWP_FRAMECHANGED | SWP_SHOWWINDOW)
    return True


def _win_rect(hwnd):
    import ctypes
    from ctypes import wintypes
    r = wintypes.RECT()
    ctypes.windll.user32.GetWindowRect(hwnd, ctypes.byref(r))
    return (r.left, r.top, r.right - r.left, r.bottom - r.top)


def _client_matches_window(hwnd):
    """客户区是否正好铺满整个窗口（否则四周会露出非客户区的黑边）。"""
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    wr = wintypes.RECT()
    cr = wintypes.RECT()
    pt = wintypes.POINT(0, 0)
    user32.GetWindowRect(hwnd, ctypes.byref(wr))
    user32.GetClientRect(hwnd, ctypes.byref(cr))
    user32.ClientToScreen(hwnd, ctypes.byref(pt))
    return (pt.x == wr.left and pt.y == wr.top
            and cr.right == wr.right - wr.left
            and cr.bottom == wr.bottom - wr.top)


def sync_client_area(hwnd=None):
    """让客户区重新铺满窗口。

    最大化/还原/SetWindowPlacement 之后，系统有时会把客户区缩进一圈（约 10px），
    表现就是窗口顶上露出一条黑边。发一次 SWP_FRAMECHANGED 让它重算就恢复了。
    """
    if not IS_WIN:
        return False
    if DESKTOP.get("sizing"):
        return False          # 用户正在拖，别打扰
    import ctypes
    user32 = ctypes.windll.user32
    hwnd = hwnd or _find_our_hwnd()
    if not hwnd:
        return False
    for _ in range(2):
        if _client_matches_window(hwnd):
            return True
        user32.SetWindowPos(hwnd, 0, 0, 0, 0, 0,
                            0x0001 | 0x0002 | 0x0004 | 0x0020 | 0x0010)
        # NOSIZE|NOMOVE|NOZORDER|FRAMECHANGED|NOACTIVATE
        time.sleep(0.03)
    return _client_matches_window(hwnd)


def _start_client_watch():
    """兜底：定期检查，发现黑边就修一次。"""
    if DESKTOP.get("client_watch"):
        return

    def loop():
        while True:
            time.sleep(1.5)
            try:
                if DESKTOP.get("animating"):
                    continue
                if DESKTOP.get("sizing"):
                    continue
                hwnd = _find_our_hwnd()
                if not hwnd:
                    return
                import ctypes
                if ctypes.windll.user32.IsIconic(hwnd):
                    continue
                if not _client_matches_window(hwnd):
                    dlog("客户区没铺满窗口，修正一次")
                    sync_client_area(hwnd)
            except Exception:
                pass

    t = threading.Thread(target=loop, daemon=True)
    t.start()
    DESKTOP["client_watch"] = t


def _restore_rect(hwnd):
    """窗口还原后应该回到的矩形（物理像素），顺便限制在工作区内。"""
    scale = _dpi_scale(hwnd) or 1.0
    x = int(round((CFG.get("winX") or 0) * scale))
    y = int(round((CFG.get("winY") or 0) * scale))
    w = int(round((CFG.get("winW") or 1240) * scale))
    h = int(round((CFG.get("winH") or 820) * scale))
    area = _work_area(hwnd)
    if area:
        ax, ay, aw, ah = area
        # 不小于最小尺寸
        scale2 = _dpi_scale(hwnd) or 1.0
        w = max(w, int(round(MIN_WIN_W * scale2)))
        h = max(h, int(round(MIN_WIN_H * scale2)))
        w = max(int(round(MIN_WIN_W * scale2)), min(w, aw))
        h = max(int(round(MIN_WIN_H * scale2)), min(h, ah))
        x = max(ax, min(x, ax + aw - w))
        y = max(ay, min(y, ay + ah - h))
    return (x, y, w, h)


def _set_placement(hwnd, rect, maximized):
    """设置窗口状态，同时把"正常窗口"矩形记下来（拖动最大化窗口还原时用）。"""
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.windll.user32

    class POINT(ctypes.Structure):
        _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]

    class WINDOWPLACEMENT(ctypes.Structure):
        _fields_ = [("length", wintypes.UINT), ("flags", wintypes.UINT),
                    ("showCmd", wintypes.UINT), ("ptMinPosition", POINT),
                    ("ptMaxPosition", POINT), ("rcNormalPosition", wintypes.RECT)]

    x, y, w, h = rect
    wp = WINDOWPLACEMENT()
    wp.length = ctypes.sizeof(WINDOWPLACEMENT)
    wp.flags = 0
    wp.showCmd = 3 if maximized else 1      # SW_SHOWMAXIMIZED / SW_SHOWNORMAL
    wp.ptMinPosition = POINT(0, 0)
    wp.ptMaxPosition = POINT(0, 0)
    wp.rcNormalPosition = wintypes.RECT(x, y, x + w, y + h)
    try:
        return bool(user32.SetWindowPlacement(hwnd, ctypes.byref(wp)))
    except Exception:
        return False


def _animate_rect(hwnd, target, duration=0.18):
    """把窗口从当前矩形平滑过渡到 target（缓出曲线），用来做最大化/还原动画。"""
    import ctypes
    user32 = ctypes.windll.user32
    SWP = 0x0004 | 0x0010            # SWP_NOZORDER | SWP_NOACTIVATE
    x0, y0, w0, h0 = _win_rect(hwnd)
    x1, y1, w1, h1 = target
    steps = max(8, min(20, int(duration * 60)))
    t0 = time.perf_counter()
    for i in range(1, steps + 1):
        t = i / float(steps)
        e = 1 - (1 - t) ** 3         # ease-out cubic
        user32.SetWindowPos(
            hwnd, 0,
            int(round(x0 + (x1 - x0) * e)),
            int(round(y0 + (y1 - y0) * e)),
            int(round(w0 + (w1 - w0) * e)),
            int(round(h0 + (h1 - h0) * e)), SWP)
        due = t0 + duration * t
        while time.perf_counter() < due:
            time.sleep(0.002)


def animate_maximize(hwnd, maximize=True):
    """最大化 / 还原，带过渡动画。

    系统自己的最大化过渡在这个环境下取不到（DWM 直接就跳过去了），
    所以这里自己补一段 180ms 的缓出动画：先按矩形动画到目标位置，
    最后再调 ShowWindow 把"最大化状态"落定，此时矩形已经一致，看不出跳变。
    """
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    if maximize:
        area = _work_area(hwnd)
        if not area:
            return False
        target = _restore_rect(hwnd)
        _animate_rect(hwnd, area, 0.18)
        # 用 SetWindowPlacement 收尾：既能变成最大化状态，又能把"正常窗口"
        # 的尺寸记住。否则拖动最大化窗口时，系统会还原成整个工作区大小。
        _set_placement(hwnd, target, maximized=True)
    else:
        target = _restore_rect(hwnd)
        # 最大化状态下系统不接受改尺寸，得先把 WS_MAXIMIZE 去掉。
        # 此时窗口矩形不变，所以看不出跳变，然后再动画缩回还原尺寸。
        WS_MAXIMIZE = 0x01000000
        style = user32.GetWindowLongW(hwnd, -16)
        if style & WS_MAXIMIZE:
            user32.SetWindowLongW(hwnd, -16, style & ~WS_MAXIMIZE)
        _animate_rect(hwnd, target, 0.16)
        _set_placement(hwnd, target, maximized=False)
    # 上面这些操作之后系统可能把客户区缩进一圈（顶上露黑边），补一次框架重算
    sync_client_area(hwnd)
    return True


def _remember_window(hwnd):
    if not hwnd or DESKTOP.get("animating"):
        return
    u = ctypes.windll.user32
    if u.IsIconic(hwnd):
        save_window_geometry(maximized=DESKTOP.get("maxed"))
    elif u.IsZoomed(hwnd):
        save_window_geometry(maximized=True)
    else:
        scale = _dpi_scale(hwnd)
        x, y, w, h = (round(v / scale) for v in _win_rect(hwnd))
        if w >= MIN_WIN_W and h >= MIN_WIN_H:
            save_window_geometry(x, y, w, h, maximized=False)


def save_window_geometry(x=None, y=None, w=None, h=None, maximized=None):
    """记住窗口位置/尺寸，下次启动还原。"""
    changed = False
    if maximized is not None:
        if CFG.get("winMax") != bool(maximized):
            CFG["winMax"] = bool(maximized)
            changed = True
    if w and h and w >= 640 and h >= 400:
        vals = {"winX": int(x or 0), "winY": int(y or 0),
                "winW": int(w), "winH": int(h)}
        for k, v in vals.items():
            if CFG.get(k) != v:
                CFG[k] = v
                changed = True
    if changed:
        save_config(CFG)


def desktop_window_action(action, body=None):
    """窗口控制：min / max / close。由 HTTP 接口调用（避免 js_api 序列化问题）。"""
    body = body or {}
    w = DESKTOP.get("window")
    if w is None:
        try:
            import webview
            w = webview.windows[0] if webview.windows else None
        except Exception:
            w = None
    if w is None:
        return False
    if action == "min":
        _remember_window(_find_our_hwnd())
        w.minimize()
    elif action == "max":
        hwnd = _find_our_hwnd()
        if hwnd:
            import ctypes
            user32 = ctypes.windll.user32
            now_zoomed = bool(user32.IsZoomed(hwnd))
            to = (body.get("to") or "").strip()
            if to == "max":
                want_max = True
            elif to == "restore":
                want_max = False
            else:
                want_max = not now_zoomed
            if want_max == now_zoomed:
                # 已经是目标状态，别再播一遍动画
                _hooklog("max-skip", to, now_zoomed)
                return now_zoomed
            _hooklog("max", to, want_max)
            if want_max:
                _remember_window(hwnd)
            DESKTOP["maxed"] = want_max

            def _run():
                if DESKTOP.get("animating"):
                    return
                DESKTOP["animating"] = True
                try:
                    animate_maximize(hwnd, want_max)
                except Exception:
                    traceback.print_exc()
                finally:
                    DESKTOP["animating"] = False
                save_window_geometry(maximized=want_max)

            if not DESKTOP.get("animating"):
                threading.Thread(target=_run, daemon=True).start()
            return want_max
        else:
            target = not DESKTOP.get("maxed")
            if target:
                w.maximize()
            else:
                w.restore()
            DESKTOP["maxed"] = target
            save_window_geometry(maximized=target)
            return target
    elif action == "close":
        try:
            _remember_window(_find_our_hwnd())
        except Exception:
            pass
        w.destroy()
    return True


_SINGLETON = {"mutex": None}


def _focus_existing_window():
    """把已经在跑的那个 LocalSubs 窗口带到前台。"""
    try:
        import ctypes
        user32 = ctypes.windll.user32
        hwnd = user32.FindWindowW(None, "LocalSubs")
        if not hwnd:
            return
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, 9)          # SW_RESTORE
        user32.SetForegroundWindow(hwnd)
    except Exception:
        pass


def _single_instance_guard():
    """同一个 Windows 会话里只允许跑一个 LocalSubs。

    快速双击图标时第二个进程会走到这里：把已有窗口拉到前面然后自己退出，
    不再像以前那样再开一个窗口（两个窗口共用同一个服务和 WebView2 数据目录，
    会出现标题栏按钮消失、任务栏也关不掉之类的假卡死）。
    """
    if not IS_WIN:
        return True
    try:
        import ctypes
        from ctypes import wintypes
        k32 = ctypes.windll.kernel32
        k32.CreateMutexW.restype = wintypes.HANDLE
        k32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
        h = k32.CreateMutexW(None, False, "LocalSubs_SingleInstance_Mutex")
        if not h:
            return True
        _SINGLETON["mutex"] = h          # 句柄要一直拿着，进程退出才释放
        if k32.GetLastError() == 183:    # ERROR_ALREADY_EXISTS
            _focus_existing_window()
            return False
    except Exception:
        return True
    return True


def run_desktop():
    """无边框桌面窗口模式（pywebview + WebView2）。"""
    import webview

    if not _single_instance_guard():
        write_log("[%s] 已有实例在运行，本次启动直接退出" % time.strftime("%Y-%m-%d %H:%M:%S"))
        return

    clean_tmp()
    load_tasks()
    threading.Thread(target=worker, daemon=True).start()
    threading.Thread(target=translate_worker, daemon=True).start()

    port0 = int(os.environ.get("LOCALSUBS_PORT", "8770"))
    httpd = None
    reuse = instance_stable(port0) and instance_same_base(port0)
    if reuse:
        url = "http://127.0.0.1:%d/" % port0
        print("复用已运行的 LocalSubs：%s" % url, flush=True)
    else:
        httpd, port = serve(port0)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        url = "http://127.0.0.1:%d/" % port
        print("LocalSubs 桌面版：%s" % url, flush=True)

    # 还原上次的窗口位置/尺寸
    w0 = int(CFG.get("winW") or 0)
    h0 = int(CFG.get("winH") or 0)
    if w0 < MIN_WIN_W or h0 < MIN_WIN_H:
        w0, h0 = 1240, 820
    geo = {"width": w0, "height": h0}
    need_center = False
    x0, y0 = CFG.get("winX"), CFG.get("winY")
    if isinstance(x0, int) and isinstance(y0, int) and x0 > -20000 and y0 > -20000:
        geo["x"], geo["y"] = x0, y0
    else:
        # 第一次运行：给个大概位置，加载完再按真实尺寸精确居中
        pos = center_position(w0, h0)
        if pos:
            geo["x"], geo["y"] = pos
        need_center = True

    window = webview.create_window(
        "LocalSubs", url + "?desktop=1",
        min_size=(MIN_WIN_W, MIN_WIN_H),
        frameless=True, easy_drag=False,
        background_color="#ffffff",
        **geo,
    )
    DESKTOP["window"] = window
    DESKTOP["maxed"] = bool(CFG.get("winMax"))

    def _on_loaded():
        """窗口建好后：接管窗口过程（原生缩放/拖动/吸附），再恢复最大化或居中。"""
        import ctypes
        try:
            hook_window()
        except Exception:
            traceback.print_exc()
        try:
            _setup_native_drop(window)
        except Exception:
            traceback.print_exc()
        hwnd = _find_our_hwnd()
        if not hwnd:
            return
        # WinForms 切换成无边框后会扣掉原生边框和标题栏的尺寸。
        # 在窗口样式生效后，先恢复普通窗口外框，再按需最大化。
        restore_max = bool(CFG.get("winMax"))
        if not need_center and not ctypes.windll.user32.IsZoomed(hwnd):
            x, y, width, height = _restore_rect(hwnd)
            ctypes.windll.user32.SetWindowPos(hwnd, 0, x, y, width, height, 0x0014)
        if restore_max:
            try:
                ctypes.windll.user32.ShowWindow(hwnd, 3)   # SW_MAXIMIZE
            except Exception:
                pass
        elif need_center:
            try:
                desktop_center()
            except Exception:
                pass
        # 启动这一段之后系统有可能把客户区缩进一圈（顶上露黑边），对齐一次
        try:
            sync_client_area(hwnd)
        except Exception:
            pass
        _start_client_watch()

    try:
        window.events.loaded += _on_loaded
    except Exception:
        pass

    if reuse:
        def _watch_backend():
            """复用的实例万一在启动过程中退出，就自己接手，避免窗口停在"拒绝连接"。"""
            for _ in range(10):
                time.sleep(1.0)
                if instance_running(port0):
                    continue
                try:
                    srv, p = serve(port0)
                    threading.Thread(target=srv.serve_forever, daemon=True).start()
                    window.load_url("http://127.0.0.1:%d/" % p)
                    print("原实例已退出，切换到 http://127.0.0.1:%d/" % p, flush=True)
                except Exception as e:
                    print("接管失败：%r" % (e,), flush=True)
                return

        threading.Thread(target=_watch_backend, daemon=True).start()

    webview.start()
    if httpd:
        httpd.shutdown()


def main():
    set_dpi_aware()
    clean_tmp()
    load_tasks()

    port = int(os.environ.get("LOCALSUBS_PORT", "8770"))
    # 已经有实例在跑：不再起第二个，直接把已有的打开
    if instance_stable(port):
        url = "http://127.0.0.1:%d/" % port
        print("LocalSubs 已经在运行：%s" % url, flush=True)
        print("已帮你打开已有窗口，这个窗口可以直接关掉。", flush=True)
        if os.environ.get("LOCALSUBS_NO_BROWSER") != "1":
            webbrowser.open(url)
        try:
            time.sleep(2)
        except Exception:
            pass
        return

    threading.Thread(target=worker, daemon=True).start()
    threading.Thread(target=translate_worker, daemon=True).start()
    httpd, port = serve(port)
    url = "http://127.0.0.1:%d/" % port
    print("LocalSubs 已启动：%s" % url, flush=True)
    print("关闭此窗口即退出。", flush=True)
    if os.environ.get("LOCALSUBS_NO_BROWSER") != "1":
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    try:
        write_log("[%s] start, frozen=%s, argv=%s"
                  % (time.strftime("%Y-%m-%d %H:%M:%S"), FROZEN, sys.argv[1:]))
        if "--browser" in sys.argv:
            main()
        elif "--desktop" in sys.argv or FROZEN:
            run_desktop()
        else:
            main()
    except BaseException:
        write_log(traceback.format_exc())
        raise

