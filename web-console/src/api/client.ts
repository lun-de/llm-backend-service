import type {
  AgentEvent,
  AgentRunPayload,
  AgentTask,
  AgentTaskPage,
  KnowledgeBase,
  KnowledgeDocument,
  RetrievalResponse,
  ToolSchema,
  ErrorCollectionEvent,
  UnresolvedEventsResponse,
  PendingErrorSignature,
  PendingErrorSignaturesResponse,
  RAGAnswerResponse,
  SecurityApproval,
  SecurityAudit,
  SecurityContext,
  SecurityDecision,
  SecurityEvent,
  SecurityPermissionSnapshot,
  SecurityPolicy,
  SecurityGroup,
  SecurityOrganizationUnit,
} from "./types";

const API_BASE_URL = (import.meta.env.VITE_API_BASE_URL ?? "").replace(/\/$/, "");

function headers(): HeadersInit {
  const result: Record<string, string> = { "Content-Type": "application/json" };
  const userId = window.localStorage.getItem("llm_user_id") || import.meta.env.VITE_DEV_USER_ID;
  if (userId) result["X-User-ID"] = userId;
  const token = window.localStorage.getItem("llm_access_token");
  if (token) result.Authorization = `Bearer ${token}`;
  return result;
}

export async function login(username: string, password: string): Promise<{ access_token: string; user_id: string; tenant_id: string }> {
  const body = await request<{ data: { access_token: string; user_id: string; tenant_id: string } }>("/api/v1/auth/login", {
    method: "POST",
    body: JSON.stringify({ username, password }),
  });
  window.localStorage.setItem("llm_access_token", body.data.access_token);
  window.localStorage.setItem("llm_user_id", body.data.user_id);
  return body.data;
}

export function logout(): void {
  window.localStorage.removeItem("llm_access_token");
  window.localStorage.removeItem("llm_user_id");
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${API_BASE_URL}${path}`, {
    ...init,
    headers: { ...headers(), ...(init?.headers ?? {}) },
  });
  const body = (await response.json().catch(() => undefined)) as T | { detail?: string } | undefined;
  if (!response.ok) {
    const errorBody = body as { detail?: string; error?: { message?: string } } | undefined;
    const detail = errorBody?.detail || errorBody?.error?.message;
    throw new Error(detail || `请求失败（${response.status}）`);
  }
  return body as T;
}

export async function listUnresolvedEvents(filters: {
  statuses?: string[];
  region?: string;
  service?: string;
  severity?: string;
  assignee?: string;
  keyword?: string;
  page?: number;
  pageSize?: number;
} = {}): Promise<UnresolvedEventsResponse> {
  const params = new URLSearchParams();
  for (const status of filters.statuses ?? []) params.append("statuses", status);
  for (const [key, value] of Object.entries(filters)) {
    if (key === "statuses") continue;
    if (value !== undefined && value !== "") params.set(key, String(value));
  }
  const query = params.toString();
  const body = await request<{ data: UnresolvedEventsResponse }>(`/api/v1/error-collection/events/unresolved${query ? `?${query}` : ""}`);
  return body.data;
}

export async function listCompletedEvents(filters: {
  statuses?: string[];
  region?: string;
  service?: string;
  severity?: string;
  assignee?: string;
  keyword?: string;
  page?: number;
  pageSize?: number;
} = {}): Promise<UnresolvedEventsResponse> {
  const params = new URLSearchParams();
  for (const status of filters.statuses ?? []) params.append("statuses", status);
  for (const [key, value] of Object.entries(filters)) {
    if (key === "statuses") continue;
    if (value !== undefined && value !== "") params.set(key, String(value));
  }
  const query = params.toString();
  const body = await request<{ data: UnresolvedEventsResponse }>(
    `/api/v1/error-collection/events/completed${query ? `?${query}` : ""}`,
  );
  return body.data;
}

export async function getDailyReport(reportAsOf?: string): Promise<{ markdown: string; reportAsOf?: string | null }> {
  const query = reportAsOf ? `?reportAsOf=${encodeURIComponent(reportAsOf)}` : "";
  const body = await request<{ data: { markdown: string; reportAsOf?: string | null } }>(
    `/api/v1/error-collection/reports/daily${query}`,
  );
  return body.data;
}

export async function getErrorCollectionEvent(eventId: string | number): Promise<ErrorCollectionEvent> {
  const body = await request<{ data: ErrorCollectionEvent }>(`/api/v1/error-collection/events/${encodeURIComponent(String(eventId))}`);
  return body.data;
}

export async function updateErrorCollectionEvent(eventId: string | number, payload: {
  status: string;
  assignee?: string;
  comment?: string;
  expectedVersion: number;
  operationId: string;
}): Promise<ErrorCollectionEvent> {
  const body = await request<{ data: ErrorCollectionEvent }>(`/api/v1/error-collection/events/${encodeURIComponent(String(eventId))}`, {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
  return body.data;
}

export async function closeErrorCollectionEvent(eventId: string | number, payload: {
  expectedVersion: number;
  closeReason: string;
  resolution: string;
  evidence?: string;
  operationId: string;
}): Promise<ErrorCollectionEvent> {
  const body = await request<{ data: ErrorCollectionEvent }>(`/api/v1/error-collection/events/${encodeURIComponent(String(eventId))}/close`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
  return body.data;
}

export async function listPendingErrorSignatures(filters: {
  fingerprint?: string;
  service?: string;
  region?: string;
  page?: number;
  pageSize?: number;
} = {}): Promise<PendingErrorSignaturesResponse> {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(filters)) {
    if (value !== undefined && value !== "") params.set(key, String(value));
  }
  const query = params.toString();
  const body = await request<{ data: PendingErrorSignaturesResponse }>(
    `/api/v1/error-collection/signatures/pending${query ? `?${query}` : ""}`,
  );
  return body.data;
}

export async function reviewErrorSignature(signatureId: string | number, payload: {
  decision: "IGNORE" | "ACTION_REQUIRED";
  reason: string;
  operationId: string;
}): Promise<unknown> {
  const body = await request<{ data: unknown }>(
    `/api/v1/error-collection/signatures/${encodeURIComponent(String(signatureId))}/review`,
    { method: "POST", body: JSON.stringify(payload) },
  );
  return body.data;
}

export async function listTools(): Promise<ToolSchema[]> {
  const body = await request<{ data?: { items?: ToolSchema[] }; items?: ToolSchema[] }>("/api/v1/tools");
  return body.data?.items ?? body.items ?? [];
}

export async function cancelAgent(taskId: string): Promise<void> {
  await request(`/api/v1/agents/tasks/${taskId}/cancel`, { method: "POST", body: "{}" });
}

export async function getAgentTask(taskId: string): Promise<AgentTask> {
  const body = await request<{ data: AgentTask }>(`/api/v1/agents/tasks/${taskId}`);
  return body.data;
}

export async function listAgentTasks(limit = 50, offset = 0): Promise<AgentTaskPage> {
  const body = await request<{ data: AgentTaskPage }>(
    `/api/v1/agents/tasks?limit=${limit}&offset=${offset}`,
  );
  return body.data;
}

export async function getAgentEvents(taskId: string, afterSequence = 0, limit = 1000): Promise<AgentEvent[]> {
  const body = await request<{ data: { items: Array<{
    id: string;
    task_id: string;
    request_id: string;
    event_type: string;
    sequence: number;
    step_number: number;
    tool_call_id?: string | null;
    tool_name?: string | null;
    summary: string;
    event_data: unknown;
    created_at: string;
  }> } }>(
    `/api/v1/agents/tasks/${taskId}/events?after_sequence=${afterSequence}&limit=${limit}`,
  );
  return body.data.items.map((event) => ({
    event_id: event.id,
    task_id: event.task_id,
    request_id: event.request_id,
    type: event.event_type,
    sequence: event.sequence,
    step_number: event.step_number,
    tool_call_id: event.tool_call_id,
    tool_name: event.tool_name,
    summary: event.summary,
    data: event.event_data,
    created_at: event.created_at,
  }));
}

export async function listKnowledgeBases(): Promise<KnowledgeBase[]> {
  const body = await request<{ data: { items: KnowledgeBase[] } }>("/api/v1/knowledge-bases");
  return body.data.items;
}

export async function createKnowledgeBase(name: string, description?: string): Promise<KnowledgeBase> {
  const body = await request<{ data: KnowledgeBase }>("/api/v1/knowledge-bases", {
    method: "POST",
    body: JSON.stringify({ name, description: description || null }),
  });
  return body.data;
}

export async function listDocuments(knowledgeBaseId: string): Promise<KnowledgeDocument[]> {
  const body = await request<{ data: { items: KnowledgeDocument[] } }>(
    `/api/v1/knowledge-bases/${knowledgeBaseId}/documents`,
  );
  return body.data.items;
}

export async function uploadDocument(knowledgeBaseId: string, file: File): Promise<KnowledgeDocument> {
  const form = new FormData();
  form.append("file", file);
  const response = await fetch(`${API_BASE_URL}/api/v1/knowledge-bases/${knowledgeBaseId}/documents`, {
    method: "POST",
    headers: (() => {
      const result: Record<string, string> = {};
      const userId = window.localStorage.getItem("llm_user_id") || import.meta.env.VITE_DEV_USER_ID;
      if (userId) result["X-User-ID"] = userId;
      const token = window.localStorage.getItem("llm_access_token");
      if (token) result.Authorization = `Bearer ${token}`;
      return result;
    })(),
    body: form,
  });
  const body = (await response.json().catch(() => undefined)) as {
    data?: KnowledgeDocument;
    detail?: string;
    error?: { message?: string };
  } | undefined;
  if (!response.ok || !body?.data) {
    const code = body?.error && "code" in body.error ? String((body.error as { code?: unknown }).code ?? "") : "";
    const message = body?.detail || body?.error?.message || `文档上传失败（${response.status}）`;
    throw new Error(code ? `${message} [${code}]` : message);
  }
  return body.data;
}

export async function searchKnowledgeBase(payload: {
  knowledge_base_id: string;
  query: string;
  top_k?: number;
  similarity_threshold?: number;
}): Promise<RetrievalResponse> {
  const body = await request<{ data: RetrievalResponse }>("/api/v1/retrieval/search", {
    method: "POST",
    body: JSON.stringify(payload),
  });
  return body.data;
}

export async function autoRagChat(payload: { question: string; top_k?: number }): Promise<RAGAnswerResponse> {
  const body = await request<{ data: RAGAnswerResponse }>("/api/v1/rag/auto-chat", {
    method: "POST",
    body: JSON.stringify(payload),
  });
  return body.data;
}

export async function getSecurityMe(): Promise<SecurityContext> {
  const body = await request<{ data: SecurityContext }>("/api/v1/security/me");
  return body.data;
}

export async function getSecurityPermissions(): Promise<SecurityPermissionSnapshot> {
  const body = await request<{ data: SecurityPermissionSnapshot }>("/api/v1/security/permissions");
  return body.data;
}

export async function authorizeSecurity(payload: {
  action: string;
  resource_type: string;
  resource_id?: string;
  required_permission: string;
  department_id?: string;
  classification?: string;
  risk_level?: string;
  requires_approval?: boolean;
}): Promise<SecurityDecision> {
  const body = await request<{ data: SecurityDecision }>("/api/v1/security/authorize", {
    method: "POST",
    body: JSON.stringify(payload),
  });
  return body.data;
}

export async function listSecurityPolicies(): Promise<SecurityPolicy[]> {
  const body = await request<{ data: SecurityPolicy[] }>("/api/v1/security/policies");
  return body.data;
}

export async function saveSecurityPolicy(payload: {
  id?: string;
  code: string;
  priority: number;
  enabled: boolean;
  effect: string;
  actions: string[];
  resource_types: string[];
  conditions: Record<string, unknown>;
}): Promise<SecurityPolicy> {
  const path = payload.id ? `/api/v1/security/policies/${encodeURIComponent(payload.id)}` : "/api/v1/security/policies";
  const body = await request<{ data: SecurityPolicy }>(path, {
    method: payload.id ? "PUT" : "POST",
    body: JSON.stringify({
      code: payload.code,
      priority: payload.priority,
      enabled: payload.enabled,
      effect: payload.effect,
      actions: payload.actions,
      resource_types: payload.resource_types,
      conditions: payload.conditions,
    }),
  });
  return body.data;
}

export async function listSecurityApprovals(status?: string): Promise<SecurityApproval[]> {
  const query = status ? `?approval_status=${encodeURIComponent(status)}` : "";
  const body = await request<{ data: SecurityApproval[] }>(`/api/v1/security/approvals${query}`);
  return body.data;
}

export async function listSecurityAudits(params: { user_id?: string; trace_id?: string; limit?: number } = {}): Promise<{ chain_valid: boolean; items: SecurityAudit[] }> {
  const query = new URLSearchParams();
  if (params.user_id) query.set("user_id", params.user_id);
  if (params.trace_id) query.set("trace_id", params.trace_id);
  query.set("limit", String(params.limit ?? 100));
  const body = await request<{ data: { chain_valid: boolean; items: SecurityAudit[] } }>(`/api/v1/security/audits?${query}`);
  return body.data;
}

export async function listSecurityEvents(params: { status?: string; limit?: number } = {}): Promise<SecurityEvent[]> {
  const query = new URLSearchParams();
  if (params.status) query.set("event_status", params.status);
  query.set("limit", String(params.limit ?? 100));
  const body = await request<{ data: SecurityEvent[] }>(`/api/v1/security/events?${query}`);
  return body.data;
}

export async function listSecurityGroups(): Promise<SecurityGroup[]> {
  const body = await request<{ data: SecurityGroup[] }>("/api/v1/security/groups");
  return body.data;
}

export async function listSecurityOrganizationUnits(): Promise<SecurityOrganizationUnit[]> {
  const body = await request<{ data: SecurityOrganizationUnit[] }>("/api/v1/security/organization-units");
  return body.data;
}

export async function createSecurityGroup(payload: { code: string; name: string; description?: string; group_type?: string }): Promise<SecurityGroup> {
  const body = await request<{ data: SecurityGroup }>("/api/v1/security/groups", { method: "POST", body: JSON.stringify(payload) });
  return body.data;
}

export async function addSecurityGroupMember(groupId: string, userId: string): Promise<void> {
  await request(`/api/v1/security/groups/${encodeURIComponent(groupId)}/members`, { method: "POST", body: JSON.stringify({ user_id: userId }) });
}

export async function* streamAgent(payload: AgentRunPayload): AsyncGenerator<AgentEvent> {
  const response = await fetch(`${API_BASE_URL}/api/v1/agents/run/stream`, {
    method: "POST",
    headers: headers(),
    body: JSON.stringify(payload),
  });
  if (!response.ok || !response.body) {
    const text = await response.text().catch(() => "");
    throw new Error(text || `Agent 请求失败（${response.status}）`);
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  try {
    while (true) {
      const { value, done } = await reader.read();
      buffer += decoder.decode(value ?? new Uint8Array(), { stream: !done });
      const frames = buffer.split("\n\n");
      buffer = frames.pop() ?? "";
      for (const frame of frames) {
        const lines = frame.split("\n");
        const dataLine = lines.find((line) => line.startsWith("data:"));
        if (!dataLine) continue;
        const raw = dataLine.slice(5).trim();
        if (!raw) continue;
        try {
          yield JSON.parse(raw) as AgentEvent;
        } catch {
          yield { type: "raw", summary: raw };
        }
      }
      if (done) break;
    }
  } finally {
    reader.releaseLock();
  }
}
