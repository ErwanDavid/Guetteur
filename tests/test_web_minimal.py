from fastapi.testclient import TestClient

from guetteur.config import Config
from guetteur.db import make_session_factory
from guetteur.web import app as web_app


def test_web_browsing_without_optional_processing_dependencies(tmp_path, monkeypatch):
    unavailable = {"openai", "httpx", "trafilatura", "pypdf", "bs4", "weasyprint"}
    original_find_spec = web_app.find_spec
    monkeypatch.setattr(web_app, "find_spec", lambda name: None if name in unavailable else original_find_spec(name))
    session_factory = make_session_factory(f"sqlite:///{tmp_path}/web.sqlite3")
    client = TestClient(web_app.create_app(Config(), session_factory))

    for path in ("/health", "/observations", "/api/observations/map", "/entities", "/graph", "/static/leaflet.js"):
        assert client.get(path).status_code == 200
    for path in ("/doc/1/extract", "/doc/1/extract-observations", "/doc/1/summarise", "/doc/1/translate"):
        response = client.post(path)
        assert response.status_code == 503
        assert "unavailable" in response.json()["detail"]
    assert client.get("/import", params={"url": "https://example.com"}).status_code == 503