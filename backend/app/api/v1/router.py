"""Aggregated v1 API router."""

from fastapi import APIRouter, Depends

from app.api.v1 import auth, dashboard, health, profile, resumes
from app.core.csrf import verify_csrf_and_origin

api_v1_router = APIRouter(dependencies=[Depends(verify_csrf_and_origin)])
api_v1_router.include_router(health.router)
api_v1_router.include_router(auth.router)
api_v1_router.include_router(dashboard.router)
api_v1_router.include_router(profile.router)
api_v1_router.include_router(resumes.router)
