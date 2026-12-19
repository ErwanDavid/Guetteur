from sqlalchemy import select, text
from typer.testing import CliRunner
import pytest
from fastapi.testclient import TestClient

from guetteur.cli import app
from guetteur.config import Config
from guetteur.db import Document, GeocodeCache, ObservationExtraction, ObservationRecord, export_to_sqlite, make_session_factory, restore_from_sqlite
from guetteur.geocoding import geocode_observations
from guetteur.web.app import create_app


def city_row(identifier, name, latitude, longitude, country, alternate=""):
    return "\t".join([identifier, name, name, alternate, str(latitude), str(longitude), "P", "PPL", country,
                      "", "", "", "", "", "0", "", "", "", "2025-01-01"])


@pytest.fixture
def data(tmp_path):
    session_factory = make_session_factory(f"sqlite:///{tmp_path}/data.sqlite3")
    with session_factory() as session:
        document = Document(source_id="source", url="url", content_hash="hash")
        extraction = ObservationExtraction(document_id=1)
        session.add(document)
        session.flush()
        session.add(extraction)
        session.flush()
        for city, country in [("Paris", "France"), (" PARIS ", " france "), ("Springfield", "US"),
                              ("Missing", "France"), ("Paris", None), (None, "France")]:
            session.add(ObservationRecord(extraction_id=extraction.id, observation="sighting", evidence="source",
                                          city=city, country=country))
        session.commit()
    countries = tmp_path / "countryInfo.txt"
    countries.write_text("# ISO\nFR\tFRA\t250\tFR\tFrance\nUS\tUSA\t840\tUS\tUnited States\n")
    cities = tmp_path / "cities.txt"
    cities.write_text("\n".join([city_row("1", "Paris", 48.8566, 2.3522, "FR"),
                                  city_row("2", "Springfield", 39.8, -89.6, "US"),
                                  city_row("3", "Springfield", 42.1, -72.6, "US")]))
    return session_factory, cities, countries


def test_offline_cache_ambiguity_retry_and_backup(data, tmp_path):
    session_factory, cities, countries = data
    assert geocode_observations(session_factory, cities, countries) == {"matched": 1, "ambiguous": 1, "not_found": 1}
    with session_factory() as session:
        entries = {entry.city_key: entry for entry in session.scalars(select(GeocodeCache))}
        assert len(entries) == 3
        assert (entries["paris"].latitude, entries["paris"].longitude) == (48.8566, 2.3522)
        assert entries["paris"].source == "GeoNames" and entries["paris"].precision == "city (PPL)"
        assert entries["springfield"].status == "ambiguous" and entries["springfield"].latitude is None
        assert entries["missing"].status == "not_found"
    cities.write_text(city_row("4", "Missing", 1, 2, "FR"))
    assert geocode_observations(session_factory, cities, countries) == {"matched": 0, "ambiguous": 0, "not_found": 0}
    assert geocode_observations(session_factory, cities, countries, retry=True) == {"matched": 1, "ambiguous": 0, "not_found": 1}
    with session_factory() as session:
        assert session.scalar(select(GeocodeCache).where(GeocodeCache.city_key == "paris")).latitude == 48.8566
    backup = export_to_sqlite(str(session_factory.kw["bind"].url), tmp_path / "backup.sqlite3")
    target = f"sqlite:///{tmp_path}/restored.sqlite3"
    assert restore_from_sqlite(target, backup)["geocode_cache"] == 3


def test_empty_gazetteer_and_legacy_export(data, tmp_path):
    session_factory, cities, countries = data
    cities.write_text("")
    with pytest.raises(ValueError, match="empty"):
        geocode_observations(session_factory, cities, countries)
    with session_factory() as session:
        assert session.scalars(select(GeocodeCache)).all() == []
        session.execute(text("DROP TABLE geocode_cache"))
        session.commit()
    backup = export_to_sqlite(str(session_factory.kw["bind"].url), tmp_path / "legacy.sqlite3")
    assert restore_from_sqlite(f"sqlite:///{tmp_path}/restored.sqlite3", backup)["geocode_cache"] == 0


def test_geocoder_cli_help():
    result = CliRunner().invoke(app, ["geocode-observations", "--help"])
    assert result.exit_code == 0
    assert "--cities" in result.output and "--countries" in result.output and "--retry" in result.output


def test_observation_map_uses_all_matched_locations(data):
    session_factory, cities, countries = data
    geocode_observations(session_factory, cities, countries)
    cfg = Config()
    cfg.web.main_page_limit = 1
    client = TestClient(create_app(cfg, session_factory))
    response = client.get("/api/observations/map")
    assert response.status_code == 200
    payload = response.json()
    assert payload["total"] == 6 and payload["mapped"] == 2
    assert {item["id"] for item in payload["observations"]} == {1, 2}
    assert all(item["latitude"] == 48.8566 and item["longitude"] == 2.3522 for item in payload["observations"])
    assert all(item["document_id"] == 1 for item in payload["observations"])