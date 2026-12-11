"""不会进入 Checkpoint 的 Workflow 运行时依赖。"""

from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Mapping, TypeVar
from uuid import UUID

T = TypeVar("T")


@dataclass(frozen=True, slots=True)
class WorkflowRuntimeContext:
    """由后端创建的可信上下文，禁止从客户端 State 反序列化。

    Service、SessionFactory 和 Provider 等不可序列化对象放在这里，而不是放入
    LangGraph State。每次执行创建独立 Context，编译后的 Graph 可以安全复用。
    """

    user_id: str
    workflow_id: UUID
    execution_id: UUID
    request_id: str
    tenant_id: str = "dev-tenant"
    services: Mapping[str, object] = field(
        default_factory=lambda: MappingProxyType({})
    )

    def __post_init__(self) -> None:
        for field_name in ("user_id", "request_id", "tenant_id"):
            value = getattr(self, field_name).strip()
            if not value:
                raise ValueError(f"{field_name} cannot be blank")
            object.__setattr__(self, field_name, value)
        # 冻结一份浅拷贝，防止调用方在执行中替换依赖映射。
        object.__setattr__(self, "services", MappingProxyType(dict(self.services)))

    def require_service(self, name: str, expected_type: type[T]) -> T:
        """按名称和运行时类型取得依赖，缺失时尽早失败。"""

        service = self.services.get(name)
        if service is None:
            raise LookupError(f"Workflow runtime service is not configured: {name}")
        if not isinstance(service, expected_type):
            raise TypeError(
                f"Workflow runtime service {name!r} must be "
                f"{expected_type.__name__}"
            )
        return service
