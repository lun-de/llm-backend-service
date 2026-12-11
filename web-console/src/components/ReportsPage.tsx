import { useEffect, useState } from "react";
import { AlertCircle, FileText, LoaderCircle, RefreshCw } from "lucide-react";
import { getDailyReport } from "../api/client";

/** 值班日报预览页；日报正文由后端按统一口径从错误收集 MCP 聚合。 */
export function ReportsPage() {
  const [markdown, setMarkdown] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  async function load() {
    setLoading(true);
    setError("");
    try {
      const result = await getDailyReport();
      setMarkdown(result.markdown);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "值班日报查询失败");
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => { void load(); }, []);

  return <section className="placeholder panel report-page">
    <div className="events-heading">
      <div><span className="eyebrow"><FileText size={13} /> ONCALL REPORT</span><h1>值班日报</h1><p>汇总未完成与已完成事件，字段包含服务、区域、严重级别、负责人和版本。</p></div>
      <button className="secondary-action" onClick={() => void load()} disabled={loading}><RefreshCw size={15} className={loading ? "spin" : ""} />刷新</button>
    </div>
    {error && <div className="error-banner"><AlertCircle size={15} />{error}</div>}
    {loading ? <div className="loading-line"><LoaderCircle size={16} className="spin" />正在生成日报…</div> : <pre className="report-markdown">{markdown || "暂无日报内容"}</pre>}
  </section>;
}
