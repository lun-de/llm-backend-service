import { FormEvent, useState } from "react";
import { LoaderCircle, LockKeyhole, LogIn } from "lucide-react";
import { login } from "../api/client";

export function LoginPage({ onLogin }: { onLogin: (userId: string) => void }) {
  const [username, setUsername] = useState(localStorage.getItem("llm_user_id") || "dev-user");
  const [password, setPassword] = useState("dev-password");
  const [error, setError] = useState<string>();
  const [loading, setLoading] = useState(false);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!username.trim() || !password || loading) return;
    setLoading(true);
    setError(undefined);
    try {
      const result = await login(username.trim(), password);
      onLogin(result.user_id);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "登录失败");
    } finally {
      setLoading(false);
    }
  }

  return <main className="login-shell"><form className="login-card panel" onSubmit={submit}><div className="brand login-brand"><div className="brand-mark">λ</div><div><strong>LLM Ops</strong><span>企业智能运检平台</span></div></div><div className="eyebrow"><LockKeyhole size={14} /> SECURE SIGN IN</div><h1>登录控制台</h1><p>登录后，系统会根据你的组织和权限组过滤知识库与检索结果。</p>{error && <div className="error-banner">{error}</div>}<label>用户 ID<input value={username} onChange={(event) => setUsername(event.target.value)} autoComplete="username" /></label><label>密码<input type="password" value={password} onChange={(event) => setPassword(event.target.value)} autoComplete="current-password" /></label><button className="primary-action login-button" disabled={loading || !username.trim() || !password}>{loading ? <LoaderCircle className="spin" size={16} /> : <LogIn size={16} />}{loading ? "登录中…" : "登录"}</button><small>本地开发默认账号：dev-user / dev-password</small></form></main>;
}
