"""Where ARIA keeps its data. Everything stays inside the project folder."""

from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = PROJECT_ROOT / "data" / "user"


class OutsideProjectError(RuntimeError):
    """Raised when ARIA is started outside its project folder."""


def require_project_folder(current: Path | None = None) -> None:
    """Refuse to run unless the current folder is inside the ARIA project."""
    folder = (current or Path.cwd()).resolve()
    if not (PROJECT_ROOT / "pyproject.toml").is_file():
        raise OutsideProjectError(
            "ARIA must be installed from its project folder: pip install -e ."
        )
    if folder != PROJECT_ROOT and PROJECT_ROOT not in folder.parents:
        raise OutsideProjectError(f"ARIA only runs inside its folder. Run: cd {PROJECT_ROOT}")
