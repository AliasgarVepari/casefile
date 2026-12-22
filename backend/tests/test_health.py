from pathlib import Path

from fastapi.testclient import TestClient

from app import __version__
from app.config import Settings
from app.main import create_app


def make_client(frontend_dist: Path) -> TestClient:
    return TestClient(create_app(Settings(frontend_dist=frontend_dist, _env_file=None)))


def test_health_reports_ok(tmp_path: Path) -> None:
    response = make_client(tmp_path / "missing").get("/api/health")

    assert response.status_code == 200
    # No world: this client never starts the app, so the simulator is not running.
    assert response.json() == {"status": "ok", "version": __version__, "world": None}


def test_built_frontend_is_served_at_root(tmp_path: Path) -> None:
    (tmp_path / "index.html").write_text("<!doctype html><title>Casefile</title>")

    client = make_client(tmp_path)

    page = client.get("/")
    assert page.status_code == 200
    assert "Casefile" in page.text
    # The static mount must not shadow the API.
    assert client.get("/api/health").status_code == 200


def test_page_is_revalidated_and_hashed_assets_are_cached(tmp_path: Path) -> None:
    # A cached index.html would keep loading the previous build's bundle after a rebuild.
    (tmp_path / "index.html").write_text("<!doctype html><title>Casefile</title>")
    (tmp_path / "assets").mkdir()
    (tmp_path / "assets" / "index-abc123.js").write_text("console.log(1)")

    client = make_client(tmp_path)

    assert client.get("/").headers["cache-control"] == "no-cache"
    assert client.get("/index.html").headers["cache-control"] == "no-cache"
    asset = client.get("/assets/index-abc123.js")
    assert asset.status_code == 200
    assert asset.headers["cache-control"] == "public, max-age=31536000, immutable"
    # A missing asset must not be remembered as missing for a year.
    missing = client.get("/assets/index-gone.js")
    assert missing.status_code == 404
    assert missing.headers.get("cache-control") != "public, max-age=31536000, immutable"


def test_api_works_without_a_built_frontend(tmp_path: Path) -> None:
    client = make_client(tmp_path / "missing")

    assert client.get("/").status_code == 404
    assert client.get("/api/health").status_code == 200


def test_the_console_is_the_same_page_at_its_own_path(tmp_path: Path) -> None:
    (tmp_path / "index.html").write_text("<!doctype html><title>Casefile</title>")

    response = make_client(tmp_path).get("/console")

    assert response.status_code == 200
    assert "<title>Casefile</title>" in response.text
    assert response.headers["cache-control"] == "no-cache"
