"""Embedding 层稳定异常，不向业务层泄露 OpenAI/Ollama SDK 类型。"""


class EmbeddingError(Exception):
    code = "EMBEDDING_ERROR"
    retryable = False


class EmbeddingConfigurationError(EmbeddingError):
    code = "EMBEDDING_CONFIGURATION_ERROR"


class EmbeddingBadRequestError(EmbeddingError):
    code = "EMBEDDING_BAD_REQUEST"


class EmbeddingRateLimitError(EmbeddingError):
    code = "EMBEDDING_RATE_LIMIT"
    retryable = True


class EmbeddingTimeoutError(EmbeddingError):
    code = "EMBEDDING_TIMEOUT"
    retryable = True


class EmbeddingConnectionError(EmbeddingError):
    code = "EMBEDDING_CONNECTION"
    retryable = True


class EmbeddingUnavailableError(EmbeddingError):
    code = "EMBEDDING_UNAVAILABLE"
    retryable = True


class EmbeddingResponseError(EmbeddingError):
    code = "EMBEDDING_RESPONSE_INVALID"
