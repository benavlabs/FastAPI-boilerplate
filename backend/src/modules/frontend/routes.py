"""FastAPI routes for serving frontend assets with basic auth gating."""

from pathlib import PurePosixPath
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse, RedirectResponse

from ...infrastructure.auth.dependencies import get_optional_user
from .service import FrontendService

router = APIRouter(tags=["Frontend"])

PUBLIC_FILES = {
    "index.html",
    "login.html",
    "signup.html",
}

PUBLIC_ASSET_DIRS = (
    "static/",
    "js/",
    "css/",
    "images/",
    "fonts/",
    "assets/",
)

EXCLUDED_PATHS = (
    "health",
    "health/ready",
    "admin",
    "auth",
    "api",
    "docs",
    "openapi.json",
)


@router.get("/{file_path:path}")
async def serve_frontend(file_path: str = "", current_user: Annotated[dict | None, Depends(get_optional_user)] = None):
    """Serve a frontend file or redirect unauthenticated users to login.

    Allows anonymous access only to paths listed in PUBLIC_FILES; any other
    requested path redirects unauthenticated visitors to `/login.html`.

    Args:
        file_path: Relative asset path within the frontend directory. Defaults
            to an empty string, which resolves to `index.html`.
        current_user: Authenticated user dictionary if present, or None for
            anonymous requests.

    Returns:
        A `RedirectResponse` (302) to `/login.html` for unauthenticated
        requests to non-public paths, or a `FileResponse` for valid files.

    Raises:
        HTTPException: 404 Not Found if the resolved file does not exist or
            falls outside the allowed frontend directory.
    """

    requested_path = file_path or "index.html"
    path_parts = PurePosixPath(requested_path).parts

    if requested_path.startswith("/") or ".." in path_parts or "\\" in requested_path:
        raise HTTPException(
            status_code=404,
            detail="File not found",
        )

    requested_path = PurePosixPath(requested_path).as_posix()

    is_public = requested_path in PUBLIC_FILES or requested_path.startswith(PUBLIC_ASSET_DIRS)

    # Redirect anonymous visitors to login.
    if not is_public and current_user is None:
        return RedirectResponse(
            url="/login.html",
            status_code=302,
        )

    file = FrontendService.get_file(requested_path)

    if file is None:
        raise HTTPException(
            status_code=404,
            detail="File not found",
        )

    return FileResponse(file)
