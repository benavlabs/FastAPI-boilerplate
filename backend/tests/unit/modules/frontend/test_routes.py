import asyncio

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from src.infrastructure.auth.dependencies import get_optional_user
from src.modules.frontend.routes import router, serve_frontend
from src.modules.frontend.service import FrontendService


@pytest.fixture
def frontend_dir(tmp_path, monkeypatch):
    # Replace the real frontend directory with a temporary one.
    monkeypatch.setattr(
        FrontendService,
        "FRONTEND_DIR",
        tmp_path,
    )

    return tmp_path


@pytest.fixture
def app():
    # Create a small FastAPI application for testing.
    application = FastAPI()

    application.include_router(router)

    # Simulate an anonymous visitor by default.
    application.dependency_overrides[get_optional_user] = lambda: None

    yield application

    # Remove dependency overrides after testing.
    application.dependency_overrides.clear()


@pytest.fixture
def client(app):
    # Don't automatically follow redirects.
    return TestClient(app, follow_redirects=False)


def test_public_login_page(client, frontend_dir):
    login = frontend_dir / "login.html"
    login.write_text("<h1>Login</h1>")

    response = client.get("/login.html")

    assert response.status_code == 200
    assert response.text == "<h1>Login</h1>"


def test_public_index_page(client, frontend_dir):
    index = frontend_dir / "index.html"
    index.write_text("<h1>Home</h1>")

    response = client.get("/")

    assert response.status_code == 200
    assert response.text == "<h1>Home</h1>"


def test_protected_page_redirects_anonymous_user(
    client,
    frontend_dir,
):
    dashboard = frontend_dir / "dashboard.html"
    dashboard.write_text("<h1>Dashboard</h1>")

    response = client.get("/dashboard.html")

    assert response.status_code == 302
    assert response.headers["location"] == "/login.html"


def test_protected_page_served_to_authenticated_user(
    app,
    client,
    frontend_dir,
):
    dashboard = frontend_dir / "dashboard.html"
    dashboard.write_text("<h1>Dashboard</h1>")

    # Simulate an authenticated user.
    app.dependency_overrides[get_optional_user] = lambda: {
        "id": 1,
        "email": "test@example.com",
    }

    response = client.get("/dashboard.html")

    assert response.status_code == 200
    assert response.text == "<h1>Dashboard</h1>"


def test_public_static_asset(client, frontend_dir):
    static_dir = frontend_dir / "static"
    static_dir.mkdir()

    css = static_dir / "style.css"
    css.write_text("body { color: red; }")

    response = client.get("/static/style.css")

    assert response.status_code == 200
    assert response.text == "body { color: red; }"


def test_public_js_asset(client, frontend_dir):
    js_dir = frontend_dir / "js"
    js_dir.mkdir()

    js = js_dir / "app.js"
    js.write_text("console.log('hello');")

    response = client.get("/js/app.js")

    assert response.status_code == 200
    assert response.text == "console.log('hello');"


def test_missing_protected_file_returns_404(
    app,
    client,
    frontend_dir,
):
    # Simulate an authenticated user.
    app.dependency_overrides[get_optional_user] = lambda: {
        "id": 1,
        "email": "test@example.com",
    }

    response = client.get("/missing.html")

    assert response.status_code == 404


def test_path_traversal_is_rejected():
    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(
            serve_frontend(
                file_path="static/../secret.txt",
                current_user=None,
            )
        )

    assert exc_info.value.status_code == 404


def test_path_traversal_from_public_directory_is_rejected():
    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(
            serve_frontend(
                file_path="js/../dashboard.html",
                current_user=None,
            )
        )

    assert exc_info.value.status_code == 404
