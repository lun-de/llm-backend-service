import { Activity, Bot, ClipboardCheck, FileText, Settings, ShieldCheck, Tickets, X, type LucideIcon } from "lucide-react";

export type PageKey = "assistant" | "tasks" | "events" | "error-review" | "reports" | "knowledge" | "settings";

const items: Array<{ key: PageKey; label: string; icon: LucideIcon }> = [
  { key: "assistant", label: "运检助手", icon: Bot },
  { key: "tasks", label: "任务中心", icon: Activity },
  { key: "events", label: "事件列表", icon: Tickets },
  { key: "error-review", label: "错误签名审核", icon: ClipboardCheck },
  { key: "reports", label: "值班日报", icon: FileText },
  { key: "knowledge", label: "RAG 知识库", icon: ShieldCheck },
  { key: "settings", label: "系统与权限", icon: Settings },
];

export function Sidebar({ page, onChange }: { page: PageKey; onChange: (page: PageKey) => void }) {
  return (
    <aside className="sidebar">
      <div className="brand">
        <div className="brand-mark">λ</div>
        <div>
          <strong>LLM Ops</strong>
          <span>运检控制台</span>
        </div>
      </div>
      <nav>
        {items.map(({ key, label, icon: Icon }) => (
          <button className={`nav-item ${page === key ? "active" : ""}`} key={key} onClick={() => onChange(key)}>
            <Icon size={17} />
            <span>{label}</span>
          </button>
        ))}
      </nav>
      <div className="sidebar-foot">
        <div className="status-dot" />
        <span>API 服务已连接</span>
        <button className="icon-button" aria-label="关闭侧栏"><X size={15} /></button>
      </div>
    </aside>
  );
}
