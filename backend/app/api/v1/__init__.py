from fastapi import APIRouter

from app.api.v1.routers import (
    audit,
    auth,
    health,
    insight,
    master,
    procurement,
    quality,
    roles,
    sales,
    stock_ops,
    sync,
    users,
    warehouses,
)

api_router = APIRouter(prefix="/api/v1")
api_router.include_router(health.router)
api_router.include_router(auth.router)
api_router.include_router(users.router)
api_router.include_router(roles.router)
api_router.include_router(audit.router)
for r in master.routers:
    api_router.include_router(r)
api_router.include_router(warehouses.router)
api_router.include_router(procurement.router)
api_router.include_router(quality.router)
api_router.include_router(stock_ops.router)
api_router.include_router(sales.router)
api_router.include_router(insight.router)
api_router.include_router(sync.router)
