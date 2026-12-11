import { useCallback, useEffect, useMemo, useState, type ReactNode } from "react";
import {
  CheckCircle2,
  ClipboardCheck,
  FileKey2,
  Fingerprint,
  LoaderCircle,
  Plus,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  TerminalSquare,
} from "lucide-react";
import {
  authorizeSecurity,
  getSecurityMe,
  getSecurityPermissions,
  listSecurityApprovals,
  listSecurityAudits,
  listSecurityEvents,
  listSecurityPolicies,
  saveSecurityPolicy,
  listSecurityGroups,
  listSecurityOrganizationUnits,
  createSecurityGroup,
  addSecurityGroupMember,
} from "../api/client";
import type {
  SecurityApproval,
  SecurityAudit,
  SecurityContext,
  SecurityDecision,
  SecurityEvent,
  SecurityPermission,
  SecurityPolicy,
  SecurityGroup,
  SecurityOrganizationUnit,
} from "../api/types";

type SecurityTab = "overview" | "groups" | "authorize" | "policies" | "approvals" | "audits" | "events";

const tabs: Array<[SecurityTab, string]> = [
  ["overview", "身份与权限"],
  ["groups", "组织与权限组"],
  ["authorize", "权限决策"],
  ["policies", "安全策略"],
  ["approvals", "审批记录"],
  ["audits", "审计日志"],
  ["events", "安全事件"],
];

function formatTime(value?: string | null): string {
  return value ? new Date(value).toLocaleString("zh-CN", { hour12: false }) : "—";
}

function listValue(values: string[] | undefined): string {
  return values && values.length > 0 ? values.join(", ") : "*";
}

function isAllowed(permissions: string[], permission: string): boolean {
  return permissions.includes(permission) || permissions.includes("*");
}

export function SecurityPage() {
  const [tab, setTab] = useState<SecurityTab>("overview");
  const [context, setContext] = useState<SecurityContext>();
  const [permissions, setPermissions] = useState<SecurityPermission[]>([]);
  const [policies, setPolicies] = useState<SecurityPolicy[]>([]);
  const [approvals, setApprovals] = useState<SecurityApproval[]>([]);
  const [audits, setAudits] = useState<SecurityAudit[]>([]);
  const [events, setEvents] = useState<SecurityEvent[]>([]);
  const [groups, setGroups] = useState<SecurityGroup[]>([]);
  const [organizations, setOrganizations] = useState<SecurityOrganizationUnit[]>([]);
  const [groupForm, setGroupForm] = useState({ code: "", name: "", userId: "" });
  const [savingGroup, setSavingGroup] = useState(false);
  const [chainValid, setChainValid] = useState<boolean>();
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<string>();
  const [notice, setNotice] = useState<string>();
  const [sectionErrors, setSectionErrors] = useState<Record<string, string>>({});

  const [authorizeForm, setAuthorizeForm] = useState({
    action: "read",
    resource_type: "knowledge_base",
    resource_id: "",
    required_permission: "knowledge.read",
    classification: "internal",
    risk_level: "low",
    requires_approval: false,
  });
  const [decision, setDecision] = useState<SecurityDecision>();
  const [authorizing, setAuthorizing] = useState(false);

  const [editingPolicy, setEditingPolicy] = useState<SecurityPolicy>();
  const [policyForm, setPolicyForm] = useState({
    code: "",
    priority: 100,
    enabled: true,
    effect: "allow",
    actions: "",
    resource_types: "",
    conditions: "{}",
  });
  const [savingPolicy, setSavingPolicy] = useState(false);

  const userPermissions = useMemo(() => context?.permissions ?? [], [context]);
  const canReadPolicies = isAllowed(userPermissions, "security.policy.read");
  const canWritePolicies = isAllowed(userPermissions, "security.policy.write");
  const canReadApprovals = isAllowed(userPermissions, "security.approval.read");
  const canReadAudits = isAllowed(userPermissions, "security.audit.read");
  const canReadEvents = isAllowed(userPermissions, "security.event.read");

  const load = useCallback(async (silent = false) => {
    if (silent) setRefreshing(true); else setLoading(true);
    setError(undefined);
    setSectionErrors({});
    const errors: Record<string, string> = {};
    const message = (reason: unknown) => reason instanceof Error ? reason.message : "接口请求失败";

    let nextPermissions: string[] = [];
    try {
      const [me, snapshot] = await Promise.all([getSecurityMe(), getSecurityPermissions()]);
      setContext(me);
      // 权限目录表可能尚未初始化；此时仍展示可信 Context 中的权限编码，避免页面误报“无权限”。
      setPermissions(snapshot.permissions.length > 0 ? snapshot.permissions : me.permissions.map((code) => ({ code })));
      nextPermissions = me.permissions;
    } catch (reason) {
      setError(message(reason));
    }
    const canReadPoliciesNow = isAllowed(nextPermissions, "security.policy.read");
    const canReadApprovalsNow = isAllowed(nextPermissions, "security.approval.read");
    const canReadAuditsNow = isAllowed(nextPermissions, "security.audit.read");
    const canReadEventsNow = isAllowed(nextPermissions, "security.event.read");
    const canReadGroupsNow = isAllowed(nextPermissions, "security.group.read");
    if (canReadPoliciesNow) {
      try { setPolicies(await listSecurityPolicies()); } catch (reason) { errors.policies = message(reason); }
    } else setPolicies([]);
    if (canReadApprovalsNow) {
      try { setApprovals(await listSecurityApprovals()); } catch (reason) { errors.approvals = message(reason); }
    } else setApprovals([]);
    if (canReadAuditsNow) {
      try { const result = await listSecurityAudits({ limit: 100 }); setAudits(result.items); setChainValid(result.chain_valid); } catch (reason) { errors.audits = message(reason); }
    } else setAudits([]);
    if (canReadEventsNow) {
      try { setEvents(await listSecurityEvents({ limit: 100 })); } catch (reason) { errors.events = message(reason); }
    } else setEvents([]);
    if (canReadGroupsNow) {
      try { const [nextGroups, nextOrganizations] = await Promise.all([listSecurityGroups(), listSecurityOrganizationUnits()]); setGroups(nextGroups); setOrganizations(nextOrganizations); } catch (reason) { errors.groups = message(reason); }
    } else { setGroups([]); setOrganizations([]); }
    setSectionErrors(errors);
    setLoading(false);
    setRefreshing(false);
  }, [canReadAudits, canReadApprovals, canReadEvents, canReadPolicies]);

  useEffect(() => { void load(); }, [load]);

  async function runAuthorize() {
    setAuthorizing(true);
    setError(undefined);
    setNotice(undefined);
    try {
      const result = await authorizeSecurity({
        ...authorizeForm,
        resource_id: authorizeForm.resource_id || undefined,
      });
      setDecision(result);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "权限决策失败");
    } finally {
      setAuthorizing(false);
    }
  }

  function startCreatePolicy() {
    setEditingPolicy(undefined);
    setPolicyForm({ code: "", priority: 100, enabled: true, effect: "allow", actions: "", resource_types: "", conditions: "{}" });
    setNotice(undefined);
  }

  function startEditPolicy(policy: SecurityPolicy) {
    setEditingPolicy(policy);
    setPolicyForm({
      code: policy.code,
      priority: policy.priority,
      enabled: policy.enabled,
      effect: policy.effect,
      actions: policy.actions.join(", "),
      resource_types: policy.resource_types.join(", "),
      conditions: JSON.stringify(policy.conditions ?? {}, null, 2),
    });
    setNotice(undefined);
  }

  async function submitPolicy() {
    if (!policyForm.code.trim() || savingPolicy) return;
    let conditions: Record<string, unknown>;
    try {
      const parsed = JSON.parse(policyForm.conditions || "{}");
      if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) throw new Error("条件必须是 JSON 对象");
      conditions = parsed as Record<string, unknown>;
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "conditions JSON 格式不正确");
      return;
    }
    setSavingPolicy(true);
    setError(undefined);
    try {
      await saveSecurityPolicy({
        id: editingPolicy?.id,
        code: policyForm.code.trim(),
        priority: Number(policyForm.priority) || 100,
        enabled: policyForm.enabled,
        effect: policyForm.effect,
        actions: policyForm.actions.split(",").map((item) => item.trim()).filter(Boolean),
        resource_types: policyForm.resource_types.split(",").map((item) => item.trim()).filter(Boolean),
        conditions,
      });
      setNotice(editingPolicy ? "策略已更新" : "策略已创建");
      setEditingPolicy(undefined);
      await load(true);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "策略保存失败");
    } finally {
      setSavingPolicy(false);
    }
  }

  async function submitGroup() {
    if (!groupForm.code.trim() || !groupForm.name.trim() || savingGroup) return;
    setSavingGroup(true); setError(undefined);
    try {
      const group = await createSecurityGroup({ code: groupForm.code.trim(), name: groupForm.name.trim() });
      if (groupForm.userId.trim()) await addSecurityGroupMember(group.id, groupForm.userId.trim());
      setGroupForm({ code: "", name: "", userId: "" }); setNotice("权限组已创建"); await load(true);
    } catch (reason) { setError(reason instanceof Error ? reason.message : "权限组保存失败"); }
    finally { setSavingGroup(false); }
  }

  return (
    <section className="security-page">
      <div className="security-heading">
        <div>
          <div className="eyebrow"><ShieldCheck size={14} /> SECURITY &amp; GOVERNANCE</div>
          <h1>系统与权限</h1>
          <p>查看可信身份上下文、权限快照、策略、审批、审计链和安全事件。所有写操作仍由后端 RBAC 决定。</p>
        </div>
        <button className="secondary-action" onClick={() => void load(true)} disabled={loading || refreshing}><RefreshCw size={15} className={refreshing ? "spin" : ""} />刷新</button>
      </div>
      {error && <div className="error-banner">{error}</div>}
      {notice && <div className="security-notice"><CheckCircle2 size={15} />{notice}</div>}

      <div className="security-tabs panel">
        {tabs.map(([key, label]) => <button key={key} className={tab === key ? "active" : ""} onClick={() => setTab(key)}>{label}</button>)}
      </div>

      {loading && !context ? <div className="security-loading panel"><LoaderCircle className="spin" size={20} />正在加载安全上下文…</div> : <>
        {tab === "overview" && <Overview context={context} permissions={permissions} />}
        {tab === "groups" && <GroupsPanel groups={groups} organizations={organizations} form={groupForm} onChange={setGroupForm} onSave={() => void submitGroup()} saving={savingGroup} allowed={isAllowed(userPermissions, "security.group.read")} canWrite={isAllowed(userPermissions, "security.group.write")} error={sectionErrors.groups} />}
        {tab === "authorize" && <AuthorizePanel form={authorizeForm} setForm={setAuthorizeForm} decision={decision} running={authorizing} onRun={() => void runAuthorize()} />}
        {tab === "policies" && <PoliciesPanel policies={policies} canRead={canReadPolicies} canWrite={canWritePolicies} error={sectionErrors.policies} editing={editingPolicy} form={policyForm} onCreate={startCreatePolicy} onEdit={startEditPolicy} onCancel={() => setEditingPolicy(undefined)} onChange={setPolicyForm} onSave={() => void submitPolicy()} saving={savingPolicy} />}
        {tab === "approvals" && <SimpleListPanel title="审批记录" eyebrow="SECURITY APPROVALS" icon={<ClipboardCheck size={18} />} error={sectionErrors.approvals} allowed={canReadApprovals} empty="当前租户没有审批记录" items={approvals} renderItem={(item) => <div className="security-row-main"><strong>{item.action_type}</strong><span>{item.status} · 风险 {item.risk_level} · 发起人 {item.requester_id}</span></div>} />}
        {tab === "audits" && <AuditPanel audits={audits} chainValid={chainValid} error={sectionErrors.audits} allowed={canReadAudits} />}
        {tab === "events" && <SimpleListPanel title="安全事件" eyebrow="SECURITY EVENTS" icon={<ShieldAlert size={18} />} error={sectionErrors.events} allowed={canReadEvents} empty="当前租户没有安全事件" items={events} renderItem={(item) => <div className="security-row-main"><strong>{item.summary}</strong><span>{item.event_type} · {item.status} · {item.severity} · {formatTime(item.created_at)}</span></div>} />}
      </>}
    </section>
  );
}

function Overview({ context, permissions }: { context?: SecurityContext; permissions: SecurityPermission[] }) {
  if (!context) return <div className="security-empty panel">无法读取当前身份上下文。</div>;
  return <div className="security-overview">
    <div className="security-card-grid">
      <div className="security-card panel"><div className="security-card-icon"><Fingerprint size={18} /></div><span>当前用户</span><strong>{context.user_id}</strong><small>认证来源：{context.authentication.source}</small></div>
      <div className="security-card panel"><div className="security-card-icon"><FileKey2 size={18} /></div><span>Tenant</span><strong>{context.tenant_id}</strong><small>策略版本：v{context.policy_version}</small></div>
      <div className="security-card panel"><div className="security-card-icon"><ShieldCheck size={18} /></div><span>角色</span><strong>{listValue(context.roles)}</strong><small>{context.permissions.length} 项权限</small></div>
      <div className="security-card panel"><div className="security-card-icon"><TerminalSquare size={18} /></div><span>请求追踪</span><strong>{context.trace_id || "无 trace"}</strong><small>Request ID：{context.request_id}</small></div>
    </div>
    <div className="security-two-column">
      <section className="security-section panel"><div className="panel-heading"><div><span className="eyebrow">PERMISSION SNAPSHOT</span><h2>权限列表</h2></div><span className="count-pill">{permissions.length} 项</span></div>{permissions.length === 0 ? <div className="empty-small">后端没有返回权限明细</div> : <div className="security-table-wrap"><table className="security-table"><thead><tr><th>权限编码</th><th>资源</th><th>动作</th><th>风险</th></tr></thead><tbody>{permissions.map((permission) => <tr key={permission.code}><td><strong>{permission.code}</strong><small>{permission.description || "—"}</small></td><td>{permission.resource_type || "—"}</td><td>{permission.action || "—"}</td><td><span className={`risk-tag ${permission.risk_level || "low"}`}>{permission.risk_level || "low"}</span></td></tr>)}</tbody></table></div>}</section>
      <section className="security-section panel"><div className="panel-heading"><div><span className="eyebrow">RESOURCE SCOPE</span><h2>资源范围</h2></div></div><div className="scope-list"><div><span>部门</span><strong>{listValue(context.resource_scope.department_ids)}</strong></div><div><span>资源 ID</span><strong>{listValue(context.resource_scope.resource_ids)}</strong></div><div><span>数据分级</span><strong>{listValue(context.resource_scope.classifications)}</strong></div></div><div className="security-meta-list"><div><span>Session ID</span><strong>{context.session_id || "—"}</strong></div><div><span>认证时间</span><strong>{formatTime(context.authentication.authenticated_at)}</strong></div></div></section>
    </div>
  </div>;
}

function AuthorizePanel({ form, setForm, decision, running, onRun }: { form: { action: string; resource_type: string; resource_id: string; required_permission: string; classification: string; risk_level: string; requires_approval: boolean }; setForm: (value: typeof form) => void; decision?: SecurityDecision; running: boolean; onRun: () => void }) {
  return <section className="security-section panel"><div className="panel-heading"><div><span className="eyebrow">AUTHORIZATION CHECK</span><h2>权限决策测试</h2><p>使用当前登录主体调用后端策略引擎，验证一次操作会得到 allow、deny 或 require_approval。</p></div><ShieldCheck size={18} /></div><div className="authorize-grid"><label>Action<input value={form.action} onChange={(event) => setForm({ ...form, action: event.target.value })} /></label><label>Resource Type<input value={form.resource_type} onChange={(event) => setForm({ ...form, resource_type: event.target.value })} /></label><label>Resource ID<input value={form.resource_id} onChange={(event) => setForm({ ...form, resource_id: event.target.value })} placeholder="可选" /></label><label>Required Permission<input value={form.required_permission} onChange={(event) => setForm({ ...form, required_permission: event.target.value })} /></label><label>Classification<select value={form.classification} onChange={(event) => setForm({ ...form, classification: event.target.value })}><option>public</option><option>internal</option><option>confidential</option><option>restricted</option></select></label><label>Risk Level<select value={form.risk_level} onChange={(event) => setForm({ ...form, risk_level: event.target.value })}><option>low</option><option>medium</option><option>high</option><option>critical</option></select></label><label className="checkbox-field"><input type="checkbox" checked={form.requires_approval} onChange={(event) => setForm({ ...form, requires_approval: event.target.checked })} />要求审批</label></div><button className="primary-action" onClick={onRun} disabled={running || !form.action || !form.resource_type || !form.required_permission}>{running ? <LoaderCircle className="spin" size={15} /> : <ShieldCheck size={15} />}{running ? "评估中…" : "执行权限评估"}</button>{decision && <div className={`decision-result ${decision.effect}`}><div><span>决策结果</span><strong>{decision.effect}</strong></div><div><span>原因</span><strong>{decision.reason_code}</strong></div><div><span>风险</span><strong>{decision.risk_level}</strong></div><small>命中规则：{decision.matched_rules?.length ? decision.matched_rules.join(", ") : "无"}</small></div>}</section>;
}

function PoliciesPanel({ policies, canRead, canWrite, error, editing, form, onCreate, onEdit, onCancel, onChange, onSave, saving }: { policies: SecurityPolicy[]; canRead: boolean; canWrite: boolean; error?: string; editing?: SecurityPolicy; form: { code: string; priority: number; enabled: boolean; effect: string; actions: string; resource_types: string; conditions: string }; onCreate: () => void; onEdit: (policy: SecurityPolicy) => void; onCancel: () => void; onChange: (value: typeof form) => void; onSave: () => void; saving: boolean }) {
  if (!canRead) return <PermissionDenied title="安全策略" required="security.policy.read" />;
  return <div className="security-two-column"><section className="security-section panel"><div className="panel-heading"><div><span className="eyebrow">POLICY ENGINE</span><h2>策略列表</h2></div>{canWrite && <button className="secondary-action" onClick={onCreate}><Plus size={14} />新建策略</button>}</div>{error && <div className="inline-error">{error}</div>}{policies.length === 0 ? <div className="empty-small">当前租户没有策略</div> : <div className="policy-list">{policies.map((policy) => <button className="policy-row" key={policy.id} onClick={() => canWrite && onEdit(policy)}><div><strong>{policy.code}</strong><span>优先级 {policy.priority} · v{policy.version} · {policy.enabled ? "启用" : "停用"}</span></div><div><span className={`effect-tag ${policy.effect}`}>{policy.effect}</span><small>{policy.actions.join(", ") || "所有动作"}</small></div></button>)}</div>}</section><section className="security-section panel"><div className="panel-heading"><div><span className="eyebrow">POLICY EDITOR</span><h2>{editing ? "编辑策略" : "策略编辑器"}</h2></div></div>{!canWrite ? <PermissionDenied title="策略写入" required="security.policy.write" /> : <div className="policy-form"><label>Code<input value={form.code} onChange={(event) => onChange({ ...form, code: event.target.value })} placeholder="例如 security.read" /></label><div className="form-row"><label>Priority<input type="number" value={form.priority} onChange={(event) => onChange({ ...form, priority: Number(event.target.value) })} /></label><label>Effect<select value={form.effect} onChange={(event) => onChange({ ...form, effect: event.target.value })}><option value="allow">allow</option><option value="deny">deny</option><option value="require_approval">require_approval</option></select></label></div><label className="checkbox-field"><input type="checkbox" checked={form.enabled} onChange={(event) => onChange({ ...form, enabled: event.target.checked })} />启用策略</label><label>Actions<input value={form.actions} onChange={(event) => onChange({ ...form, actions: event.target.value })} placeholder="逗号分隔，例如 read,write" /></label><label>Resource Types<input value={form.resource_types} onChange={(event) => onChange({ ...form, resource_types: event.target.value })} placeholder="逗号分隔，例如 knowledge_base" /></label><label>Conditions（JSON）<textarea rows={6} value={form.conditions} onChange={(event) => onChange({ ...form, conditions: event.target.value })} /></label><div className="form-actions"><button className="secondary-action" onClick={onCancel}>取消</button><button className="primary-action" onClick={onSave} disabled={saving || !form.code.trim()}>{saving ? <LoaderCircle className="spin" size={15} /> : <CheckCircle2 size={15} />}{saving ? "保存中…" : editing ? "保存修改" : "创建策略"}</button></div></div>}</section></div>;
}

function AuditPanel({ audits, chainValid, error, allowed }: { audits: SecurityAudit[]; chainValid?: boolean; error?: string; allowed: boolean }) {
  if (!allowed) return <PermissionDenied title="审计日志" required="security.audit.read" />;
  return <section className="security-section panel"><div className="panel-heading"><div><span className="eyebrow">IMMUTABLE AUDIT LOG</span><h2>审计日志</h2></div><span className={`chain-status ${chainValid ? "valid" : "invalid"}`}>{chainValid === undefined ? "未校验" : chainValid ? "链校验通过" : "链校验失败"}</span></div>{error && <div className="inline-error">{error}</div>}{audits.length === 0 ? <div className="empty-small">暂无审计记录</div> : <div className="audit-list">{audits.map((item) => <article className="audit-row" key={item.id}><div className="audit-row-head"><strong>{item.action}</strong><span>{item.decision} · {item.risk_level} · {formatTime(item.created_at)}</span></div><p>{item.reason_code} · {item.resource_type}{item.resource_id ? `/${item.resource_id}` : ""}</p><small>user {item.user_id} · trace {item.trace_id || "—"} · request {item.request_id}</small></article>)}</div>}</section>;
}

function SimpleListPanel<T>({ title, eyebrow, icon, items, allowed, error, empty, renderItem }: { title: string; eyebrow: string; icon: ReactNode; items: T[]; allowed: boolean; error?: string; empty: string; renderItem: (item: T) => ReactNode }) {
  if (!allowed) return <PermissionDenied title={title} required={title === "审批记录" ? "security.approval.read" : "security.event.read"} />;
  return <section className="security-section panel"><div className="panel-heading"><div><span className="eyebrow">{icon}{eyebrow}</span><h2>{title}</h2></div><span className="count-pill">{items.length} 条</span></div>{error && <div className="inline-error">{error}</div>}{items.length === 0 ? <div className="empty-small">{empty}</div> : <div className="security-list">{items.map((item, index) => <article className="security-row" key={index}>{renderItem(item)}</article>)}</div>}</section>;
}

function PermissionDenied({ title, required }: { title: string; required: string }) {
  return <section className="security-denied panel"><ShieldAlert size={26} /><h2>无权查看{title}</h2><p>当前用户缺少后端权限 <code>{required}</code>。前端仅隐藏/提示入口，不能绕过服务端校验。</p></section>;
}

function GroupsPanel({ groups, organizations, form, onChange, onSave, saving, allowed, canWrite, error }: { groups: SecurityGroup[]; organizations: SecurityOrganizationUnit[]; form: { code: string; name: string; userId: string }; onChange: (value: typeof form) => void; onSave: () => void; saving: boolean; allowed: boolean; canWrite: boolean; error?: string }) {
  if (!allowed) return <PermissionDenied title="组织与权限组" required="security.group.read" />;
  return <div className="security-two-column"><section className="security-section panel"><div className="panel-heading"><div><span className="eyebrow">ORGANIZATION TREE</span><h2>组织架构</h2></div><span className="count-pill">{organizations.length} 个节点</span></div>{organizations.length === 0 ? <div className="empty-small">暂无组织节点</div> : <div className="security-list">{organizations.map((item) => <article className="security-row" key={item.id}><div className="security-row-main"><strong>{item.name}</strong><span>{item.code} · {item.unit_type} · {item.path}</span></div></article>)}</div>}</section><section className="security-section panel"><div className="panel-heading"><div><span className="eyebrow">PERMISSION GROUPS</span><h2>权限组</h2></div><span className="count-pill">{groups.length} 个</span></div>{error && <div className="inline-error">{error}</div>}{groups.length === 0 ? <div className="empty-small">暂无权限组</div> : <div className="security-list">{groups.map((item) => <article className="security-row" key={item.id}><div className="security-row-main"><strong>{item.name}</strong><span>{item.code} · {item.group_type} · {item.status}</span></div></article>)}</div>}{canWrite && <div className="policy-form group-form"><label>权限组编码<input value={form.code} onChange={(event) => onChange({ ...form, code: event.target.value })} placeholder="例如 oncall-operators" /></label><label>权限组名称<input value={form.name} onChange={(event) => onChange({ ...form, name: event.target.value })} placeholder="例如 值班运检组" /></label><label>初始成员（可选）<input value={form.userId} onChange={(event) => onChange({ ...form, userId: event.target.value })} placeholder="用户 ID" /></label><button className="primary-action" onClick={onSave} disabled={saving || !form.code.trim() || !form.name.trim()}>{saving ? "保存中…" : "创建权限组"}</button></div>}</section></div>;
}
