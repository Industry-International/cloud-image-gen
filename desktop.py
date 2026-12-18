"""Windows settings and one-shot image generation UI."""
import ctypes
import json
import os
import tkinter as tk
from concurrent.futures import ThreadPoolExecutor
from tkinter import messagebox, ttk

from PIL import Image, ImageTk

import settings
from cloud import generate, list_models
from settings import ImageError, PROVIDERS, Profile

WHITE = "#ffffff"
INK = "#102734"
MUTED = "#546877"
TEAL = "#006e65"
BG = "#eff4f5"
FONT = "Microsoft YaHei UI"


class Studio:
    def __init__(self, root, mcp):
        self.root = root
        self.pool = ThreadPoolExecutor(max_workers=2)
        self.busy = False
        self.latest = None
        root.title("IM  ·  云端生图")
        root.configure(bg=BG)
        root.option_add("*Font", (FONT, 10))
        style = ttk.Style()
        style.theme_use("clam")
        style.configure(".", font=(FONT, 10), foreground=INK)
        style.configure("TFrame", background=WHITE)
        style.configure("TLabel", background=WHITE)
        style.configure("Muted.TLabel", foreground=MUTED, font=(FONT, 9))
        style.configure("TButton", padding=(16, 8), background=BG, borderwidth=0)
        style.configure("Main.TButton", background=TEAL, foreground=WHITE)
        style.map("Main.TButton", background=[("disabled", "#809b99"), ("active", "#00564f")])
        style.configure("TNotebook", background=BG, borderwidth=0)
        style.configure("TNotebook.Tab", padding=(20, 9), background=BG)
        style.map("TNotebook.Tab", background=[("selected", WHITE)], foreground=[("selected", TEAL)])
        style.configure("TEntry", padding=6)
        style.configure("TCombobox", padding=5)
        top = tk.Frame(root, bg=INK, padx=24, pady=15)
        top.pack(fill="x")
        tk.Label(top, text="IM   /   云端生图", bg=INK, fg=WHITE, font=(FONT, 14, "bold")).pack(side="left")
        self.badge = tk.Label(top, bg=INK, fg="#92e5cf", font=(FONT, 10))
        self.badge.pack(side="right")
        self.tabs = ttk.Notebook(root)
        self.tabs.pack(fill="both", expand=True, padx=20, pady=16)
        self.draw_tab, self.config_tab, agents = [
            ttk.Frame(self.tabs, padding=22) for _ in range(3)]
        for tab, text in zip((self.draw_tab, self.config_tab, agents), ("生成图片", "服务设置", "Agent 接入")):
            self.tabs.add(tab, text=text)
        self.build_settings()
        self.build_draw()
        self.build_agents(agents, mcp)
        self.refresh()
        root.protocol("WM_DELETE_WINDOW", self.close)

    def build_settings(self):
        f = self.config_tab
        f.columnconfigure(1, weight=1)
        self.vendor = ttk.Combobox(f, values=[p.name for p in PROVIDERS.values()], state="readonly")
        self.vendor.bind("<<ComboboxSelected>>", lambda _: self.load_form())
        self.url, self.model, self.key = tk.StringVar(), tk.StringVar(), tk.StringVar()
        self.size = ttk.Combobox(f)
        self.timeout = tk.StringVar()
        self.key_note = ttk.Label(f, style="Muted.TLabel")
        line = ttk.Frame(f)
        self.fetch_button = ttk.Button(line, text="获取模型", command=self.fetch_models)
        self.fetch_button.pack(side="right", padx=(8, 0))
        self.model_box = ttk.Combobox(line, textvariable=self.model, height=12)
        self.model_box.pack(side="left", fill="x", expand=True)
        self.model_note = ttk.Label(f, style="Muted.TLabel")
        self.catalog = []
        self.revision = 0
        self.url.trace_add("write", self.reset_models)
        self.key.trace_add("write", self.reset_models)
        self.model.trace_add("write", self.filter_models)
        for i, (label, widget) in enumerate([
            ("接口类型", self.vendor),
            ("基础地址", ttk.Entry(f, textvariable=self.url, width=49)),
            ("API Key", ttk.Entry(f, textvariable=self.key, show="●", exportselection=False)),
            ("", self.key_note),
            ("模型 ID", line),
            ("", self.model_note),
            ("默认尺寸 / 比例", self.size),
            ("超时（秒）", ttk.Entry(f, textvariable=self.timeout)),
        ]):
            ttk.Label(f, text=label).grid(row=i, column=0, sticky="w", padx=(0, 20))
            widget.grid(row=i, column=1, sticky="ew", pady=5 if label else (0, 3))
        ttk.Label(f, style="Muted.TLabel", text="基础地址填到版本号，例如 https://api.openai.com/v1。密钥按 Windows 账户加密保存。").grid(
            row=8, column=0, columnspan=2, sticky="w", pady=(11, 18))
        actions = ttk.Frame(f)
        actions.grid(row=9, column=0, columnspan=2, sticky="ew")
        ttk.Button(actions, text="清除此配置", command=self.forget).pack(side="left")
        ttk.Button(actions, text="保存并启用", style="Main.TButton", command=self.save).pack(side="right")

    @property
    def provider(self):
        return list(PROVIDERS)[self.vendor.current()]

    def reset_models(self, *_):
        self.revision += 1
        self.catalog = []
        self.model_box.configure(values=())
        self.model_note["text"] = "填写密钥后获取列表，或直接输入模型 ID。"

    def filter_models(self, *_):
        if not self.catalog:
            return
        query = self.model.get().strip().casefold()
        if self.model.get() in self.catalog:
            query = ""
        matches = [m for m in self.catalog if query in m.casefold()]
        self.model_box.configure(values=matches)
        self.model_note["text"] = (f"匹配 {len(matches)} 项，按 ↓ 选择，清空可查看全部。"
                                   if matches else "没有匹配项，可手填模型 ID 或清空重新选择。")

    def fetch_models(self):
        try:
            # Discovery needs only the connection, even if the model field is blank.
            p = Profile(self.provider, self.url.get(), PROVIDERS[self.provider].model,
                        self.key.get().strip(), timeout=int(self.timeout.get()))
            p = settings.resolve_profile(p, self.saved)
        except ValueError:
            self.model_note["text"] = "超时请填整数秒数。"
            return
        except ImageError as e:
            self.model_note["text"] = str(e)
            return
        self.fetch_button.configure(text="获取中…", state="disabled")
        self.model_note["text"] = "正在查询服务商的模型列表…"
        task = self.pool.submit(list_models, p)
        self.root.after(100, self.show_models, task, self.revision)

    def show_models(self, task, revision):
        if not task.done():
            self.root.after(100, self.show_models, task, revision)
            return
        self.fetch_button.configure(text="获取模型", state="normal")
        if revision != self.revision:
            return
        try:
            self.catalog = task.result()
        except ImageError as e:
            self.model_note["text"] = str(e)
            return
        except Exception:
            self.model_note["text"] = "读取模型列表失败，可手填模型 ID。"
            return
        self.model_box.configure(values=self.catalog)
        self.model_note["text"] = f"已获取 {len(self.catalog)} 项。点下拉箭头选择，或输入关键词筛选。"
        if self.tabs.select() == str(self.config_tab):
            self.model_box.focus_set()
            self.model_box.selection_range(0, "end")

    def load_form(self):
        name = self.provider
        old = self.saved.get(name)
        preset = PROVIDERS[name]
        self.url.set(old.url if old else preset.url)
        self.model.set(old.model if old else preset.model)
        self.key.set("")
        self.key_note["text"] = ("已保存。留空沿用密钥，更换地址时需重新输入。" if old
                                 else "粘贴服务商签发的密钥，无需加 Bearer 前缀。")
        self.size.configure(values=preset.sizes, state="normal" if name == "openai" else "readonly")
        self.size.set(old.size if old else "auto")
        self.timeout.set(str(old.timeout if old else 180))

    def refresh(self):
        active, self.saved = settings.profiles()
        p = self.saved.get(active)
        self.vendor.current(list(PROVIDERS).index(active))
        self.load_form()
        self.badge["text"] = f"已启用   {PROVIDERS[active].name}" if p else "待配置"
        self.info["text"] = f"{p.model}    /    {p.size}" if p else "请先在「服务设置」中保存并启用配置"
        self.submit["state"] = "normal" if p else "disabled"
        self.tabs.select(self.draw_tab if p else self.config_tab)

    def save(self):
        try:
            settings.save(Profile(self.provider, self.url.get(), self.model.get().strip(),
                                  self.key.get().strip(), self.size.get().strip(), int(self.timeout.get())))
            self.refresh()
            self.note["text"] = "已保存。点击生成会向当前服务商提交一次请求。"
        except ValueError:
            messagebox.showerror("检查设置", "超时请填整数秒数。")
        except (ImageError, OSError) as e:
            messagebox.showerror("保存失败", str(e))

    def forget(self):
        if self.provider in self.saved and messagebox.askyesno("确认清除", "删除此服务商的密钥和设置？"):
            try:
                settings.forget(self.provider)
                self.refresh()
                self.tabs.select(self.config_tab)
            except (ImageError, OSError) as e:
                messagebox.showerror("清除失败", str(e))

    def build_draw(self):
        f = self.draw_tab
        self.info = ttk.Label(f, foreground=TEAL)
        self.info.pack(anchor="w")
        body = ttk.Frame(f)
        body.pack(fill="both", expand=True, pady=14)
        body.columnconfigure((0, 1), weight=1, uniform="col")
        body.rowconfigure(1, weight=1)
        ttk.Label(body, text="提示词").grid(row=0, column=0, sticky="w", pady=(0, 7))
        ttk.Label(body, text="图片预览").grid(row=0, column=1, sticky="w", pady=(0, 7))
        self.prompt = tk.Text(body, width=29, height=10, padx=12, pady=12, wrap="word",
                              undo=True, bg=BG, fg=INK, relief="flat")
        self.prompt.grid(row=1, column=0, sticky="nsew", padx=(0, 14))
        self.preview = tk.Label(body, text="生成后在这里预览", bg=BG, fg=MUTED)
        self.preview.grid(row=1, column=1, sticky="nsew")
        self.note = ttk.Label(f, style="Muted.TLabel", text="每次生成发送一次云端请求，费用由服务商收取。")
        self.note.pack(anchor="w", pady=(0, 14))
        actions = ttk.Frame(f)
        actions.pack(fill="x")
        self.submit = ttk.Button(actions, text="生成一张", style="Main.TButton", command=self.start)
        self.submit.pack(side="left")
        ttk.Button(actions, text="输出文件夹", command=self.open_dir).pack(side="right")
        self.copy = ttk.Button(actions, text="复制图片路径", state="disabled",
                               command=lambda: self.clip(self.latest))
        self.copy.pack(side="right", padx=8)

    def start(self):
        prompt = self.prompt.get("1.0", "end").strip()
        if not prompt:
            self.prompt.focus_set()
            self.note["text"] = "请先输入提示词。"
            return
        if self.busy:
            return
        self.busy = True
        self.submit["state"] = self.copy["state"] = "disabled"
        self.tabs.tab(self.config_tab, state="disabled")
        self.preview.configure(text="正在生成…", image="")
        self.note["text"] = "已提交请求，请稍候…"
        self.task = self.pool.submit(generate, prompt)
        self.root.after(150, self.finish)

    def finish(self):
        if not self.task.done():
            self.root.after(150, self.finish)
            return
        self.busy = False
        self.tabs.tab(self.config_tab, state="normal")
        self.submit["state"] = "normal"
        try:
            data = self.task.result()
            self.latest = data["path"]
            self.copy["state"] = "normal"
            with Image.open(self.latest) as image:
                image.thumbnail((310, 270), Image.Resampling.LANCZOS)
                self.photo = ImageTk.PhotoImage(image)
            self.preview.configure(image=self.photo, text="")
            self.note["text"] = f"已保存到输出文件夹   ·   {data['width']} × {data['height']}   {data['format'].upper()}"
        except (ImageError, OSError) as e:
            self.preview.configure(text="暂无预览")
            self.note["text"] = str(e)
        except Exception:
            self.preview.configure(text="暂无预览")
            self.note["text"] = "处理结果失败，请先检查输出目录和服务商记录。"

    def open_dir(self):
        settings.OUTPUT.mkdir(exist_ok=True)
        os.startfile(settings.OUTPUT)

    def clip(self, text):
        self.root.clipboard_clear()
        self.root.clipboard_append(text)

    def build_agents(self, f, mcp):
        config = json.dumps(mcp, ensure_ascii=False, indent=2)
        ttk.Label(f, text="MCP  /  stdio", font=(FONT, 12, "bold")).pack(anchor="w")
        ttk.Label(f, text="将下方配置合并进客户端，再重启客户端。Agent 与窗口共用当前启用的设置。").pack(anchor="w", pady=8)
        box = tk.Text(f, font=("Consolas", 10), width=65, height=12, bg=BG, fg=INK, relief="flat", padx=10, pady=10)
        box.insert("1.0", config)
        box.configure(state="disabled")
        box.pack(fill="both", expand=True)
        ttk.Label(f, style="Muted.TLabel", text="image_status 检查本地配置   /   generate_image 提交生图请求").pack(anchor="w", pady=12)
        ttk.Button(f, text="复制 MCP 配置", style="Main.TButton", command=lambda: self.clip(config)).pack(side="left")
        ttk.Button(f, text="打开 Skill 目录", command=lambda: os.startfile(settings.ROOT / "skills")).pack(side="right")

    def close(self):
        if self.busy:
            messagebox.showinfo("正在生成", "请等当前请求结束后关闭窗口。")
            return
        self.pool.shutdown(wait=False)
        self.root.destroy()


def run(mcp):
    ctypes.windll.user32.SetProcessDPIAware()
    root = tk.Tk()
    try:
        Studio(root, mcp)
    except ImageError as e:
        messagebox.showerror("配置读取失败", str(e))
        root.destroy()
        return
    root.mainloop()
