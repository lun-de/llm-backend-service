"""Phase 13 内建 Agent 使用的结构化输入输出契约。"""

from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class AgentWorkRequest(BaseModel):
    """通用专家 Agent 的受控工作请求；后续领域 Agent 可注册更严格 Schema。"""

    model_config = ConfigDict(extra="forbid")

    objective: str = Field(min_length=1, max_length=4000)
    input_data: dict[str, Any] = Field(default_factory=dict)
    dependency_result_refs: list[str] = Field(default_factory=list, max_length=64)


class AgentCitation(BaseModel):
    """Agent 输出中可审计的证据引用。"""

    model_config = ConfigDict(extra="forbid")

    source_id: str = Field(min_length=1, max_length=256)
    excerpt: str = Field(default="", max_length=2000)


class AgentWorkResult(BaseModel):
    """通用专家 Agent 的结构化结果。"""

    model_config = ConfigDict(extra="forbid")

    summary: str = Field(min_length=1, max_length=12000)
    structured_data: dict[str, Any] = Field(default_factory=dict)
    citations: list[AgentCitation] = Field(default_factory=list, max_length=100)
    warnings: list[str] = Field(default_factory=list, max_length=50)


class AgentErrorMessagePayload(BaseModel):
    """Agent 失败消息允许传播的安全字段。"""

    model_config = ConfigDict(extra="forbid")

    code: str = Field(min_length=1, max_length=128)
    message: str = Field(min_length=1, max_length=2000)
    retryable: bool = False
