import pytest

from src.modules.frontend.service import FrontendService


@pytest.fixture
def frontend_dir(tmp_path, monkeypatch):
    # Use a temporary directory instead of the real frontend.
    monkeypatch.setattr(FrontendService, "FRONTEND_DIR", tmp_path)

    return tmp_path


def test_get_index_file(frontend_dir):
    # Arrange: create a file.
    expected = frontend_dir / "index.html"
    expected.write_text("<h1>Home</h1>")

    # Act: call our FrontendService.
    result = FrontendService.get_file("index.html")

    # Assert: check the result.
    assert result == expected


def test_get_html_without_extension(frontend_dir):
    expected = frontend_dir / "dashboard.html"
    expected.write_text("<h1>Dashboard</h1>")

    result = FrontendService.get_file("dashboard")

    assert result == expected


def test_get_static_asset(frontend_dir):
    assets = frontend_dir / "assets"
    assets.mkdir()

    expected = assets / "app.js"
    expected.write_text("console.log('hello');")

    result = FrontendService.get_file("assets/app.js")

    assert result == expected


def test_get_missing_file(frontend_dir):
    result = FrontendService.get_file("missing.html")

    assert result is None


def test_get_directory_index(frontend_dir):
    dashboard = frontend_dir / "dashboard"
    dashboard.mkdir()

    expected = dashboard / "index.html"
    expected.write_text("<h1>Dashboard</h1>")

    result = FrontendService.get_file("dashboard/")

    assert result == expected


def test_reject_path_outside_frontend(frontend_dir):
    # Create a file outside the frontend directory.
    secret = frontend_dir.parent / "secret.txt"
    secret.write_text("This should not be accessible")

    result = FrontendService.get_file("../secret.txt")

    assert result is None
