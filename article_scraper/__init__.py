"""A small, dependency-free GUI app that saves web articles as plain text."""

from .crawl import CrawlConfig, Crawler, default_output_dir, safe_filename
from .extract import Article, extract_article
from .fetch import FetchError, Fetcher

__version__ = "1.0.0"

__all__ = [
    "Article",
    "CrawlConfig",
    "Crawler",
    "FetchError",
    "Fetcher",
    "default_output_dir",
    "extract_article",
    "safe_filename",
    "__version__",
]
