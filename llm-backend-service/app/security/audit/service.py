"""追加式安全审计：写入前脱敏，并使用租户级 Hash Chain 防篡改。"""

import hashlib
import json
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.security import SecurityAuditLog, SecurityTenant
from app.security.context import SecurityContext
from app.security.sensitive import SensitiveDataScanner


class SecurityAuditService:
    """安全审计唯一写入口；业务层不允许更新或删除审计记录。"""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.scanner = SensitiveDataScanner()

    def _protect_value(self, value: Any) -> Any:
        """递归脱敏；Finding 只保留类型和位置，绝不保存命中的原始值。"""

        if isinstance(value, str):
            return self.scanner.scan(value).masked_text
        if isinstance(value, dict):
            return {
                str(key): self._protect_value(item) for key, item in value.items()
            }
        if isinstance(value, (list, tuple)):
            return [self._protect_value(item) for item in value]
        if value is None or isinstance(value, (bool, int, float)):
            return value
        return self.scanner.scan(str(value)).masked_text

    @staticmethod
    def _hash_payload(payload: dict[str, Any]) -> str:
        canonical = json.dumps(
            payload,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            default=str,
        )
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    async def append(
        self,
        *,
        context: SecurityContext,
        action: str,
        resource_type: str,
        decision: str,
        risk_level: str,
        reason_code: str,
        resource_id: str | None = None,
        policy_id: str | None = None,
        tool_name: str | None = None,
        task_id=None,
        event_data: dict[str, Any] | None = None,
    ) -> SecurityAuditLog:
        """在租户行锁保护下追加事件，使同一租户的 Hash Chain 串行化。"""

        # PostgreSQL 使用 Tenant 行作为链头互斥锁；SQLite 测试忽略 FOR UPDATE。
        await self.session.execute(
            select(SecurityTenant.id)
            .where(SecurityTenant.id == context.tenant_id)
            .with_for_update()
        )
        previous = (
            await self.session.execute(
                select(SecurityAuditLog)
                .where(SecurityAuditLog.tenant_id == context.tenant_id)
                .order_by(SecurityAuditLog.created_at.desc(), SecurityAuditLog.id.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        protected = self._protect_value(event_data or {})
        previous_hash = previous.event_hash if previous is not None else None
        hash_material = {
            "previous_hash": previous_hash,
            "tenant_id": context.tenant_id,
            "user_id": context.user_id,
            "request_id": context.request_id,
            "trace_id": context.trace_id,
            "session_id": context.session_id,
            "agent_id": context.agent_id,
            "workflow_id": str(context.workflow_id) if context.workflow_id else None,
            "task_id": str(task_id) if task_id else None,
            "tool_name": tool_name,
            "action": action,
            "resource_type": resource_type,
            "resource_id": resource_id,
            "policy_id": policy_id,
            "decision": decision,
            "risk_level": risk_level,
            "reason_code": reason_code,
            "event_data": protected,
        }
        item = SecurityAuditLog(
            tenant_id=context.tenant_id,
            user_id=context.user_id,
            request_id=context.request_id,
            trace_id=context.trace_id,
            session_id=context.session_id,
            agent_id=context.agent_id,
            workflow_id=context.workflow_id,
            task_id=task_id,
            tool_name=tool_name,
            action=action,
            resource_type=resource_type,
            resource_id=resource_id,
            policy_id=policy_id,
            decision=decision,
            risk_level=risk_level,
            reason_code=reason_code,
            event_data=protected,
            previous_hash=previous_hash,
            event_hash=self._hash_payload(hash_material),
        )
        self.session.add(item)
        await self.session.flush()
        return item

    async def list_for_tenant(
        self,
        tenant_id: str,
        *,
        user_id: str | None = None,
        trace_id: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[SecurityAuditLog]:
        statement = select(SecurityAuditLog).where(
            SecurityAuditLog.tenant_id == tenant_id
        )
        if user_id:
            statement = statement.where(SecurityAuditLog.user_id == user_id)
        if trace_id:
            statement = statement.where(SecurityAuditLog.trace_id == trace_id)
        result = await self.session.execute(
            statement.order_by(
                SecurityAuditLog.created_at.desc(), SecurityAuditLog.id.desc()
            )
            .limit(limit)
            .offset(offset)
        )
        return list(result.scalars())

    async def verify_chain(self, tenant_id: str) -> bool:
        rows = list(
            (
                await self.session.execute(
                    select(SecurityAuditLog)
                    .where(SecurityAuditLog.tenant_id == tenant_id)
                    .order_by(SecurityAuditLog.created_at, SecurityAuditLog.id)
                )
            ).scalars()
        )
        previous_hash = None
        for item in rows:
            payload = {
                "previous_hash": previous_hash,
                "tenant_id": item.tenant_id,
                "user_id": item.user_id,
                "request_id": item.request_id,
                "trace_id": item.trace_id,
                "session_id": item.session_id,
                "agent_id": item.agent_id,
                "workflow_id": str(item.workflow_id) if item.workflow_id else None,
                "task_id": str(item.task_id) if item.task_id else None,
                "tool_name": item.tool_name,
                "action": item.action,
                "resource_type": item.resource_type,
                "resource_id": item.resource_id,
                "policy_id": item.policy_id,
                "decision": item.decision,
                "risk_level": item.risk_level,
                "reason_code": item.reason_code,
                "event_data": item.event_data,
            }
            if item.previous_hash != previous_hash:
                return False
            if item.event_hash != self._hash_payload(payload):
                return False
            previous_hash = item.event_hash
        return True
