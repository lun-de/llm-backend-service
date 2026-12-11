"""统一安全异常；公开文案不暴露策略与资源存在性。"""

from app.core.exceptions import AppError


class SecurityError(AppError):
    pass


class AuthenticationRequiredError(SecurityError):
    def __init__(self, message: str = "Authentication is required") -> None:
        super().__init__("AUTHENTICATION_REQUIRED", message, status_code=401)


class AuthorizationDeniedError(SecurityError):
    def __init__(self, message: str = "Access denied") -> None:
        super().__init__("AUTHORIZATION_DENIED", message, status_code=403)


class CrossTenantAccessError(SecurityError):
    def __init__(self) -> None:
        # 对跨租户对象返回 404，避免 ID 枚举泄露。
        super().__init__("RESOURCE_NOT_FOUND", "Resource not found", status_code=404)
