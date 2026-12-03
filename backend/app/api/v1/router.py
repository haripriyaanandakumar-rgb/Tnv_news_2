"""Aggregates all API v1 routers."""

from fastapi import APIRouter

from app.api.v1.routers.admin_curation import router as admin_curation_router
from app.api.v1.routers.admin_users import router as admin_users_router
from app.api.v1.routers.articles import router as articles_router
from app.api.v1.routers.auth import router as auth_router
from app.api.v1.routers.breaking_news import router as breaking_news_router
from app.api.v1.routers.editor import router as editor_router
from app.api.v1.routers.engagement import router as engagement_router
from app.api.v1.routers.epaper import router as epaper_router
from app.api.v1.routers.media import router as media_router
from app.api.v1.routers.news import router as news_router
from app.api.v1.routers.newsletter import router as newsletter_router
from app.api.v1.routers.notifications import router as notifications_router
from app.api.v1.routers.reports import router as reports_router
from app.api.v1.routers.subscriptions import router as subscriptions_router
from app.api.v1.routers.taxonomy import router as taxonomy_router
from app.api.v1.routers.users import router as users_router

api_v1_router = APIRouter()

api_v1_router.include_router(auth_router)
api_v1_router.include_router(users_router)
api_v1_router.include_router(admin_users_router)
api_v1_router.include_router(admin_curation_router)
api_v1_router.include_router(editor_router)
api_v1_router.include_router(taxonomy_router)
api_v1_router.include_router(articles_router)
api_v1_router.include_router(engagement_router)
api_v1_router.include_router(media_router)
api_v1_router.include_router(epaper_router)
api_v1_router.include_router(news_router)
api_v1_router.include_router(breaking_news_router)
api_v1_router.include_router(subscriptions_router)
api_v1_router.include_router(notifications_router)
api_v1_router.include_router(newsletter_router)
api_v1_router.include_router(reports_router)
