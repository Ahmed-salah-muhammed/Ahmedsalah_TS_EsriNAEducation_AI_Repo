"""The window that asks the reviewer: save this change, or not?

The desktop server (desktop.py) starts this file as a program of its own for each question. The question comes
in on its input, and one answer goes out on its output. The window is not part of the chat: an AI client cannot
see it or press its buttons. Everything in it is shown as plain text, also the reason the model wrote and the
values that field crews typed. Closing the window, or not answering in time, is no answer, and nothing is saved.

Run by the server as: python -m tree_mcp.confirm
"""
import json
import sys

try:
    import tkinter as tk
    from tkinter import font
except ImportError:  # this Python was installed without tkinter
    tk = font = None

NO_WINDOW = 3  # how the program ends when this computer cannot show a window
BLUE, BLUE_PRESSED, BLUE_ASLEEP = "#007ac2", "#00619b", "#a6cfe8"   # Calcite's brand blue
INK, MUTED, LINE, PAPER = "#151515", "#6a6a6a", "#cacaca", "#ffffff"
WIDTH = 460         # how wide the text may run, in pixels
ARMED_AFTER = 800   # milliseconds before the buttons work: a click meant for another window cannot answer
LONGEST = 400       # characters of one value that are shown
WAIT = 180          # seconds before the window closes by itself, when the server names no other time


def plain(value):
    """Any value as one line of printable text. A whole number reads 28, not 28.0."""
    said = f"{value:g}" if isinstance(value, float) else str(value)
    text = "".join(letter if letter.isprintable() else " " for letter in said)
    return text if len(text) <= LONGEST else text[:LONGEST] + "…"


class Window:
    """One question on screen. answer stays None unless the reviewer presses a button."""

    def __init__(self, question, show=True):
        self.answer = None
        self.armed = False
        self.needs_evidence = bool(question.get("needs_evidence"))
        root = self.root = tk.Tk()
        if not show:  # the tests press the buttons without putting a window on screen
            root.withdraw()
        root.title("Tree review: confirm a change")
        root.configure(bg=PAPER, padx=26, pady=22)
        root.resizable(False, False)
        root.attributes("-topmost", True)  # above the chat window, so it is seen. It does not take the keyboard.
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.bind("<Escape>", lambda event: self.close())
        text = font.Font(family="Segoe UI", size=10)
        strong = font.Font(family="Segoe UI", size=10, weight="bold")
        heading = font.Font(family="Segoe UI", size=14, weight="bold")
        small = font.Font(family="Segoe UI", size=9)

        def words(said, row, style=text, colour=INK, column=0, span=2, space=(0, 0), wrap=WIDTH):
            label = tk.Label(root, text=said, font=style, fg=colour, bg=PAPER, justify="left", anchor="w",
                             wraplength=wrap)
            label.grid(row=row, column=column, columnspan=span, sticky="nw", pady=space)
            return label

        words("Save this change to the tree layer?", 0, heading)
        words(f"The AI assistant asks to save proposal {plain(question.get('proposal', ''))}. "
              "It cannot press these buttons: the decision is yours.", 1, colour=MUTED, space=(4, 16))
        facts = [("Tree", question.get("tree_id")), ("Field", question.get("field")),
                 ("Now", question.get("current")), ("Change to", question.get("proposed")),
                 ("Reason given", question.get("reason"))]
        for row, (name, value) in enumerate(facts, start=2):
            words(name, row, colour=MUTED, span=1, space=(3, 3)).grid_configure(padx=(0, 18))
            words(plain("" if value is None else value), row, strong if name == "Change to" else text,
                  column=1, span=1, space=(3, 3), wrap=WIDTH - 120)
        row = 2 + len(facts)
        self.evidence = tk.StringVar()
        self.box = None
        if self.needs_evidence:
            words("How did you check this?", row, strong, space=(16, 4))
            self.box = tk.Entry(root, textvariable=self.evidence, font=text, relief="solid", bd=1,
                                highlightthickness=1, highlightcolor=BLUE, highlightbackground=LINE)
            self.box.grid(row=row + 1, column=0, columnspan=2, sticky="we", ipady=4)
            words("For example: photo, measured on site. The assistant cannot judge this field from the record, "
                  "so Save needs a few words from you.", row + 2, small, MUTED, space=(4, 0))
            self.evidence.trace_add("write", lambda *changed: self.ready())
            row += 3
        buttons = tk.Frame(root, bg=PAPER)
        buttons.grid(row=row, column=0, columnspan=2, sticky="e", pady=(20, 0))
        self.no = tk.Button(buttons, text="Don't save", command=self.decline, font=text, fg=INK, bg=PAPER,
                            activebackground="#f3f3f3", relief="solid", bd=1, padx=16, pady=4, state="disabled")
        self.no.pack(side="left", padx=(0, 10))
        self.yes = tk.Button(buttons, text="Save", command=self.save, font=strong, fg="#ffffff", bg=BLUE_ASLEEP,
                             activebackground=BLUE_PRESSED, activeforeground="#ffffff", disabledforeground="#ffffff",
                             relief="flat", bd=0, padx=24, pady=6, state="disabled")
        self.yes.pack(side="left")
        words("Nothing is saved unless you press Save. Closing this window leaves the proposal waiting.",
              row + 1, small, MUTED, space=(14, 0))
        # The keyboard starts in the text box, or nowhere: never on a button, where a stray key could answer.
        (self.box or root).focus_set()
        root.after(ARMED_AFTER, self.arm)
        root.after(1000 * int(question.get("wait") or WAIT), self.close)

    def arm(self):
        """The buttons wake up a moment after the window appears."""
        self.armed = True
        self.no.config(state="normal")
        self.ready()

    def ready(self):
        """Save works once the buttons are awake and, where it is needed, the reviewer wrote how they checked."""
        ok = self.armed and (not self.needs_evidence or len(self.evidence.get().strip()) >= 5)
        self.yes.config(state="normal" if ok else "disabled", bg=BLUE if ok else BLUE_ASLEEP)
        return ok

    def save(self):
        if self.ready():
            self.answer = {"answer": "save", "evidence": self.evidence.get().strip()[:300]}
            self.root.destroy()

    def decline(self):
        if self.armed:
            self.answer = {"answer": "decline", "evidence": self.evidence.get().strip()[:300]}
            self.root.destroy()

    def close(self):
        """Closed without a choice, or the time ran out: no answer."""
        self.root.destroy()

    def run(self):
        root = self.root
        root.update_idletasks()  # now the window knows its size: put it in the middle of the screen
        across = (root.winfo_screenwidth() - root.winfo_reqwidth()) // 2
        down = (root.winfo_screenheight() - root.winfo_reqheight()) // 3
        root.geometry(f"+{max(across, 0)}+{max(down, 0)}")
        root.bell()
        root.mainloop()
        return self.answer


def main():
    try:
        question = json.loads(sys.stdin.buffer.read().decode("utf-8"))
        if not isinstance(question, dict):
            raise ValueError
    except ValueError:
        return 2
    if tk is None:
        return NO_WINDOW
    try:  # sharp text on a high-resolution screen. Windows only, and the window works without it.
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass
    try:
        window = Window(question)
    except tk.TclError:  # there is no screen
        return NO_WINDOW
    answer = window.run()
    if answer is None:
        return 1
    sys.stdout.write(json.dumps(answer) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
