import { useEffect, useMemo, useState } from "react";
import { AlertCircle, CheckCircle2, ChevronRight, Clock3, LoaderCircle, RefreshCw, Search, ShieldAlert, Ticket, UserRound, X } from "lucide-react";
import { closeErrorCollectionEvent, getErrorCollectionEvent, listCompletedEvents, listUnresolvedEvents, updateErrorCollectionEvent } from "../api/client";
import type { ErrorCollectionEvent } from "../api/types";

function eventId(event: ErrorCollectionEvent): string {
  return String(event.eventId ?? event.id ?? "");
}

function value(event: ErrorCollectionEvent | null, key: string, fallback = "-"): string {
  const result = event?.[key];
  return result === undefined || result === null || result === "" ? fallback : String(result);
}

function formatDate(raw?: string): string {
  if (!raw) return "-";
  const date = new Date(raw);
  return Number.isNaN(date.getTime()) ? raw : date.toLocaleString("zh-CN", { hour12: false });
}

function operationId(): string {
  return typeof crypto !== "undefined" && crypto.randomUUID ? crypto.randomUUID() : `web-${Date.now()}`;
}

export function EventsPage() {
  const [activeTab, setActiveTab] = useState<"open" | "completed">("open");
  const [events, setEvents] = useState<ErrorCollectionEvent[]>([]);
  const [total, setTotal] = useState(0);
  const [filters, setFilters] = useState({ region: "", service: "", severity: "", assignee: "", keyword: "" });
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [detail, setDetail] = useState<ErrorCollectionEvent | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [status, setStatus] = useState("IN_PROGRESS");
  const [assignee, setAssignee] = useState("");
  const [comment, setComment] = useState("");
  const [closeReason, setCloseReason] = useState("");
  const [resolution, setResolution] = useState("");
  const [evidence, setEvidence] = useState("");
  const [saving, setSaving] = useState(false);

  const selected = useMemo(() => events.find((item) => eventId(item) === selectedId) ?? null, [events, selectedId]);

  async function load() {
    setLoading(true);
    setError("");
    try {
      const result = await (activeTab === "open" ? listUnresolvedEvents : listCompletedEvents)({
        ...filters,
        statuses: activeTab === "open" ? ["OPEN", "IN_PROGRESS", "REOPENED"] : ["RESOLVED", "CLOSED"],
      });
      setEvents(result.items);
      setTotal(result.total);
      if (selectedId && !result.items.some((item) => eventId(item) === selectedId)) {
        setSelectedId(null);
        setDetail(null);
      }
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "事件列表查询失败");
    } finally {
      setLoading(false);
    }
  }

  async function selectEvent(item: ErrorCollectionEvent) {
    const id = eventId(item);
    if (!id) return;
    setSelectedId(id);
    setDetailLoading(true);
    setError("");
    try {
      const result = await getErrorCollectionEvent(id);
      setDetail(result);
      setStatus(value(result, "status", "IN_PROGRESS"));
      setAssignee(value(result, "assignee", ""));
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "事件详情查询失败");
      setDetail(item);
    } finally {
      setDetailLoading(false);
    }
  }

  async function saveUpdate() {
    const current = detail ?? selected;
    if (!current || !eventId(current)) return;
    setSaving(true);
    setError("");
    try {
      const updated = await updateErrorCollectionEvent(eventId(current), {
        status,
        assignee: assignee || undefined,
        comment: comment || undefined,
        expectedVersion: Number(current.version ?? 0),
        operationId: operationId(),
      });
      setDetail(updated);
      setComment("");
      await load();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "事件更新失败");
    } finally {
      setSaving(false);
    }
  }

  async function closeSelected() {
    const current = detail ?? selected;
    if (!current || !eventId(current) || !closeReason.trim() || !resolution.trim()) return;
    setSaving(true);
    setError("");
    try {
      await closeErrorCollectionEvent(eventId(current), {
        expectedVersion: Number(current.version ?? 0),
        closeReason: closeReason.trim(),
        resolution: resolution.trim(),
        evidence: evidence.trim() || undefined,
        operationId: operationId(),
      });
      setSelectedId(null);
      setDetail(null);
      setCloseReason("");
      setResolution("");
      setEvidence("");
      await load();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "事件关闭失败");
    } finally {
      setSaving(false);
    }
  }

  useEffect(() => { void load(); }, [activeTab]);

  const current = detail ?? selected;
  return <section className="events-page">
    <div className="events-heading">
      <div><span className="eyebrow"><Ticket size={13} /> ERROR COLLECTION</span><h1>事件列表</h1><p>按未完成和已完成状态查看错误收集事件，并跟进处理进展。</p></div>
      <button className="secondary-action" onClick={() => void load()} disabled={loading}><RefreshCw size={15} className={loading ? "spin" : ""} />刷新</button>
    </div>
    <div className="event-tabs panel">
      <button className={activeTab === "open" ? "active" : ""} onClick={() => { setActiveTab("open"); setSelectedId(null); setDetail(null); }}>未完成<span>OPEN · IN_PROGRESS · REOPENED</span></button>
      <button className={activeTab === "completed" ? "active" : ""} onClick={() => { setActiveTab("completed"); setSelectedId(null); setDetail(null); }}>已完成<span>RESOLVED · CLOSED</span></button>
    </div>
    <div className="event-filter panel"><div className="event-filter-grid">
      <input value={filters.keyword} onChange={(event) => setFilters({ ...filters, keyword: event.target.value })} placeholder="关键词 / 标题 / 指纹" />
      <input value={filters.region} onChange={(event) => setFilters({ ...filters, region: event.target.value })} placeholder="区域，如 id" />
      <input value={filters.service} onChange={(event) => setFilters({ ...filters, service: event.target.value })} placeholder="服务名" />
      <input value={filters.severity} onChange={(event) => setFilters({ ...filters, severity: event.target.value })} placeholder="严重级别" />
      <input value={filters.assignee} onChange={(event) => setFilters({ ...filters, assignee: event.target.value })} placeholder="负责人" />
      <button className="primary-action" onClick={() => void load()} disabled={loading}><Search size={15} />查询</button>
    </div></div>
    {error && <div className="error-banner"><AlertCircle size={15} />{error}</div>}
    <div className="events-layout">
      <div className="events-list panel"><div className="panel-heading"><div><span className="eyebrow">{activeTab === "open" ? "OPEN WORK" : "COMPLETED WORK"}</span><h2>{activeTab === "open" ? "未完成事件" : "已完成事件"}</h2></div><span className="count-pill">{total} 条</span></div>
        {loading ? <div className="loading-line"><LoaderCircle size={16} className="spin" />正在查询{activeTab === "open" ? "未完成" : "已完成"}事件…</div> : events.length === 0 ? <div className="empty-small"><CheckCircle2 size={23} /><span>当前没有匹配的{activeTab === "open" ? "未完成" : "已完成"}事件</span></div> : <div className="event-card-list">{events.map((item) => <button className={`event-card ${eventId(item) === selectedId ? "active" : ""}`} key={eventId(item)} onClick={() => void selectEvent(item)}><div className="event-card-icon"><ShieldAlert size={15} /></div><div className="event-card-main"><div className="event-card-title"><strong>{value(item, "title", "未命名事件")}</strong><span className={`event-status status-${value(item, "status", "OPEN").toLowerCase()}`}>{value(item, "status")}</span></div><div className="event-card-facts"><span>服务：{value(item, "serviceName", value(item, "service", "未知服务"))}</span><span>区域：{value(item, "region", value(item, "idc", "未知区域"))}</span><span>级别：{value(item, "severity", "未知")}</span></div><small>#{eventId(item)} · 发生 {Number(item.occurrenceCount ?? 0).toLocaleString()} 次 · 更新于 {formatDate(item.updatedAt)}</small></div><ChevronRight size={15} /></button>)}</div>}
      </div>
      <aside className={`event-detail panel ${selectedId ? "open" : ""}`}>
        {!selectedId ? <div className="empty-state"><Ticket size={30} /><p>选择左侧事件查看详情<br />可查看最新样本、版本和处理历史</p></div> : detailLoading ? <div className="loading-line"><LoaderCircle size={16} className="spin" />正在加载详情…</div> : <>
          <div className="panel-heading"><div><span className="eyebrow">EVENT DETAIL</span><h2>{value(current, "title", "未命名事件")}</h2></div><button className="icon-button" onClick={() => { setSelectedId(null); setDetail(null); }}><X size={16} /></button></div>
          <div className="event-meta-grid"><span>事件 ID<strong>{eventId(current!)}</strong></span><span>状态<strong>{value(current, "status")}</strong></span><span>版本<strong>{value(current, "version", "0")}</strong></span><span>负责人<strong><UserRound size={12} /> {value(current, "assignee")}</strong></span><span>服务<strong>{value(current, "serviceName", value(current, "service", "未知服务"))}</strong></span><span>区域<strong>{value(current, "region", value(current, "idc", "未知区域"))}</strong></span></div>
          <div className="event-sample"><div><Clock3 size={14} />最新样本</div><pre>{value((current?.latestSample ?? null) as ErrorCollectionEvent | null, "rawMessage", "暂无样本")}</pre></div>
          {activeTab === "open" && <><div className="event-form"><h3>更新处理进展</h3><div className="event-form-row"><select value={status} onChange={(event) => setStatus(event.target.value)}><option>OPEN</option><option>IN_PROGRESS</option><option>RESOLVED</option><option>REOPENED</option></select><input value={assignee} onChange={(event) => setAssignee(event.target.value)} placeholder="负责人" /></div><textarea value={comment} onChange={(event) => setComment(event.target.value)} placeholder="填写本次处理进展（可选）" /><button className="secondary-action" onClick={() => void saveUpdate()} disabled={saving}><RefreshCw size={14} />{saving ? "保存中…" : "保存进展"}</button></div>
          <div className="event-form close-form"><h3>关闭事件</h3><input value={closeReason} onChange={(event) => setCloseReason(event.target.value)} placeholder="关闭原因（必填）" /><textarea value={resolution} onChange={(event) => setResolution(event.target.value)} placeholder="解决方案（必填）" /><input value={evidence} onChange={(event) => setEvidence(event.target.value)} placeholder="证据或关联链接（可选）" /><button className="danger-action" onClick={() => void closeSelected()} disabled={saving || !closeReason.trim() || !resolution.trim()}><CheckCircle2 size={14} />确认关闭</button><small>关闭会携带当前版本号；若期间有人更新，系统会返回版本冲突，不会覆盖对方修改。</small></div></>}
        </>}
      </aside>
    </div>
  </section>;
}
