from fastapi import APIRouter

from app.analytics.router import router as analytics_router
from app.audit.router import router as audit_router
from app.commercial.router import router as commercial_router
from app.compliance.router import router as compliance_router
from app.copilot.router import router as copilot_router
from app.customers.router import router as customers_router
from app.documents.router import router as documents_router
from app.expenses.router import router as expenses_router
from app.identity.router import router as auth_router
from app.intelligence.router import router as intelligence_router
from app.inventory.router import router as inventory_router
from app.organisations.router import router as org_router
from app.platform.router import router as platform_router
from app.procurement.router import router as procurement_router
from app.products.router import router as products_router
from app.promotions.router import router as promotions_router
from app.recipes.router import router as recipes_router
from app.reports.router import router as reports_router
from app.restaurant.router import router as restaurant_router
from app.sales.router import router as sales_router
from app.suppliers.router import router as suppliers_router
from app.sync.router import router as sync_router
from app.tax.router import router as tax_router

api_router = APIRouter()
for r in (
    auth_router,
    org_router,
    tax_router,
    products_router,
    inventory_router,
    recipes_router,
    suppliers_router,
    procurement_router,
    sales_router,
    restaurant_router,
    customers_router,
    expenses_router,
    promotions_router,
    analytics_router,
    reports_router,
    intelligence_router,
    copilot_router,
    documents_router,
    audit_router,
    sync_router,
    compliance_router,
    commercial_router,
    platform_router,
):
    api_router.include_router(r)
