"""phase8 commercial compliance platform

Plans/subscriptions/licences, Compliance Centre (FSSAI per premises, configurable checklist, reminders), support
requests, app releases. Seeds regulatory reference rows and the platform checklist, each with its official source and
verification date (verified 2026-12-04 against fssai.gov.in / foscos.fssai.gov.in / consumeraffairs.nic.in /
epfindia.gov.in / esic.gov.in). Items whose link was not checked keep verified_on NULL.

Revision ID: d33e51d247c9
Revises: 46eeed38daa9
Create Date: 2026-12-04 09:45:13.462197
"""

import datetime as dt
import uuid
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from migrations.rls import enable_tenant_rls, make_append_only

revision: str = "d33e51d247c9"
down_revision: str | None = "46eeed38daa9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

VERIFIED = dt.date(2026, 12, 4)
TENANT_TABLES = [
    "subscriptions",
    "subscription_events",
    "business_compliance",
    "compliance_alerts",
    "food_licence_records",
    "support_requests",
    "support_messages",
]
REPLICATED = [  # (table, mode, key columns) -> sync_capture trigger, see app/sync/policy.py
    ("subscriptions", "central", ("id",)),
    ("compliance_requirements", "cfg", ("id",)),
    ("business_compliance", "cfg", ("id",)),
    ("food_licence_records", "cfg", ("id",)),
]
FSSAI_ORDER_2026 = (
    "https://www.fssai.gov.in/upload/advisories/2026/03/"
    "69b4054bb6cd6Order%20dated%2013thMarch2026_Revised%20Turnover%20threshold.pdf"
)
FSSAI_PRESS_2026 = "https://fssai.gov.in/docs/latest/press/Press%20Release_FSSAI%20Reforms_130326.pdf"
FSSAI_BILL_ORDER = "https://fssai.gov.in/upload/advisories/2021/10/6156936ac80bbOrder_License_Number_Print_01_10_2021.pdf"
FOSCOS_FAQ = "https://foscos.fssai.gov.in/faqs-license-registration?faqType=LR"
FOSCOS_ELIGIBILITY = "https://foscos.fssai.gov.in/assets/docs/KindofBusinessEligibilityLatest.pdf"
LM_PACKAGED = (
    "https://consumeraffairs.nic.in/organisation-and-units/division/legal-metrology/"
    "registration-certificates-of-packaged-commodities"
)

REGULATORY = [
    dict(
        key="fssai.turnover_thresholds",
        effective_from=dt.date(2026, 4, 1),
        source_url=FSSAI_ORDER_2026,
        rule_version="FSSAI order 13-03-2026",
        value={
            "currency": "INR",
            "registration_max_turnover": "15000000",
            "state_licence_max_turnover": "500000000",
            "central_licence_above_turnover": "500000000",
            "also_depends_on": "kind of business (some activities need a State/Central licence at any turnover)",
        },
        notes="Registration up to Rs 1.5 crore, State licence above Rs 1.5 crore up to Rs 50 crore, Central above "
        "Rs 50 crore (F. No. RCD-01002/1/2021-Regulatory-FSSAI-Part(1)). Guidance only: DukaanIQ never "
        "decides which applies.",
    ),
    dict(
        key="fssai.validity",
        effective_from=dt.date(2026, 3, 13),
        source_url=FSSAI_PRESS_2026,
        rule_version="MoHFW approval 13-03-2026",
        value={"perpetual_validity": True, "subject_to": "risk-based inspections"},
        notes="Approved reform: registrations/licences get perpetual validity. Implementation details (fees, annual "
        "obligations, treatment of existing expiry dates) to be confirmed on FoSCoS; record expiry dates printed "
        "on existing certificates.",
    ),
    dict(
        key="fssai.number_on_bills",
        effective_from=dt.date(2021, 10, 1),
        source_url=FSSAI_BILL_ORDER,
        rule_version="FSSAI order 15(31)2020/FoSCoS/RCD",
        value={
            "required_for": "food businesses",
            "digits": 14,
            "licence_prefix": "1",
            "registration_prefix": "2",
            "documents": ["cash receipts", "purchase invoices", "cash memos", "bills"],
        },
        notes="FAQ (foscos.fssai.gov.in): licence numbers start with 1, registration numbers with 2. One FSSAI "
        "advisory cites w.e.f. 01-01-2022; check the order text for the exact date.",
    ),
]


def _link(label: str, url: str, verified: bool = True) -> dict:
    return {"label": label, "url": url, "verified_on": VERIFIED.isoformat() if verified else None}


CATALOGUE = [
    dict(
        code="fssai",
        category="food_safety",
        title="FSSAI registration / licence",
        food_only=True,
        per_store=True,
        tracks_expiry=True,
        sort_order=10,
        source_url=FSSAI_ORDER_2026,
        verified_on=VERIFIED,
        rule_version="FSSAI order 13-03-2026",
        guidance="Food businesses need an FSSAI registration or licence for each premises; the type depends on the "
        "kind of business and turnover. Record it in the FSSAI section so the 14-digit number prints on "
        "bills. You can bill without it while you apply.",
        links=[
            _link("FoSCoS portal", "https://foscos.fssai.gov.in"),
            _link("Eligibility by kind of business", FOSCOS_ELIGIBILITY),
            _link("Licensing FAQ", FOSCOS_FAQ),
        ],
    ),
    dict(
        code="shops_establishments",
        category="shops_establishments",
        title="Shops & Establishments registration",
        per_store=True,
        tracks_expiry=True,
        sort_order=20,
        guidance="Most states require shops and commercial establishments to register under the state's Shops and "
        "Establishments law, usually through the state Labour Department portal. Rules and exemptions differ "
        "by state; record your registration or why it does not apply.",
        links=[],
    ),
    dict(
        code="trade_licence",
        category="trade_licence",
        title="Municipal trade licence",
        per_store=True,
        tracks_expiry=True,
        sort_order=30,
        guidance="Many municipal bodies require a trade/health licence for shops and eateries. Check with your "
        "municipal corporation or local body.",
        links=[],
    ),
    dict(
        code="fire_safety",
        category="fire_safety",
        title="Fire safety (NOC), where applicable",
        per_store=True,
        tracks_expiry=True,
        sort_order=40,
        business_types=["restaurant", "qsr"],
        guidance="Depending on the premises (area, seating, building type) and the state, eateries may need a fire "
        "NOC from the local fire service. Check with your state or city fire department.",
        links=[],
    ),
    dict(
        code="gst_registration",
        category="tax",
        title="GST registration status",
        per_store=False,
        sort_order=50,
        guidance="Your GST status (regular, composition, unregistered) is set under Settings -> Tax and decides the "
        "bill type DukaanIQ issues. Registration is done on the GST portal.",
        links=[_link("GST portal", "https://www.gst.gov.in", verified=False)],
    ),
    dict(
        code="legal_metrology",
        category="weights_measures",
        title="Legal Metrology (weights, measures, packaging)",
        per_store=True,
        tracks_expiry=True,
        sort_order=60,
        business_types=["kirana", "retail"],
        source_url=LM_PACKAGED,
        verified_on=VERIFIED,
        rule_version="Packaged Commodities Rules 2011",
        guidance="Weighing/measuring instruments used in trade and labels on pre-packed goods are governed by Legal "
        "Metrology law, enforced by the state Legal Metrology department. Manufacturers, packers and "
        "importers of pre-packed commodities register under the Packaged Commodities Rules (the department's "
        "FAQ says within 90 days of starting).",
        links=[_link("Packaged commodity registration (Dept. of Consumer Affairs)", LM_PACKAGED)],
    ),
    dict(
        code="epf_esic",
        category="employment",
        title="Employee PF / ESI",
        per_store=False,
        sort_order=70,
        guidance="EPF and ESI apply to establishments above employee-count and wage thresholds set by law. Check "
        "applicability and register through the official portals (a common EPFO/ESIC registration exists).",
        links=[_link("EPFO", "https://www.epfindia.gov.in"), _link("ESIC", "https://esic.gov.in")],
    ),
    dict(
        code="udyam",
        category="business_registration",
        title="Udyam (MSME) registration",
        per_store=False,
        sort_order=80,
        guidance="Udyam registration identifies a business as an MSME for government schemes and credit programmes. "
        "Check the Ministry of MSME's portal for eligibility.",
        links=[_link("Udyam registration portal", "https://udyamregistration.gov.in", verified=False)],
    ),
]


def upgrade() -> None:
    # ### commands auto generated by Alembic - please adjust! ###
    op.create_table(
        "app_releases",
        sa.Column("version", sa.String(length=20), nullable=False),
        sa.Column("channel", sa.String(length=20), nullable=False),
        sa.Column("released_on", sa.Date(), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("schema_rev", sa.String(length=40), nullable=True),
        sa.Column("download_url", sa.Text(), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_app_releases")),
        sa.UniqueConstraint("version", "channel", name=op.f("uq_app_releases_version_channel")),
    )
    op.create_table(
        "installation_licence",
        sa.Column("id", sa.SmallInteger(), nullable=False),
        sa.Column("installation_id", sa.String(length=64), nullable=False),
        sa.Column("token", sa.Text(), nullable=True),
        sa.Column("installed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_refresh_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_refresh_error", sa.Text(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("id = 1", name=op.f("ck_installation_licence_single_row")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_installation_licence")),
    )
    op.create_table(
        "subscription_plans",
        sa.Column("code", sa.String(length=40), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("monthly_price", sa.Numeric(precision=14, scale=2), nullable=True),
        sa.Column("yearly_price", sa.Numeric(precision=14, scale=2), nullable=True),
        sa.Column("limits", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("features", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("trial_days", sa.Integer(), nullable=False),
        sa.Column("is_default", sa.Boolean(), nullable=False),
        sa.Column("is_public", sa.Boolean(), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("sort_order", sa.Integer(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_subscription_plans")),
        sa.UniqueConstraint("code", name=op.f("uq_subscription_plans_code")),
    )
    op.create_table(
        "compliance_requirements",
        sa.Column("org_id", sa.UUID(), nullable=True),
        sa.Column("code", sa.String(length=60), nullable=False),
        sa.Column("category", sa.String(length=30), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("guidance", sa.Text(), nullable=False),
        sa.Column("business_types", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("food_only", sa.Boolean(), nullable=False),
        sa.Column("jurisdiction", sa.String(length=40), nullable=False),
        sa.Column("per_store", sa.Boolean(), nullable=False),
        sa.Column("tracks_expiry", sa.Boolean(), nullable=False),
        sa.Column("links", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("source_url", sa.Text(), nullable=True),
        sa.Column("verified_on", sa.Date(), nullable=True),
        sa.Column("rule_version", sa.String(length=40), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("sort_order", sa.Integer(), nullable=False),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["org_id"], ["organisations.id"], name=op.f("fk_compliance_requirements_org_id_organisations")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_compliance_requirements")),
        sa.UniqueConstraint("org_id", "code", name=op.f("uq_compliance_requirements_org_id_code")),
    )
    op.create_index(op.f("ix_compliance_requirements_org_id"), "compliance_requirements", ["org_id"], unique=False)
    op.create_table(
        "software_licences",
        sa.Column("org_id", sa.UUID(), nullable=True),
        sa.Column("key_hash", sa.String(length=64), nullable=False),
        sa.Column("key_hint", sa.String(length=8), nullable=False),
        sa.Column("licensee_name", sa.String(length=200), nullable=False),
        sa.Column("licensee_email", sa.String(length=320), nullable=True),
        sa.Column("edition", sa.String(length=40), nullable=False),
        sa.Column("limits", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("features", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("max_installations", sa.Integer(), nullable=False),
        sa.Column("valid_until", sa.Date(), nullable=True),
        sa.Column("maintenance_until", sa.Date(), nullable=False),
        sa.Column("offline_grace_days", sa.Integer(), nullable=False),
        sa.Column("refresh_interval_days", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("issued_by", sa.UUID(), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["issued_by"], ["users.id"], name=op.f("fk_software_licences_issued_by_users")),
        sa.ForeignKeyConstraint(["org_id"], ["organisations.id"], name=op.f("fk_software_licences_org_id_organisations")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_software_licences")),
        sa.UniqueConstraint("key_hash", name=op.f("uq_software_licences_key_hash")),
    )
    op.create_index(op.f("ix_software_licences_org_id"), "software_licences", ["org_id"], unique=False)
    op.create_table(
        "subscriptions",
        sa.Column("plan_id", sa.UUID(), nullable=False),
        sa.Column("plan_snapshot", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("billing_cycle", sa.String(length=10), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("current_period_start", sa.Date(), nullable=False),
        sa.Column("current_period_end", sa.Date(), nullable=False),
        sa.Column("trial_ends_on", sa.Date(), nullable=True),
        sa.Column("cancel_at_period_end", sa.Boolean(), nullable=False),
        sa.Column("addons", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("limit_overrides", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("feature_overrides", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("payment_reference", sa.String(length=120), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("org_id", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["org_id"], ["organisations.id"], name=op.f("fk_subscriptions_org_id_organisations"), ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_subscriptions")),
        sa.UniqueConstraint("org_id", name=op.f("uq_subscriptions_org_id")),
    )
    op.create_index(op.f("ix_subscriptions_org_id"), "subscriptions", ["org_id"], unique=False)
    op.create_index(op.f("ix_subscriptions_plan_id"), "subscriptions", ["plan_id"], unique=False)
    op.create_table(
        "business_compliance",
        sa.Column("requirement_id", sa.UUID(), nullable=False),
        sa.Column("store_id", sa.UUID(), nullable=True),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("reference_number", sa.String(length=100), nullable=True),
        sa.Column("issuing_authority", sa.String(length=200), nullable=True),
        sa.Column("issued_on", sa.Date(), nullable=True),
        sa.Column("valid_until", sa.Date(), nullable=True),
        sa.Column("applicability_note", sa.Text(), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("document_id", sa.UUID(), nullable=True),
        sa.Column("verification_status", sa.String(length=20), nullable=False),
        sa.Column("verified_by", sa.UUID(), nullable=True),
        sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_by", sa.UUID(), nullable=True),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("org_id", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["org_id"], ["organisations.id"], name=op.f("fk_business_compliance_org_id_organisations"), ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["requirement_id"],
            ["compliance_requirements.id"],
            name=op.f("fk_business_compliance_requirement_id_compliance_requirements"),
        ),
        sa.ForeignKeyConstraint(["store_id"], ["stores.id"], name=op.f("fk_business_compliance_store_id_stores")),
        sa.ForeignKeyConstraint(["updated_by"], ["users.id"], name=op.f("fk_business_compliance_updated_by_users")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_business_compliance")),
    )
    op.create_index(op.f("ix_business_compliance_org_id"), "business_compliance", ["org_id"], unique=False)
    op.create_index(op.f("ix_business_compliance_store_id"), "business_compliance", ["store_id"], unique=False)
    op.create_index(
        "uq_business_compliance_item",
        "business_compliance",
        ["org_id", "requirement_id", "store_id"],
        unique=True,
        postgresql_nulls_not_distinct=True,
    )
    op.create_table(
        "compliance_alerts",
        sa.Column("store_id", sa.UUID(), nullable=True),
        sa.Column("kind", sa.String(length=30), nullable=False),
        sa.Column("severity", sa.String(length=10), nullable=False),
        sa.Column("source_type", sa.String(length=30), nullable=False),
        sa.Column("source_id", sa.UUID(), nullable=True),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("due_on", sa.Date(), nullable=True),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("dedupe_key", sa.String(length=200), nullable=False),
        sa.Column("acknowledged_by", sa.UUID(), nullable=True),
        sa.Column("acknowledged_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("org_id", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["acknowledged_by"], ["users.id"], name=op.f("fk_compliance_alerts_acknowledged_by_users")),
        sa.ForeignKeyConstraint(
            ["org_id"], ["organisations.id"], name=op.f("fk_compliance_alerts_org_id_organisations"), ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(["store_id"], ["stores.id"], name=op.f("fk_compliance_alerts_store_id_stores")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_compliance_alerts")),
        sa.UniqueConstraint("org_id", "dedupe_key", name=op.f("uq_compliance_alerts_org_id_dedupe_key")),
    )
    op.create_index(op.f("ix_compliance_alerts_org_id"), "compliance_alerts", ["org_id"], unique=False)
    op.create_table(
        "food_licence_records",
        sa.Column("store_id", sa.UUID(), nullable=False),
        sa.Column("status", sa.String(length=25), nullable=False),
        sa.Column("licence_kind", sa.String(length=20), nullable=False),
        sa.Column("number", sa.String(length=14), nullable=True),
        sa.Column("issued_on", sa.Date(), nullable=True),
        sa.Column("valid_until", sa.Date(), nullable=True),
        sa.Column("kind_of_business", sa.String(length=200), nullable=True),
        sa.Column("premises_address", sa.Text(), nullable=True),
        sa.Column("application_reference", sa.String(length=100), nullable=True),
        sa.Column("status_note", sa.Text(), nullable=True),
        sa.Column("print_on_bills", sa.Boolean(), nullable=False),
        sa.Column("document_id", sa.UUID(), nullable=True),
        sa.Column("verification_status", sa.String(length=20), nullable=False),
        sa.Column("verified_by", sa.UUID(), nullable=True),
        sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_by", sa.UUID(), nullable=True),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("org_id", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["org_id"], ["organisations.id"], name=op.f("fk_food_licence_records_org_id_organisations"), ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(["store_id"], ["stores.id"], name=op.f("fk_food_licence_records_store_id_stores")),
        sa.ForeignKeyConstraint(["updated_by"], ["users.id"], name=op.f("fk_food_licence_records_updated_by_users")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_food_licence_records")),
        sa.UniqueConstraint("store_id", name=op.f("uq_food_licence_records_store_id")),
    )
    op.create_index(op.f("ix_food_licence_records_org_id"), "food_licence_records", ["org_id"], unique=False)
    op.create_table(
        "licence_activations",
        sa.Column("licence_id", sa.UUID(), nullable=False),
        sa.Column("installation_id", sa.String(length=64), nullable=False),
        sa.Column("installation_name", sa.String(length=120), nullable=True),
        sa.Column("fingerprint_hash", sa.String(length=64), nullable=True),
        sa.Column("app_version", sa.String(length=20), nullable=True),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("activated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("deactivated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("tokens_issued", sa.Integer(), nullable=False),
        sa.Column("method", sa.String(length=10), nullable=False),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["licence_id"], ["software_licences.id"], name=op.f("fk_licence_activations_licence_id_software_licences")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_licence_activations")),
        sa.UniqueConstraint("licence_id", "installation_id", name=op.f("uq_licence_activations_licence_id_installation_id")),
    )
    op.create_index(op.f("ix_licence_activations_licence_id"), "licence_activations", ["licence_id"], unique=False)
    op.create_table(
        "subscription_events",
        sa.Column("subscription_id", sa.UUID(), nullable=False),
        sa.Column("kind", sa.String(length=30), nullable=False),
        sa.Column("data", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("actor_user_id", sa.UUID(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("org_id", sa.UUID(), nullable=False),
        sa.ForeignKeyConstraint(["actor_user_id"], ["users.id"], name=op.f("fk_subscription_events_actor_user_id_users")),
        sa.ForeignKeyConstraint(
            ["org_id"], ["organisations.id"], name=op.f("fk_subscription_events_org_id_organisations"), ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["subscription_id"], ["subscriptions.id"], name=op.f("fk_subscription_events_subscription_id_subscriptions")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_subscription_events")),
    )
    op.create_index(op.f("ix_subscription_events_org_id"), "subscription_events", ["org_id"], unique=False)
    op.create_index(op.f("ix_subscription_events_subscription_id"), "subscription_events", ["subscription_id"], unique=False)
    op.create_table(
        "support_requests",
        sa.Column("store_id", sa.UUID(), nullable=True),
        sa.Column("created_by", sa.UUID(), nullable=False),
        sa.Column("subject", sa.String(length=200), nullable=False),
        sa.Column("category", sa.String(length=30), nullable=False),
        sa.Column("priority", sa.String(length=10), nullable=False),
        sa.Column("status", sa.String(length=25), nullable=False),
        sa.Column("assigned_to", sa.UUID(), nullable=True),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("org_id", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["assigned_to"], ["users.id"], name=op.f("fk_support_requests_assigned_to_users")),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], name=op.f("fk_support_requests_created_by_users")),
        sa.ForeignKeyConstraint(
            ["org_id"], ["organisations.id"], name=op.f("fk_support_requests_org_id_organisations"), ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(["store_id"], ["stores.id"], name=op.f("fk_support_requests_store_id_stores")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_support_requests")),
    )
    op.create_index(op.f("ix_support_requests_org_id"), "support_requests", ["org_id"], unique=False)
    op.create_table(
        "support_messages",
        sa.Column("request_id", sa.UUID(), nullable=False),
        sa.Column("author_id", sa.UUID(), nullable=False),
        sa.Column("author_kind", sa.String(length=10), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("org_id", sa.UUID(), nullable=False),
        sa.ForeignKeyConstraint(["author_id"], ["users.id"], name=op.f("fk_support_messages_author_id_users")),
        sa.ForeignKeyConstraint(
            ["org_id"], ["organisations.id"], name=op.f("fk_support_messages_org_id_organisations"), ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["request_id"], ["support_requests.id"], name=op.f("fk_support_messages_request_id_support_requests")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_support_messages")),
    )
    op.create_index(op.f("ix_support_messages_org_id"), "support_messages", ["org_id"], unique=False)
    op.create_index(op.f("ix_support_messages_request_id"), "support_messages", ["request_id"], unique=False)
    # ### end Alembic commands ###
    for t in TENANT_TABLES:
        enable_tenant_rls(t)
    enable_tenant_rls("compliance_requirements", extra_using="org_id IS NULL")  # platform catalogue readable by all
    enable_tenant_rls("software_licences", nullable_org=True)  # licensing server uses an audited bypass
    make_append_only("subscription_events")
    make_append_only("support_messages")
    for table, mode, keys in REPLICATED:
        args = ", ".join(f"'{a}'" for a in (mode, *keys))
        op.execute(
            f"CREATE TRIGGER {table}_sync AFTER INSERT OR UPDATE OR DELETE ON {table} "
            f"FOR EACH ROW EXECUTE FUNCTION sync_capture({args})"
        )

    reg = sa.table(
        "regulatory_parameters",
        sa.column("id", sa.UUID()),
        sa.column("key"),
        sa.column("jurisdiction"),
        sa.column("value", postgresql.JSONB()),
        sa.column("effective_from", sa.Date()),
        sa.column("source_url"),
        sa.column("verified_on", sa.Date()),
        sa.column("rule_version"),
        sa.column("notes"),
    )
    op.bulk_insert(
        reg,
        [
            {
                **r,
                "id": uuid.uuid5(uuid.NAMESPACE_URL, f"dukaaniq:reg:{r['key']}:{r['effective_from']}"),
                "jurisdiction": "IN",
                "verified_on": VERIFIED,
            }
            for r in REGULATORY
        ],
    )
    req = sa.table(
        "compliance_requirements",
        sa.column("id", sa.UUID()),
        sa.column("org_id", sa.UUID()),
        sa.column("code"),
        sa.column("category"),
        sa.column("title"),
        sa.column("guidance"),
        sa.column("business_types", postgresql.JSONB()),
        sa.column("food_only", sa.Boolean()),
        sa.column("jurisdiction"),
        sa.column("per_store", sa.Boolean()),
        sa.column("tracks_expiry", sa.Boolean()),
        sa.column("links", postgresql.JSONB()),
        sa.column("source_url"),
        sa.column("verified_on", sa.Date()),
        sa.column("rule_version"),
        sa.column("is_active", sa.Boolean()),
        sa.column("sort_order", sa.Integer()),
    )
    rows = []
    for c in CATALOGUE:
        rows.append(
            {
                "business_types": [],
                "food_only": False,
                "tracks_expiry": False,
                "source_url": None,
                "verified_on": None,
                "rule_version": None,
                **c,
                "org_id": None,
                "jurisdiction": "IN",
                "is_active": True,
                # same id on every database (cloud and local servers) so replicated records can reference it
                "id": uuid.uuid5(uuid.NAMESPACE_URL, f"dukaaniq:compliance:{c['code']}"),
            }
        )
    op.bulk_insert(req, rows)


def downgrade() -> None:
    op.execute(
        "DELETE FROM regulatory_parameters WHERE key IN ('fssai.turnover_thresholds', 'fssai.validity', "
        "'fssai.number_on_bills')"
    )
    # ### commands auto generated by Alembic - please adjust! ###
    op.drop_index(op.f("ix_support_messages_request_id"), table_name="support_messages")
    op.drop_index(op.f("ix_support_messages_org_id"), table_name="support_messages")
    op.drop_table("support_messages")
    op.drop_index(op.f("ix_support_requests_org_id"), table_name="support_requests")
    op.drop_table("support_requests")
    op.drop_index(op.f("ix_subscription_events_subscription_id"), table_name="subscription_events")
    op.drop_index(op.f("ix_subscription_events_org_id"), table_name="subscription_events")
    op.drop_table("subscription_events")
    op.drop_index(op.f("ix_licence_activations_licence_id"), table_name="licence_activations")
    op.drop_table("licence_activations")
    op.drop_index(op.f("ix_food_licence_records_org_id"), table_name="food_licence_records")
    op.drop_table("food_licence_records")
    op.drop_index(op.f("ix_compliance_alerts_org_id"), table_name="compliance_alerts")
    op.drop_table("compliance_alerts")
    op.drop_index("uq_business_compliance_item", table_name="business_compliance", postgresql_nulls_not_distinct=True)
    op.drop_index(op.f("ix_business_compliance_store_id"), table_name="business_compliance")
    op.drop_index(op.f("ix_business_compliance_org_id"), table_name="business_compliance")
    op.drop_table("business_compliance")
    op.drop_index(op.f("ix_subscriptions_plan_id"), table_name="subscriptions")
    op.drop_index(op.f("ix_subscriptions_org_id"), table_name="subscriptions")
    op.drop_table("subscriptions")
    op.drop_index(op.f("ix_software_licences_org_id"), table_name="software_licences")
    op.drop_table("software_licences")
    op.drop_index(op.f("ix_compliance_requirements_org_id"), table_name="compliance_requirements")
    op.drop_table("compliance_requirements")
    op.drop_table("subscription_plans")
    op.drop_table("installation_licence")
    op.drop_table("app_releases")
    # ### end Alembic commands ###
