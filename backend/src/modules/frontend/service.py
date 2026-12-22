from pathlib import Path


class FrontendService:
    FRONTEND_DIR = (Path(__file__).resolve().parents[4] / "frontend").resolve()

    @staticmethod
    def get_file(file_path: str) -> Path | None:
        requested_path = file_path or "index.html"

        target = (FrontendService.FRONTEND_DIR / requested_path).resolve()

        if not target.is_relative_to(FrontendService.FRONTEND_DIR):
            return None

        if target.is_dir():
            target = (target / "index.html").resolve()

        elif not target.suffix:
            target = target.with_suffix(".html").resolve()

        if not target.is_relative_to(FrontendService.FRONTEND_DIR):
            return None

        if not target.is_file():
            return None

        return target
