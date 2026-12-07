from fastapi import APIRouter

from app.api.v1.routers import (
    audit,
    auth,
    health,
    insight,
    master,
    procurement,
    product_media,
    quality,
    roles,
    sales,
    stock,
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
api_router.include_router(product_media.router)
for r in master.routers:
    api_router.include_router(r)
api_router.include_router(warehouses.router)
api_router.include_router(procurement.router)
api_router.include_router(quality.router)
api_router.include_router(stock_ops.router)
api_router.include_router(sales.router)
api_router.include_router(insight.router)
api_router.include_router(sync.router)
# Simplified stock system (university edition).
api_router.include_router(stock.router)
api_router.include_router(stock.prices_router)
