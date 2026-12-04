"""Documentation must match the code (PROMPT §27): generated references are current, every setting is documented,
and relative links between docs resolve."""

import re
from pathlib import Path
from typing import Any

from app.core.config import Settings
from app.scripts import gen_docs

ROOT = Path(__file__).resolve().parents[3]


def test_generated_references_are_current(app: Any, admin_engine: Any) -> None:
    for path, content in gen_docs.render(app, admin_engine).items():
        assert path.read_text() == content, f"{path.name} is stale: run `uv run python -m app.scripts.gen_docs`"


def test_every_setting_is_in_the_configuration_reference() -> None:
    doc = (ROOT / "docs" / "CONFIGURATION.md").read_text()
    missing = [name.upper() for name in Settings.model_fields if f"`{name.upper()}`" not in doc]
    assert missing == [], f"undocumented settings: {missing}"


def test_relative_links_between_docs_resolve() -> None:
    broken = []
    for md in [ROOT / "README.md", *(ROOT / "docs").glob("*.md"), *(ROOT / "infrastructure").rglob("*.md")]:
        for target in re.findall(r"\]\(([^)#\s]+)(?:#[^)]*)?\)", md.read_text()):
            if target.startswith(("http://", "https://", "mailto:")):
                continue
            if not (md.parent / target).exists():
                broken.append(f"{md.relative_to(ROOT)} -> {target}")
    assert broken == []
