from __future__ import annotations

import re
from urllib.parse import urlsplit

from bs4 import BeautifulSoup, NavigableString, Tag
from markupsafe import Markup
from weasyprint import HTML


_CITATION = re.compile(r"\[(\d+(?:\s*[,;]\s*\d+)*)\]")


def original_url(url: str) -> str | None:
    """Only make absolute HTTP(S) document URLs clickable."""
    try:
        parsed = urlsplit(url)
        if parsed.scheme.lower() in ("http", "https") and parsed.hostname and not any(
            character.isspace() or ord(character) < 32 or ord(character) == 127 for character in url
        ):
            return url
    except ValueError:
        return None
    return None


def deny_resource_fetch(url: str, *args, **kwargs):
    # Summary text is untrusted: rendering must not fetch local or remote resources.
    raise ValueError(f"PDF resource fetch is disabled: {url}")


def render_citations(html: Markup, documents) -> Markup:
    """Annotate known document IDs without altering Markdown links or code."""
    documents_by_id = {document.id: document for document in documents}
    soup = BeautifulSoup(str(html), "html.parser")

    def annotation(citation: str) -> Tag | None:
        referenced = [documents_by_id[int(number)] for number in re.findall(r"\d+", citation)
                      if int(number) in documents_by_id]
        if not referenced:
            return None
        span = soup.new_tag("span", attrs={"class": "citation-source"})
        span.append(" (")
        for index, document in enumerate(referenced):
            if index:
                span.append("; ")
            span.append(document.title or document.url)
            url = original_url(document.url)
            if url:
                span.append(" — ")
                link = soup.new_tag("a", href=url)
                link.string = url
                span.append(link)
        span.append(")")
        return span

    for node in list(soup.find_all(string=True)):
        if node.find_parent(["a", "pre", "code", "script", "style"]):
            continue
        matches = list(_CITATION.finditer(str(node)))
        if not matches:
            continue
        position = 0
        for match in matches:
            node.insert_before(NavigableString(str(node)[position:match.end()]))
            extra = annotation(match.group(1))
            if extra:
                node.insert_before(extra)
            position = match.end()
        node.insert_before(NavigableString(str(node)[position:]))
        node.extract()
    for link in list(soup.find_all("a")):
        if link.find_parent(["pre", "code", "script", "style"]) or link.find_parent(class_="citation-source"):
            continue
        match = re.fullmatch(r"\[?(\d+(?:\s*[,;]\s*\d+)*)\]?", link.get_text(strip=True))
        if match:
            extra = annotation(match.group(1))
            if extra:
                link.insert_after(extra)
    return Markup(str(soup))


def create_corpus_pdf(template, summary, translation, documents, lang: str) -> bytes:
    labels = {
        "en": {
            "title": "Source summary",
            "summary": "Summary",
            "sources": "Original documents",
            "generated": "Summary created",
            "model": "Model",
            "prompt": "Prompt version",
            "articles": "available documents",
            "missing": "Referenced documents no longer available",
            "empty": "No original documents are available for this summary.",
            "open": "Original URL",
            "published": "Published",
            "page": "Page",
        },
        "fr": {
            "title": "Synthèse de la source",
            "summary": "Synthèse",
            "sources": "Documents originaux",
            "generated": "Synthèse créée",
            "model": "Modèle",
            "prompt": "Version du prompt",
            "articles": "documents disponibles",
            "missing": "Documents référencés indisponibles",
            "empty": "Aucun document original n'est disponible pour cette synthèse.",
            "open": "URL originale",
            "published": "Publié",
            "page": "Page",
        },
    }["fr" if lang == "fr" else "en"]
    references = [
        {"document": document, "url": original_url(document.url)}
        for document in documents
    ]
    document_ids = {doc.id for doc in documents}
    html = template.render(
        summary=summary, translation=translation, references=references,
        missing_ids=[doc_id for doc_id in summary.document_ids or []
                     if doc_id not in document_ids],
        lang=lang, labels=labels,
        render_citations=lambda text: render_citations(template.environment.filters["markdown"](text), documents),
    )
    return HTML(string=html, url_fetcher=deny_resource_fetch).write_pdf()


def export_filename(source_id: str, summary_id: int) -> str:
    name = re.sub(r"[^A-Za-z0-9._-]+", "-", source_id).strip("-") or "source-summary"
    return f"{name}-{summary_id}.pdf"
