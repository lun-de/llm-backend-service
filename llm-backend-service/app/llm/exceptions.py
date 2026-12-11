"""标准化模型异常层级；每类异常明确标记是否允许重试。"""


class ProviderError(Exception):
    """所有模型厂商异常的统一基类。"""

    code = "PROVIDER_ERROR"
    retryable = False

    def __init__(self, message: str, *, provider: str = "openai") -> None:
        super().__init__(message)
        self.provider = provider


class ProviderConfigurationError(ProviderError):
    """本地配置缺失，例如没有设置 API Key。"""

    code = "PROVIDER_CONFIGURATION_ERROR"


class ProviderAuthenticationError(ProviderError):
    """上游认证失败，不应自动重试。"""

    code = "PROVIDER_AUTHENTICATION_ERROR"


class ProviderPermissionError(ProviderError):
    """API Key 没有访问模型或能力的权限。"""

    code = "PROVIDER_PERMISSION_ERROR"


class ProviderBadRequestError(ProviderError):
    """请求参数被上游拒绝，重复请求不会自行恢复。"""

    code = "PROVIDER_BAD_REQUEST"


class ProviderRateLimitError(ProviderError):
    """上游限流，可按退避策略重试。"""

    code = "PROVIDER_RATE_LIMIT"
    retryable = True


class ProviderTimeoutError(ProviderError):
    """上游调用超时。"""

    code = "PROVIDER_TIMEOUT"
    retryable = True


class ProviderConnectionError(ProviderError):
    """连接模型服务失败。"""

    code = "PROVIDER_CONNECTION_ERROR"
    retryable = True


class ProviderUnavailableError(ProviderError):
    """上游临时不可用，例如 HTTP 5xx。"""

    code = "PROVIDER_UNAVAILABLE"
    retryable = True


class ProviderResponseError(ProviderError):
    """上游返回无法正常解释的失败响应。"""

    code = "PROVIDER_RESPONSE_ERROR"


class ProviderIncompleteError(ProviderResponseError):
    """Responses API 明确标记响应未完成。"""

    code = "PROVIDER_INCOMPLETE_RESPONSE"


class ProviderRefusalError(ProviderResponseError):
    """模型明确拒绝回答。"""

    code = "PROVIDER_REFUSAL"
