import os

from alembic import context
from sqlalchemy import create_engine, text

from app import models_registry  # noqa: F401
from app.core.config import get_settings
from app.core.db import Base

target_metadata = Base.metadata
APP_ROLE = os.environ.get("APP_DB_USER", "dukaaniq_app")


def _url() -> str:
    x = context.get_x_argument(as_dictionary=True)
    return x.get("db_url") or get_settings().database_admin_url


def _grant_app_role(connection) -> None:  # type: ignore[no-untyped-def]
    """Least-privilege grants for the runtime role (idempotent, re-applied after every migration run)."""
    exists = connection.execute(text("SELECT 1 FROM pg_roles WHERE rolname = :r"), {"r": APP_ROLE}).scalar()
    if not exists:
        return
    connection.execute(text(f"GRANT USAGE ON SCHEMA public TO {APP_ROLE}"))
    connection.execute(text(f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {APP_ROLE}"))
    connection.execute(text(f"GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {APP_ROLE}"))
    connection.execute(text(f"REVOKE ALL ON alembic_version FROM {APP_ROLE}"))
    # read-only: sync compares edge/cloud schema revisions before exchanging rows
    connection.execute(text(f"GRANT SELECT ON alembic_version TO {APP_ROLE}"))


def run_migrations_offline() -> None:
    context.configure(url=_url(), target_metadata=target_metadata, literal_binds=True, compare_type=True)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    engine = create_engine(_url())
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata, compare_type=True)
        with context.begin_transaction():
            context.run_migrations()
            _grant_app_role(connection)
    engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
