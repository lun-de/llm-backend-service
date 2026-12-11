export type AgentEvent = {
  event_id?: string;
  task_id?: string;
  request_id?: string;
  type?: string;
  sequence?: number;
  step_number?: number;
  summary?: string;
  tool_call_id?: string | null;
  tool_name?: string | null;
  data?: unknown;
  created_at?: string;
};

export type AgentTask = {
  id: string;
  conversation_id?: string | null;
  goal: string;
  status: string;
  current_step: number;
  tool_call_count: number;
  final_answer?: string | null;
  error_code?: string | null;
  error_message?: string | null;
  error_retryable: boolean;
  input_tokens: number;
  output_tokens: number;
  total_tokens: number;
  resume_allowed: boolean;
  cancel_requested_at?: string | null;
  created_at: string;
  updated_at: string;
};

export type AgentTaskPage = {
  items: AgentTask[];
  total: number;
  limit: number;
  offset: number;
};

export type ToolSchema = {
  name: string;
  description: string;
  parameters?: Record<string, unknown>;
};

export type KnowledgeBase = {
  id: string;
  name: string;
  description?: string | null;
  embedding_provider: string;
  embedding_model: string;
  embedding_dimension: number;
  chunk_strategy: string;
  chunk_size: number;
  chunk_overlap: number;
  created_at: string;
  updated_at: string;
};

export type KnowledgeDocument = {
  id: string;
  knowledge_base_id: string;
  filename: string;
  file_type: string;
  mime_type: string;
  file_size: number;
  file_hash: string;
  status: string;
  error_code?: string | null;
  error_message?: string | null;
  attempt_count: number;
  chunk_count: number;
  processed_at?: string | null;
  created_at: string;
  updated_at: string;
};

export type RetrievalItem = {
  chunk_id: string;
  document_id: string;
  knowledge_base_id: string;
  filename: string;
  file_type: string;
  chunk_index: number;
  content: string;
  token_count: number;
  metadata: Record<string, unknown>;
  retrieval_score: number;
  original_rank: number;
  reranked_rank: number;
  rerank_score?: number | null;
};

export type RetrievalResponse = {
  results: RetrievalItem[];
  query_model: string;
  embedding_ms: number;
  vector_search_ms: number;
  rerank_ms: number;
  retrieval_ms: number;
  rerank_applied: boolean;
  rerank_status: string;
  rerank_provider: string;
  rerank_model?: string | null;
  applied_filters: Record<string, unknown>;
};

export type AgentRunPayload = {
  input: string;
  allowed_tools?: string[];
  enable_planning?: boolean;
  timeout_seconds?: number;
};

export type ErrorCollectionEvent = {
  eventId?: string | number;
  id?: string | number;
  signatureId?: string | number;
  status?: string;
  title?: string;
  assignee?: string | null;
  severity?: string;
  version?: number;
  createdAt?: string;
  updatedAt?: string;
  serviceName?: string;
  moduleName?: string;
  region?: string;
  fingerprint?: string;
  occurrenceCount?: number;
  latestSample?: {
    occurredAt?: string;
    rawMessage?: string;
    stackTrace?: string;
    traceId?: string;
    requestId?: string;
    podName?: string;
  } | null;
  resolution?: string | null;
  closeReason?: string | null;
  closedBy?: string | null;
  closedAt?: string | null;
  [key: string]: unknown;
};

export type UnresolvedEventsResponse = {
  items: ErrorCollectionEvent[];
  total: number;
  page: number;
  pageSize: number;
};

export type PendingErrorSignature = {
  id?: string | number;
  signatureId?: string | number;
  fingerprint?: string;
  fingerprintVersion?: string;
  serviceName?: string;
  moduleName?: string;
  environment?: string;
  region?: string;
  exceptionType?: string | null;
  normalizedMessage?: string;
  severity?: string;
  reviewDecision?: string;
  firstSeenAt?: string;
  lastSeenAt?: string;
  occurrenceCount?: number;
  observedCount?: number;
  version?: number;
  [key: string]: unknown;
};

export type PendingErrorSignaturesResponse = {
  items: PendingErrorSignature[];
  total: number;
  page: number;
  pageSize: number;
  hasMore?: boolean;
};

export type RAGAnswerResponse = {
  answer: string;
  model: string | null;
  sources: Array<{
    source_id: string;
    filename: string;
    chunk_index: number;
    content_excerpt: string;
    retrieval_score: number;
  }>;
  timing: { retrieval_ms: number; context_ms: number; generation_ms: number; total_ms: number };
  grounded: boolean;
  rerank_status: string;
};

export type SecurityResourceScope = {
  department_ids: string[];
  resource_ids: string[];
  classifications: string[];
};

export type SecurityAuthentication = {
  source: string;
  authenticated_at: string;
  issuer?: string | null;
  token_id?: string | null;
};

export type SecurityContext = {
  user_id: string;
  tenant_id: string;
  request_id: string;
  trace_id?: string | null;
  session_id?: string | null;
  conversation_id?: string | null;
  agent_id?: string | null;
  workflow_id?: string | null;
  roles: string[];
  permissions: string[];
  permission_group_ids?: string[];
  resource_scope: SecurityResourceScope;
  authentication: SecurityAuthentication;
  policy_version: number;
};

export type SecurityPermission = {
  code: string;
  description?: string | null;
  resource_type?: string | null;
  action?: string | null;
  risk_level?: string | null;
};

export type SecurityPermissionSnapshot = {
  roles: string[];
  permissions: SecurityPermission[];
  policy_version: number;
};

export type SecurityGroup = { id: string; code: string; name: string; description?: string | null; group_type: string; organization_unit_id?: string | null; status: string };
export type SecurityOrganizationUnit = { id: string; code: string; name: string; unit_type: string; parent_id?: string | null; path: string; level: number; status: string };

export type SecurityDecision = {
  effect: string;
  risk_level: string;
  reason_code: string;
  policy_id?: string | null;
  matched_rules: string[];
  [key: string]: unknown;
};

export type SecurityPolicy = {
  id: string;
  tenant_id: string;
  code: string;
  version: number;
  priority: number;
  enabled: boolean;
  effect: "allow" | "deny" | "require_approval" | string;
  actions: string[];
  resource_types: string[];
  conditions: Record<string, unknown>;
  created_at: string;
};

export type SecurityApproval = {
  id: string;
  workflow_id: string;
  status: string;
  action_type: string;
  requester_id: string;
  decided_by?: string | null;
  risk_level: string;
  expires_at?: string | null;
};

export type SecurityAudit = {
  id: string;
  request_id: string;
  trace_id?: string | null;
  user_id: string;
  action: string;
  resource_type: string;
  resource_id?: string | null;
  decision: string;
  risk_level: string;
  reason_code: string;
  event_data: Record<string, unknown>;
  previous_hash?: string | null;
  event_hash?: string | null;
  created_at: string;
};

export type SecurityEvent = {
  id: string;
  request_id: string;
  user_id: string;
  event_type: string;
  severity: string;
  status: string;
  summary: string;
  details: Record<string, unknown>;
  created_at: string;
};

