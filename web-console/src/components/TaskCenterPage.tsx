import { useCallback, useEffect, useMemo, useState } from "react";
import { Activity, CheckCircle2, Clock3, LoaderCircle, PauseCircle, RefreshCw, XCircle } from "lucide-react";
import { cancelAgent, getAgentEvents, getAgentTask, listAgentTasks } from "../api/client";
import type { AgentEvent, AgentTask } from "../api/types";

const statusLabels: Record<string, string> = {
  pending: "排队中",
  running: "执行中",
  completed: "已完成",
  failed: "执行失败",
  cancelled: "已取消",
};

const filters = [
  ["all", "全部"],
  ["running", "执行中"],
  ["completed", "已完成"],
  ["failed", "失败"],
  ["cancelled", "已取消"],
] as const;

function formatTime(value: string): string {
  return new Date(value).toLocaleString("zh-CN", { hour12: false });
}

function eventLabel(event: AgentEvent): string {
  if (event.type === "tool_call_started") return "工具开始执行";
  if (event.type === "tool_call_completed") return "工具执行成功";
  if (event.type === "tool_call_failed") return "工具执行失败";
  if (event.type === "agent_completed") return "Agent 已完成";
  if (event.type === "agent_failed") return "Agent 执行失败";
  if (event.type === "agent_thinking") return "Agent 分析中";
  return event.type ?? "执行事件";
}

function eventData(event: AgentEvent): Record<string, unknown> | undefined {
  return event.data && typeof event.data === "object" && !Array.isArray(event.data)
    ? event.data as Record<string, unknown>
    : undefined;
}

export function TaskCenterPage() {
  const [tasks, setTasks] = useState<AgentTask[]>([]);
  const [selectedId, setSelectedId] = useState<string>();
  const [selected, setSelected] = useState<AgentTask>();
  const [events, setEvents] = useState<AgentEvent[]>([]);
  const [filter, setFilter] = useState<(typeof filters)[number][0]>("all");
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<string>();

  const loadTasks = useCallback(async (silent = false) => {
    if (silent) setRefreshing(true); else setLoading(true);
    setError(undefined);
    try {
      const page = await listAgentTasks(100, 0);
      setTasks(page.items);
      setSelectedId((current) => current ?? page.items[0]?.id);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "任务列表加载失败");
    } finally {
      setLoading(false);
      setRefreshing(false);
    }
  }, []);

  const loadDetail = useCallback(async (taskId: string, silent = false) => {
    try {
      const [task, taskEvents] = await Promise.all([
        getAgentTask(taskId),
        getAgentEvents(taskId),
      ]);
      setSelected(task);
      setEvents(taskEvents);
      if (!silent) setError(undefined);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "任务详情加载失败");
    }
  }, []);

  useEffect(() => { void loadTasks(); }, [loadTasks]);

  useEffect(() => {
    if (!selectedId) {
      setSelected(undefined);
      setEvents([]);
      return;
    }
    void loadDetail(selectedId);
    const timer = window.setInterval(() => {
      void loadDetail(selectedId, true);
      void loadTasks(true);
    }, 5000);
    return () => window.clearInterval(timer);
  }, [selectedId, loadDetail, loadTasks]);

  const visibleTasks = useMemo(
    () => filter === "all" ? tasks : tasks.filter((task) => task.status === filter),
    [filter, tasks],
  );

  async function cancelSelected() {
    if (!selected || !["pending", "running"].includes(selected.status)) return;
    try {
      await cancelAgent(selected.id);
      await loadDetail(selected.id);
      await loadTasks(true);
    } catch (reason) {
      setError(reason instanceof Error ? `取消失败：${reason.message}` : "取消失败");
    }
  }

  return (
    <section className="tasks-page">
      <div className="tasks-heading">
        <div>
          <div className="eyebrow"><Activity size={14} /> TASK CENTER</div>
          <h1>任务中心</h1>
          <p>查看 Agent 任务的状态、工具调用、执行事件和取消结果。</p>
        </div>
        <button className="secondary-action" onClick={() => void loadTasks(true)} disabled={refreshing}><RefreshCw size={15} className={refreshing ? "spin" : ""} />刷新</button>
      </div>
      {error && <div className="error-banner">{error}</div>}
      <div className="tasks-filter panel">
        {filters.map(([key, label]) => <button key={key} className={filter === key ? "active" : ""} onClick={() => setFilter(key)}>{label}{key === "all" ? ` ${tasks.length}` : ` ${tasks.filter((task) => task.status === key).length}`}</button>)}
      </div>
      <div className="tasks-layout">
        <section className="tasks-list panel">
          <div className="panel-heading"><div><span className="eyebrow">AGENT TASKS</span><h2>任务列表</h2></div><span className="count-pill">{visibleTasks.length} 条</span></div>
          {loading ? <div className="empty-small"><LoaderCircle className="spin" size={18} />加载中…</div> : visibleTasks.length === 0 ? <div className="empty-small">暂无符合条件的任务<br />从「运检助手」发起一条自然语言指令</div> : <div className="task-card-list">{visibleTasks.map((task) => <button key={task.id} className={`task-card ${selectedId === task.id ? "active" : ""}`} onClick={() => setSelectedId(task.id)}><div className={`task-card-icon status-${task.status}`}>{task.status === "completed" ? <CheckCircle2 size={16} /> : task.status === "failed" ? <XCircle size={16} /> : task.status === "cancelled" ? <PauseCircle size={16} /> : <Clock3 size={16} />}</div><div className="task-card-main"><div className="task-card-title"><strong>{task.goal}</strong><span className={`task-status status-${task.status}`}>{statusLabels[task.status] ?? task.status}</span></div><small>{formatTime(task.updated_at)} · 步骤 {task.current_step} · 工具 {task.tool_call_count}</small></div></button>)}</div>}
        </section>
        <section className="task-detail panel">
          {!selected ? <div className="empty-small"><Activity size={28} /><p>选择一个任务查看详情</p></div> : <>
            <div className="panel-heading"><div><span className="eyebrow">TASK DETAIL</span><h2>{statusLabels[selected.status] ?? selected.status}</h2></div><span className={`run-state ${selected.status === "running" ? "running" : ""} ${selected.status === "failed" ? "failed" : ""}`}>{selected.status}</span></div>
            <div className="task-detail-goal">{selected.goal}</div>
            <div className="task-metric-grid"><span>任务 ID<strong>{selected.id}</strong></span><span>更新时间<strong>{formatTime(selected.updated_at)}</strong></span><span>步骤<strong>{selected.current_step}</strong></span><span>工具调用<strong>{selected.tool_call_count}</strong></span><span>Token<strong>{selected.total_tokens}</strong></span><span>可恢复<strong>{selected.resume_allowed ? "是" : "否"}</strong></span></div>
            {selected.final_answer && <div className="task-result"><strong>最终结果</strong><p>{selected.final_answer}</p></div>}
            {selected.error_code && <div className="task-error-detail">错误码：{selected.error_code}{selected.error_message ? ` · ${selected.error_message}` : ""}</div>}
            {["pending", "running"].includes(selected.status) && <button className="danger-action task-cancel" onClick={() => void cancelSelected()}><PauseCircle size={15} />取消任务</button>}
            <div className="task-events-heading"><span className="eyebrow">EXECUTION EVENTS</span><span>{events.length} 条</span></div>
            {events.length === 0 ? <div className="empty-small">暂无执行事件</div> : <div className="task-event-list">{events.map((event) => { const data = eventData(event); return <article className={`task-event ${event.type === "tool_call_failed" || event.type === "agent_failed" ? "failed" : ""}`} key={`${event.event_id}-${event.sequence}`}><div className="task-event-head"><strong>{event.tool_name ?? eventLabel(event)}</strong><span>#{event.sequence}</span></div><p>{event.summary}</p>{data && <small>{Object.entries(data).slice(0, 3).map(([key, value]) => `${key}: ${String(value)}`).join(" · ")}</small>}</article>; })}</div>}
          </>}
        </section>
      </div>
    </section>
  );
}
