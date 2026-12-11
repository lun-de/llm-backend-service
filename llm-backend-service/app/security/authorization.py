"""从数据库权威数据加载角色、权限和资源范围。"""

from datetime import UTC, datetime

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.security import (
    SecurityPermission,
    SecurityRole,
    SecurityRolePermission,
    SecurityGroupMember,
    SecurityGroupRole,
    SecurityPermissionGroup,
    SecurityUserOrganization,
    SecurityTenant,
    SecurityTenantMembership,
    SecurityUserRole,
)
from app.security.context import ResourceScope, SecurityContext
from app.security.exceptions import AuthorizationDeniedError


class AuthorizationService:
    # 缓存键包含数据库权威 policy_version；策略变更递增版本后旧缓存自然失效。
    # 这里只缓存低敏感的角色/权限代码，不缓存 Token 或资源内容。
    _permission_cache: dict[
        tuple[str, str, int], tuple[frozenset[str], frozenset[str], frozenset[str], frozenset[str], frozenset[str], frozenset[str]]
    ] = {}
    _cache_max_entries = 2_048

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def hydrate(self, context: SecurityContext) -> SecurityContext:
        """忽略 Token 中的授权声明，以数据库中的有效 Membership/RBAC 为准。"""

        membership = (
            await self.session.execute(
                select(SecurityTenantMembership, SecurityTenant.policy_version)
                .join(SecurityTenant, SecurityTenant.id == SecurityTenantMembership.tenant_id)
                .where(
                    SecurityTenantMembership.tenant_id == context.tenant_id,
                    SecurityTenantMembership.user_id == context.user_id,
                    SecurityTenantMembership.status == "active",
                    SecurityTenant.status == "active",
                )
            )
        ).first()
        if membership is None:
            raise AuthorizationDeniedError("Tenant membership is not active")
        member, policy_version = membership
        cache_key = (context.tenant_id, context.user_id, policy_version)
        cached = self._permission_cache.get(cache_key)
        if cached is None:
            direct_rows = (
                await self.session.execute(
                    select(SecurityRole.code, SecurityPermission.code)
                    .join(SecurityUserRole, SecurityUserRole.role_id == SecurityRole.id)
                    .join(SecurityRolePermission, SecurityRolePermission.role_id == SecurityRole.id)
                    .join(
                        SecurityPermission,
                        SecurityPermission.code == SecurityRolePermission.permission_code,
                    )
                    .where(
                        SecurityUserRole.tenant_id == context.tenant_id,
                        SecurityUserRole.user_id == context.user_id,
                        SecurityRole.enabled.is_(True),
                    )
                )
            ).all()
            group_rows = (
                await self.session.execute(
                    select(SecurityPermissionGroup.id, SecurityRole.code, SecurityPermission.code)
                    .join(SecurityGroupMember, SecurityGroupMember.group_id == SecurityPermissionGroup.id)
                    .join(SecurityGroupRole, SecurityGroupRole.group_id == SecurityPermissionGroup.id)
                    .join(SecurityRole, SecurityRole.id == SecurityGroupRole.role_id)
                    .join(SecurityRolePermission, SecurityRolePermission.role_id == SecurityRole.id)
                    .join(SecurityPermission, SecurityPermission.code == SecurityRolePermission.permission_code)
                    .where(
                        SecurityGroupMember.tenant_id == context.tenant_id,
                        SecurityGroupMember.user_id == context.user_id,
                        SecurityGroupMember.status == "active",
                        or_(SecurityGroupMember.expires_at.is_(None), SecurityGroupMember.expires_at > datetime.now(UTC)),
                        SecurityGroupRole.tenant_id == context.tenant_id,
                        or_(SecurityGroupRole.expires_at.is_(None), SecurityGroupRole.expires_at > datetime.now(UTC)),
                        SecurityRole.enabled.is_(True),
                    )
                )
            ).all()
            org_rows = (
                await self.session.execute(
                    select(SecurityUserOrganization.organization_unit_id)
                    .where(
                        SecurityUserOrganization.tenant_id == context.tenant_id,
                        SecurityUserOrganization.user_id == context.user_id,
                        SecurityUserOrganization.status == "active",
                    )
                )
            ).scalars().all()
            group_scope_rows = (
                await self.session.execute(
                    select(SecurityGroupRole.scope_type, SecurityGroupRole.scope_id, SecurityGroupRole.conditions)
                    .join(SecurityGroupMember, SecurityGroupMember.group_id == SecurityGroupRole.group_id)
                    .where(
                        SecurityGroupMember.tenant_id == context.tenant_id,
                        SecurityGroupMember.user_id == context.user_id,
                        SecurityGroupMember.status == "active",
                        or_(SecurityGroupMember.expires_at.is_(None), SecurityGroupMember.expires_at > datetime.now(UTC)),
                        SecurityGroupRole.tenant_id == context.tenant_id,
                        or_(SecurityGroupRole.expires_at.is_(None), SecurityGroupRole.expires_at > datetime.now(UTC)),
                    )
                )
            ).all()
            all_rows = [*direct_rows, *[(role, permission) for _, role, permission in group_rows]]
            group_ids = frozenset(str(group_id) for group_id, _, _ in group_rows)
            resource_ids = frozenset(
                str(scope_id) for scope_type, scope_id, _ in group_scope_rows
                if scope_type == "resource" and scope_id
            )
            classifications = {"public", "internal"}
            for _, _, conditions in group_scope_rows:
                if isinstance(conditions, dict):
                    values = conditions.get("classifications")
                    if isinstance(values, list):
                        classifications.update(str(value) for value in values)
            cached = (
                frozenset(row[0] for row in all_rows),
                frozenset(row[1] for row in all_rows),
                group_ids,
                frozenset(member.department_ids) | frozenset(str(value) for value in org_rows),
                resource_ids,
                frozenset(classifications),
            )
            # 有界缓存；超限时整体清空，避免权限缓存无界占用内存。
            if len(self._permission_cache) >= self._cache_max_entries:
                self._permission_cache.clear()
            for key in tuple(self._permission_cache):
                if key[:2] == cache_key[:2] and key != cache_key:
                    self._permission_cache.pop(key, None)
            self._permission_cache[cache_key] = cached
        roles, permissions, group_ids, department_ids, resource_ids, classifications = cached
        return context.model_copy(
            update={
                "roles": roles,
                "permissions": permissions,
                "permission_group_ids": group_ids,
                "resource_scope": ResourceScope(
                    department_ids=department_ids,
                    resource_ids=resource_ids,
                    classifications=classifications,
                ),
                "policy_version": policy_version,
            }
        )
