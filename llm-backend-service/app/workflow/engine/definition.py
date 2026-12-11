"""可注册、可版本化的 Graph Definition。"""

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from langgraph.graph import StateGraph

_NAME = re.compile(r"^[a-z][a-z0-9_]{1,63}$")
_VERSION = re.compile(r"^[0-9]+\.[0-9]+(?:\.[0-9]+)?$")

GraphBuilder = Callable[[], StateGraph[Any, Any, Any, Any]]


@dataclass(frozen=True, slots=True)
class WorkflowDefinition:
    """Graph 拓扑元数据；Builder 不得捕获请求级依赖。"""

    name: str
    version: str
    description: str
    builder: GraphBuilder

    def __post_init__(self) -> None:
        if not _NAME.fullmatch(self.name):
            raise ValueError("workflow name must use lower_snake_case")
        if not _VERSION.fullmatch(self.version):
            raise ValueError("workflow version must be numeric semantic version")
        if not self.description.strip():
            raise ValueError("workflow description cannot be blank")
        if not callable(self.builder):
            raise TypeError("workflow builder must be callable")

    @property
    def key(self) -> tuple[str, str]:
        return self.name, self.version
