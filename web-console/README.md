# LLM 运检控制台

## 本地开发

```bash
cd web-console
cp .env.example .env
npm install
npm run dev
```

浏览器访问 `http://localhost:3000`。Vite 会把 `/api` 请求代理到 `http://localhost:8000`。

开发环境默认通过 `VITE_DEV_USER_ID=dev-user` 发送 `X-User-ID`。生产环境应改成后端签发的 Bearer Token，不要把 MCP、Carbon 或 Gmail Token 放到前端。

## Docker

从项目根目录启动：

```bash
docker compose up -d --build api worker web-console
```

浏览器访问 `http://localhost:3000`。Nginx 会将 `/api/*` 反向代理到后端容器。需要更换宿主机端口时，在后端项目的 `.env` 设置 `WEB_CONSOLE_PORT=3100`，然后重新执行 Compose 命令。

MCP、Carbon、Gmail 等凭证只配置在后端项目 `.env`，不要写入本目录的 `VITE_*` 变量或浏览器存储。

## 当前 FE-1 范围

- 运检助手页面和自然语言输入框；
- Agent `POST /api/v1/agents/run/stream` SSE 消费；
- Tool/Agent 执行时间线；
- 任务取消；
- 任务、事件、日报、RAG 和系统权限页面骨架；
- 后端 Tool 目录缺失或服务不可用时的显式错误提示。

