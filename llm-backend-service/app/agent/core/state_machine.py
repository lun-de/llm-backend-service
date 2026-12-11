"""Agent State 的唯一更新入口与状态转移规则。"""

from datetime import UTC, datetime
from uuid import UUID, uuid4

from app.agent.core.context import AgentContext
from app.agent.core.events import AgentEvent, AgentEventType
from app.agent.core.messages import AgentMessage, AgentMessageKind
from app.agent.core.state import (
    AgentError,
    AgentState,
    AgentStatus,
    AgentToolResult,
    AgentUsage,
)


class InvalidAgentStateTransition(ValueError):
    """调用方试图执行不符合生命周期的状态变化。"""


class AgentStateMachine:
    """通过不可变快照集中维护 Agent State。

    方法不修改传入对象，而是完整校验并返回一个新 AgentState。这样 Runtime、
    Planner 和 API 都无法在不同位置偷偷改变状态或制造状态/事件不一致。
    """

    @staticmethod
    def create(
        context: AgentContext,
        *,
        task_id: UUID | None = None,
        now: datetime | None = None,
    ) -> AgentState:
        timestamp = now or datetime.now(UTC)
        # 只把本次原始输入放入执行消息；conversation_history 仍留在 AgentContext。
        initial = AgentMessage(
            kind=AgentMessageKind.INPUT,
            role="user",
            content=context.original_input,
        )
        return AgentState(
            task_id=task_id or uuid4(),
            user_id=context.user_id,
            conversation_id=context.conversation_id,
            original_input=context.original_input,
            messages=(initial,),
            created_at=timestamp,
            updated_at=timestamp,
        )

    @classmethod
    def start(
        cls,
        state: AgentState,
        *,
        request_id: str,
        now: datetime | None = None,
    ) -> AgentState:
        cls._require_status(state, AgentStatus.PENDING)
        timestamp = now or datetime.now(UTC)
        event = cls._event(
            state,
            request_id=request_id,
            event_type=AgentEventType.AGENT_STARTED,
            summary="Agent 任务已开始",
            now=timestamp,
        )
        return cls._updated(
            state,
            execution_status=AgentStatus.RUNNING,
            execution_events=(*state.execution_events, event),
            updated_at=timestamp,
        )

    @classmethod
    def record_thinking(
        cls,
        state: AgentState,
        *,
        request_id: str,
        summary: str = "Agent 正在分析下一步操作",
        now: datetime | None = None,
    ) -> AgentState:
        """记录分析状态；参数只有公开摘要，没有隐藏 Thought 字段。"""

        cls._require_status(state, AgentStatus.RUNNING)
        timestamp = now or datetime.now(UTC)
        event = cls._event(
            state,
            request_id=request_id,
            event_type=AgentEventType.AGENT_THINKING,
            summary=summary,
            now=timestamp,
        )
        return cls._updated(
            state,
            execution_events=(*state.execution_events, event),
            updated_at=timestamp,
        )

    @classmethod
    def record_tool_call_started(
        cls,
        state: AgentState,
        *,
        request_id: str,
        tool_call_id: str,
        tool_name: str,
        now: datetime | None = None,
    ) -> AgentState:
        cls._require_status(state, AgentStatus.RUNNING)
        used_call_ids = {
            event.tool_call_id
            for event in state.execution_events
            if event.tool_call_id is not None
        }
        if tool_call_id in used_call_ids:
            raise ValueError(f"duplicate tool_call_id: {tool_call_id}")
        timestamp = now or datetime.now(UTC)
        event = cls._event(
            state,
            request_id=request_id,
            event_type=AgentEventType.TOOL_CALL_STARTED,
            summary=f"工具 {tool_name} 开始执行",
            tool_call_id=tool_call_id,
            tool_name=tool_name,
            now=timestamp,
        )
        return cls._updated(
            state,
            tool_call_count=state.tool_call_count + 1,
            execution_events=(*state.execution_events, event),
            updated_at=timestamp,
        )

    @classmethod
    def record_model_step(
        cls,
        state: AgentState,
        *,
        request_id: str,
        messages: tuple[AgentMessage, ...] = (),
        usage: AgentUsage | None = None,
        summary: str = "Agent 模型步骤已完成",
        now: datetime | None = None,
    ) -> AgentState:
        """原子增加步骤数、消息、Usage 和 step completed 事件。"""

        cls._require_status(state, AgentStatus.RUNNING)
        timestamp = now or datetime.now(UTC)
        next_step = state.current_step + 1
        event = cls._event(
            state,
            request_id=request_id,
            event_type=AgentEventType.AGENT_STEP_COMPLETED,
            summary=summary,
            step_number=next_step,
            now=timestamp,
        )
        return cls._updated(
            state,
            messages=(*state.messages, *messages),
            current_step=next_step,
            aggregate_usage=state.aggregate_usage.add(usage or AgentUsage()),
            execution_events=(*state.execution_events, event),
            updated_at=timestamp,
        )

    @classmethod
    def record_plan_created(
        cls,
        state: AgentState,
        *,
        request_id: str,
        version: int,
        replan_count: int,
        step_count: int,
        messages: tuple[AgentMessage, ...] = (),
        usage: AgentUsage | None = None,
        now: datetime | None = None,
    ) -> AgentState:
        """记录一次真实 Planner 模型调用和受控计划摘要。"""

        cls._require_status(state, AgentStatus.RUNNING)
        timestamp = now or datetime.now(UTC)
        next_step = state.current_step + 1
        event = cls._event(
            state,
            request_id=request_id,
            event_type=AgentEventType.PLAN_CREATED,
            summary=("Agent 计划已创建" if replan_count == 0 else "Agent 计划已重新生成"),
            step_number=next_step,
            data={
                "version": version,
                "replan_count": replan_count,
                "step_count": step_count,
            },
            now=timestamp,
        )
        return cls._updated(
            state,
            messages=(*state.messages, *messages),
            current_step=next_step,
            aggregate_usage=state.aggregate_usage.add(usage or AgentUsage()),
            execution_events=(*state.execution_events, event),
            updated_at=timestamp,
        )

    @classmethod
    def record_plan_step_started(
        cls,
        state: AgentState,
        *,
        request_id: str,
        plan_step_id: str,
        tool_name: str | None,
        attempt: int,
        now: datetime | None = None,
    ) -> AgentState:
        """记录公开的计划步骤进度，不保存模型隐藏推理。"""

        cls._require_status(state, AgentStatus.RUNNING)
        timestamp = now or datetime.now(UTC)
        event = cls._event(
            state,
            request_id=request_id,
            event_type=AgentEventType.AGENT_STEP_STARTED,
            summary=f"计划步骤 {plan_step_id} 开始执行",
            tool_name=tool_name,
            data={"plan_step_id": plan_step_id, "attempt": attempt},
            now=timestamp,
        )
        return cls._updated(
            state,
            execution_events=(*state.execution_events, event),
            updated_at=timestamp,
        )

    @classmethod
    def record_plan_step_completed(
        cls,
        state: AgentState,
        *,
        request_id: str,
        plan_step_id: str,
        status: str,
        summary: str,
        now: datetime | None = None,
    ) -> AgentState:
        """记录 completed、failed 或 skipped 计划步骤的安全摘要。"""

        cls._require_status(state, AgentStatus.RUNNING)
        timestamp = now or datetime.now(UTC)
        event = cls._event(
            state,
            request_id=request_id,
            event_type=AgentEventType.PLAN_STEP_COMPLETED,
            summary=summary,
            data={"plan_step_id": plan_step_id, "status": status},
            now=timestamp,
        )
        return cls._updated(
            state,
            execution_events=(*state.execution_events, event),
            updated_at=timestamp,
        )

    @classmethod
    def record_tool_results(
        cls,
        state: AgentState,
        *,
        request_id: str,
        results: tuple[AgentToolResult, ...],
        messages: tuple[AgentMessage, ...] = (),
        now: datetime | None = None,
    ) -> AgentState:
        """一次写入同轮全部工具结果，并为每个 call 生成独立关联事件。"""

        cls._require_status(state, AgentStatus.RUNNING)
        if not results:
            raise ValueError("results cannot be empty")
        call_ids = [item.tool_call_id for item in results]
        if len(set(call_ids)) != len(call_ids):
            raise ValueError("tool_call_id must be unique within a result batch")
        started_calls = {
            event.tool_call_id: event.tool_name
            for event in state.execution_events
            if event.type == AgentEventType.TOOL_CALL_STARTED
        }
        completed_call_ids = {item.tool_call_id for item in state.tool_results}
        if not set(call_ids) <= set(started_calls):
            raise ValueError("every tool result must match a started tool call")
        if set(call_ids) & completed_call_ids:
            raise ValueError("tool result has already been recorded")
        if any(started_calls[item.tool_call_id] != item.tool_name for item in results):
            raise ValueError("tool result name must match its started tool call")

        timestamp = now or datetime.now(UTC)
        events = tuple(
            cls._event(
                state,
                request_id=request_id,
                event_type=(
                    AgentEventType.TOOL_CALL_COMPLETED
                    if result.success
                    else AgentEventType.TOOL_CALL_FAILED
                ),
                summary=result.result_summary,
                tool_call_id=result.tool_call_id,
                tool_name=result.tool_name,
                data={
                    "success": result.success,
                    "execution_time_ms": result.execution_time_ms,
                    **(
                        {}
                        if result.error is None
                        else {"error_code": result.error.code}
                    ),
                },
                sequence=len(state.execution_events) + index + 1,
                now=timestamp,
            )
            for index, result in enumerate(results)
        )
        return cls._updated(
            state,
            messages=(*state.messages, *messages),
            tool_results=(*state.tool_results, *results),
            execution_events=(*state.execution_events, *events),
            updated_at=timestamp,
        )

    @classmethod
    def complete(
        cls,
        state: AgentState,
        *,
        request_id: str,
        final_answer: str,
        now: datetime | None = None,
    ) -> AgentState:
        cls._require_status(state, AgentStatus.RUNNING)
        answer = final_answer.strip()
        if not answer:
            raise ValueError("final_answer cannot be blank")
        timestamp = now or datetime.now(UTC)
        event = cls._event(
            state,
            request_id=request_id,
            event_type=AgentEventType.AGENT_COMPLETED,
            summary="Agent 任务已完成",
            now=timestamp,
        )
        return cls._updated(
            state,
            execution_status=AgentStatus.COMPLETED,
            final_answer=answer,
            execution_events=(*state.execution_events, event),
            updated_at=timestamp,
        )

    @classmethod
    def fail(
        cls,
        state: AgentState,
        *,
        request_id: str,
        error: AgentError,
        now: datetime | None = None,
    ) -> AgentState:
        cls._require_status(state, AgentStatus.RUNNING)
        timestamp = now or datetime.now(UTC)
        event = cls._event(
            state,
            request_id=request_id,
            event_type=AgentEventType.AGENT_FAILED,
            summary="Agent 任务执行失败",
            data={"error_code": error.code, "retryable": error.retryable},
            now=timestamp,
        )
        return cls._updated(
            state,
            execution_status=AgentStatus.FAILED,
            error=error,
            execution_events=(*state.execution_events, event),
            updated_at=timestamp,
        )

    @classmethod
    def cancel(
        cls,
        state: AgentState,
        *,
        request_id: str,
        summary: str = "Agent 任务已取消",
        now: datetime | None = None,
    ) -> AgentState:
        """允许取消排队中或运行中的任务；终态不允许再次变化。"""

        cls._require_status(state, AgentStatus.PENDING, AgentStatus.RUNNING)
        timestamp = now or datetime.now(UTC)
        event = cls._event(
            state,
            request_id=request_id,
            event_type=AgentEventType.AGENT_CANCELLED,
            summary=summary,
            now=timestamp,
        )
        return cls._updated(
            state,
            execution_status=AgentStatus.CANCELLED,
            execution_events=(*state.execution_events, event),
            updated_at=timestamp,
        )

    @staticmethod
    def _require_status(state: AgentState, *allowed: AgentStatus) -> None:
        if state.execution_status not in allowed:
            expected = ", ".join(item.value for item in allowed)
            raise InvalidAgentStateTransition(
                f"cannot update {state.execution_status.value} state; expected {expected}"
            )

    @staticmethod
    def _updated(state: AgentState, **changes: object) -> AgentState:
        # model_copy(update=...) 不会重新校验更新字段，因此使用 model_validate 保持不变量。
        payload = state.model_dump(mode="python")
        payload.update(changes)
        return AgentState.model_validate(payload)

    @staticmethod
    def _event(
        state: AgentState,
        *,
        request_id: str,
        event_type: AgentEventType,
        summary: str,
        now: datetime,
        step_number: int | None = None,
        tool_call_id: str | None = None,
        tool_name: str | None = None,
        data: dict | None = None,
        sequence: int | None = None,
    ) -> AgentEvent:
        return AgentEvent(
            task_id=state.task_id,
            request_id=request_id,
            type=event_type,
            sequence=sequence or len(state.execution_events) + 1,
            step_number=(state.current_step if step_number is None else step_number),
            summary=summary,
            tool_call_id=tool_call_id,
            tool_name=tool_name,
            data=data or {},
            created_at=now,
        )
