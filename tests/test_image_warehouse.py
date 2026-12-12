import hashlib
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor

import pytest
from typer.testing import CliRunner

from guetteur.cli import app
from guetteur.image_warehouse import FAKE_GIF, import_image, load_image_config


@pytest.fixture
def image_config(tmp_path):
    config_path = tmp_path / "image_sources.json"
    config_path.write_text(json.dumps({
        "database": "data/catalog.sqlite3",
        "image_directory": "data/images",
        "sources": [
            {"id": "first", "name": "First source", "url": "https://example.com/"},
            {"id": "second", "name": "Second source"},
            {"id": "synthetic", "type": "synthetic"},
        ],
    }))
    return config_path


def test_import_deduplicates_content_and_preserves_every_source(image_config, tmp_path):
    config = load_image_config(image_config)
    first = tmp_path / "first.gif"
    second = tmp_path / "other-name.gif"
    first.write_bytes(FAKE_GIF)
    second.write_bytes(FAKE_GIF)
    first_id, created = import_image(config, first, "first", page_url="https://example.com/case",
                                     metadata={"witness": "anonymous", "date": "1950"})
    assert created
    second_id, created = import_image(config, second, "second", image_url="https://example.com/image",
                                      is_fake=True)
    assert second_id == first_id
    assert not created
    with sqlite3.connect(config["database"]) as db:
        images = db.execute("SELECT sha256, relative_path, size_bytes FROM images").fetchall()
        observations = db.execute(
            "SELECT source_id, source_snapshot, original_filename, page_url, image_url, metadata, is_fake "
            "FROM image_observations ORDER BY id"
        ).fetchall()
    assert images == [(hashlib.sha256(FAKE_GIF).hexdigest(), hashlib.sha256(FAKE_GIF).hexdigest() + ".gif",
                       len(FAKE_GIF))]
    assert (config["image_directory"] / images[0][1]).read_bytes() == FAKE_GIF
    assert len(observations) == 2
    assert observations[0][0] == "first"
    assert json.loads(observations[0][1])["url"] == "https://example.com/"
    assert observations[0][2:5] == ("first.gif", "https://example.com/case", None)
    assert json.loads(observations[0][5]) == {"witness": "anonymous", "date": "1950"}
    assert observations[1][2:5] == ("other-name.gif", None, "https://example.com/image")
    assert observations[1][6] == 1


def test_bad_inputs_and_corrupted_storage_are_reported(image_config, tmp_path):
    config = load_image_config(image_config)
    path = tmp_path / "image.gif"
    path.write_bytes(FAKE_GIF)
    with pytest.raises(ValueError, match="unknown image source"):
        import_image(config, path, "missing")
    with pytest.raises(ValueError, match="require --fake"):
        import_image(config, path, "synthetic")
    with pytest.raises(ValueError, match="metadata must"):
        import_image(config, path, "first", metadata=[])
    path.write_text("not an image")
    with pytest.raises(ValueError, match="unsupported image"):
        import_image(config, path, "first")
    path.write_bytes(FAKE_GIF)
    import_image(config, path, "first")
    stored = config["image_directory"] / (hashlib.sha256(FAKE_GIF).hexdigest() + ".gif")
    stored.write_text("corrupted")
    with pytest.raises(ValueError, match="does not match"):
        import_image(config, path, "second")
    stored.unlink()
    assert not import_image(config, path, "second")[1]
    assert stored.read_bytes() == FAKE_GIF


def test_cli_fake_and_display(image_config):
    runner = CliRunner()
    result = runner.invoke(app, ["images", "init", "--config", str(image_config), "--fake"])
    assert result.exit_code == 0, result.output
    assert "synthetic placeholder" in result.output
    result = runner.invoke(app, ["images", "list", "--config", str(image_config)])
    assert result.exit_code == 0, result.output
    entries = json.loads(result.output)
    assert len(entries) == 1
    assert entries[0]["fake_observations"] == 1
    result = runner.invoke(app, ["images", "show", str(entries[0]["id"]), "--config", str(image_config)])
    assert result.exit_code == 0, result.output
    observation = json.loads(result.output)["observations"][0]
    assert observation["source_id"] == "synthetic"
    assert observation["is_fake"] == 1
    assert "not a UFO image" in observation["metadata"]["description"]
    result = runner.invoke(app, ["images", "show", "999", "--config", str(image_config)])
    assert result.exit_code != 0
    assert "image not found" in result.output


def test_config_rejects_duplicate_sources(image_config):
    data = json.loads(image_config.read_text())
    data["sources"].append({"id": "first"})
    image_config.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="duplicate image source"):
        load_image_config(image_config)


def test_cli_import_preserves_metadata_and_errors(image_config, tmp_path):
    runner = CliRunner()
    image = tmp_path / "capture.gif"
    image.write_bytes(FAKE_GIF)
    metadata = tmp_path / "metadata.json"
    metadata.write_text(json.dumps({"case_number": "example-42", "license": "unknown"}))
    result = runner.invoke(app, [
        "images", "import", str(image), "--config", str(image_config), "--source", "first",
        "--page-url", "https://example.com/case", "--image-url", "https://example.com/image",
        "--metadata", str(metadata), "--fake",
    ])
    assert result.exit_code == 0, result.output
    result = runner.invoke(app, ["images", "show", "1", "--config", str(image_config)])
    observation = json.loads(result.output)["observations"][0]
    assert observation["metadata"]["case_number"] == "example-42"
    assert observation["page_url"] == "https://example.com/case"
    assert observation["image_url"] == "https://example.com/image"
    assert observation["is_fake"] == 1
    metadata.write_text("[]")
    result = runner.invoke(app, [
        "images", "import", str(image), "--config", str(image_config), "--source", "first",
        "--metadata", str(metadata),
    ])
    assert result.exit_code != 0
    assert "metadata must be a JSON object" in result.output


def test_concurrent_imports_keep_both_observations(image_config, tmp_path):
    config = load_image_config(image_config)
    path = tmp_path / "capture.gif"
    path.write_bytes(FAKE_GIF)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda source: import_image(config, path, source), ["first", "second"]))
    assert results[0][0] == results[1][0]
    assert sorted(result[1] for result in results) == [False, True]
    with sqlite3.connect(config["database"]) as db:
        assert db.execute("SELECT COUNT(*) FROM images").fetchone()[0] == 1
        assert db.execute("SELECT COUNT(*) FROM image_observations").fetchone()[0] == 2
