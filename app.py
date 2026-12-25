"""Double-click launcher for the article scraper GUI."""

import os
import sys
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

LOG_PATH = os.path.join(HERE, "startup-error.log")


def report_failure(message: str) -> None:
    """pythonw has no console, so an error must be shown and written down."""
    try:
        with open(LOG_PATH, "a", encoding="utf-8") as handle:
            handle.write(message.rstrip() + "\n\n")
    except OSError:
        pass

    try:
        import tkinter as tk
        from tkinter import messagebox

        root = tk.Tk()
        root.withdraw()
        messagebox.showerror("Article Scraper", message[:1200])
        root.destroy()
    except Exception:
        pass


def main() -> int:
    try:
        from article_scraper.gui import main as run_gui
    except Exception:
        report_failure("Could not load the scraper:\n\n" + traceback.format_exc())
        return 1

    try:
        run_gui()
    except Exception:
        report_failure("The scraper stopped unexpectedly:\n\n" + traceback.format_exc())
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
