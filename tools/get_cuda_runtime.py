"""把 CUDA 12 运行库（cuBLAS + cuDNN）抓到程序目录下的 cuda\\ 里。

用途：目标机器只有 NVIDIA 驱动、没装 CUDA 运行库，也想让 faster-whisper
跑在显卡上。跑完这个脚本之后：
  * 跑源码：程序会自动把 cuda\\ 加进 DLL 搜索路径；
  * 打包 exe：build_exe.bat 发现有 cuda\\ 就会一起打进去，
    这样 exe 拷到别的机器上只要有驱动就能用 GPU。

用法（需要联网，只下一次）：
    py tools\\get_cuda_runtime.py

也可以在装了 CUDA 运行库的机器上先跑一次，再把整个 cuda\\ 目录拷到
离线的机器旁边，效果一样。
"""

import argparse
import glob
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# ctranslate2 4.x 用的是 CUDA 12，这两个包就是官方的可再分发运行库
PKGS = ["nvidia-cublas-cu12", "nvidia-cudnn-cu12"]


def fetch_wheels(tmp):
    cmd = [sys.executable, "-m", "pip", "download", "--no-deps",
           "--only-binary", ":all:", "-d", tmp] + PKGS
    print("下载中：" + " ".join(PKGS))
    try:
        subprocess.check_call(cmd)
    except subprocess.CalledProcessError:
        raise SystemExit("下载失败：检查网络，或改用 --from 指定已有的 whl/目录")
    wheels = sorted(glob.glob(os.path.join(tmp, "*.whl")))
    if not wheels:
        raise SystemExit("没下载到 whl")
    return wheels


def extract(wheels, out):
    os.makedirs(out, exist_ok=True)
    count = 0
    for whl in wheels:
        print("解包：" + os.path.basename(whl))
        with zipfile.ZipFile(whl) as z:
            for name in z.namelist():
                low = name.replace("\\", "/").lower()
                if not low.endswith(".dll") or "/bin/" not in low:
                    continue
                target = os.path.join(out, os.path.basename(low))
                with z.open(name) as src, open(target, "wb") as dst:
                    shutil.copyfileobj(src, dst)
                count += 1
    return count


def copy_from_dir(src, out):
    """从已有的目录里拷 CUDA 运行库（`*/bin/*.dll` 或者平铺的 dll 都行）。"""
    os.makedirs(out, exist_ok=True)
    count = 0
    prefixes = ("cublas", "cudnn", "zlibwapi", "nvrtc", "cudart")
    for path in glob.glob(os.path.join(src, "**", "*.dll"), recursive=True):
        name = os.path.basename(path).lower()
        if not name.startswith(prefixes):
            continue
        shutil.copy2(path, os.path.join(out, os.path.basename(path)))
        count += 1
    return count


def main():
    ap = argparse.ArgumentParser(description="下载 CUDA 12 运行库到 cuda\\")
    ap.add_argument("--dir", default=os.path.join(ROOT, "cuda"),
                    help="输出目录（默认程序目录下的 cuda）")
    ap.add_argument("--from", dest="src", default="",
                    help="不从网络下载，改用这个已解开的目录 / whl 目录")
    args = ap.parse_args()
    out = args.dir

    if args.src:
        p = os.path.abspath(args.src)
        if os.path.isdir(p) and glob.glob(os.path.join(p, "*.whl")):
            n = extract(sorted(glob.glob(os.path.join(p, "*.whl"))), out)
        elif os.path.isfile(p) and p.lower().endswith(".whl"):
            n = extract([p], out)
        else:
            n = copy_from_dir(p, out)
    else:
        with tempfile.TemporaryDirectory() as tmp:
            n = extract(fetch_wheels(tmp), out)

    if not n:
        raise SystemExit("没找到可用的 dll")
    total = sum(os.path.getsize(os.path.join(out, f))
                for f in os.listdir(out)) / (1024 * 1024)
    print("完成：%d 个 dll，共 %.0f MB -> %s" % (n, total, out))
    print("打包 exe 时会自动带上 cuda\\ 目录。")


if __name__ == "__main__":
    main()