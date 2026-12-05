"""The web POS checks its bill arithmetic against cases computed by the server's tax code. If the server's rules
change, the fixture must be regenerated (and the POS test re-run) so the two cannot drift apart silently."""

from app.scripts import pos_totals_fixture


def test_pos_totals_fixture_matches_server_arithmetic():
    assert pos_totals_fixture.FIXTURE.exists(), "run: uv run python -m app.scripts.pos_totals_fixture"
    assert pos_totals_fixture.FIXTURE.read_text() == pos_totals_fixture.render(), (
        "Bill arithmetic changed: run `uv run python -m app.scripts.pos_totals_fixture`, then `npm test` in apps/web"
    )
