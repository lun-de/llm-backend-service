"""Prometheus 拉取端点。"""

from fastapi import APIRouter, Request, Response

router = APIRouter(tags=["monitoring"])


@router.get("/metrics", include_in_schema=False)
async def metrics(request: Request) -> Response:
    """导出进程内 HTTP 指标，供 Prometheus 或本地 curl 拉取。"""

    registry = request.app.state.metrics
    return Response(
        registry.render(),
        media_type="text/plain; version=0.0.4; charset=utf-8",
    )
