"""gately's approval window on Windows and Linux: a small window that a person answers.

It runs on its own, with no gately imports (`python -I -B tkdialog.py`). It reads one JSON object on stdin:
{"title", "text", "mode": "two" | "three" | "field", "label", "seconds"}, and prints one JSON object:
{"button", "gave_up", "text"}. Closing the window or pressing Escape is Cancel. Return does not approve.
"""
import json
import sys
import tkinter as tk
from tkinter import scrolledtext


def main():
    ask = json.loads(sys.stdin.read() or "{}")
    mode = ask.get("mode") if ask.get("mode") in ("two", "three", "field") else "two"
    text = str(ask.get("text", ""))
    result = {"button": "Cancel", "gave_up": False, "text": ""}

    root = tk.Tk()
    root.title(str(ask.get("title") or "gately"))
    root.attributes("-topmost", True)
    root.minsize(420, 200)
    box = None

    def answer(button):
        result["button"] = button
        if box is not None:
            result["text"] = box.get("1.0", "end").strip()
        root.destroy()

    def give_up():
        result["gave_up"] = True
        root.destroy()

    body = scrolledtext.ScrolledText(root, wrap="word", width=72, height=min(22, max(6, text.count("\n") + 3)))
    body.insert("1.0", text)
    body.configure(state="disabled")
    body.pack(fill="both", expand=True, padx=12, pady=(12, 6))
    if mode == "field":
        box = tk.Text(root, height=3, width=72, wrap="word")
        box.pack(fill="x", padx=12)
        box.focus_set()
    buttons = {"two": ["Cancel", str(ask.get("label") or "Approve")], "three": ["Cancel", "Send back", "Approve"],
               "field": ["Cancel", "Send back"]}[mode]
    row = tk.Frame(root)
    row.pack(anchor="e", padx=12, pady=12)
    for name in buttons:
        tk.Button(row, text=name, width=10, command=lambda n=name: answer(n)).pack(side="left", padx=4)
    root.protocol("WM_DELETE_WINDOW", lambda: answer("Cancel"))
    root.bind("<Escape>", lambda event: answer("Cancel"))
    root.after(max(1, int(ask.get("seconds") or 900)) * 1000, give_up)
    root.lift()
    root.focus_force()
    root.mainloop()
    sys.stdout.write(json.dumps(result))


if __name__ == "__main__":
    main()
