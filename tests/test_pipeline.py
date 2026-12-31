import json
import logging
import sys
from io import BytesIO
from types import SimpleNamespace
import pytest
from pypdf import PdfReader
from guetteur.config import Config, Source, load_config
from guetteur.db import CorpusSummary, CorpusTranslation, Document, Entity, Mention, Relation, SourceState, Summary, archive_and_reset, make_session_factory
from guetteur.ingest import _document_title, run_source
from guetteur.llm.summarise import summarise_pending
from guetteur.web.app import create_app
from guetteur.keywords import matching_keywords
from guetteur.logging_config import configure_logging
from guetteur.summary_data import normalize_key_points
from fastapi.testclient import TestClient
import guetteur.collectors.rss as rss
import guetteur.collectors.youtube as youtube

FEED = b"""<?xml version="1.0"?><rss version="2.0"><channel><title>t</title>
<item><title>AARO releases report</title><link>http://x/a</link><description>%s</description></item>
<item><title>Cooking tips</title><link>http://x/b</link><description>pasta</description></item>
</channel></rss>""" % (b"UAP report text. " * 120)


class FakeResp:
    content = FEED
    def raise_for_status(self): pass


class FakeLLM:
    def __init__(self):
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))
    def create(self, **kw):
        self.request = kw
        data = {"summary": "S", "key_points": ["k"], "claims": [], "topics": ["aaro"], "relevance": 8, "strangeness": "15"}
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(data)))])


def test_global_keyword_matching():
    keywords = ["ET", "disclosure"]
    assert matching_keywords("planetary science", keywords) == []
    assert matching_keywords("ET report on disclosure", keywords) == ["ET", "disclosure"]


def test_run_source_commits_each_item_before_fetching_next(monkeypatch, tmp_path):
    from guetteur.collectors.base import RawItem

    session_factory = make_session_factory(f"sqlite:///{tmp_path}/stream.db")
    source = Source(id="stream", type="rss", url="https://example.test/feed")
    cfg = Config(sources=[source], keywords=["UAP"])

    class FailingCollector:
        def iter_fetch(self):
            yield RawItem(url="https://example.test/first", title="UAP", content_text="UAP report")
            with session_factory() as session:
                assert session.query(Document).count() == 1
                assert session.get(SourceState, source.id).items_total == 1
            raise RuntimeError("fetch interrupted")

    monkeypatch.setattr("guetteur.ingest.build_collector", lambda source, cfg: FailingCollector())

    assert run_source(cfg, session_factory, source) == 1
    with session_factory() as session:
        assert session.query(Document).one().url == "https://example.test/first"
        state = session.get(SourceState, source.id)
        assert state.items_total == 1
        assert state.last_status == "error"
        assert state.last_error == "fetch interrupted"


def test_youtube_interrupt_keeps_previous_video(monkeypatch, tmp_path):
    session_factory = make_session_factory(f"sqlite:///{tmp_path}/youtube.db")
    source = Source(id="youtube", type="youtube_channel", channel_id="UC123",
                    transcript=True, max_items=50)
    cfg = Config(sources=[source], keywords=["UAP"])
    monkeypatch.setattr(youtube.YoutubeCollector, "_playlist_entries", lambda self, limit: [
        {"id": "first", "title": "UAP first"},
        {"id": "second", "title": "UAP second"},
    ])

    def transcript(self, video_id):
        if video_id == "second":
            with session_factory() as session:
                assert session.query(Document).count() == 1
            raise KeyboardInterrupt
        return "UAP transcript"

    monkeypatch.setattr(youtube.YoutubeCollector, "_transcript", transcript)
    with pytest.raises(KeyboardInterrupt):
        run_source(cfg, session_factory, source)

    with session_factory() as session:
        assert session.query(Document).one().url == "https://www.youtube.com/watch?v=first"
        assert session.get(SourceState, source.id).items_total == 1


def test_youtube_max_items_uses_upload_playlist(monkeypatch):
    calls = {}

    class FakeYoutubeDL:
        def __init__(self, options):
            calls["options"] = options

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return None

        def extract_info(self, url, download):
            calls["url"] = url
            return {"entries": [
                {"id": "old-video", "title": "Old UAP report", "description": "UAP report",
                 "upload_date": "20200102"},
            ]}

    monkeypatch.setitem(sys.modules, "yt_dlp", SimpleNamespace(YoutubeDL=FakeYoutubeDL))
    source = Source(id="youtube", type="youtube_channel", channel_id="UC123", max_items=50)
    collector = youtube.YoutubeCollector(source, Config(keywords=["UAP"]))

    items = collector.fetch()

    assert calls["options"]["playlistend"] == 50
    assert calls["url"] == "https://www.youtube.com/playlist?list=UU123"
    assert len(items) == 1
    assert items[0].url == "https://www.youtube.com/watch?v=old-video"
    assert items[0].published_at.isoformat() == "2020-01-02T00:00:00+00:00"


def test_youtube_transcript_uses_configured_languages(monkeypatch):
    calls = {}

    class FakeTranscriptApi:
        def fetch(self, video_id, languages):
            calls["video_id"] = video_id
            calls["languages"] = languages
            return [SimpleNamespace(text="Bonjour"), SimpleNamespace(text="monde")]

    monkeypatch.setitem(sys.modules, "youtube_transcript_api", SimpleNamespace(
        YouTubeTranscriptApi=FakeTranscriptApi
    ))
    source = Source(id="youtube", type="youtube_channel", channel_id="UC123",
                    transcript_languages=["en-US", "fr"])
    collector = youtube.YoutubeCollector(source, Config(keywords=["UAP"]))

    transcript = collector._transcript("video-123")

    assert transcript == "Bonjour monde"
    assert calls == {"video_id": "video-123", "languages": ["en-US", "fr"]}


def test_file_fetch_interval_applies_between_downloads_and_transcripts(monkeypatch):
    import guetteur.collectors.base as base

    events = []
    clock = [100.0]
    monkeypatch.setattr(base, "_last_fetch_finished", None)
    monkeypatch.setattr(base.time, "monotonic", lambda: clock[0])

    def fake_sleep(seconds):
        events.append(("sleep", seconds))
        clock[0] += seconds

    monkeypatch.setattr(base.time, "sleep", fake_sleep)

    class FakeResponse:
        headers = {}
        text = "UAP report"

        def raise_for_status(self):
            pass

    class FakeTranscriptApi:
        def fetch(self, video_id, languages):
            events.append(("transcript", video_id))
            raise RuntimeError("unavailable")

    monkeypatch.setitem(sys.modules, "youtube_transcript_api", SimpleNamespace(
        YouTubeTranscriptApi=FakeTranscriptApi
    ))
    source = Source(id="test", type="youtube_channel", channel_id="UC123")
    collector = youtube.YoutubeCollector(source, Config())
    other_collector = youtube.YoutubeCollector(source, Config())
    monkeypatch.setattr(collector.client, "get", lambda url: events.append(("download", url)) or FakeResponse())
    monkeypatch.setattr(base.trafilatura, "extract", lambda *args, **kwargs: "UAP report")

    try:
        collector.fetch_page_text("https://example.test/one")
        other_collector._transcript("video-1")
        other_collector._transcript("video-2")
    finally:
        collector.client.close()
        other_collector.client.close()

    assert events == [
        ("download", "https://example.test/one"),
        ("sleep", 5.0),
        ("transcript", "video-1"),
        ("sleep", 5.0),
        ("transcript", "video-2"),
    ]


def test_corpus_defaults_to_war_ufo_pursue_source(tmp_path):
    S = make_session_factory(f"sqlite:///{tmp_path}/corpus.db")
    with S() as s:
        s.add_all([
            CorpusSummary(source_id="war-ufo-pursue-r1", limit=10, document_ids=[], model="test",
                          prompt_version="v1", text="Default source summary"),
            CorpusSummary(source_id="another-source", limit=10, document_ids=[], model="test",
                          prompt_version="v1", text="Other source summary"),
        ])
        s.commit()

    client = TestClient(create_app(Config(), S))

    default_response = client.get("/corpus")
    assert default_response.status_code == 200
    assert "Default source summary" in default_response.text
    assert "Other source summary" not in default_response.text

    other_response = client.get("/corpus", params={"source": "another-source"})
    assert other_response.status_code == 200
    assert "Other source summary" in other_response.text
    assert "Default source summary" not in other_response.text


def test_corpus_summary_export_has_pdf_content_and_original_links(tmp_path):
    S = make_session_factory(f"sqlite:///{tmp_path}/corpus-export.db")
    with S() as s:
        document = Document(
            source_id="news-source", url="https://original.example/report?id=1&lang=en",
            title="Original report", content_hash="abc123",
        )
        s.add(document)
        s.flush()
        summary = CorpusSummary(
            source_id="news-source", limit=10, document_ids=[document.id], model="test-model",
            prompt_version="v1", text="# English chapter\n\nEnglish corpus summary",
        )
        s.add(summary)
        s.flush()
        s.add(CorpusTranslation(
            corpus_summary_id=summary.id, lang="fr", model="test-model", prompt_version="v1",
            text="# Chapitre français\n\nRésumé du corpus",
        ))
        s.commit()
        summary_id = summary.id

    client = TestClient(create_app(Config(), S))
    client.cookies.set("lang", "fr")
    response = client.get(f"/corpus/{summary_id}/export")

    assert response.status_code == 200
    assert response.headers["content-type"] == "application/pdf"
    assert f'filename="news-source-{summary_id}.pdf"' in response.headers["content-disposition"]
    assert response.content.startswith(b"%PDF-")
    pdf = PdfReader(BytesIO(response.content))
    text = "\n".join(page.extract_text() for page in pdf.pages)
    assert "Chapitre français" in text
    assert "Résumé du corpus" in text
    assert "English chapter" not in text
    assert "English corpus summary" not in text
    assert "Original report" in text
    assert "Documents originaux" in text
    assert "https://original.example/report?id=1&lang=en" in text
    links = [annotation.get_object().get("/A", {}).get("/URI")
             for page in pdf.pages for annotation in page.get("/Annots", [])]
    assert "https://original.example/report?id=1&lang=en" in links
    outlines = str(pdf.outline)
    assert "Chapitre français" in outlines
    assert "Documents originaux" in outlines
    client.cookies.set("lang", "en")
    response = client.get(f"/corpus/{summary_id}/export")
    english_pdf = PdfReader(BytesIO(response.content))
    english_text = "\n".join(page.extract_text() for page in english_pdf.pages)
    assert "English corpus summary" in english_text
    assert "Résumé du corpus" not in english_text


def test_corpus_pdf_long_summary_fallback_missing_documents_and_invalid_links(tmp_path):
    S = make_session_factory(f"sqlite:///{tmp_path}/corpus-long.db")
    long_url = "https://original.example/" + "long-path-" * 30 + "end"
    with S() as s:
        docs = [
            Document(source_id="source", url=long_url,
                     title="Premier document", content_hash="first"),
            Document(source_id="source", url="javascript:alert(1)",
                     title="Unsafe document", content_hash="second"),
        ]
        s.add_all(docs)
        s.flush()
        summary = CorpusSummary(
            source_id="source", limit=3, document_ids=[docs[1].id, 99999, docs[0].id],
            model="test", prompt_version="v1",
            text="# Chapter one\n\n" + ("Long paragraph with evidence. " * 1200) + "\n\n## Final chapter\n\nEnd.",
        )
        s.add(summary)
        s.commit()
        summary_id = summary.id
        document_ids = [doc.id for doc in docs]
    client = TestClient(create_app(Config(), S))
    client.cookies.set("lang", "fr")
    response = client.get(f"/corpus/{summary_id}/export")
    pdf = PdfReader(BytesIO(response.content))
    assert len(pdf.pages) > 1
    text = "\n".join(page.extract_text() for page in pdf.pages)
    assert "Chapter one" in text and "Final chapter" in text
    assert "Synthèse originale" not in text
    assert "Documents référencés indisponibles" in text and "99999" in text
    assert text.index("Unsafe document") < text.index("Premier document")
    assert all(f"[{doc_id}]" in text for doc_id in document_ids)
    links = [annotation.get_object().get("/A", {}).get("/URI")
             for page in pdf.pages for annotation in page.get("/Annots", [])]
    assert long_url in links
    assert long_url in "".join(text.split())
    assert "javascript:alert(1)" not in links
    assert client.get("/corpus/999999/export").status_code == 404


def test_corpus_page_labels_pdf_export(tmp_path):
    S = make_session_factory(f"sqlite:///{tmp_path}/corpus-page.db")
    with S() as s:
        s.add(CorpusSummary(source_id="war-ufo-pursue-r1", limit=1, document_ids=[], model="test",
                            prompt_version="v1", text="Summary"))
        s.commit()
    client = TestClient(create_app(Config(), S))
    assert "Export PDF" in client.get("/corpus").text
    client.cookies.set("lang", "fr")
    assert "Exporter en PDF" in client.get("/corpus").text


def test_corpus_pdf_empty_references_and_resource_fetch_denied(tmp_path):
    from guetteur.web.corpus_pdf import deny_resource_fetch

    with pytest.raises(ValueError, match="resource fetch is disabled"):
        deny_resource_fetch("file:///etc/passwd")
    S = make_session_factory(f"sqlite:///{tmp_path}/corpus-empty.db")
    with S() as s:
        summary = CorpusSummary(source_id="source", limit=1, document_ids=[], model="test",
                                prompt_version="v1", text="Summary without documents.")
        s.add(summary)
        s.commit()
        summary_id = summary.id
    response = TestClient(create_app(Config(), S)).get(f"/corpus/{summary_id}/export")
    assert response.status_code == 200
    text = "\n".join(page.extract_text() for page in PdfReader(BytesIO(response.content)).pages)
    assert "No original documents are available for this summary." in text


def test_corpus_pdf_citations_include_each_source_in_selected_language(tmp_path):
    S = make_session_factory(f"sqlite:///{tmp_path}/corpus-citations.db")
    with S() as s:
        docs = [
            Document(source_id="source", url="https://example.org/first?x=1&y=2",
                     title="First <report>", content_hash="first"),
            Document(source_id="source", url="https://example.org/second",
                     title="Second document", content_hash="second"),
        ]
        s.add_all(docs)
        s.flush()
        first, second = (doc.id for doc in docs)
        summary = CorpusSummary(
            source_id="source", limit=2, document_ids=[first, second], model="test", prompt_version="v1",
            text=f"Original [{first}, {second}] and [{first}]. Unknown [99999].",
        )
        s.add(summary)
        s.flush()
        s.add(CorpusTranslation(corpus_summary_id=summary.id, lang="fr", model="test", prompt_version="v1",
                                text=f"Traduction [{first}, {second}]."))
        s.commit()
        summary_id = summary.id
    client = TestClient(create_app(Config(), S))
    client.cookies.set("lang", "fr")
    response = client.get(f"/corpus/{summary_id}/export")
    assert response.status_code == 200
    pdf = PdfReader(BytesIO(response.content))
    text = "\n".join(page.extract_text() for page in pdf.pages)
    assert text.count("First <report>") == 2  # one inline citation and one source entry
    assert text.count("Second document") == 2
    assert "[99999]" not in text
    links = [annotation.get_object().get("/A", {}).get("/URI")
             for page in pdf.pages for annotation in page.get("/Annots", [])]
    assert links.count("https://example.org/first?x=1&y=2") >= 2
    assert links.count("https://example.org/second") >= 2
    client.cookies.set("lang", "en")
    response = client.get(f"/corpus/{summary_id}/export")
    pdf = PdfReader(BytesIO(response.content))
    text = "\n".join(page.extract_text() for page in pdf.pages)
    assert "[99999]" in text
    assert text.count("First <report>") == 3
    assert text.count("Second document") == 2


def test_citation_markup_preserves_links_code_and_unknown_ids():
    from bs4 import BeautifulSoup
    from guetteur.web.app import render_markdown
    from guetteur.web.corpus_pdf import render_citations

    documents = [
        SimpleNamespace(id=835, title='Source <name>', url='https://example.org/a?x=1&y=2'),
        SimpleNamespace(id=836, title='Unsafe', url='javascript:alert(1)'),
    ]
    html = render_markdown(
        'Plain [835, 836, 999] and **[835]** and [835](https://other.example). '
        '`[835]` [999] and <script>alert(1)</script>'
    )
    soup = BeautifulSoup(str(render_citations(html, documents)), "html.parser")
    assert len(soup.select(".citation-source")) == 3
    assert len(soup.select('a[href="https://example.org/a?x=1&y=2"]')) == 3
    assert soup.select_one('a[href="https://other.example"]').get_text() == "835"
    assert soup.code.get_text() == "[835]"
    assert "[999]" in soup.get_text()
    assert not soup.find("script")
    assert not soup.select('a[href^="javascript:"]')
    assert soup.select_one(".citation-source").get_text().count("Source <name>") == 1


def test_voir_title_uses_first_20_context_characters():
    assert _document_title("voir", "  UAP observation report continues") == "UAP observation re"
    assert _document_title(" AARO report ", "ignored context") == " AARO report "


def test_normalize_key_points_handles_string_and_list_values():
    assert normalize_key_points("CIA FOIA case, File F-2021") == ["CIA FOIA case", "File F-2021"]
    assert normalize_key_points(["First point", " Second point "]) == ["First point", "Second point"]


def test_load_config_selects_named_llm_profile(tmp_path):
    config_path = tmp_path / "config.yaml"
    config_path.write_text(
        "keywords: [UAP]\n"
        "llm: llm_mistral\n"
        "llm_local:\n"
        "  model: local-model\n"
        "llm_mistral:\n"
        "  base_url: https://example.test/v1\n"
        "  api_key_env: TEST_LLM_KEY\n"
        "  model: mistral-model\n"
    )

    cfg = load_config(config_path)

    assert cfg.llm.model == "mistral-model"
    assert cfg.llm.base_url == "https://example.test/v1"
    assert cfg.llm.api_key_env == "TEST_LLM_KEY"


def test_load_config_rejects_unknown_llm_profile(tmp_path):
    config_path = tmp_path / "config.yaml"
    config_path.write_text("keywords: [UAP]\nllm: llm_missing\n")

    with pytest.raises(ValueError, match="LLM profile 'llm_missing' is missing"):
        load_config(config_path)


def test_config_includes_recommended_sources():
    from pathlib import Path

    cfg = load_config(Path(__file__).parents[1] / "config.yaml")
    sources = {source.id: source for source in cfg.sources}

    assert {"geipan", "nasa-uap", "narcap", "scu", "metabunk", "nuforc"} <= sources.keys()
    assert sources["metabunk"].type == "rss"
    assert sources["nuforc"].enabled is False
    assert "PAN" in cfg.keywords


def test_source_headers_override_default_user_agent():
    from guetteur.collectors.base import Collector

    source = Source(id="war-ufo-pursue", type="html_list", headers={"User-Agent": "browser-agent"})
    collector = Collector(source, Config(defaults={"user_agent": "Guetteur/0.1"}))

    try:
        assert collector.client.headers["User-Agent"] == "browser-agent"
    finally:
        collector.client.close()


def test_war_pursue_collector_selects_requested_release(monkeypatch):
    from guetteur.collectors.war_pursue import WarPursueCollector

    class CsvResponse:
        text = (
            "Release Date,Title,Type,Description Blurb,PDF | Image Link\n"
            '1/1/26,Old UAP record,PDF,Old description,https://example.test/old.pdf\n'
            '2/1/26,Release 2 UAP record,PDF,Current description,https://example.test/current.pdf\n'
            '2/1/26,Release 2 image,IMG,Image description,https://example.test/image.jpg\n'
        )

        def raise_for_status(self):
            pass

    source = Source(
        id="war-ufo-pursue",
        type="war_pursue",
        url="https://example.test/data.csv?release=2",
    )
    collector = WarPursueCollector(source, Config(keywords=["UAP"]))
    monkeypatch.setattr(collector.client, "get", lambda url: CsvResponse())
    monkeypatch.setattr(collector, "fetch_page_text", lambda url: "Extracted document text")

    try:
        items = collector.fetch()
    finally:
        collector.client.close()

    assert len(items) == 1
    assert items[0].url == "https://example.test/current.pdf"
    assert items[0].published_at.strftime("%Y-%m-%d") == "2026-02-01"
    assert "Extracted document text" in items[0].content_text


def test_file_logging_is_created_and_reconfigured_without_duplicates(tmp_path):
    root = logging.getLogger()
    original_level = root.level
    log_dir = tmp_path / "log"
    try:
        configure_logging(log_dir)
        configure_logging(log_dir)
        logging.getLogger("guetteur.test").info("file logging works")
        for handler in root.handlers:
            if getattr(handler, "_guetteur_managed", False):
                handler.flush()
        contents = (log_dir / "guetteur.log").read_text()
        assert contents.count("file logging works") == 1
    finally:
        for handler in root.handlers[:]:
            if getattr(handler, "_guetteur_managed", False):
                root.removeHandler(handler)
                handler.close()
        root.setLevel(original_level)


def test_logging_level_can_be_set_to_debug(tmp_path):
    root = logging.getLogger()
    original_level = root.level
    try:
        configure_logging(tmp_path / "log", level=logging.DEBUG)
        assert root.level == logging.DEBUG
    finally:
        for handler in root.handlers[:]:
            if getattr(handler, "_guetteur_managed", False):
                root.removeHandler(handler)
                handler.close()
        root.setLevel(original_level)


def test_archive_and_reset(tmp_path):
    database_url = f"sqlite:///{tmp_path}/live.db"
    Session = make_session_factory(database_url)
    with Session() as s:
        document = Document(
            source_id="test", url="https://example.test/article", title="UAP report",
            content_text="A report", content_hash="abc", tags=["UAP"],
        )
        s.add(document)
        s.flush()
        s.add(Summary(
            document_id=document.id, model="test", prompt_version="v1",
            data={"summary": "Saved summary"}, relevance=7,
        ))
        s.add(SourceState(id="test", items_total=1))
        s.commit()

    archive_path = archive_and_reset(database_url, tmp_path / "archives")
    ArchivedSession = make_session_factory(f"sqlite:///{archive_path}")
    with ArchivedSession() as s:
        assert s.query(Document).count() == 1
        assert s.query(Summary).one().data == {"summary": "Saved summary"}
        assert s.query(SourceState).one().items_total == 1
    with Session() as s:
        assert s.query(Document).count() == 0
        assert s.query(Summary).count() == 0
        assert s.query(SourceState).count() == 0


def test_end_to_end(monkeypatch, tmp_path):
    monkeypatch.setattr(rss.RssCollector, "__init__", lambda self, s, c: (setattr(self, "source", s), setattr(self, "cfg", c), setattr(self, "client", SimpleNamespace(get=lambda u: FakeResp()))) and None)
    src = Source(id="t", type="rss", url="http://x/feed")
    cfg = Config(sources=[src], keywords=["UAP", "AARO"])
    S = make_session_factory(f"sqlite:///{tmp_path}/t.db")
    assert run_source(cfg, S, src) == 1
    assert run_source(cfg, S, src) == 0  # dedup
    with S() as s:
        document = s.query(Document).one()
        assert document.tags == ["UAP", "AARO"]
        assert set(document.tags) <= set(cfg.keywords)
    llm = FakeLLM()
    assert summarise_pending(cfg, S, client=llm) == 1
    assert llm.request["messages"][0]["content"] == cfg.task("summary")[0].load_prompt()
    with S() as s:
        summary = s.query(Summary).one()
        summary.data = {**summary.data, "key_points": "CIA FOIA case, File F-2021"}
        person = Entity(type="PERSON", key="luis-elizondo", name="Luis Elizondo")
        s.add(person)
        s.flush()
        s.add(Mention(document_id=1, entity_id=person.id, local_id="e1", surface="Luis Elizondo"))
        s.commit()
    c = TestClient(create_app(cfg, S))
    r = c.get("/")
    assert r.status_code == 200 and "AARO releases report" in r.text and "Cooking" not in r.text
    assert "person: Luis Elizondo" in r.text and "/entity/" in r.text
    assert "Tags:" not in r.text and "UAP" not in r.text
    detail = c.get("/doc/1")
    assert detail.status_code == 200 and "Tags:" in detail.text and "UAP" in detail.text
    assert "<th>Type</th>" in detail.text and "<td>PERSON</td>" in detail.text
    assert '<a href="/entity/1">Luis Elizondo</a>' in detail.text
    assert "<li>CIA FOIA case</li>" in detail.text and "<li>File F-2021</li>" in detail.text
    assert c.get("/health").json() == {"status": "ok"}
    deleted = c.post("/doc/1/delete", follow_redirects=False)
    assert deleted.status_code == 303 and deleted.headers["location"] == "/"
    assert c.get("/doc/1").status_code == 404
    with S() as s:
        assert s.query(Document).count() == 0


DOC = ("Former AATIP director Luis Elizondo told the Senate on 2023-07-26 that sailors on the USS Nimitz "
       "saw a tic-tac object in 2004. Lue Elizondo denied any cover-up of the program.")
EXTRACT = {
    "entities": [
        {"id": "e1", "type": "PERSON", "name": "Luis Elizondo", "aliases": ["Lue Elizondo"]},
        {"id": "e2", "type": "ORG", "name": "Senate"},
        {"id": "e3", "type": "OBSERVATION", "name": "Nimitz sighting", "attrs": {"date": "2004"}},
        {"id": "e4", "type": "BOGUS", "name": "x"},
    ],
    "relations": [
        {"subject": "e1", "predicate": "TESTIFIED_BEFORE", "object": "e2",
         "evidence": "told the Senate on 2023-07-26", "confidence": 0.9, "asserted_as": "fact"},
        {"subject": "e1", "predicate": "REPORTED", "object": "e3",
         "evidence": "invented quote that is not in the text", "confidence": 0.9},
        {"subject": "e1", "predicate": "FLEW", "object": "e3", "evidence": "tic-tac object in 2004"},
        {"subject": "e1", "predicate": "REPORTED", "object": "e9", "evidence": "tic-tac object in 2004"},
    ],
}


def _extract_cfg(tmp_path, **kw):
    return Config(llm_log=str(tmp_path / "llm.jsonl"), **kw)


@pytest.mark.parametrize("task", ["summary", "extract"])
def test_failed_documents_retry_beyond_three_attempts_without_starving_new_work(tmp_path, caplog, task):
    from datetime import datetime
    from guetteur.llm.extract import extract_pending

    S = make_session_factory(f"sqlite:///{tmp_path}/retry.db")
    cfg = _extract_cfg(tmp_path, tasks={"extract": {"min_relevance": 3}})
    with S() as s:
        failed = Document(source_id="t", url="failed", title="Failed", content_text=DOC,
                          content_hash="failed", published_at=datetime(2026, 1, 2))
        fresh = Document(source_id="t", url="fresh", title="Fresh", content_text=DOC,
                         content_hash="fresh", published_at=datetime(2026, 1, 1))
        if task == "summary":
            failed.summary_status, failed.summary_attempts = "failed", 3
        else:
            failed.extract_status, failed.extract_attempts = "failed", 3
        s.add_all([failed, fresh])
        s.flush()
        if task == "extract":
            for doc in (failed, fresh):
                s.add(Summary(document_id=doc.id, model="m", prompt_version="v1", data={}, relevance=5))
        failed_id, fresh_id = failed.id, fresh.id
        s.commit()

    llm = FakeLLM()
    if task == "extract":
        llm.chat = SimpleNamespace(completions=SimpleNamespace(create=lambda **kw: SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(EXTRACT)))])))
    run = summarise_pending if task == "summary" else extract_pending
    assert run(cfg, S, limit=1, client=llm) == 1
    with S() as s:
        assert getattr(s.get(Document, fresh_id), f"{task}_status") == "done"
        assert getattr(s.get(Document, failed_id), f"{task}_attempts") == 3

    class BrokenLLM(FakeLLM):
        def create(self, **kw):
            raise RuntimeError("model unavailable")

    with caplog.at_level(logging.WARNING):
        assert run(cfg, S, limit=1, client=BrokenLLM()) == 0
    assert f"doc {failed_id} after 3 attempts" in caplog.text
    with S() as s:
        assert getattr(s.get(Document, failed_id), f"{task}_attempts") == 4
        assert getattr(s.get(Document, failed_id), f"{task}_status") == "failed"

    assert run(cfg, S, limit=1, client=llm) == 1
    with S() as s:
        assert getattr(s.get(Document, failed_id), f"{task}_attempts") == 5
        assert getattr(s.get(Document, failed_id), f"{task}_status") == "done"


def test_extraction_validates_and_resolves(tmp_path):
    from guetteur.db import Entity, Relation
    from guetteur.llm.extract import extract_pending

    S = make_session_factory(f"sqlite:///{tmp_path}/x.db")
    with S() as s:
        s.add(Document(source_id="t", url="u1", title="T", content_text=DOC, content_hash="h1"))
        s.add(Document(source_id="t", url="u2", title="T2", content_text=DOC, content_hash="h2"))
        s.commit()
    llm = FakeLLM()
    llm.create = lambda **kw: SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(EXTRACT)))])
    llm.chat = SimpleNamespace(completions=SimpleNamespace(create=llm.create))
    assert extract_pending(_extract_cfg(tmp_path), S, client=llm) == 2
    with S() as s:
        assert s.query(Document).filter_by(extract_status="done").count() == 2
        rels = s.query(Relation).all()
        assert len(rels) == 2 and {r.predicate for r in rels} == {"TESTIFIED_BEFORE"}  # bad ones dropped
        assert s.query(Entity).filter_by(type="PERSON").count() == 1  # merged across documents
        assert s.query(Entity).filter_by(type="BOGUS").count() == 0
    assert (tmp_path / "llm.jsonl").exists()


def test_llm_verbose_logs_request_and_response(tmp_path):
    from guetteur.llm.client import LLMClient

    for verbose in (False, True):
        log = tmp_path / f"{verbose}.jsonl"
        cfg = Config(llm_log=str(log), llm_verbose=verbose)
        LLMClient(cfg, "summary", FakeLLM()).chat_json("hello", 5)
        rec = json.loads(log.read_text().splitlines()[0])
        assert rec["doc_id"] == 5 and ("request" in rec) == verbose and ("response" in rec) == verbose


def test_extract_skips_low_relevance_and_task_profiles(tmp_path):
    from guetteur.config import Endpoint, Task
    from guetteur.llm.extract import extract_pending

    cfg = Config(llm_log=str(tmp_path / "l.jsonl"), endpoints={"big": Endpoint(base_url="https://big.test/v1", api_key_env="BIG_KEY")},
                 tasks={"extract": Task(endpoint="big", model="big-model", min_relevance=5)})
    t, prof = cfg.task("extract")
    assert prof.model == "big-model" and prof.base_url == "https://big.test/v1" and t.load_prompt()
    assert cfg.task("summary")[1].model == cfg.llm.model
    S = make_session_factory(f"sqlite:///{tmp_path}/y.db")
    with S() as s:
        d = Document(source_id="t", url="u", title="T", content_text=DOC, content_hash="h")
        s.add(d)
        s.flush()
        s.add(Summary(document_id=d.id, model="m", prompt_version="v1", data={}, relevance=2))
        s.commit()
    assert extract_pending(cfg, S, client=FakeLLM()) == 0
    with S() as s:
        assert s.query(Document).one().extract_status == "skipped"


def test_migrates_old_status_column(tmp_path):
    from sqlalchemy import create_engine, text

    url = f"sqlite:///{tmp_path}/old.db"
    e = create_engine(url)
    with e.begin() as c:
        c.execute(text("CREATE TABLE document (id INTEGER PRIMARY KEY, source_id VARCHAR, url VARCHAR, title TEXT,"
                       " author VARCHAR, kind VARCHAR, published_at DATETIME, fetched_at DATETIME, content_text TEXT,"
                       " content_hash VARCHAR, tags JSON, status VARCHAR NOT NULL)"))
        c.execute(text("INSERT INTO document (source_id,url,content_hash,status) VALUES ('s','u','h','summarised')"))
    S = make_session_factory(url)
    with S() as s:
        d = s.query(Document).one()
        assert d.summary_status == "done" and d.extract_status == "pending"


def test_entity_pages_and_delete_cascade(tmp_path):
    from guetteur.db import Relation
    from guetteur.llm.extract import extract_pending

    S = make_session_factory(f"sqlite:///{tmp_path}/z.db")
    with S() as s:
        s.add(Document(source_id="t", url="u1", title="T", content_text=DOC, content_hash="h1"))
        s.commit()
    llm = FakeLLM()
    llm.chat = SimpleNamespace(completions=SimpleNamespace(create=lambda **kw: SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(EXTRACT)))])))
    extract_pending(_extract_cfg(tmp_path), S, client=llm)
    c = TestClient(create_app(Config(), S))
    assert "Luis Elizondo" in c.get("/entities?type=PERSON").text
    assert "TESTIFIED_BEFORE" in c.get("/entity/1").text
    page = c.get("/doc/1").text
    assert "TESTIFIED_BEFORE" in page and "told the Senate" in page
    assert c.get("/").status_code == 200
    assert c.post("/doc/1/delete", follow_redirects=False).status_code == 303
    with S() as s:
        assert s.query(Relation).count() == 0


def test_document_entities_show_article_count_sorted_descending(tmp_path):
    S = make_session_factory(f"sqlite:///{tmp_path}/entity-counts.db")
    with S() as s:
        documents = [
            Document(source_id="t", url=f"u{i}", title=f"T{i}", content_text="", content_hash=f"h{i}",
                     extract_status="done")
            for i in range(1, 4)
        ]
        frequent = Entity(type="PERSON", key="frequent", name="Frequent")
        less_frequent = Entity(type="PERSON", key="less", name="Less frequent")
        s.add_all([*documents, frequent, less_frequent])
        s.flush()
        s.add_all([
            Mention(document_id=documents[0].id, entity_id=frequent.id, local_id="a", surface="Frequent"),
            Mention(document_id=documents[1].id, entity_id=frequent.id, local_id="a", surface="Frequent"),
            Mention(document_id=documents[2].id, entity_id=frequent.id, local_id="a", surface="Frequent"),
            Mention(document_id=documents[0].id, entity_id=less_frequent.id, local_id="b", surface="Less frequent"),
        ])
        s.commit()

    page = TestClient(create_app(Config(), S)).get("/doc/1").text
    assert page.index("Frequent</a>") < page.index("Less frequent</a>")
    assert "<th>Articles</th>" in page
    assert "<td>3</td>" in page and "<td>1</td>" in page


def test_mainpage_article_entities_sorted_by_mention_count(tmp_path):
    S = make_session_factory(f"sqlite:///{tmp_path}/article-entity-order.db")
    with S() as s:
        document = Document(source_id="t", url="u", title="Article",
                            content_text="Often mentioned. Often mentioned again. Often mentioned once more. Rarely mentioned.",
                            content_hash="h")
        frequent = Entity(type="PERSON", key="frequent", name="Often mentioned")
        infrequent = Entity(type="PERSON", key="infrequent", name="Rarely mentioned")
        s.add_all([document, frequent, infrequent])
        s.flush()
        s.add_all([
            Mention(document_id=document.id, entity_id=frequent.id, local_id="a1", surface=frequent.name),
            Mention(document_id=document.id, entity_id=infrequent.id, local_id="b1", surface=infrequent.name),
        ])
        s.commit()

    page = TestClient(create_app(Config(), S)).get("/").text
    assert page.index("Often mentioned") < page.index("Rarely mentioned")


def test_mainpage_respects_configured_result_limit(tmp_path):
    from guetteur.config import Web

    S = make_session_factory(f"sqlite:///{tmp_path}/main-page-limit.db")
    with S() as s:
        s.add_all([
            Document(source_id="t", url=f"u{i}", title=f"Article {i}",
                     content_text="", content_hash=f"h{i}")
            for i in range(1, 5)
        ])
        s.commit()

    response = TestClient(create_app(Config(web=Web(main_page_limit=2)), S)).get("/")
    assert response.status_code == 200
    assert response.text.count('class="card"') == 2
    client = TestClient(create_app(Config(web=Web(main_page_limit=2)), S))
    page_two = client.get("/?page=2")
    assert page_two.text.count('class="card"') == 2
    assert "Page 2 of 2" in page_two.text
    assert 'rel="prev" href="/?page=1&amp;hours=0"' in page_two.text
    assert "rel=\"next\"" not in page_two.text


def test_article_source_filter_uses_stored_sources(tmp_path):
    from bs4 import BeautifulSoup

    S = make_session_factory(f"sqlite:///{tmp_path}/sources.db")
    with S() as s:
        s.add_all([
            Document(source_id="removed-source", url="https://example.test/old", title="Old article",
                     content_text="Old content", content_hash="old", tags=[]),
            Document(source_id="removed-source", url="https://example.test/old2", title="Another old article",
                     content_text="Old content", content_hash="old2", tags=[]),
            Document(source_id="library", url="https://example.test/library", title="Library article",
                     content_text="Library content", content_hash="library", tags=[]),
        ])
        s.commit()
    cfg = Config(sources=[Source(id="configured-empty", type="rss", url="https://example.test/feed")])
    client = TestClient(create_app(cfg, S))
    page = client.get("/", params={"source": "removed-source"})
    assert page.status_code == 200
    options = BeautifulSoup(page.text, "html.parser").select('select[name="source"] option')
    assert [option.get_text(strip=True) for option in options] == ["all sources", "library", "removed-source"]
    assert options[-1].has_attr("selected")
    assert "Old article" in page.text and "Library article" not in page.text


def test_source_status_has_dedicated_page(tmp_path):
    S = make_session_factory(f"sqlite:///{tmp_path}/source-status.db")
    with S() as s:
        s.add(SourceState(id="feed", items_total=3))
        s.commit()

    client = TestClient(create_app(Config(), S))
    article_page = client.get("/")
    status_page = client.get("/sources")
    assert article_page.status_code == status_page.status_code == 200
    assert "feed" not in article_page.text
    assert "feed" in status_page.text and "3" in status_page.text


def test_slow_sql_queries_are_logged_at_info_without_parameters(tmp_path, caplog, monkeypatch):
    import guetteur.db as database
    from sqlalchemy import text

    S = make_session_factory(f"sqlite:///{tmp_path}/slow-query.db")
    ticks = iter([10.0, 12.5])
    monkeypatch.setattr(database, "perf_counter", lambda: next(ticks))

    with caplog.at_level(logging.INFO, logger="guetteur.db"):
        with S() as s:
            s.execute(text("SELECT :secret_value"), {"secret_value": "do-not-log"}).all()

    assert "slow SQL query (2.500s)" in caplog.text
    assert "SELECT ?" in caplog.text
    assert "do-not-log" not in caplog.text


def test_sample_config_tasks_use_separate_prompts():
    from pathlib import Path

    cfg = load_config(Path(__file__).parents[1] / "config.yaml")
    (st, sp), (et, ep) = cfg.task("summary"), cfg.task("extract")
    assert sp.base_url and ep.base_url and sp.model and ep.model
    assert st.load_prompt() != et.load_prompt() and "entities" in et.load_prompt()


def test_view_selector_and_two_column_layout(tmp_path):
    S = make_session_factory(f"sqlite:///{tmp_path}/v.db")
    c = TestClient(create_app(Config(), S))
    home, ents = c.get("/"), c.get("/entities?predicate=WITNESSED")
    assert home.status_code == 200 and 'class="grid"' in home.text
    assert 'class="help-link"' in home.text and 'class="help-mark"' in home.text
    assert '<option value="/" selected>' in home.text and '<option value="/entities" >' in home.text
    assert ents.status_code == 200 and '<option value="/entities" selected>' in ents.text
    assert "Top 25 relations" in ents.text and "No relations yet." in ents.text


def test_status_endpoint_checks_database_and_records_client_ip(tmp_path):
    from guetteur.db import StatusCheck

    S = make_session_factory(f"sqlite:///{tmp_path}/status.db")
    with S() as s:
        document = Document(source_id="t", url="u", title="T", content_text="x", content_hash="h",
                            extract_status="done", extract_model="ministral-8b-2512",
                            extract_prompt_version="v1")
        s.add(document)
        s.flush()
        s.add(Summary(document_id=document.id, model="ministral-8b-2512", prompt_version="v2",
                      data={"summary": "S"}, relevance=5))
        s.commit()
    response = TestClient(create_app(Config(), S)).get("/status")

    assert response.status_code == 200
    assert response.json()["database"] == "ok"
    assert response.json()["counts"]["documents"] == 1
    assert response.json()["model_versions"]["summary"] == [
        {"model": "ministral-8b-2512", "version": "v2", "count": 1}
    ]
    assert response.json()["model_versions"]["extraction"] == [
        {"model": "ministral-8b-2512", "version": "v1", "count": 1}
    ]
    articles = TestClient(create_app(Config(), S)).get("/")
    assert "ministral-8b-2512 / v2 (1)" in articles.text
    assert "ministral-8b-2512 / v1 (1)" in articles.text
    with S() as s:
        check = s.query(StatusCheck).one()
        assert check.client_ip == "testclient"
        assert check.checked_at is not None


def test_status_command_queries_configured_web_endpoint(tmp_path, monkeypatch):
    import httpx
    from typer.testing import CliRunner
    from guetteur.cli import app

    config_path = tmp_path / "config.yaml"
    config_path.write_text(f"storage:\n  url: sqlite:///{tmp_path / 'status.db'}\nweb:\n  host: 127.0.0.1\n  port: 8123\n")
    requested = []

    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return {"status": "ok", "counts": {"documents": 3}, "summary": {"done": 2}, "extraction": {"done": 1},
                    "model_versions": {"summary": [{"model": "ministral-8b-2512", "version": "v2", "count": 2}],
                                       "extraction": [{"model": "ministral-8b-2512", "version": "v1", "count": 1}]}}

    monkeypatch.setattr(httpx, "get", lambda url, timeout: requested.append((str(url), timeout)) or Response())
    result = CliRunner().invoke(app, ["status", "-c", str(config_path)])

    assert result.exit_code == 0, result.output
    assert requested == [("http://127.0.0.1:8123/status", 5)]
    assert "3 documents" in result.output and "summary: done=2" in result.output
    assert "summary models: ministral-8b-2512 / v2=2" in result.output
    assert "extraction models: ministral-8b-2512 / v1=1" in result.output


def test_graph_api_and_page(tmp_path):
    from guetteur.db import Entity, Mention, Relation

    S = make_session_factory(f"sqlite:///{tmp_path}/g.db")
    with S() as s:
        d = Document(source_id="t", url="u", title="T", content_text="x", content_hash="h",
                     extract_status="done")
        s.add(d)
        a, b, c3 = (Entity(type=t, key=k, name=k.title()) for t, k in
                    [("PERSON", "ann"), ("ORG", "senate"), ("LOCATION", "paris")])
        s.add_all([a, b, c3])
        s.flush()
        s.add(Mention(document_id=d.id, entity_id=a.id, local_id="e1", surface="Ann"))
        for pred, tgt, kind in [("TESTIFIED_BEFORE", b, "fact"), ("DENIES", b, "denial"), ("WITNESSED", c3, "claim")]:
            s.add(Relation(document_id=d.id, subject_id=a.id, predicate=pred, object_id=tgt.id,
                           evidence="quote text", confidence=.8, asserted_as=kind))
        s.commit()
    c = TestClient(create_app(Config(), S))
    g = c.get("/api/graph").json()
    assert len(g["nodes"]) == 3 and len(g["edges"]) == 3
    by = {e["data"]["label"]: e["data"] for e in g["edges"]}
    assert by["DENIES"]["asserted_as"] == "denial" and by["WITNESSED"]["evidence"][0]["doc"] == 1
    assert {n["data"]["label"] for n in c.get("/api/graph?predicate=WITNESSED").json()["nodes"]} == {"Ann", "Paris"}
    assert len(c.get("/api/graph?entity=2&depth=1").json()["nodes"]) == 2  # Senate + Ann
    assert len(c.get("/api/graph?doc=1").json()["edges"]) == 3
    assert c.get("/api/graph?type=ORG").json()["nodes"][0]["data"]["label"] == "Senate"
    assert c.get("/api/graph?entity=999").json()["nodes"] == []
    page = c.get("/graph?entity=1")
    assert page.status_code == 200 and "cytoscape.min.js" in page.text and '<option value="/graph" selected>' in page.text
    assert c.get("/static/cytoscape.min.js").status_code == 200
    assert "Open in graph" in c.get("/entity/1").text and "view as graph" in c.get("/doc/1").text


def test_extract_now_button(tmp_path):
    from guetteur.db import Relation

    S = make_session_factory(f"sqlite:///{tmp_path}/b.db")
    with S() as s:
        s.add(Document(source_id="t", url="u", title="T", content_text=DOC, content_hash="h"))
        s.commit()
    llm = FakeLLM()
    llm.chat = SimpleNamespace(completions=SimpleNamespace(create=lambda **kw: SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(EXTRACT)))])))
    import guetteur.web.app as webapp
    from guetteur.llm.extract import extract_by_id
    orig = webapp.extract_by_id
    webapp.extract_by_id = lambda cfg, Session, doc_id: extract_by_id(cfg, Session, doc_id, client=llm)
    try:
        cfg = _extract_cfg(tmp_path)
        c = TestClient(create_app(cfg, S))
        assert "Extract now" in c.get("/doc/1").text
        r = c.post("/doc/1/extract", follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/doc/1"
        page = c.get("/doc/1").text
        assert "Luis Elizondo" in page and "TESTIFIED_BEFORE" in page and "Re-extract" in page
        assert c.post("/doc/99/extract").status_code == 404
    finally:
        webapp.extract_by_id = orig


def test_queries_avoid_postgres_json_comparisons(tmp_path):
    """Postgres cannot DISTINCT/GROUP BY json columns; capture every statement and compile it for Postgres."""
    from sqlalchemy import event
    from sqlalchemy.dialects import postgresql
    from guetteur.db import Entity, Mention

    S = make_session_factory(f"sqlite:///{tmp_path}/p.db")
    with S() as s:
        d = Document(source_id="t", url="u", title="T", content_text="x", content_hash="h", extract_status="done")
        e = Entity(type="PERSON", key="a", name="A")
        s.add_all([d, e])
        s.flush()
        s.add(Mention(document_id=d.id, entity_id=e.id, local_id="e1", surface="A"))
        s.commit()
    seen = []
    engine = S.kw["bind"]
    event.listen(engine, "before_cursor_execute", lambda c, cur, stmt, *a: seen.append(stmt))
    c = TestClient(create_app(Config(), S))
    for url in ["/", "/entities", "/entity/1", "/doc/1", "/graph", "/api/graph", "/api/graph?entity=1&depth=2"]:
        assert c.get(url).status_code == 200, url
    for stmt in seen:
        up = stmt.upper()
        assert "SELECT DISTINCT" not in up or "DOCUMENT.TAGS" not in up, stmt


def test_savedb_exports_without_modifying_source(tmp_path):
    from typer.testing import CliRunner
    from guetteur.cli import app
    from guetteur.db import Entity, export_to_sqlite

    url = f"sqlite:///{tmp_path}/live.db"
    S = make_session_factory(url)
    with S() as s:
        d = Document(source_id="t", url="u", title="T", content_text="x", content_hash="h", tags=["UAP"])
        s.add_all([d, Entity(type="PERSON", key="a", name="A")])
        s.flush()
        s.add(Summary(document_id=d.id, model="m", prompt_version="v1", data={"summary": "S"}, relevance=5))
        s.commit()
    out = export_to_sqlite(url, tmp_path / "out" / "copy.sqlite3")
    E = make_session_factory(f"sqlite:///{out}")
    with E() as s:
        assert s.query(Document).one().tags == ["UAP"] and s.query(Summary).one().relevance == 5
        assert s.query(Entity).count() == 1
    with S() as s:
        assert s.query(Document).count() == 1  # source untouched
    with pytest.raises(FileExistsError):
        export_to_sqlite(url, out)
    with pytest.raises(ValueError):
        export_to_sqlite(url, tmp_path / "live.db")
    cfg = tmp_path / "c.yaml"
    cfg.write_text(f"storage: {{url: '{url}'}}\n")
    res = CliRunner().invoke(app, ["savedb", "-c", str(cfg), "--dir", str(tmp_path / "ex")])
    assert res.exit_code == 0 and "Exported database to" in res.output and len(list((tmp_path / "ex").glob("*.sqlite3"))) == 1


def test_digest_sorting(tmp_path):
    from datetime import datetime, timedelta, timezone
    import re

    S = make_session_factory(f"sqlite:///{tmp_path}/s.db")
    now = datetime.now(timezone.utc)
    with S() as s:
        for i, (title, rel, age) in enumerate([("old-high", 9, 5), ("new-low", 1, 1), ("mid-mid", 5, 3), ("new-unscored", None, 0)]):
            d = Document(source_id="t", url=f"u{i}", title=title, content_text="x", content_hash=str(i),
                         published_at=now - timedelta(hours=age), summary_status="done" if rel is not None else "pending")
            s.add(d)
            s.flush()
            if rel is not None:
                s.add(Summary(document_id=d.id, model="m", prompt_version="v1", data={"summary": "s"}, relevance=rel))
        s.commit()
    c = TestClient(create_app(Config(), S))
    order = lambda url: re.findall(r"(old-high|new-low|mid-mid|new-unscored)</b>", c.get(url).text)
    assert order("/") == ["new-unscored", "new-low", "mid-mid", "old-high"]
    assert order("/?sort=relevance") == ["old-high", "mid-mid", "new-low", "new-unscored"]
    assert order("/?sort=latest") == ["new-unscored", "new-low", "mid-mid", "old-high"]
    assert order("/?sort=bogus") == order("/?sort=relevance")
    assert '<option value="latest" selected>' in c.get("/?sort=latest").text
    assert order("/?sort=published") == ["new-unscored", "new-low", "mid-mid", "old-high"]
    with S() as s:  # fetch order differs from publication order; one document has no publication date
        for title, h in (("old-high", 0), ("mid-mid", 1), ("new-low", 2), ("new-unscored", 3)):
            d = s.query(Document).filter_by(title=title).one()
            d.fetched_at = now - timedelta(hours=h)
        s.query(Document).filter_by(title="new-low").one().published_at = None
        s.commit()
    assert order("/?sort=fetched") == ["old-high", "mid-mid", "new-low", "new-unscored"]
    assert order("/?sort=published") == ["new-unscored", "mid-mid", "old-high", "new-low"]
    assert '<option value="fetched" selected>' in c.get("/?sort=fetched").text
    with S() as s:
        s.query(Document).filter_by(title="old-high").one().fetched_at = now - timedelta(hours=1000)
        s.commit()
    all_time = c.get("/")
    recent = c.get("/?hours=72")
    assert "old-high" in order("/")
    assert "old-high" not in order("/?hours=72")
    assert '<option value="0" selected>any time</option>' in all_time.text


def test_restoredb_roundtrip_and_guards(tmp_path):
    from typer.testing import CliRunner
    from guetteur.cli import app
    from guetteur.db import Entity, Mention, Relation, export_to_sqlite, restore_from_sqlite

    src_url = f"sqlite:///{tmp_path}/src.db"
    S = make_session_factory(src_url)
    with S() as s:
        d = Document(source_id="t", url="u", title="T", content_text=DOC, content_hash="h", tags=["UAP"],
                     extract_status="done", published_at=__import__("datetime").datetime(2026, 1, 2, 3, 4, tzinfo=__import__("datetime").timezone.utc))
        a, b = Entity(type="PERSON", key="a", name="A", aliases=["x"]), Entity(type="ORG", key="b", name="B")
        s.add_all([d, a, b])
        s.flush()
        s.add_all([Summary(document_id=d.id, model="m", prompt_version="v1", data={"summary": "S"}, relevance=6),
                   Mention(document_id=d.id, entity_id=a.id, local_id="e1", surface="A"),
                   Relation(document_id=d.id, subject_id=a.id, predicate="WORKS_FOR", object_id=b.id, evidence="ev"),
                   SourceState(id="t", items_total=3)])
        s.commit()
    dump = export_to_sqlite(src_url, tmp_path / "dump.sqlite3")

    dst_url = f"sqlite:///{tmp_path}/dst.db"
    D = make_session_factory(dst_url)
    counts = restore_from_sqlite(dst_url, dump)
    assert counts["document"] == 1 and counts["relation"] == 1 and counts["entity"] == 2
    with D() as s:
        d = s.query(Document).one()
        assert d.tags == ["UAP"] and d.extract_status == "done" and d.published_at.year == 2026
        assert s.query(Summary).one().relevance == 6 and s.query(Entity).filter_by(key="a").one().aliases == ["x"]
        assert s.query(Relation).one().predicate == "WORKS_FOR" and s.query(SourceState).one().items_total == 3

    with pytest.raises(ValueError, match="not empty"):
        restore_from_sqlite(dst_url, dump)
    with D() as s:
        s.add(Document(source_id="t", url="extra", title="E", content_text="x", content_hash="e"))
        s.commit()
    assert restore_from_sqlite(dst_url, dump, replace=True)["document"] == 1
    with D() as s:
        assert s.query(Document).count() == 1  # replaced, extra row gone

    with pytest.raises(FileNotFoundError):
        restore_from_sqlite(dst_url, tmp_path / "nope.sqlite3")
    junk = tmp_path / "junk.sqlite3"
    junk.write_bytes(b"")
    with pytest.raises(ValueError, match="does not look like"):
        restore_from_sqlite(dst_url, junk)
    with pytest.raises(ValueError, match="must differ"):
        restore_from_sqlite(dst_url, tmp_path / "dst.db", replace=True)

    cfg = tmp_path / "c.yaml"
    cfg.write_text(f"storage: {{url: '{dst_url}'}}\n")
    r = CliRunner()
    bad = r.invoke(app, ["restoredb", str(dump), "-c", str(cfg)])
    assert bad.exit_code == 1 and "not empty" in bad.output
    declined = r.invoke(app, ["restoredb", str(dump), "-c", str(cfg), "--replace"], input="n\n")
    assert declined.exit_code != 0
    ok = r.invoke(app, ["restoredb", str(dump), "-c", str(cfg), "--replace", "-y"])
    assert ok.exit_code == 0 and "1 document" in ok.output


def test_add_is_a_creates_relations_from_longer_to_contained_entity(tmp_path):
    from typer.testing import CliRunner
    from guetteur.cli import app

    db_url = f"sqlite:///{tmp_path}/is-a.db"
    S = make_session_factory(db_url)
    with S() as s:
        document = Document(source_id="t", url="u", title="T", content_text="", content_hash="h")
        encelade = Entity(type="LOCATION", key="encelade", name="Encelade")
        surface = Entity(type="LOCATION", key="encelade-surface", name="Encelade surface")
        unrelated = Entity(type="OBJECT", key="surface", name="Surface")
        s.add_all([document, encelade, surface, unrelated])
        s.flush()
        s.add_all([
            Mention(document_id=document.id, entity_id=encelade.id, local_id="a", surface=encelade.name),
            Mention(document_id=document.id, entity_id=surface.id, local_id="b", surface=surface.name),
        ])
        s.commit()
    config_path = tmp_path / "config.yaml"
    config_path.write_text(f"storage: {{url: '{db_url}'}}\n")
    runner = CliRunner()

    completed = runner.invoke(app, ["add_is_a", "-c", str(config_path)])
    assert completed.exit_code == 0 and "Added 2 IS_A relations." in completed.output
    with S() as s:
        relations = s.query(Relation).filter_by(predicate="IS_A").all()
        assert {(relation.subject.name, relation.object.name) for relation in relations} == {
            ("Encelade surface", "Encelade"),
            ("Encelade surface", "Surface"),
        }
        assert all(relation.document_id == document.id for relation in relations)

    rerun = runner.invoke(app, ["add_is_a", "-c", str(config_path)])
    assert rerun.exit_code == 0 and "Added 0 IS_A relations." in rerun.output


def test_recalculate_entity_rebuilds_from_mentions_and_remaps_relations(tmp_path):
    from typer.testing import CliRunner
    from guetteur.cli import app

    db_url = f"sqlite:///{tmp_path}/recalculate.db"
    S = make_session_factory(db_url)
    with S() as s:
        document = Document(source_id="t", url="u", title="T", content_text="", content_hash="h")
        fused = Entity(type="OBSERVATION", key="old-key", name="Ariel School UFO sighting (1994)",
                       aliases=["Ariel School UFO sighting"])
        witness = Entity(type="PERSON", key="witness", name="Witness", aliases=["The Witness"])
        s.add_all([document, fused, witness])
        s.flush()
        s.add_all([
            Mention(document_id=document.id, entity_id=fused.id, local_id="a", surface="Ariel School UFO sighting"),
            Mention(document_id=document.id, entity_id=fused.id, local_id="b", surface="Ariel School UFO sighting (1994)"),
                Mention(document_id=document.id, entity_id=witness.id, local_id="c", surface="Witness",
                    attrs={"role": "pilot"}),
            Relation(document_id=document.id, subject_id=fused.id, predicate="REPORTED",
                     object_id=witness.id, evidence="Ariel School UFO sighting (1994) was reported by Witness."),
        ])
        s.commit()

    config_path = tmp_path / "config.yaml"
    config_path.write_text(f"storage: {{url: '{db_url}'}}\n")
    result = CliRunner().invoke(app, ["recalculate-entity", "-c", str(config_path), "--yes"])
    assert result.exit_code == 0, result.output
    assert "2 -> 3 entities" in result.output

    with S() as s:
        entities = s.query(Entity).order_by(Entity.type, Entity.name).all()
        assert all(not entity.aliases for entity in entities)
        assert {entity.name for entity in entities} == {
            "Ariel School UFO sighting",
            "Ariel School UFO sighting (1994)",
            "Witness",
        }
        assert next(entity for entity in entities if entity.name == "Witness").attrs == {"role": "pilot"}
        relation = s.query(Relation).one()
        assert relation.subject.name == "Ariel School UFO sighting (1994)"
        assert relation.object.name == "Witness"


def test_import_library(tmp_path, monkeypatch):
    import guetteur.library as lib
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "one.yaml").write_text(
        "title: Phoenix Lights\nkind: wikipedia\nurl: https://en.wikipedia.org/wiki/Phoenix_Lights\n")
    (tmp_path / "documents.yaml").write_text(
        "documents:\n  - {title: Cometa, kind: official, author: COMETA, url: 'https://x/c.pdf', published_at: 1999-07-01}\n"
        "  - {title: Broken, kind: official, url: 'https://x/broken'}\n")
    cfg = Config(storage={"url": f"sqlite:///{tmp_path}/t.db"}, keywords=["UFO"], library=["documents.yaml", "docs"],
                 base_dir=tmp_path)
    calls = []

    def fake_fetch(_cfg, url):
        calls.append(url)
        if "broken" in url:
            raise RuntimeError("boom")
        return f"UFO text for {url} " * 30
    monkeypatch.setattr(lib, "fetch_text", fake_fetch)
    S = make_session_factory(cfg.storage.url)

    res = lib.import_library(cfg, S)
    assert res["new"] == 2 and len(res["failed"]) == 1 and res["failed"][0][0] == "https://x/broken"
    with S() as s:
        d = s.query(Document).filter_by(title="Cometa").one()
        assert d.source_id == "library" and d.kind == "official" and d.author == "COMETA"
        assert d.published_at.year == 1999 and d.tags == ["UFO"]
        assert s.query(Document).filter_by(kind="wikipedia").one().author is None

    calls.clear()
    (tmp_path / "documents.yaml").write_text(
        "- {title: Cometa EN, kind: official, author: COMETA, url: 'https://x/c.pdf'}\n")
    res = lib.import_library(cfg, S)
    assert (res["new"], res["updated"], res["unchanged"]) == (0, 1, 1) and calls == []
    with S() as s:
        assert s.query(Document).filter_by(title="Cometa EN").count() == 1
    assert lib.import_library(cfg, S, refresh=True)["new"] == 0

    (tmp_path / "bad.yaml").write_text("- {title: T, kind: this-kind-is-way-too-long-here, url: 'https://x'}\n")
    assert lib.import_library(cfg, S, [tmp_path / "bad.yaml"])["failed"]
    (tmp_path / "bad2.yaml").write_text("- {title: T, kind: k, url: 'ftp://x'}\n")
    assert lib.import_library(cfg, S, [tmp_path / "bad2.yaml"])["failed"]


@pytest.mark.parametrize("refresh", [False, True])
def test_import_library_source_and_kind(tmp_path, monkeypatch, refresh):
    import guetteur.library as lib

    documents = tmp_path / "documents.yaml"
    documents.write_text(
        "documents:\n"
        "  - {title: First, kind: web, url: 'https://x/first'}\n"
        "  - {title: Second, source: archive, kind: report, url: 'https://x/second'}\n"
    )
    cfg = Config(storage={"url": f"sqlite:///{tmp_path}/t.db"}, base_dir=tmp_path)
    calls = []

    def fake_fetch(_cfg, url):
        calls.append(url)
        return "Text for " + url

    monkeypatch.setattr(lib, "fetch_text", fake_fetch)
    Session = make_session_factory(cfg.storage.url)
    assert lib.import_library(cfg, Session)["new"] == 2
    with Session() as s:
        assert [(d.source_id, d.kind) for d in s.query(Document).order_by(Document.url)] == [
            ("library", "web"), ("archive", "report")]
        assert s.get(SourceState, "library").items_total == 1
        assert s.get(SourceState, "archive").items_total == 1

    documents.write_text(
        "- {title: First, source: archive, kind: official, url: 'https://x/first'}\n")
    calls.clear()
    result = lib.import_library(cfg, Session, refresh=refresh)
    assert (result["new"], result["updated"], result["unchanged"]) == (0, 1, 0)
    assert calls == (["https://x/first"] if refresh else [])
    with Session() as s:
        doc = s.query(Document).filter_by(url="https://x/first").one()
        assert (doc.source_id, doc.kind) == ("archive", "official")
        assert s.get(SourceState, "library").items_total == 0
        assert s.get(SourceState, "archive").items_total == 2
    assert lib.import_library(cfg, Session, refresh=refresh)["unchanged"] == 1


def test_import_library_refresh_reassigns_all_versions(tmp_path, monkeypatch):
    import guetteur.library as lib

    documents = tmp_path / "documents.yaml"
    documents.write_text("- {title: Report, kind: web, url: 'https://x/report'}\n")
    cfg = Config(storage={"url": f"sqlite:///{tmp_path}/t.db"}, base_dir=tmp_path)
    Session = make_session_factory(cfg.storage.url)
    texts = iter(["first version", "second version", "third version"])
    monkeypatch.setattr(lib, "fetch_text", lambda _cfg, url: next(texts))
    assert lib.import_library(cfg, Session)["new"] == 1
    assert lib.import_library(cfg, Session, refresh=True)["new"] == 1

    documents.write_text("- {title: Report, source: archive, kind: report, url: 'https://x/report'}\n")
    assert lib.import_library(cfg, Session, refresh=True)["new"] == 1
    with Session() as s:
        assert [(d.source_id, d.kind) for d in s.query(Document).all()] == [("archive", "report")] * 3
        assert s.get(SourceState, "library").items_total == 0
        assert s.get(SourceState, "archive").items_total == 3


def test_import_library_tracks_failures_per_source(tmp_path, monkeypatch):
    import guetteur.library as lib

    documents = tmp_path / "documents.yaml"
    documents.write_text(
        "- {title: Good, source: good, kind: web, url: 'https://x/good'}\n"
        "- {title: Bad, source: bad, kind: web, url: 'https://x/bad'}\n")
    cfg = Config(storage={"url": f"sqlite:///{tmp_path}/t.db"}, base_dir=tmp_path)
    Session = make_session_factory(cfg.storage.url)

    def fake_fetch(_cfg, url):
        if url.endswith("/bad"):
            raise ValueError("fetch failed")
        return "Text"

    monkeypatch.setattr(lib, "fetch_text", fake_fetch)
    result = lib.import_library(cfg, Session)
    assert result["new"] == 1 and len(result["failed"]) == 1
    with Session() as s:
        assert s.get(SourceState, "good").last_status == "ok"
        assert s.get(SourceState, "bad").last_status == "error"
        assert "fetch failed" in s.get(SourceState, "bad").last_error


@pytest.mark.parametrize("source", ["", "  ", "x" * 101])
def test_import_library_rejects_invalid_source(source):
    import guetteur.library as lib

    with pytest.raises(ValueError):
        lib.LibraryEntry(title="Invalid source", kind="web", url="https://x", source=source)


def test_library_imports_local_pdf_file_urls(tmp_path, monkeypatch):
    import guetteur.library as lib

    pdf_path = tmp_path / "local report.pdf"
    pdf_path.write_bytes(b"%PDF-test")
    monkeypatch.setattr(lib, "pdf_text", lambda content: "Extracted local PDF text")

    entry = lib.LibraryEntry(title="Local report", kind="report", url=pdf_path.as_uri())

    assert lib.fetch_text(Config(), entry.url) == "Extracted local PDF text"
    with pytest.raises(ValueError, match="local file:// URL"):
        lib.LibraryEntry(title="Remote file", kind="report", url="file://example.test/report.pdf")


def test_response_format_fallback(tmp_path):
    from openai import BadRequestError
    import httpx
    from guetteur.llm.client import LLMClient

    class Strict(FakeLLM):
        def create(self, **kw):
            fmt = kw.get("response_format")
            self.seen = getattr(self, "seen", []) + [fmt and fmt["type"]]
            if fmt and fmt["type"] == "json_object":
                req = httpx.Request("POST", "http://x")
                raise BadRequestError("'response_format.type' must be 'json_schema' or 'text'",
                                      response=httpx.Response(400, request=req), body=None)
            return super().create(**kw)

    (tmp_path / "p.md").write_text("sys")
    cfg = Config(tasks={"summary": {"prompt": str(tmp_path / "p.md")}}, base_dir=tmp_path)
    fake = Strict()
    llm = LLMClient(cfg, "summary", fake)
    assert "summary" in llm.chat_json("hi")
    llm.chat_json("again")
    assert fake.seen == ["json_object", "json_schema", "json_schema"]


def test_strangeness_stored_sorted_and_migrated(tmp_path):
    from sqlalchemy import create_engine, inspect, text
    url = f"sqlite:///{tmp_path}/old.db"
    S = make_session_factory(url)
    with S() as s:
        s.add(Document(source_id="t", url="u", title="Doc", content_text="UAP " * 50, content_hash="h"))
        s.commit()
    assert summarise_pending(Config(), S, client=FakeLLM()) == 1
    with S() as s:
        sm = s.query(Summary).one()
        assert sm.strangeness == 10 and sm.data["strangeness"] == 10  # clamped from "15"

    # old database without the column gets it added; existing rows stay NULL
    eng = create_engine(url)
    with eng.begin() as c:
        c.execute(text("DROP INDEX ix_summary_strangeness"))
        c.execute(text("ALTER TABLE summary DROP COLUMN strangeness"))
    S = make_session_factory(url)
    assert "strangeness" in {c["name"] for c in inspect(eng).get_columns("summary")}
    with S() as s:
        assert s.query(Summary).one().strangeness is None
        for i, (title, rel, strange) in enumerate([("calm", 9, 0), ("weird", 2, 9), ("unscored", 5, None)]):
            d = Document(source_id="t", url=f"x{i}", title=title, content_text="x", content_hash=f"x{i}")
            s.add(d)
            s.flush()
            s.add(Summary(document_id=d.id, model="m", prompt_version="v1", data={"summary": "s"},
                          relevance=rel, strangeness=strange))
        s.commit()
    import re
    c = TestClient(create_app(Config(), S))
    order = lambda u: re.findall(r"(calm|weird|unscored)</b>", c.get(u).text)
    assert order("/?sort=strangeness") == ["weird", "calm", "unscored"]
    assert order("/?min_strangeness=5") == ["weird"]
    assert "Strangeness" in c.get("/").text and ">9</strong>" in c.get("/").text
    assert '<option value="strangeness" selected>' in c.get("/?sort=strangeness").text


def test_resummarise_from_doc_page(tmp_path):
    S = make_session_factory(f"sqlite:///{tmp_path}/r.db")
    with S() as s:
        s.add(Document(source_id="t", url="u", title="Doc", content_text="UAP " * 50, content_hash="h"))
        s.commit()
    cfg = Config()
    c = TestClient(create_app(cfg, S))
    assert "Summarise now" in c.get("/doc/1").text
    assert summarise_pending(cfg, S, client=FakeLLM()) == 1
    assert "Re-summarise" in c.get("/doc/1").text

    import guetteur.web.app as webapp
    from guetteur.llm.summarise import summarise_by_id
    class Better(FakeLLM):
        def create(self, **kw):
            r = super().create(**kw)
            r.choices[0].message.content = json.dumps({"summary": "NEW", "relevance": 3, "strangeness": 7})
            return r
    assert summarise_by_id(cfg, S, 1, client=Better())
    with S() as s:
        sm = s.query(Summary).one()
        assert (sm.data["summary"], sm.relevance, sm.strangeness) == ("NEW", 3, 7)

    class Broken(FakeLLM):
        def create(self, **kw):
            r = super().create(**kw)
            r.choices[0].message.content = "not json"
            return r
    assert not summarise_by_id(cfg, S, 1, client=Broken())
    with S() as s:
        assert s.query(Summary).one().data["summary"] == "NEW" and s.get(Document, 1).summary_status == "done"
    with pytest.raises(KeyError):
        summarise_by_id(cfg, S, 99, client=Better())
    assert c.post("/doc/99/summarise", follow_redirects=False).status_code == 404


def test_digest_card_scores_tags_and_entity_limit(tmp_path):
    S = make_session_factory(f"sqlite:///{tmp_path}/cards.db")
    with S() as s:
        d = Document(source_id="test", url="https://example.test", title="UAP report",
                     content_text="UAP report", content_hash="card", tags=["keyword-tag"])
        s.add(d)
        s.flush()
        s.add(Summary(document_id=d.id, model="m", prompt_version="v1",
                      data={"summary": "Summary text", "topics": ["topic-tag"]},
                      relevance=8, strangeness=4))
        for i in range(12):
            entity = Entity(type="PERSON", key=f"person-{i:02}", name=f"Person {i:02}")
            s.add(entity)
            s.flush()
            s.add(Mention(document_id=d.id, entity_id=entity.id, local_id=f"e{i}",
                          surface=entity.name))
        s.commit()

    response = TestClient(create_app(Config(), S)).get("/")
    assert response.status_code == 200
    assert "Relevance" in response.text and "Strangeness" in response.text
    assert "👽" in response.text and "article-scores" in response.text
    assert "keyword-tag" not in response.text and "topic-tag" not in response.text
    assert response.text.count("/entity/") == 10
    assert "and 2 more" in response.text


def test_export_website_cli_writes_static_snapshot_without_full_text(tmp_path):
    from typer.testing import CliRunner
    from guetteur.cli import app

    db_path = tmp_path / "website.db"
    Session = make_session_factory(f"sqlite:///{db_path}")
    full_text = "PRIVATE_FULL_ARTICLE_TEXT_SHOULD_NOT_BE_EXPORTED"
    with Session() as s:
        doc = Document(
            source_id="test-source", url="https://example.test/article", title="A public article",
            author="Reporter", kind="article", content_text=full_text, content_hash="website",
        )
        s.add(doc)
        s.flush()
        s.add(Summary(
            document_id=doc.id, model="test-model", prompt_version="v2",
            data={
                "summary": "A short public summary",
                "key_points": ["First point"],
                "claims": [{"claim": "A claim", "source": "Witness", "verified": False}],
                "topics": ["UAP"],
                "credibility_notes": "Unverified",
                "strangeness_reasons": ["unusual movement"],
            },
            relevance=8, strangeness=4,
        ))
        person = Entity(type="PERSON", key="jane-doe", name="Jane Doe", aliases=["J. Doe"])
        sighting = Entity(type="OBSERVATION", key="sighting-1", name="Sighting 1")
        s.add_all([person, sighting])
        s.flush()
        s.add_all([
            Mention(document_id=doc.id, entity_id=person.id, local_id="e1", surface="Jane Doe"),
            Mention(document_id=doc.id, entity_id=sighting.id, local_id="e2", surface="Sighting 1"),
            Relation(document_id=doc.id, subject_id=person.id, predicate="OBSERVED",
                     object_id=sighting.id, evidence="Jane Doe reported the sighting.",
                     confidence=0.8, asserted_as="claim"),
        ])
        s.commit()

    config_path = tmp_path / "config.yaml"
    config_path.write_text(f"storage:\n  url: sqlite:///{db_path}\n", encoding="utf-8")
    output = tmp_path / "site"
    output.mkdir()
    (output / "keep-me.txt").write_text("not generated by Guetteur", encoding="utf-8")
    result = CliRunner().invoke(app, ["export-website", str(output), "-c", str(config_path)])
    assert result.exit_code == 0, result.output
    assert "Exported static website" in result.output
    assert (output / "keep-me.txt").read_text(encoding="utf-8") == "not generated by Guetteur"
    for filename in ("index.html", "doc.html", "entities.html", "entity.html", "graph.html",
                     "data.json", "export-site.css", "export-site.js", "cytoscape.min.js", "README.txt"):
        assert (output / filename).is_file(), filename

    exported = json.loads((output / "data.json").read_text(encoding="utf-8"))
    assert full_text not in (output / "data.json").read_text(encoding="utf-8")
    assert set(exported["documents"][0]) == {
        "id", "title", "url", "author", "kind", "source_id", "published_at", "fetched_at",
        "summary_status", "extract_status", "summary", "entities",
    }
    assert exported["documents"][0]["summary"]["strangeness"] == 4
    assert len(exported["documents"][0]["entities"]) == 2
    assert exported["relations"][0]["evidence"] == "Jane Doe reported the sighting."
    assert "Delete" not in (output / "index.html").read_text(encoding="utf-8")
    assert "delete" not in (output / "export-site.js").read_text(encoding="utf-8").lower()


def test_translate_and_language_switch(tmp_path):
    from guetteur.llm.translate import translate_pending

    S = make_session_factory(f"sqlite:///{tmp_path}/tr.db")
    with S() as s:
        s.add(Document(source_id="t", url="u", title="Hello", content_text="x", content_hash="h"))
        s.flush()
        s.add(Summary(document_id=1, model="m", prompt_version="v1", relevance=5,
                      data={"summary": "English text", "key_points": ["a"], "claims": []}))
        s.commit()
    out = {"title": "Bonjour", "summary": "Texte francais", "key_points": ["a"], "claims": []}
    llm = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(
        create=lambda **kw: SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(out)))]))))
    cfg = Config(llm_log=str(tmp_path / "llm.jsonl"))
    assert translate_pending(cfg, S, "fr", client=llm) == 1
    assert translate_pending(cfg, S, "fr", client=llm) == 0
    c = TestClient(create_app(cfg, S))
    assert "English text" in c.get("/").text
    assert c.get("/lang/fr?next=//evil.test", follow_redirects=False).headers["location"] == "/"
    c.cookies.set("lang", "fr")
    assert "Texte francais" in c.get("/").text and "Bonjour" in c.get("/doc/1").text


def test_translation_rejects_response_without_json_object(tmp_path):
    from guetteur.llm.translate import translate_text

    class EmptyResponse:
        def chat_json(self, user, doc_id):
            return ""

        def note_error(self, doc_id, error):
            pass

    with pytest.raises(ValueError, match="did not contain a JSON object"):
        translate_text(EmptyResponse(), {"summary": "text"}, "fr", doc_id=454)


def test_translation_table_migrated_and_restored(tmp_path):
    from sqlalchemy import create_engine, inspect
    from guetteur.db import Translation, export_to_sqlite, restore_from_sqlite

    url = f"sqlite:///{tmp_path}/old.db"
    S = make_session_factory(url)
    with S() as s:
        s.add(Document(source_id="t", url="u", content_hash="h"))
        s.commit()
    e = create_engine(url)
    Translation.__table__.drop(e)
    assert "translation" not in inspect(e).get_table_names()
    S = make_session_factory(url)  # startup migration recreates the table
    assert "translation" in inspect(e).get_table_names()
    with S() as s:
        s.add(Translation(document_id=1, lang="fr", model="m", prompt_version="v1", data={"summary": "x"}))
        s.commit()
    dump = export_to_sqlite(url, tmp_path / "dump.sqlite3")
    url2 = f"sqlite:///{tmp_path}/new.db"
    counts = restore_from_sqlite(url2, dump)
    assert counts["translation"] == 1


def test_translate_now_button(tmp_path):
    S = make_session_factory(f"sqlite:///{tmp_path}/btn.db")
    with S() as s:
        s.add(Document(source_id="t", url="u", title="Hello", content_text="x", content_hash="h"))
        s.flush()
        s.add(Summary(document_id=1, model="m", prompt_version="v1", relevance=5, data={"summary": "English text"}))
        s.commit()
    out = {"title": "Bonjour", "summary": "Texte francais"}
    llm = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(
        create=lambda **kw: SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(out)))]))))
    from guetteur.llm.translate import translate_by_id
    cfg = Config(llm_log=str(tmp_path / "llm.jsonl"))
    c = TestClient(create_app(cfg, S))
    assert "Translate now" in c.get("/doc/1").text
    assert translate_by_id(cfg, S, 1, client=llm) is True
    c.cookies.set("lang", "fr")
    page = c.get("/doc/1").text
    assert "Texte francais" in page and "Re-translate" in page
    assert c.post("/doc/99/translate", follow_redirects=False).status_code == 404


def test_index_endpoint(monkeypatch, tmp_path):
    import guetteur.library as library
    monkeypatch.setattr(library.socket, "getaddrinfo", lambda host, port: [(2, 1, 6, "", ("93.184.216.34", 0))])
    monkeypatch.setattr(library, "fetch_text", lambda cfg, url: "UAP report text")
    cfg = Config(keywords=["UAP"])
    S = make_session_factory(f"sqlite:///{tmp_path}/t.db")
    c = TestClient(create_app(cfg, S))
    r = c.get("/index", params={"url": "https://example.test/page"})
    assert r.status_code == 200 and r.json()["new"] == 1
    assert c.get("/index", params={"url": "https://example.test/page"}).json()["unchanged"] == 1
    with S() as s:
        assert s.query(Document).one().tags == ["UAP"]
    monkeypatch.setattr(library.socket, "getaddrinfo", lambda host, port: [(2, 1, 6, "", ("127.0.0.1", 0))])
    assert c.get("/index", params={"url": "http://localhost/x"}).status_code == 400
    assert c.get("/index", params={"url": "file:///etc/passwd"}).status_code == 400
