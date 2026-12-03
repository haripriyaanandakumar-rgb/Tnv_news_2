"""Idempotent database seeder for 38 Tamil Nadu districts, 8 categories, and Super Admin."""

import asyncio
import re

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.logging import get_logger, setup_logging
from app.core.security import hash_password
from app.db.session import AsyncSessionLocal, dispose_engines
from app.models.enums import UserRole
from app.models.taxonomy import Category, District
from app.models.user import User

logger = get_logger(__name__)

# Exact 38 Tamil Nadu districts matching frontend src/data.ts
TAMIL_NADU_DISTRICTS: tuple[str, ...] = (
    "Ariyalur",
    "Chengalpattu",
    "Chennai",
    "Coimbatore",
    "Cuddalore",
    "Dharmapuri",
    "Dindigul",
    "Erode",
    "Kallakurichi",
    "Kanchipuram",
    "Kanyakumari",
    "Karur",
    "Krishnagiri",
    "Madurai",
    "Mayiladuthurai",
    "Nagapattinam",
    "Namakkal",
    "Nilgiris",
    "Perambalur",
    "Pudukkottai",
    "Ramanathapuram",
    "Ranipet",
    "Salem",
    "Sivaganga",
    "Tenkasi",
    "Thanjavur",
    "Theni",
    "Thoothukudi",
    "Tiruchirappalli",
    "Tirunelveli",
    "Tirupathur",
    "Tiruppur",
    "Tiruvallur",
    "Tiruvannamalai",
    "Tiruvarur",
    "Vellore",
    "Viluppuram",
    "Virudhunagar",
)

# Approved 8 initial news categories
INITIAL_CATEGORIES: tuple[tuple[str, str], ...] = (
    ("Politics", "Governance, policy updates, civic administration, and elections."),
    ("Infrastructure", "Roads, metro rail, water projects, and public utilities."),
    ("Agriculture", "Farming, irrigation, crop yields, and rural development."),
    ("Culture", "Heritage, festivals, arts, literature, and local traditions."),
    ("Business", "Startups, MSMEs, industry, trade, and regional economy."),
    ("Travel", "Tourism, hill stations, heritage walks, and eco-travel."),
    ("City Life", "Community events, education, health, and neighbourhood stories."),
    ("Environment", "Conservation, lakes, climate resilience, and green initiatives."),
)


def _slugify(value: str) -> str:
    """Convert a display name into a lowercase URL-safe slug."""
    return re.sub(r"[^a-z0-9]+", "-", value.strip().lower()).strip("-")


async def seed_districts(session: AsyncSession) -> int:
    """Insert all 38 Tamil Nadu districts idempotently."""
    rows = [{"name": name, "slug": _slugify(name)} for name in TAMIL_NADU_DISTRICTS]
    stmt = pg_insert(District).values(rows).on_conflict_do_nothing()
    result = await session.execute(stmt)
    return result.rowcount or 0


async def seed_categories(session: AsyncSession) -> int:
    """Insert the 8 approved categories idempotently."""
    rows = [
        {"name": name, "slug": _slugify(name), "description": desc, "is_active": True}
        for name, desc in INITIAL_CATEGORIES
    ]
    stmt = pg_insert(Category).values(rows).on_conflict_do_nothing()
    result = await session.execute(stmt)
    return result.rowcount or 0


async def seed_super_admin(session: AsyncSession) -> bool:
    """Create the initial Super Admin account if it does not already exist."""
    settings = get_settings()
    email = (settings.SEED_ADMIN_EMAIL or "").strip().lower()
    name = (settings.SEED_ADMIN_NAME or "").strip()
    password = (
        settings.SEED_ADMIN_PASSWORD.get_secret_value()
        if settings.SEED_ADMIN_PASSWORD
        else ""
    )

    if not email or not name or not password:
        raise RuntimeError(
            "SEED_ADMIN_NAME, SEED_ADMIN_EMAIL, and SEED_ADMIN_PASSWORD must be set in backend/.env."
        )

    existing = await session.scalar(select(User.id).where(User.email == email))
    if existing is not None:
        return False

    admin_user = User(
        full_name=name,
        email=email,
        password_hash=hash_password(password),
        role=UserRole.SUPER_ADMIN,
        is_active=True,
    )
    session.add(admin_user)
    return True


async def run_seed() -> dict[str, int | bool]:
    """Run all seeders inside a single atomic transaction."""
    async with AsyncSessionLocal() as session:
        async with session.begin():
            districts_added = await seed_districts(session)
            categories_added = await seed_categories(session)
            admin_created = await seed_super_admin(session)
    return {
        "districts_inserted": districts_added,
        "categories_inserted": categories_added,
        "super_admin_created": admin_created,
    }


async def main() -> None:
    """CLI entrypoint for `python -m app.db.seed`."""
    settings = get_settings()
    setup_logging(settings.LOG_LEVEL)
    try:
        summary = await run_seed()
        logger.info("Seed completed: %s", summary)
    finally:
        await dispose_engines()


if __name__ == "__main__":
    asyncio.run(main())
