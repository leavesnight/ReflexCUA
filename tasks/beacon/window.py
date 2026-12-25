"""Standalone target process. No automation API. Only writes a final receipt."""

import json
import random
import sys
import tkinter as tk
from pathlib import Path

out, seed, title = sys.argv[1:]
rng = random.Random(int(seed))
root = tk.Tk()
root.title(title)
root.overrideredirect(True)
root.geometry("800x500+0+0")
canvas = tk.Canvas(root, width=800, height=500, bg="#0c1d2d", highlightthickness=0)
canvas.pack()
targets = rng.sample(range(8), 6)
step = 0
history = []


def text(x, y, msg, size, color="#e9f4fa"):
    canvas.create_text(
        x, y, text=msg, font=("Arial", -size, "bold"), fill=color, anchor="w"
    )


def paint():
    canvas.delete("all")
    text(44, 46, "REFLEX   /   BEACON", 20, "#6ce2c7")
    text(44, 100, "Tap the signal with a white cross", 32)
    text(666, 46, f"{step}  /  6", 20)
    for j in range(6):
        canvas.create_rectangle(
            44 + 119 * j,
            138,
            154 + 119 * j,
            145,
            fill="#5bdabd" if j < step else "#26485c",
            outline="",
        )
    if step == 6:
        canvas.create_rectangle(44, 175, 754, 425, fill="#174438", outline="")
        text(88, 274, "All signals restored", 38)
        text(88, 336, "6 of 6 verified", 23, "#63e6c8")
        return
    target = targets[step]
    colors = ["#28bfa7", "#36b7b2", "#ca8bfd", "#28bfa7", "#28bfa7", "#28bfa7"]
    for i in range(8):
        x, y = 130 + i % 4 * 180, 232 + i // 4 * 145
        color = colors[step] if i == target else "#244256"
        if step == 2 and i in ((target + 1) % 8, (target + 2) % 8):
            color = "#28bfa7" if i == (target + 1) % 8 else "#35b9b0"
        canvas.create_rectangle(x - 76, y - 60, x + 76, y + 60, fill=color, outline="")
        text(x - 62, y - 39, str(i + 1), 16)
        canvas.create_rectangle(
            x - 20,
            y - 3,
            x + 20,
            y + 3,
            fill="#ffffff" if i == target else "#8ab1c4",
            outline="",
        )
        if i == target:
            canvas.create_rectangle(
                x - 3, y - 20, x + 3, y + 20, fill="#ffffff", outline=""
            )


def select(x, y):
    global step
    if step >= 6:
        return
    i = targets[step]
    hit = abs(x - (130 + i % 4 * 180)) < 76 and abs(y - (232 + i // 4 * 145)) < 60
    history.append([x, y, hit])
    if hit:
        step += 1
        paint()
        if step == 6:
            Path(out).write_text(
                json.dumps({"hits": step, "clicks": history}), encoding="utf8"
            )


canvas.bind("<ButtonRelease-1>", lambda e: select(e.x, e.y))


def key(e):
    if e.char and e.char in "12345678":
        i = int(e.char) - 1
        select(130 + i % 4 * 180, 232 + i // 4 * 145)


root.bind("<KeyPress>", key)
root.after(50, canvas.focus_set)
root.bind("<Escape>", lambda _: root.destroy())
paint()
root.after(120000, root.destroy)
root.mainloop()
