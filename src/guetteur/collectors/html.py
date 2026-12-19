from __future__ import annotations
import logging
import re
from urllib.parse import urljoin
from bs4 import BeautifulSoup
from .base import Collector, RawItem

log = logging.getLogger("guetteur.collectors.html")


class HtmlListCollector(Collector):
    """Index page -> links (optionally filtered by regex) -> extract each page or PDF."""

    def iter_fetch(self):
        r = self.client.get(self.source.url)
        r.raise_for_status()
        soup = BeautifulSoup(r.text, "html.parser")
        pat = re.compile(self.source.link_pattern) if self.source.link_pattern else None
        seen, count = set(), 0
        for a in soup.find_all("a", href=True):
            url = urljoin(self.source.url, a["href"]).split("#")[0]
            if url in seen or url == self.source.url or not url.startswith("http"):
                continue
            if pat and not pat.search(url):
                continue
            seen.add(url)
            try:
                text = self.fetch_page_text(url)
            except Exception:
                log.warning("failed to extract linked page %s", url, exc_info=True)
                continue
            item = RawItem(url=url, title=a.get_text(" ", strip=True) or url, content_text=text,
                           kind="pdf" if url.lower().endswith(".pdf") else "article")
            if text and self.matches_filter(item):
                count += 1
                yield item
            if count >= (self.source.max_items or 40):
                break
