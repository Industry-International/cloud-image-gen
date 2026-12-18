"""Windows GUI entry point; bootstrap the project environment without a console."""
import ctypes
import importlib.util
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
VENV = ROOT / ".venv"
PYW = VENV / "Scripts" / "pythonw.exe"


def setup(*args):
    import tkinter as tk
    from tkinter import ttk

    window = tk.Tk()
    window.title("IM  ·  云端生图")
    window.resizable(False, False)
    window.protocol("WM_DELETE_WINDOW", lambda: None)
    ttk.Label(window, text="首次启动，正在准备运行环境…", padding=22).pack()
    bar = ttk.Progressbar(window, mode="indeterminate")
    bar.pack(fill="x", padx=22, pady=(0, 18))
    bar.start()
    with (ROOT / "setup.log").open("ab") as log:
        process = subprocess.Popen(args, cwd=ROOT, stdin=subprocess.DEVNULL, stdout=log,
                                   stderr=subprocess.STDOUT, creationflags=subprocess.CREATE_NO_WINDOW)

        def check():
            if process.poll() is None:
                window.after(150, check)
            else:
                window.destroy()

        check()
        window.mainloop()
        if process.wait():
            raise RuntimeError("准备环境失败，请检查 Python 和网络连接。\n详情：" + str(ROOT / "setup.log"))


def main():
    if not PYW.exists():
        setup(sys.executable, "-m", "venv", str(VENV))
    if Path(sys.prefix).resolve() != VENV:
        subprocess.Popen([str(PYW), str(ROOT / "start.pyw")], cwd=ROOT)
        return
    if any(importlib.util.find_spec(pkg) is None for pkg in ("httpx", "PIL", "mcp")):
        setup(str(PYW.with_name("python.exe")), "-m", "pip", "install", "-r", "requirements.txt")
    from desktop import run
    from im import mcp_config
    run(mcp_config())


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        ctypes.windll.user32.MessageBoxW(None, str(exc), "IM 云端生图 · 启动失败", 0x10)
