# Article Scraper

Paste a link, pick a folder, get clean `.txt` files. One page, a whole site, or a
list of ten URLs at once.

Plain Python 3 standard library only — no `pip install`, no virtualenv. The GUI is
Tkinter, the parser is a small HTML tree built on `html.parser`. No account, no
cloud, no telemetry: everything runs on your machine and the files go where you
point it.

![Article Scraper's window](screenshot.png)

## Antivirus clean

VirusTotal scanned the 1.0.3 downloads — no security vendor flagged either file:

| Download | Size | SHA-256 | VirusTotal |
| --- | --- | --- | --- |
| `ArticleScraper-1.0.3-win64-portable.zip` | 17.87 MB | `68f04326d772a380708ab732a9f507ad39cba134d1cd0cb367853ab1582afc65` | **0/65** |
| `ArticleScraper-1.0.3-win64-onedir.zip` | 12.22 MB | `8a29bb6283011ba235935f88f993d4fb5166e01d77fc863e46f323a039e3b208` | **0/67** |

![VirusTotal scan — ArticleScraper-1.0.3-win64-portable.zip: 0/65](docs/virustotal-portable.png)

![VirusTotal scan — ArticleScraper-1.0.3-win64-onedir.zip: 0/67](docs/virustotal-onedir.png)

## Download (Windows, no Python needed)

Two portable packages on the [latest release](../../releases/latest):

- **`ArticleScraper-<version>-win64-portable.zip` (recommended)** — embeddable Python
  (python.org, signed) with Tkinter and the app in one folder. Unzip anywhere and
  double-click **`Start Scraper.bat`**. Nothing to install, no Python on your
  machine, nothing unpacked to `%TEMP%` — the only executable is python.org's signed
  `pythonw.exe`, so antivirus heuristics leave it alone.
- **`ArticleScraper-<version>-win64-onedir.zip`** — the same app with its own
  `ArticleScraper.exe` (PyInstaller, folder build: keep `_internal\` next to the
  exe). Unzip and run `ArticleScraper.exe`. It does not self-extract and scored
  0/67 on VirusTotal; it is unsigned, so Windows SmartScreen may still warn the
  first time: *More info → Run anyway*.

(A single-file PyInstaller `--onefile` exe was retired: its self-extracting
bootloader trips generic antivirus heuristics — `Wacatac` and friends — even though
the app is harmless.)

## Run it

| How | Command |
| --- | --- |
| Portable zip (recommended) | unzip, double-click `Start Scraper.bat` |
| Portable exe (onedir) | unzip, run `ArticleScraper.exe` (keep the folder together) |
| Double-click | `Start Scraper.bat` |
| From a terminal | `python app.py` |
| As a module | `python -m article_scraper` |
| Headless / batch | `python -m article_scraper URL1 URL2 URL3 -o <folder>` |

Needs Python 3.10 or newer with Tkinter (the normal python.org installer has it).

## Three ways to scrape

**One URL** — paste one link, press Start. One page, one file.

**One URL + Whole site** — tick *Whole site* under the URL. Follows every in-site
link from that page, breadth-first, and saves each article it finds.

**Batch** — switch the source to *Batch*, paste a list of URLs, one per line.
Every URL is fetched as a single page. Batch mode never crawls a site; that is the
point of it.

```
https://example.com/some-article
https://example.org/another-one
https://example.net/post-42
```

Blank lines and lines starting with `#` are ignored, so you can keep notes in the
list. *Load list from file...* reads a `.txt` with one URL per line.

**A page you saved yourself** — for sites that put a bot check (Cloudflare and
similar) in front of every page. Use *Import saved page(s)...*, choose the `.html`
file(s) you saved from your browser, and the same extraction runs on the file. The
site folder comes from the page's own canonical URL, so imported pages land in the
same `example.com\` folder a live scrape would have used.

## Where the files go

Pick a folder once; it is remembered. Inside it, each site gets **one subfolder**,
named after the domain without `www.`:

```
Scraped Articles\
  example.com\
      001 - First article.txt
      002 - Second article.txt
  example.org\
      003 - Another article.txt
  index.csv          <- every article in the run, with its site
  all-articles.txt   <- only if you ticked the combined-file box
```

Batch mode puts each URL in its own site folder, so ten URLs across five sites give
five folders. Tick *One subfolder per site* off (or pass `--flat`) to dump everything
side by side instead.

Numbering runs `001`, `002`, … across the whole run, whatever the mode, so the
order in `index.csv` matches the order of the files.

## What the window does

- **Source** — *One URL* or *Batch*, as above.
- **Whole site** — under the single URL field; enables the crawl-only options.
- **Save articles to** — target folder, with *Browse* and *Open*.
- **One subfolder per site** — the folder-per-domain behaviour; on by default.
- **Dark mode** — on by default; remembered.
- **Max articles** — stop after this many saved files (whole-site mode only).
- **Link depth** — how many hops from the start page (1 = only pages linked from it).
- **Delay (s)** — pause between requests. 1 s is polite; 0 is fast and rude.
- **Min words** — pages with less text are skipped (stubs, error pages, empty shells).
- **Stay on same site / Include subdomains** — keep the crawl contained.
- **Respect robots.txt** — on by default; applies to every fetch in every mode.
- **Seed from sitemap.xml** — whole-site mode; starts from the sitemap, newest first.
- **Skip index / listing pages** — drops section pages that are mostly links.
- **Strip buying clutter** — removes affiliate disclosure lines, price/cost tables,
  buy buttons, price-only cells and bare URLs. On by default; untick to keep everything.
- **Also write one combined file** — `all-articles.txt` with everything back to back.

Options that do nothing in the current mode are greyed out.

Settings live in `%APPDATA%\ArticleScraper\settings.json` (including your last batch
list and the dark-mode choice) when running from source. A portable copy — the
Python zip (`settings.json` next to `pythonw.exe`) or the single exe (`settings.json`
next to `ArticleScraper.exe`) — keeps `settings.json` beside itself instead, so the
app and its settings move together; if that folder is not writable it falls back to
`%APPDATA%`. The save folder is yours to pick too: choose it once in *Save articles
to* and it is remembered.

## Output format

```
Title:     ‘They’re just live experiments’: the dark and deadly world of looksmaxxing
URL:       https://www.theguardian.com/tv-and-radio/2026/nov/07/get-huge-looksmaxxing-docuseries
Author:    Adrian Horton
Published: 2026-11-07T10:00:08.000Z
Site:      the Guardian
Scraped:   2026-11-07 14:29:22
Words:     1590
------------------------------------------------------------------------------

Paragraph text...

## Section heading

More paragraph text...
```

Headings keep `##` / `###` so the structure survives without any markup noise. Tables
become one line per row with ` | ` between cells, so a comparison table stays readable
instead of collapsing into one word per line.

## Command line

```bash
# one page
python -m article_scraper "https://example.com/post" -o "D:\scrapes"

# whole site, newest 300 articles, sitemap first
python -m article_scraper "https://blog.example.com" --site --sitemap --max-pages 300 -o "D:\scrapes"

# a list of URLs (batch: one page each)
python -m article_scraper url1 url2 url3 url4 -o "D:\scrapes"

# same, everything in one flat folder, quiet
python -m article_scraper url1 url2 -o "D:\scrapes" --flat -q
```

Other flags: `--delay`, `--min-words`, `--max-depth`, `--any-domain`, `--subdomains`,
`--no-robots`, `--keep-listings`, `--keep-buying`, `--combined`.

## Limits — read this once

- **JavaScript-rendered sites** (React/Vue/SPA shells, infinite scroll) return little or
  nothing, because no browser is running. Static HTML is what gets read. News sites,
  blogs, wikis, docs and forums are fine.
- **Logins and paywalls** are not handled. Public pages only.
- **Bot checks are not bypassed, by design.** A Cloudflare "Verify you are human"
  page cannot be passed by delaying requests: the challenge needs a browser running
  its JavaScript, and faking that is defeating the site's access control. The
  scraper recognises these pages, reports them as *blocked* instead of saving the
  interstitial as an article, and offers the honest route — save the page from your
  own browser and import it. Save as `.html`; single-file `.mht`/`.webarchive`
  downloads are not supported.
- **PDFs, video, images, feeds** are skipped by design.
- **Extraction is heuristic.** It removes nav, ads, cookie bars, comment sections,
  sidebars, related-link blocks and trailing tag lists, then picks the densest text
  block. Odd layouts may keep a stray line or drop a caption.
- **Links inside a sentence stay**, because removing them would break the sentence:
  "the home resin printing safety guide is where gloves live" needs its anchor text.
  What gets removed is link lists, bare URLs, buy buttons and affiliate boilerplate.
- **Buying content is dropped heuristically.** A table whose header mentions price,
  cost, buy or budget is treated as a shopping table and removed entirely.
- **Batch mode does not deduplicate against previous runs** — it skips duplicates
  inside the same list, not files already on disk.
- **Be a decent citizen.** One second between requests is the default, robots.txt is
  followed, and a full-site pull of a big site takes a while. Respect the site's
  terms and copyright — this is a reading/archiving tool, not a re-publishing tool.

`robots.txt` handling note: the file is fetched and parsed per RFC 9309, so a 4xx
answer counts as "unavailable" (no rules) rather than "everything is forbidden".
Some sites block `/robots.txt` for non-browser clients while serving pages fine.
Untick the box deliberately, not by habit.

## Troubleshooting

| Symptom | Cause |
| --- | --- |
| `Cannot use that folder` | That folder is not writable — use Browse and pick another. |
| `robots.txt disallows: ...` and nothing saved | The site forbids crawling. Untick the box only if you know that is fine. |
| Saved files are nearly empty | The page is JavaScript-rendered, or it is a PDF/video page. |
| `HTTP 403` / `HTTP 429` | The site is blocking automated requests. Raise the delay, or stop. |
| Batch says `Skipped (not a URL)` | That line in the list is not a URL. |
| Garbled accents in a terminal | Only the console is confused; the `.txt` files are UTF-8. |

## Layout

```
article-scraper/
  app.py                  double-click entry point
  Start Scraper.bat       launcher (prefers pythonw, so no console window)
  article_scraper/
    dom.py                forgiving HTML -> tree, text gathering
    extract.py            junk removal, article block scoring, metadata, links
    fetch.py              HTTP with retries, gzip, charset sniffing, robots.txt
    crawl.py              seeds, crawl queue, URL filtering, .txt writing, manifest
    gui.py                the Tkinter window
    cli.py                command line front end
```

Engine and GUI are separate, so `crawl.py` can be imported into your own scripts:

```python
from pathlib import Path
from article_scraper.crawl import CrawlConfig, Crawler

config = CrawlConfig(
    start_url="https://example.com/a",
    out_dir=Path("out"),
    mode="batch",
    batch_urls=["https://example.com/a", "https://example.org/b"],
)
Crawler(config, on_log=print).run()
```

## License

MIT — see [LICENSE](LICENSE). Release history: [CHANGELOG.md](CHANGELOG.md).
