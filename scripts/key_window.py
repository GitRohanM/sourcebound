"""One small window for a Gemini key. It shows progress, and the key never leaves memory."""

import queue
import re
import threading

KEY = re.compile(r"[A-Za-z0-9_.-]{30,180}")
WAIT = 60 * 60 * 1000  # Close an unused window after an hour.


def run_with_key(work, *, note, close_after=30_000, prefill=None):
    """Ask for a key, then return work(key, tell, stopped) from another thread.

    tell(done, total) moves the progress bar. Closing the window asks the work to stop. It always
    finishes cleanly before this returns, so a temporary database is never left running.
    """
    import tkinter as tk
    from tkinter import ttk

    root, inbox, stop, ended = tk.Tk(), queue.Queue(), threading.Event(), {}
    root.title("Sourcebound | Gemini key")
    root.resizable(False, False)
    pane = ttk.Frame(root, padding=24)
    pane.pack()
    title = tk.StringVar(value="Paste your Gemini API key")
    detail = tk.StringVar(value=note + "\nYour key is never saved or shown.")
    status = tk.StringVar(value="Waiting for a key")
    ttk.Label(pane, textvariable=title, font=("Segoe UI", 14, "bold")).pack(anchor="w")
    ttk.Label(pane, textvariable=detail, wraplength=430).pack(anchor="w", pady=(6, 14))
    middle = ttk.Frame(pane)
    middle.pack(anchor="w")
    entry = ttk.Entry(middle, show="*", width=60)
    entry.pack()
    bar = ttk.Progressbar(middle, length=430)
    ttk.Label(pane, textvariable=status, wraplength=430).pack(anchor="w", pady=(8, 14))
    button = ttk.Button(pane, text="Start")
    button.pack(anchor="e")
    threads = []

    def run(key):
        try:
            ended["result"] = work(key, lambda *step: inbox.put(step), stop.is_set)
        except Exception as exc:  # noqa: BLE001 - raised again below, on the main thread
            ended["error"] = exc
        inbox.put(None)

    def submit(_event=None):
        key = entry.get().strip()
        if not KEY.fullmatch(key):
            status.set("That doesn't look like a Gemini key. Copy it again.")
            return
        entry.delete(0, "end")
        entry.pack_forget()
        button.pack_forget()
        root.unbind("<Return>")
        bar.pack()
        title.set("Asking the questions")
        detail.set("Leave this window open. It closes by itself.")
        status.set("Getting ready")
        threads.append(threading.Thread(target=run, args=(key,)))
        threads[0].start()
        poll()

    def poll():
        while not inbox.empty():
            step = inbox.get()
            if step is None:
                title.set("Stopped" if "error" in ended else "Finished")
                detail.set(ended.get("result", "Something went wrong. Tell Claude."))
                status.set("")
                button.configure(text="Close", command=root.destroy)
                button.pack(anchor="e")
                root.protocol("WM_DELETE_WINDOW", root.destroy)
                root.after(close_after, root.destroy)
                return
            done, total = step
            bar.configure(maximum=total, value=done)
            if not stop.is_set():
                status.set(f"{done} of {total} done")
        root.after(150, poll)

    def close():
        if not threads:
            root.destroy()
            return
        stop.set()
        status.set("Stopping after this question")

    button.configure(command=submit)
    root.bind("<Return>", submit)
    root.protocol("WM_DELETE_WINDOW", close)
    root.attributes("-topmost", True)
    root.update_idletasks()
    across = (root.winfo_screenwidth() - root.winfo_width()) // 2
    root.geometry(f"+{across}+{root.winfo_screenheight() // 4}")
    entry.focus_force()
    root.after(WAIT, lambda: None if threads else root.destroy())
    if prefill:
        entry.insert(0, prefill)
        root.after(1500, submit)
    root.mainloop()
    for thread in threads:
        thread.join()
    if "error" in ended:
        raise ended["error"]
    if not threads:
        raise ValueError("No key entered. Nothing was sent.")
    return ended["result"]
