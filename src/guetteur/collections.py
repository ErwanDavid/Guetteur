from __future__ import annotations

from urllib.parse import urljoin, urlsplit

import httpx
from bs4 import BeautifulSoup

from .config import Config, DocumentCollection
from .library import LibraryEntry, import_entries


def parse_majestic_page(html: str, page_url: str, collection: DocumentCollection) -> list[LibraryEntry]:
    soup = BeautifulSoup(html, "html.parser")
    entries = []
    for row in soup.select(".divTableRow"):
        for cell in row.select(".divTableCell:not(.left)"):
            heading = cell.find("p", recursive=False)
            if heading is None:
                continue
            link = next((anchor for anchor in heading.find_all("a", href=True)
                         if urlsplit(urljoin(page_url, anchor["href"])).path.lower().endswith(".pdf")
                         and anchor.get_text(" ", strip=True)), None)
            if link is None:
                continue
            url = urljoin(page_url, link["href"])
            if urlsplit(url).scheme not in ("http", "https"):
                continue
            description = "\n\n".join(text for sibling in heading.find_next_siblings()
                                      if (text := sibling.get_text(" ", strip=True)))
            entries.append(LibraryEntry(title=link.get_text(" ", strip=True), url=url,
                                        kind=collection.kind, tags=collection.tags,
                                        source_page=page_url, source_description=description or None))
    if not entries:
        raise ValueError("no PDF entries found on collection page")
    return entries


def import_collections(cfg: Config, Session, source: str | None = None, refresh: bool = False) -> dict:
    result = {"new": 0, "updated": 0, "unchanged": 0, "failed": []}
    collections = [collection for collection in cfg.document_collections
                   if source is None or collection.source == source]
    if source is not None and not collections:
        raise ValueError(f"unknown document collection source: {source}")
    with httpx.Client(headers={"User-Agent": cfg.defaults.user_agent}, timeout=120, follow_redirects=True) as client:
        for collection in collections:
            for page in collection.pages:
                try:
                    parsed = urlsplit(page)
                    if parsed.scheme not in ("http", "https") or not parsed.hostname:
                        raise ValueError("collection page must be an HTTP(S) URL")
                    response = client.get(page)
                    response.raise_for_status()
                    entries = parse_majestic_page(response.text, str(response.url), collection)
                    page_result = import_entries(cfg, Session, entries, refresh=refresh, source_id=collection.source)
                    for key in ("new", "updated", "unchanged"):
                        result[key] += page_result[key]
                    result["failed"].extend(page_result["failed"])
                except Exception as error:
                    result["failed"].append((page, str(error)))
    return result