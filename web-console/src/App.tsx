import { useState } from "react";
import { Bell, Menu, UserRound } from "lucide-react";
import { AssistantPage } from "./components/AssistantPage";
import { KnowledgePage } from "./components/KnowledgePage";
import { EventsPage } from "./components/EventsPage";
import { PlaceholderPage } from "./components/PlaceholderPage";
import { TaskCenterPage } from "./components/TaskCenterPage";
import { SecurityPage } from "./components/SecurityPage";
import { ErrorReviewPage } from "./components/ErrorReviewPage";
import { ReportsPage } from "./components/ReportsPage";
import { LoginPage } from "./components/LoginPage";
import { logout } from "./api/client";
import { PageKey, Sidebar } from "./components/Sidebar";

const pages: Record<Exclude<PageKey, "assistant">, { title: string; description: string }> = {
  tasks: { title: "任务中心", description: "查看 Agent、Workflow 和 Multi-Agent 任务的状态、执行事件和取消操作。" },
  events: { title: "事件列表", description: "按未完成和已完成状态查看事件，并在后端版本校验后执行更新或关闭。" },
  "error-review": { title: "错误签名审核", description: "审核错误巡检归集后的 PENDING 错误签名，决定忽略或进入后续处理流程。" },
  reports: { title: "值班日报", description: "汇总未完成与已完成错误事件，并按北京时间每天 18:00 发送日报。" },
  knowledge: { title: "RAG 知识库", description: "管理知识库、上传文档、执行检索问答并查看来源引用。" },
  settings: { title: "系统与权限", description: "查看当前身份、可用工具、安全审批和审计信息。" },
};

export default function App() {
  const [userId, setUserId] = useState<string | null>(() => localStorage.getItem("llm_user_id"));
  const [page, setPage] = useState<PageKey>("assistant");
  if (!userId) return <LoginPage onLogin={setUserId} />;
  function signOut() { logout(); setUserId(null); }
  return <div className="app-shell"><Sidebar page={page} onChange={setPage} /><main className="content"><header className="topbar"><button className="mobile-menu" aria-label="菜单"><Menu size={18} /></button><div className="breadcrumbs">控制台 <span>/</span> {page === "assistant" ? "运检助手" : pages[page as Exclude<PageKey, "assistant">].title}</div><div className="topbar-actions"><button className="icon-button"><Bell size={17} /></button><div className="user-chip"><UserRound size={15} /><span>{userId}</span><button className="logout-link" onClick={signOut}>退出</button></div></div></header>{page === "assistant" ? <AssistantPage /> : page === "tasks" ? <TaskCenterPage /> : page === "knowledge" ? <KnowledgePage /> : page === "events" ? <EventsPage /> : page === "error-review" ? <ErrorReviewPage /> : page === "reports" ? <ReportsPage /> : page === "settings" ? <SecurityPage /> : <PlaceholderPage {...pages[page as Exclude<PageKey, "assistant">]} />}</main></div>;
}
