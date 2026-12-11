"""存活与就绪检查接口：区分“进程存在”和“依赖可用”。"""

from fastapi import APIRouter, Response, status

from app.api.response import success
from app.services.health import readiness

router = APIRouter(prefix="/health", tags=["health"])


@router.get("/live")
async def live() -> dict:
    """仅检查 FastAPI 进程是否能够响应，不访问外部依赖。"""

    return success({"status": "ok"})


@router.get("/ready")
async def ready(response: Response) -> dict:
    """并行检查 PostgreSQL 与 Redis，任一失败时返回 HTTP 503。"""

    healthy, checks = await readiness()
    if not healthy:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return success({"status": "ok" if healthy else "unavailable", "checks": checks})


@router.get("")
async def health(response: Response) -> dict:
    """兼容入口，语义与 ready 完全一致。"""

    return await ready(response)
