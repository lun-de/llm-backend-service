import { useEffect, useMemo, useState } from "react";
import { ArrowUp, CheckCircle2, Clock3, Copy, PauseCircle, PlayCircle, Sparkles, Wrench } from "lucide-react";
import { cancelAgent, getAgentTask, listTools, streamAgent } from "../api/client";
import type { AgentEvent, AgentTask, ToolSchema } from "../api/types";

const examples = [
  "查询今天 00:00 到现在 ID 区 backstage 的 ERROR，归集后提交错误收集系统。",
  "查看当前所有 HIGH 且未关闭的事件，生成今天的值班日报预览。",
  "在知识库中查找错误处理规范，并给出带来源的说明。",
];

export function AssistantPage() {
  const [input, setInput] = useState("");
  const [events, setEvents] = useState<AgentEvent[]>([]);
  const [tools, setTools] = useState<ToolSchema[]>([]);
  const [running, setRunning] = useState(false);
  const [taskId, setTaskId] = useState<string>();
  const [task, setTask] = useState<AgentTask>();
  const [copied, setCopied] = useState(false);
  const [error, setError] = useState<string>();

  useEffect(() => {
    listTools().then(setTools).catch((reason: Error) => setError(`工具目录加载失败：${reason.message}`));
  }, []);

  const availableToolNames = useMemo(() => tools.map((tool) => tool.name), [tools]);
  const taskStatus = running ? "running" : task?.status ?? "idle";
  const statusLabels: Record<string, string> = {
    idle: "等待任务",
    pending: "排队中",
    running: "执行中",
    completed: "已完成",
    failed: "执行失败",
    cancelled: "已取消",
  };

  async function submit() {
    const message = input.trim();
    if (!message || running) return;
    setRunning(true);
    setError(undefined);
    setEvents([]);
    setTaskId(undefined);
    setTask(undefined);
    let receivedTaskId: string | undefined;
    try {
      // 本地 Ollama Qwen 的 Function Calling 已验证稳定；控制台默认走
      // 直接工具模式，避免其对复杂 Planner JSON Schema 的兼容差异影响
      // 日志巡检。后端仍保留 enable_planning=true 的独立接口能力。
      for await (const event of streamAgent({ input: message, allowed_tools: availableToolNames, enable_planning: false })) {
        setEvents((current) => [...current, event]);
        if (event.task_id) {
          receivedTaskId = event.task_id;
          setTaskId(event.task_id);
        }
      }
      if (receivedTaskId) {
        setTask(await getAgentTask(receivedTaskId));
      }
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Agent 执行失败");
    } finally {
      setRunning(false);
    }
  }

  function eventAttempt(event: AgentEvent, index: number): number {
    if (!event.tool_name || event.type !== "tool_call_started") return 0;
    return events.slice(0, index + 1).filter((item) => item.type === "tool_call_started" && item.tool_name === event.tool_name).length;
  }

  function hasRetryAfter(event: AgentEvent, index: number): boolean {
    return Boolean(event.tool_name && events.slice(index + 1).some((item) => item.type === "tool_call_started" && item.tool_name === event.tool_name));
  }

  function eventData(event: AgentEvent): Record<string, unknown> | undefined {
    return event.data && typeof event.data === "object" && !Array.isArray(event.data)
      ? event.data as Record<string, unknown>
      : undefined;
  }

  function eventLabel(event: AgentEvent): string {
    if (event.type === "tool_call_failed") return "工具执行失败";
    if (event.type === "tool_call_completed") return "工具执行成功";
    if (event.type === "tool_call_started") return "工具开始执行";
    if (event.type === "agent_thinking") return "Agent 分析中";
    if (event.type === "agent_step_completed") return "模型步骤完成";
    if (event.type === "agent_completed") return "Agent 已完成";
    if (event.type === "agent_failed") return "Agent 执行失败";
    return event.type ?? "Agent 事件";
  }

  async function stop() {
    if (!taskId) return;
    await cancelAgent(taskId).catch((reason: Error) => setError(`取消失败：${reason.message}`));
  }

  async function copyTaskId() {
    if (!taskId) return;
    try {
      // Clipboard API 在非 HTTPS、部分内嵌浏览器或权限受限的环境中可能不可用，
      // 保留一个基于隐藏 textarea 的兼容回退，确保本地 Docker 页面也能复制。
      let copiedSuccessfully = false;
      if (navigator.clipboard?.writeText) {
        try {
          await navigator.clipboard.writeText(taskId);
          copiedSuccessfully = true;
        } catch {
          // 某些浏览器虽然暴露了 Clipboard API，但会因权限/安全上下文拒绝写入，
          // 此时继续走下面的兼容回退，而不是直接提示失败。
        }
      }
      if (!copiedSuccessfully) {
        const textarea = document.createElement("textarea");
        textarea.value = taskId;
        textarea.setAttribute("readonly", "");
        textarea.style.position = "fixed";
        textarea.style.opacity = "0";
        document.body.appendChild(textarea);
        try {
          textarea.select();
          textarea.setSelectionRange(0, textarea.value.length);
          copiedSuccessfully = document.execCommand("copy");
        } finally {
          textarea.remove();
        }
      }
      if (!copiedSuccessfully) {
        throw new Error("copy command failed");
      }
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1600);
    } catch {
      setError("复制任务 ID 失败，请检查浏览器剪贴板权限");
    }
  }

  return (
    <div className="page-grid assistant-grid">
      <section className="assistant-main panel">
        <div className="page-heading">
          <div>
            <div className="eyebrow"><Sparkles size={14} /> NATURAL LANGUAGE OPS</div>
            <h1>今天要处理什么？</h1>
            <p>用自然语言发起日志巡检、事件查询、知识库问答和日报生成。</p>
          </div>
          <div className="connection-pill"><span className="status-dot" /> Qwen · Agent Runtime</div>
        </div>
        <div className="example-row">
          {examples.map((example) => <button key={example} onClick={() => setInput(example)}>{example}</button>)}
        </div>
        <div className="composer">
          <textarea value={input} onChange={(event) => setInput(event.target.value)} placeholder="例如：查询今天 ID 区 backstage 的线上 ERROR，并提交到错误收集系统" onKeyDown={(event) => { if ((event.metaKey || event.ctrlKey) && event.key === "Enter") void submit(); }} />
          <div className="composer-foot">
            <span>⌘ Enter 发送 · 当前已发现 {tools.length} 个工具</span>
            {running ? <button className="send-button stop" onClick={() => void stop()}><PauseCircle size={17} />停止</button> : <button className="send-button" disabled={!input.trim()} onClick={() => void submit()}><ArrowUp size={17} />发送</button>}
          </div>
        </div>
        {error && <div className="error-banner">{error}</div>}
        {task && <div className={`task-summary task-${task.status}`}>
          <div className="task-summary-heading"><span>任务状态</span><strong>{statusLabels[task.status] ?? task.status}</strong></div>
          <div className="task-summary-meta">步骤 {task.current_step} · 工具调用 {task.tool_call_count} · Token {task.total_tokens}</div>
          {task.final_answer && <p>{task.final_answer}</p>}
          {task.error_code && <div className="task-error-detail">错误码：{task.error_code}{task.error_message ? ` · ${task.error_message}` : ""}</div>}
        </div>}
      </section>
      <section className="timeline panel">
        <div className="panel-heading"><div><span className="eyebrow">LIVE TRACE</span><h2>执行详情</h2></div><span className={`run-state ${taskStatus === "running" ? "running" : ""} ${taskStatus === "failed" ? "failed" : ""}`}>{statusLabels[taskStatus] ?? taskStatus}</span></div>
        {events.length === 0 ? <div className="empty-state"><PlayCircle size={30} /><p>发送一条自然语言指令<br />这里会显示 Agent、Tool 和审批事件</p></div> : <div className="timeline-list">{events.map((event, index) => {
          const data = eventData(event);
          const attempt = eventAttempt(event, index);
          const retryAfter = event.type === "tool_call_failed" && hasRetryAfter(event, index);
          return <div className={`timeline-item ${event.type === "tool_call_failed" ? "failed" : ""} ${event.type === "tool_call_completed" ? "succeeded" : ""}`} key={`${event.event_id ?? "event"}-${event.sequence ?? index}`}>
            <div className="timeline-icon">{event.tool_name ? <Wrench size={14} /> : <Clock3 size={14} />}</div>
            <div className="timeline-content"><strong>{event.tool_name ?? eventLabel(event)}</strong><span>{event.summary ?? ""}</span>
              {event.type === "tool_call_started" && attempt > 1 && <div className="event-retry">第 {attempt} 次调用（重试）</div>}
              {event.type === "tool_call_failed" && <div className="event-failure">失败码：{String(data?.error_code ?? "TOOL_ERROR")} · 耗时：{String(data?.execution_time_ms ?? "-")} ms{retryAfter ? " · 后续已重试" : " · 未发现后续重试"}</div>}
              {event.type === "tool_call_completed" && <div className="event-success">工具已成功返回 · 耗时：{String(data?.execution_time_ms ?? "-")} ms</div>}
              {event.data != null ? <details><summary>查看事件数据</summary><pre>{JSON.stringify(event.data, null, 2)}</pre></details> : null}
            </div>
          </div>;
        })}</div>}
        {taskId && <div className="task-footer"><span>Task {taskId.slice(0, 8)}…</span><button className="text-button" onClick={() => void copyTaskId()} title={taskId}>{copied ? "已复制" : <><Copy size={14} />复制 ID</>}</button></div>}
      </section>
    </div>
  );
}
