"""站点公开只读 HTTP 路由（/api/v1/site/settings），供用户端实时获取项目名称。"""

from logging import getLogger
from uuid import uuid4

from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError

from app.contracts import ErrorResponse
from app.site.siteModels import PublicSiteSettingsView
from app.site.siteService import getPublicSiteSettings

siteRouteLogger = getLogger("uvicorn.error.siteRoutes")
router = APIRouter(prefix="/api/v1/site", tags=["站点配置"])


@router.get(
    "/settings",
    response_model=PublicSiteSettingsView,
    responses={503: {"model": ErrorResponse}},
)
async def getPublicSiteSettingsRoute(
    request: Request,
    response: Response,
) -> PublicSiteSettingsView | JSONResponse:
    """返回公开站点配置并禁用缓存，保证后台改名后前端刷新即可生效。"""
    response.headers["Cache-Control"] = "no-store"
    try:
        return await getPublicSiteSettings(request.app.state.engine)
    except SQLAlchemyError as error:
        siteRouteLogger.warning("读取站点配置失败 reason=%s", type(error).__name__)
        body = ErrorResponse(
            code="SITE_SETTINGS_UNAVAILABLE",
            message="暂时无法读取站点配置。",
            requestId=str(uuid4()),
        ).model_dump()
        return JSONResponse(status_code=503, content=body, headers={"Cache-Control": "no-store"})
