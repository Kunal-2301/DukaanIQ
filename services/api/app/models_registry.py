"""Import every ORM model so SQLAlchemy metadata (and Alembic autogenerate) sees the full schema."""

from app.audit import models as audit_models  # noqa: F401
from app.commercial import models as commercial_models  # noqa: F401
from app.compliance import models as compliance_models  # noqa: F401
from app.copilot import models as copilot_models  # noqa: F401
from app.customers import models as customer_models  # noqa: F401
from app.documents import models as document_models  # noqa: F401
from app.expenses import models as expense_models  # noqa: F401
from app.identity import models as identity_models  # noqa: F401
from app.intelligence import models as intelligence_models  # noqa: F401
from app.inventory import models as inventory_models  # noqa: F401
from app.organisations import models as organisation_models  # noqa: F401
from app.platform import models as platform_models  # noqa: F401
from app.procurement import models as procurement_models  # noqa: F401
from app.products import models as product_models  # noqa: F401
from app.promotions import models as promotion_models  # noqa: F401
from app.recipes import models as recipe_models  # noqa: F401
from app.restaurant import models as restaurant_models  # noqa: F401
from app.sales import models as sales_models  # noqa: F401
from app.suppliers import models as supplier_models  # noqa: F401
from app.sync import models as sync_models  # noqa: F401
from app.tax import models as tax_models  # noqa: F401
