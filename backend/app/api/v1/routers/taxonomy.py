"""Public reference data endpoints for Tamil Nadu districts and news categories."""

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db
from app.schemas.common import ErrorResponse
from app.schemas.taxonomy import (
    CategoryListResponse,
    CategoryOut,
    DistrictListResponse,
    DistrictOut,
)
from app.services import taxonomy_service

router = APIRouter(tags=["Reference Data"])


@router.get(
    "/districts",
    response_model=DistrictListResponse,
    summary="List Tamil Nadu districts",
)
async def list_districts(
    q: str | None = Query(default=None, max_length=80, description="Search districts by name"),
    page: int = Query(default=1, ge=1),
    limit: int = Query(default=50, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
) -> DistrictListResponse:
    """Publicly list the 38 Tamil Nadu districts with published article counts."""
    return await taxonomy_service.list_districts(db, q=q, page=page, limit=limit)


@router.get(
    "/districts/{district_id}",
    response_model=DistrictOut,
    summary="Get district by ID",
    responses={404: {"model": ErrorResponse, "description": "District not found"}},
)
async def get_district(
    district_id: int,
    db: AsyncSession = Depends(get_db),
) -> DistrictOut:
    """Publicly retrieve a single Tamil Nadu district by ID."""
    return await taxonomy_service.get_district_by_id(db, district_id)


@router.get(
    "/categories",
    response_model=CategoryListResponse,
    summary="List active news categories",
)
async def list_categories(
    q: str | None = Query(default=None, max_length=80, description="Search categories by name"),
    page: int = Query(default=1, ge=1),
    limit: int = Query(default=50, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
) -> CategoryListResponse:
    """Publicly list active news categories with published article counts."""
    return await taxonomy_service.list_categories(db, q=q, page=page, limit=limit)


@router.get(
    "/categories/{category_id}",
    response_model=CategoryOut,
    summary="Get active category by ID",
    responses={404: {"model": ErrorResponse, "description": "Category not found"}},
)
async def get_category(
    category_id: int,
    db: AsyncSession = Depends(get_db),
) -> CategoryOut:
    """Publicly retrieve a single active news category by ID."""
    return await taxonomy_service.get_category_by_id(db, category_id)
