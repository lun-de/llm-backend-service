"""单个 Agent 任务使用的受控运行配置。"""

from pydantic import BaseModel, ConfigDict, Field, field_validator


class AgentConfig(BaseModel):
    """Agent 任务配置快照。

    这里的上限保护模型本身，API 层在 Phase 10.11 还会把客户端请求与服务端
    全局上限取最小值，避免客户端通过请求参数扩大权限或资源配额。
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    max_steps: int = Field(default=10, ge=1, le=100)
    max_tool_calls: int = Field(default=20, ge=1, le=200)
    timeout_seconds: float = Field(default=1800.0, gt=0, le=3600)
    max_retries: int = Field(default=2, ge=0, le=10)
    max_plan_steps: int = Field(default=20, ge=1, le=50)
    max_replans: int = Field(default=2, ge=0, le=5)
    enable_planning: bool = False
    enable_streaming: bool = False
    model: str | None = Field(default=None, min_length=1, max_length=128)
    # temperature 只有 Provider/模型确认支持时才会由后续 Runtime 传入请求。
    temperature: float | None = Field(default=None, ge=0, le=2)

    @field_validator("model")
    @classmethod
    def normalize_model(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip()
        if not normalized:
            raise ValueError("model cannot be blank")
        return normalized
