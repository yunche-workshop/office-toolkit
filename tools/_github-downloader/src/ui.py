# -*- coding: utf-8 -*-
"""GitHub 下载器 · Tk 界面（参考 img2pdf/docreplace 的深色卡片风格）"""

import tkinter as tk
from tkinter import ttk, filedialog, messagebox, simpledialog
import threading
import queue
import os
from datetime import datetime

from src.brand import about_rows
from src.core import fetch_releases, download_file, compute_md5


class DownloadQueue:
    def __init__(self):
        self.items = []
        self.running = False
        self.current: list[str] = []  # (url, path)

    def add(self, url: str, path: str):
        self.items.append((url, path))

    def is_empty(self):
        return len(self.items) == 0

    def get_all(self):
        result = self.items[:]
        self.items.clear()
        return result


def format_size(n: int) -> str:
    """字节 → 可读大小"""
    if n >= 1024**3:
        return f"{n / 1024**3:.1f} GB"
    elif n >= 1024**2:
        return f"{n / 1024**2:.1f} MB"
    elif n >= 1024:
        return f"{n / 1024:.1f} KB"
    else:
        return f"{n} B"


def main():
    root = tk.Tk()
    root.title(f"{about_rows[1]} v0.1.0")
    root.minsize(700, 500)
    
    queue_ctrl = DownloadQueue()
    log_queue = queue.Queue()
    
    # ==================== 控件 ====================
    frame_url = ttk.Frame(root)
    frame_url.pack(fill="x", padx=20, pady=(20, 5))
    
    ttk.Label(frame_url, text="Repo URL").pack(side="left")
    url_entry = ttk.Entry(frame_url, width=60)
    url_entry.pack(side="left", padx=(10, 10), fill="x", expand=True)
    
    token_entry = ttk.Entry(frame_url, width=30, show="*")
    token_entry.pack(side="left", padx=(10, 10))
    ttk.Label(frame_url, text="(可选)").pack(side="left")
    
    btn_refresh = ttk.Button(frame_url, text="+ 刷新")
    btn_refresh.pack(side="left", padx=10)
    
    btn_browse = ttk.Button(frame_url, text="浏览输出目录")
    btn_browse.pack(side="right")
    
    output_var = tk.StringVar(value=os.path.expanduser("~/Downloads"))
    
    frame_list = ttk.Frame(root)
    frame_list.pack(fill="both", expand=True, padx=20, pady=(10, 5))
    
    tree = ttk.Treeview(frame_list, show="headings", height=10)
    tree.heading("#0", text="版本")
    tree.column("#0", width=200)
    
    scrollbar_y = ttk.Scrollbar(frame_list, orient="vertical", command=tree.yview)
    scrollbar_x = ttk.Scrollbar(frame_list, orient="horizontal", command=tree.xview)
    tree.configure(yscrollcommand=scrollbar_y.set, xscrollcommand=scrollbar_x.set)
    
    scrollable_frame = ttk.Frame(tree)
    tree_window = tree.create_window((0, 0), window=scrollable_frame, anchor="nw")
    
    def _on_mousewheel(event):
        if tree.exists(""):
            tree.selection_set(tree.get_children())
    
    tree.bind("<MouseWheel>", _on_mousewheel)
    
    status_bar = ttk.Frame(root)
    status_bar.pack(fill="x", side="bottom", padx=20, pady=(10, 5))
    
    progress_label = ttk.Label(status_bar, text="")
    progress_label.pack(side="left", padx=10)
    
    pb = ttk.Progressbar(status_bar, mode="determinate")
    pb.pack(side="left", fill="x", expand=True, padx=(10, 0))
    
    status_label = ttk.Label(status_bar, text="制作 by 允澈工坊 · GitHub 下载器 v0.1.0")
    status_label.pack(side="right")
    
    # ==================== 逻辑 ====================
    
    def refresh():
        url = url_entry.get().strip()
        token = token_entry.get().strip() or None
        
        if not re.match(r"(?:https?://)?(?:www\.)?github\.com[/@]?[^/]+/[^/#?]+", url):
            messagebox.showerror("URL 错误", "请输入有效的 GitHub 仓库 URL（如 github.com/user/repo）")
            return
        
        btn_refresh.configure(state="disabled")
        progress_label.configure(text="正在拉取 Release 列表...")
        
        def worker():
            try:
                releases = fetch_releases(url, token=token)
                
                def update_ui():
                    for item in tree.get_children():
                        tree.delete(item)
                    
                    for r in releases:
                        tag = f"{r.tag_name} — {r.name[:30]}" if r.name else r.tag_name
                        info = f"[{r.attachment_count}] · {r.published_at[:10]}"
                        
                        pid = tree.insert("", "end", values=(tag, info), open=False)
                        tree.item(pid, tags=(pid,))
                        
                        for a in r.attachments:
                            tree.insert(pid, "end", text=f"  ☐ {a.name}", values=(a.download_url, a.name, a.size))
                
                update_ui()
            except RuntimeError as e:
                def update_ui():
                    messagebox.showerror("错误", str(e))
                update_ui()
            finally:
                def done():
                    btn_refresh.configure(state="normal")
                    progress_label.configure(text="")
                done()
        
        thread = threading.Thread(target=worker, daemon=True)
        thread.start()
    
    def on_tree_select(event):
        sel = tree.selection()
        if sel:
            child = tree.get_children(sel[0])
            for c in child:
                cb = tree.item(c, "text")[0]
                new_text = "☑ " if cb == "☐ " else "☐ " + tree.item(c, "text")[1:]
                tree.item(c, text=new_text)
    
    tree.bind("<<TreeviewSelect>>", on_tree_select)
    
    def start_download():
        selected = tree.selection()
        if not selected:
            messagebox.showwarning("提示", "请先勾选要下载的附件")
            return
        
        urls_to_download = []
        for pid in selected:
            for cid in tree.get_children(pid):
                if tree.item(cid, "text").startswith("☑"):
                    vals = tree.item(cid, "values")
                    if vals:
                        urls_to_download.append(vals)
        
        if not urls_to_download:
            messagebox.showinfo("提示", "没有选择任何附件")
            return
        
        queue_ctrl.items.extend(urls_to_download)
        progress_label.configure(text="开始下载…")
        
        def worker():
            while queue_ctrl.items:
                url, name, size = queue_ctrl.items.pop(0)
                dst = os.path.join(output_var.get(), name)
                
                def progress(pct, written, total):
                    q = log_queue.put(("progress", pct, written, total, name))
                
                try:
                    download_file(url, dst, on_progress=progress)
                    md5 = compute_md5(dst)
                    log_queue.put(("done", name, md5))
                except Exception as e:
                    log_queue.put(("fail", name, str(e)))
            
            def done():
                progress_label.configure(text="下载完成")
                messagebox.showinfo("完成", "所有附件已下载至指定目录")
            done()
        
        thread = threading.Thread(target=worker, daemon=True)
        thread.start()
    
    btn_refresh.configure(command=refresh)
    
    def browse_folder():
        folder = filedialog.askdirectory(initialdir=output_var.get())
        if folder:
            output_var.set(folder)
    
    btn_browse.configure(command=browse_folder)
    
    def poll_logs():
        try:
            while True:
                kind, *args = log_queue.get_nowait()
                if kind == "progress":
                    pct, written, total, name = args
                    progress_label.configure(text=f"{name}: {pct:.1f}%")
                    pb.configure(value=pct)
                elif kind == "done":
                    name, md5 = args
                    progress_label.configure(text=f"✓ {name} ({md5})")
                elif kind == "fail":
                    name, err = args
                    progress_label.configure(text=f"✗ {name}: {err}")
        except queue.Empty:
            pass
        root.after(200, poll_logs)
    
    poll_logs()
    
    # ==================== 启动 ====================
    btn_refresh.invoke()
    root.mainloop()


run = main
