from importlib.resources import files
from pathlib import Path


def assurance_schema_text() -> str:
    bundled = files("tau").joinpath("_schemas", "assurance.cue")
    if bundled.is_file():
        return bundled.read_text(encoding="utf-8")
    repo_schema = Path(__file__).resolve().parents[3] / "schemas" / "assurance.cue"
    return repo_schema.read_text(encoding="utf-8")
