"""开发身份与生产签名 Bearer Token 解析。"""

import base64
import hashlib
import hmac
import json
import time
from typing import Any

from fastapi import Request

from app.core.config import Settings
from app.security.context import (
    AuthenticationContext,
    SecurityContext,
    SecurityContextSource,
)
from app.security.exceptions import AuthenticationRequiredError


def _decode_segment(value: str) -> bytes:
    padding = "=" * (-len(value) % 4)
    try:
        return base64.urlsafe_b64decode(value + padding)
    except Exception as exc:
        raise AuthenticationRequiredError("Bearer token is invalid") from exc


def _verified_hs256_claims(token: str, settings: Settings) -> dict[str, Any]:
    """使用标准库验证 HS256 JWT；永不接受 alg=none 或客户端提供的算法。"""

    secret = settings.security_jwt_hs256_secret
    if secret is None:
        raise AuthenticationRequiredError("Production authentication is not configured")
    parts = token.split(".")
    if len(parts) != 3:
        raise AuthenticationRequiredError("Bearer token is invalid")
    signing_input = f"{parts[0]}.{parts[1]}".encode()
    expected = hmac.new(
        secret.get_secret_value().encode(), signing_input, hashlib.sha256
    ).digest()
    if not hmac.compare_digest(expected, _decode_segment(parts[2])):
        raise AuthenticationRequiredError("Bearer token signature is invalid")
    try:
        header = json.loads(_decode_segment(parts[0]))
        claims = json.loads(_decode_segment(parts[1]))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise AuthenticationRequiredError("Bearer token is invalid") from exc
    if header.get("alg") != "HS256" or not isinstance(claims, dict):
        raise AuthenticationRequiredError("Bearer token algorithm is not allowed")
    now = int(time.time())
    if not isinstance(claims.get("exp"), int) or claims["exp"] <= now:
        raise AuthenticationRequiredError("Bearer token has expired")
    issuer = settings.security_jwt_issuer
    audience = settings.security_jwt_audience
    if issuer and claims.get("iss") != issuer:
        raise AuthenticationRequiredError("Bearer token issuer is invalid")
    raw_audience = claims.get("aud")
    audiences = {raw_audience} if isinstance(raw_audience, str) else set(raw_audience or [])
    if audience and audience not in audiences:
        raise AuthenticationRequiredError("Bearer token audience is invalid")
    return claims


def build_security_context(request: Request, settings: Settings) -> SecurityContext:
    """只在认证边界构造 Security Context，忽略客户端 roles/permissions Header。"""

    request_id = str(getattr(request.state, "request_id", "") or "unknown-request")
    if settings.app_env != "production":
        user_id = (request.headers.get("X-User-ID") or settings.dev_default_user_id or "").strip()
        if not user_id:
            raise AuthenticationRequiredError("X-User-ID is required")
        if len(user_id) > 128:
            raise AuthenticationRequiredError("X-User-ID is invalid")
        return SecurityContext(
            user_id=user_id,
            tenant_id=settings.security_dev_tenant_id,
            request_id=request_id,
            permissions=settings.security_dev_permissions,
            authentication=AuthenticationContext(
                source=SecurityContextSource.DEVELOPMENT,
                issuer="llm-backend-development",
            ),
        )

    authorization = request.headers.get("Authorization", "")
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise AuthenticationRequiredError()
    claims = _verified_hs256_claims(token, settings)
    user_id = str(claims.get("sub") or "").strip()
    tenant_id = str(claims.get("tid") or "").strip()
    if not user_id or not tenant_id:
        raise AuthenticationRequiredError("Bearer token is missing subject or tenant")
    return SecurityContext(
        user_id=user_id,
        tenant_id=tenant_id,
        request_id=request_id,
        session_id=str(claims["sid"]) if claims.get("sid") else None,
        authentication=AuthenticationContext(
            source=SecurityContextSource.SIGNED_BEARER,
            issuer=str(claims.get("iss")) if claims.get("iss") else None,
            token_id=str(claims.get("jti")) if claims.get("jti") else None,
        ),
    )
