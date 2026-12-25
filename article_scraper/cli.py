"""Command line interface - handy for batch runs and for testing the engine."""

from __future__ import annotations

import argparse
from pathlib import Path

from .crawl import CrawlConfig, Crawler, default_output_dir


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="article-scraper",
        description="Save web articles as plain .txt files.",
    )
    parser.add_argument(
        "urls", nargs="+", metavar="URL",
        help="one URL, or several for batch mode (one page each)",
    )
    parser.add_argument(
        "-o", "--out", default=str(default_output_dir()), help="output folder"
    )
    parser.add_argument(
        "--site", action="store_true",
        help="crawl the whole site of the single URL instead of just that page",
    )
    parser.add_argument(
        "--flat", action="store_true",
        help="write files straight into --out instead of one subfolder per site",
    )
    parser.add_argument("--max-pages", type=int, default=100)
    parser.add_argument("--max-depth", type=int, default=3)
    parser.add_argument("--delay", type=float, default=1.0, help="seconds between requests")
    parser.add_argument("--min-words", type=int, default=40)
    parser.add_argument("--any-domain", action="store_true", help="follow external links")
    parser.add_argument("--subdomains", action="store_true")
    parser.add_argument("--no-robots", action="store_true", help="ignore robots.txt")
    parser.add_argument("--sitemap", action="store_true", help="seed from sitemap.xml")
    parser.add_argument(
        "--keep-listings", action="store_true",
        help="also save index/listing pages instead of skipping them",
    )
    parser.add_argument(
        "--keep-buying", action="store_true",
        help="keep affiliate notes, price tables and buy buttons",
    )
    parser.add_argument(
        "--combined", action="store_true", help="also write all-articles.txt"
    )
    parser.add_argument("-q", "--quiet", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.site and len(args.urls) > 1:
        parser.error("--site takes a single URL; batch mode is always one page per URL.")

    if args.site:
        mode = "site"
    elif len(args.urls) > 1:
        mode = "batch"
    else:
        mode = "single"

    config = CrawlConfig(
        start_url=args.urls[0],
        out_dir=Path(args.out),
        mode=mode,
        batch_urls=list(args.urls) if mode == "batch" else [],
        max_pages=max(1, args.max_pages),
        max_depth=max(1, args.max_depth),
        delay=max(0.0, args.delay),
        min_words=max(0, args.min_words),
        same_site=not args.any_domain,
        include_subdomains=args.subdomains,
        respect_robots=not args.no_robots,
        use_sitemap=args.sitemap and mode == "site",
        skip_listing=not args.keep_listings,
        strip_commercial=not args.keep_buying,
        combined_file=args.combined,
        per_site_folders=not args.flat,
    )

    log = (lambda message: None) if args.quiet else (lambda message: print(message, flush=True))

    def on_progress(payload: dict) -> None:
        if args.quiet:
            return
        if payload.get("current"):
            print(f"  -> {payload['current']}", flush=True)

    crawler = Crawler(config, on_log=log, on_progress=on_progress)
    saved = crawler.run()
    print(f"\n{len(saved)} article(s) saved to {config.out_dir}")
    return 0 if saved else 1


if __name__ == "__main__":
    raise SystemExit(main())
