"""Agent 输入输出 Pydantic Schema 注册表。"""

import re
from typing import Any

from pydantic import BaseModel

_SCHEMA_KEY = re.compile(r"^[a-z][a-z0-9_.-]{1,127}$")


class AgentSchemaAlreadyRegisteredError(ValueError):
    """同名 Schema 被重复注册。"""


class AgentSchemaNotRegisteredError(LookupError):
    """请求了未注册的 Schema。"""


class AgentSchemaRegistry:
    """启动期写入、运行期只读的 Pydantic Schema Registry。"""

    def __init__(self) -> None:
        self._schemas: dict[str, type[BaseModel]] = {}
        self._frozen = False

    @property
    def frozen(self) -> bool:
        return self._frozen

    def register(self, key: str, schema: type[BaseModel]) -> type[BaseModel]:
        if self._frozen:
            raise RuntimeError("agent schema registry is frozen")
        if not _SCHEMA_KEY.fullmatch(key):
            raise ValueError("schema key must use a stable lowercase identifier")
        if not isinstance(schema, type) or not issubclass(schema, BaseModel):
            raise TypeError("agent schema must be a Pydantic BaseModel class")
        if key in self._schemas:
            raise AgentSchemaAlreadyRegisteredError(
                f"Agent schema is already registered: {key}"
            )
        # 在启动期生成一次 JSON Schema，尽早暴露无法序列化的定义。
        schema.model_json_schema()
        self._schemas[key] = schema
        return schema

    def get(self, key: str) -> type[BaseModel]:
        try:
            return self._schemas[key]
        except KeyError as exc:
            raise AgentSchemaNotRegisteredError(
                f"Agent schema is not registered: {key}"
            ) from exc

    def validate(self, key: str, payload: Any) -> BaseModel:
        """使用注册的 Schema 校验不可信输入或模型输出。"""

        return self.get(key).model_validate(payload)

    def json_schema(self, key: str) -> dict[str, Any]:
        return self.get(key).model_json_schema()

    def list(self) -> tuple[tuple[str, type[BaseModel]], ...]:
        return tuple((key, self._schemas[key]) for key in sorted(self._schemas))

    def freeze(self) -> None:
        if not self._schemas:
            raise RuntimeError("cannot freeze an empty agent schema registry")
        self._frozen = True

