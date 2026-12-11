"""本地控制台登录接口；生产环境应由企业 IdP/OIDC 颁发 Bearer Token。"""

import base64
import hashlib
import hmac
import json
import time
from typing import Annotated

from fastapi import APIRouter, Request, status
from pydantic import BaseModel, ConfigDict, Field

from app.api.response import success
from app.core.exceptions import AppError

router = APIRouter(prefix="/auth", tags=["auth"])


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    username: str = Field(min_length=1, max_length=128)
    password: str = Field(min_length=1, max_length=512)


def _jwt(secret: str, subject: str, tenant_id: str) -> str:
    header = {"alg": "HS256", "typ": "JWT"}
    payload = {"sub": subject, "tid": tenant_id, "iat": int(time.time()), "exp": int(time.time()) + 8 * 3600}

    def encode(value: dict) -> str:
        raw = json.dumps(value, separators=(",", ":"), ensure_ascii=False).encode()
        return base64.urlsafe_b64encode(raw).decode().rstrip("=")

    encoded_header = encode(header)
    encoded_payload = encode(payload)
    signing_input = f"{encoded_header}.{encoded_payload}".encode()
    signature = hmac.new(secret.encode(), signing_input, hashlib.sha256).digest()
    return f"{encoded_header}.{encoded_payload}.{base64.urlsafe_b64encode(signature).decode().rstrip('=')}"


@router.post("/login")
async def login(payload: LoginRequest, request: Request) -> dict:
    """本地开发登录；不接受客户端自带角色/权限，后续仍由数据库授权展开。"""

    settings = request.app.state.settings
    if settings.app_env == "production":
        raise AppError(
            "AUTH_EXTERNAL_IDP_REQUIRED",
            "Production login must be handled by the configured enterprise identity provider",
            status_code=status.HTTP_501_NOT_IMPLEMENTED,
        )
    username = payload.username.strip()
    if not hmac.compare_digest(payload.password, settings.auth_login_password.get_secret_value()):
        raise AppError("AUTH_INVALID_CREDENTIALS", "用户名或密码错误", status_code=401)
    secret = settings.security_jwt_hs256_secret
    signing_secret = secret.get_secret_value() if secret else "local-dev-jwt-secret-change-me"
    token = _jwt(signing_secret, username, settings.security_dev_tenant_id)
    return success({"access_token": token, "token_type": "bearer", "expires_in": 8 * 3600, "user_id": username, "tenant_id": settings.security_dev_tenant_id})
