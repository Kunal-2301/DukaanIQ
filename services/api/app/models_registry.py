"""Import every ORM model so SQLAlchemy metadata (and Alembic autogenerate) sees the full schema."""

from app.audit import models as audit_models  # noqa: F401
from app.identity import models as identity_models  # noqa: F401
from app.organisations import models as organisation_models  # noqa: F401
