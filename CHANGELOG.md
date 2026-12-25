# Changelog

Only the latest release carries downloads; this file keeps the history.

## 1.0.3 — 2026-12-25

- Distributions: the embeddable-Python portable zip (embeddable Python 3.15.2 + Tk 9.0; 0/64 on VirusTotal) and a PyInstaller `--onedir` zip (`ArticleScraper.exe` + `_internal\`; the onedir build scored 0/67 on VirusTotal). The single-file PyInstaller `--onefile` exe was retired — its self-extracting bootloader trips generic antivirus heuristics (`Wacatac` etc.) even though the app is harmless.
- README: Download / Run-it sections updated; `__version__` 1.0.3.

## 1.0.2 — 2026-12-25

- Added the embeddable-Python portable zip as the recommended download, after the one-file exe drew 7/70 false positives on VirusTotal.
- `settings.json` stays beside the app in both portable forms (`%APPDATA%` fallback); `Start Scraper.bat` prefers a bundled `pythonw.exe`.
- README: both downloads documented, antivirus note, window screenshot added.

## 1.0.1 — 2026-12-25

- Portable settings: `settings.json` beside the exe when that folder is writable; icon bundled in the one-file build; release asset renamed `…-portable.zip`.

## 1.0.0 — 2026-12-25

- First release: one page, a whole site, or a batch list of URLs → clean `.txt` files; one subfolder per site, `index.csv`, combined `all-articles.txt`; import pages saved from a browser; `robots.txt` respected; CLI (`python -m article_scraper`); portable PyInstaller one-file exe; MIT license.
