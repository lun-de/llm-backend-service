import { useEffect, useMemo, useState } from "react";
import {
  AlertCircle,
  Check,
  ClipboardCheck,
  Clock3,
  Filter,
  LoaderCircle,
  RefreshCw,
  Search,
  ShieldAlert,
  X,
} from "lucide-react";
import {
  listPendingErrorSignatures,
  reviewErrorSignature,
} from "../api/client";
import type { PendingErrorSignature } from "../api/types";

function signatureId(item: PendingErrorSignature): string {
  return String(item.signatureId ?? item.id ?? "");
}

function text(item: PendingErrorSignature | null, key: string, fallback = "-"): string {
  const value = item?.[key];
  return value === undefined || value === null || value === "" ? fallback : String(value);
}

function formatDate(raw?: string): string {
  if (!raw) return "-";
  const date = new Date(raw);
  return Number.isNaN(date.getTime()) ? raw : date.toLocaleString("zh-CN", { hour12: false });
}

function operationId(): string {
  return typeof crypto !== "undefined" && crypto.randomUUID ? crypto.randomUUID() : `web-${Date.now()}`;
}

export function ErrorReviewPage() {
  const [items, setItems] = useState<PendingErrorSignature[]>([]);
  const [total, setTotal] = useState(0);
  const [filters, setFilters] = useState({ fingerprint: "", service: "", region: "" });
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [reason, setReason] = useState("");
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  const selected = useMemo(
    () => items.find((item) => signatureId(item) === selectedId) ?? null,
    [items, selectedId],
  );

  async function load(options: { preserveNotice?: boolean } = {}) {
    setLoading(true);
    setError("");
    if (!options.preserveNotice) setNotice("");
    try {
      const result = await listPendingErrorSignatures({ ...filters, page: 1, pageSize: 200 });
      setItems(result.items);
      setTotal(result.total);
      if (selectedId && !result.items.some((item) => signatureId(item) === selectedId)) {
        setSelectedId(null);
        setReason("");
      }
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "待审核错误签名查询失败");
    } finally {
      setLoading(false);
    }
  }

  async function review(decision: "IGNORE" | "ACTION_REQUIRED") {
    if (!selected || !signatureId(selected) || !reason.trim()) return;
    setSaving(true);
    setError("");
    setNotice("");
    try {
      await reviewErrorSignature(signatureId(selected), {
        decision,
        reason: reason.trim(),
        operationId: operationId(),
      });
      const reviewedId = signatureId(selected);
      setNotice(decision === "IGNORE" ? "已忽略该错误签名" : "已标记为需要处理，后续事件流程可继续接管");
      setSelectedId(null);
      setReason("");
      // 先本地移除已成功提交的签名，让审核结果立即从待审核队列消失；
      // 随后再向服务端刷新，避免用户看到旧列表误以为提交没有生效。
      setItems((current) => current.filter((item) => signatureId(item) !== reviewedId));
      setTotal((current) => Math.max(0, current - 1));
      await load({ preserveNotice: true });
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "错误签名审核失败");
    } finally {
      setSaving(false);
    }
  }

  useEffect(() => { void load(); }, []);

  return <section className="error-review-page">
    <div className="error-review-heading">
      <div>
        <span className="eyebrow"><ClipboardCheck size={13} /> ERROR REVIEW</span>
        <h1>错误签名审核</h1>
        <p>查看错误巡检归集后的 PENDING 签名。审核决定不会直接关闭业务事件。</p>
      </div>
      <button className="secondary-action" onClick={() => void load()} disabled={loading}>
        <RefreshCw size={15} className={loading ? "spin" : ""} />刷新
      </button>
    </div>

    <div className="error-review-filter panel">
      <div className="error-review-filter-title"><Filter size={14} />筛选待审核签名</div>
      <div className="error-review-filter-grid">
        <input value={filters.fingerprint} onChange={(event) => setFilters({ ...filters, fingerprint: event.target.value })} placeholder="Fingerprint" />
        <input value={filters.service} onChange={(event) => setFilters({ ...filters, service: event.target.value })} placeholder="服务名" />
        <input value={filters.region} onChange={(event) => setFilters({ ...filters, region: event.target.value })} placeholder="区域，如 id" />
        <button className="primary-action" onClick={() => void load()} disabled={loading}><Search size={15} />查询</button>
      </div>
    </div>

    {error && <div className="error-banner"><AlertCircle size={15} />{error}</div>}
    {notice && <div className="review-notice"><Check size={15} />{notice}</div>}

    <div className="error-review-layout">
      <div className="error-signature-list panel">
        <div className="panel-heading">
          <div><span className="eyebrow">PENDING QUEUE</span><h2>待审核队列</h2></div>
          <span className="count-pill">{total} 条</span>
        </div>
        {loading ? <div className="loading-line"><LoaderCircle size={16} className="spin" />正在查询待审核签名…</div> : items.length === 0 ? <div className="empty-small"><Check size={23} /><span>当前没有待审核错误签名</span></div> : <div className="signature-card-list">
          {items.map((item) => <button className={`signature-card ${signatureId(item) === selectedId ? "active" : ""}`} key={signatureId(item)} onClick={() => { setSelectedId(signatureId(item)); setReason(""); setNotice(""); }}>
            <div className="signature-card-icon"><ShieldAlert size={15} /></div>
            <div className="signature-card-main">
              <div className="signature-card-title"><strong>{text(item, "normalizedMessage", "未提供规范化错误消息")}</strong><span>{text(item, "severity", "ERROR")}</span></div>
              <p>{text(item, "serviceName")} · {text(item, "moduleName")} · {text(item, "region")}</p>
              <small>#{signatureId(item)} · 发生 {Number(item.occurrenceCount ?? 0).toLocaleString()} 次 · 最近 {formatDate(item.lastSeenAt)}</small>
            </div>
          </button>)}
        </div>}
      </div>

      <aside className={`error-review-detail panel ${selectedId ? "open" : ""}`}>
        {!selected ? <div className="empty-state"><ClipboardCheck size={30} /><p>选择左侧错误签名查看详情<br />确认后执行“忽略”或“需要处理”</p></div> : <>
          <div className="panel-heading"><div><span className="eyebrow">SIGNATURE DETAIL</span><h2>错误签名 #{signatureId(selected)}</h2></div><button className="icon-button" onClick={() => { setSelectedId(null); setReason(""); }}><X size={16} /></button></div>
          <div className="signature-meta-grid">
            <span>服务<strong>{text(selected, "serviceName")}</strong></span>
            <span>模块<strong>{text(selected, "moduleName")}</strong></span>
            <span>区域<strong>{text(selected, "region")}</strong></span>
            <span>环境<strong>{text(selected, "environment")}</strong></span>
            <span>严重级别<strong>{text(selected, "severity", "ERROR")}</strong></span>
            <span>发生次数<strong>{Number(selected.occurrenceCount ?? 0).toLocaleString()}</strong></span>
            <span>首次发生<strong>{formatDate(selected.firstSeenAt)}</strong></span>
            <span>最后发生<strong>{formatDate(selected.lastSeenAt)}</strong></span>
          </div>
          <div className="signature-fingerprint"><small>Fingerprint</small><code>{text(selected, "fingerprint")}</code></div>
          <div className="signature-message"><div><Clock3 size={14} />规范化错误消息</div><pre>{text(selected, "normalizedMessage", "暂无消息")}</pre></div>
          <div className="review-form"><h3>提交审核决定</h3><textarea value={reason} onChange={(event) => setReason(event.target.value)} placeholder="填写审核原因（必填），例如：确认是线上真实故障，需要值班跟进" /><div className="review-actions"><button className="secondary-action" onClick={() => void review("IGNORE")} disabled={saving || !reason.trim()}><X size={14} />忽略</button><button className="primary-action" onClick={() => void review("ACTION_REQUIRED")} disabled={saving || !reason.trim()}><Check size={14} />需要处理</button></div><small>IGNORE 只记录忽略决策；ACTION_REQUIRED 表示确认需要后续处理，不等同于事件已经关闭。</small></div>
        </>}
      </aside>
    </div>
  </section>;
}
