import { useEffect, useMemo, useRef, useState } from "react";
import { BookOpen, FileUp, LoaderCircle, MessageCircle, Plus, Search, UploadCloud } from "lucide-react";
import {
  createKnowledgeBase,
  listDocuments,
  listKnowledgeBases,
  searchKnowledgeBase,
  uploadDocument,
  autoRagChat,
} from "../api/client";
import type { KnowledgeBase, KnowledgeDocument, RetrievalResponse, RAGAnswerResponse } from "../api/types";

function formatBytes(value: number): string {
  if (value < 1024) return `${value} B`;
  if (value < 1024 * 1024) return `${(value / 1024).toFixed(1)} KB`;
  return `${(value / (1024 * 1024)).toFixed(1)} MB`;
}

function documentStatus(status: string): string {
  return ({ ready: "已就绪", processing: "处理中", failed: "处理失败", pending: "排队中" } as Record<string, string>)[status] ?? status;
}

/**
 * 浏览器显示的编码不一定等于文件实际字节编码。
 * 对文本文件先严格尝试 UTF-8；失败时尝试常见中文 GB18030，并在浏览器端转回 UTF-8，
 * 这样后端仍然可以保持“服务端只接收 UTF-8 文本”的安全约束。
 */
async function normalizeTextUpload(file: File): Promise<File> {
  const suffix = file.name.toLowerCase().split(".").pop();
  if (suffix === "pdf" || !["md", "markdown", "txt"].includes(suffix ?? "")) return file;
  const bytes = await file.arrayBuffer();
  try {
    new TextDecoder("utf-8", { fatal: true }).decode(bytes);
    return file;
  } catch {
    try {
      const text = new TextDecoder("gb18030", { fatal: true }).decode(bytes);
      const utf8 = new TextEncoder().encode(text);
      return new File([utf8], file.name, { type: file.type || "text/plain", lastModified: file.lastModified });
    } catch {
      return file;
    }
  }
}

export function KnowledgePage() {
  const [knowledgeBases, setKnowledgeBases] = useState<KnowledgeBase[]>([]);
  const [selectedId, setSelectedId] = useState<string>();
  const [documents, setDocuments] = useState<KnowledgeDocument[]>([]);
  const [query, setQuery] = useState("");
  const [topK, setTopK] = useState(5);
  const [retrieval, setRetrieval] = useState<RetrievalResponse>();
  const [loading, setLoading] = useState(true);
  const [uploading, setUploading] = useState(false);
  const [selectedFile, setSelectedFile] = useState<File>();
  const [draggingFile, setDraggingFile] = useState(false);
  const [searching, setSearching] = useState(false);
  const [question, setQuestion] = useState("");
  const [answer, setAnswer] = useState<RAGAnswerResponse>();
  const [answering, setAnswering] = useState(false);
  const [creating, setCreating] = useState(false);
  const [newName, setNewName] = useState("");
  const [error, setError] = useState<string>();
  const fileRef = useRef<HTMLInputElement>(null);

  const selected = useMemo(
    () => knowledgeBases.find((item) => item.id === selectedId),
    [knowledgeBases, selectedId],
  );

  useEffect(() => {
    void loadKnowledgeBases();
  }, []);

  async function loadKnowledgeBases(preferredId?: string) {
    setLoading(true);
    setError(undefined);
    try {
      const items = await listKnowledgeBases();
      setKnowledgeBases(items);
      const nextId = preferredId ?? selectedId ?? items[0]?.id;
      setSelectedId(nextId);
      if (nextId) setDocuments(await listDocuments(nextId));
      else setDocuments([]);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "知识库加载失败");
    } finally {
      setLoading(false);
    }
  }

  async function selectKnowledgeBase(id: string) {
    setSelectedId(id);
    setRetrieval(undefined);
    setError(undefined);
    try {
      setDocuments(await listDocuments(id));
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "文档列表加载失败");
    }
  }

  async function create() {
    const name = newName.trim();
    if (!name || creating) return;
    setCreating(true);
    setError(undefined);
    try {
      const item = await createKnowledgeBase(name);
      setNewName("");
      await loadKnowledgeBases(item.id);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "知识库创建失败");
    } finally {
      setCreating(false);
    }
  }

  async function upload(file: File | undefined) {
    if (!file || !selectedId || uploading) return;
    const suffix = file.name.toLowerCase().split(".").pop();
    if (!suffix || !["md", "markdown", "txt", "pdf"].includes(suffix)) {
      setError("仅支持 PDF、Markdown（.md/.markdown）或 TXT 文件");
      return;
    }
    setSelectedFile(file);
    setUploading(true);
    setError(undefined);
    setRetrieval(undefined);
    try {
      const normalizedFile = await normalizeTextUpload(file);
      const item = await uploadDocument(selectedId, normalizedFile);
      setDocuments((current) => [item, ...current.filter((document) => document.id !== item.id)]);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "文档上传失败");
    } finally {
      setUploading(false);
      if (fileRef.current) fileRef.current.value = "";
    }
  }

  function chooseFile(file: File | undefined) {
    if (file) void upload(file);
  }

  async function search() {
    const text = query.trim();
    if (!selectedId || !text || searching) return;
    setSearching(true);
    setError(undefined);
    try {
      setRetrieval(await searchKnowledgeBase({ knowledge_base_id: selectedId, query: text, top_k: topK }));
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "知识库检索失败");
    } finally {
      setSearching(false);
    }
  }

  async function askAllKnowledgeBases() {
    const text = question.trim();
    if (!text || answering) return;
    setAnswering(true);
    setError(undefined);
    try {
      setAnswer(await autoRagChat({ question: text, top_k: topK }));
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "知识库问答失败");
    } finally {
      setAnswering(false);
    }
  }

  return (
    <section className="knowledge-page">
      <div className="knowledge-heading">
        <div>
          <div className="eyebrow"><BookOpen size={14} /> RAG KNOWLEDGE BASE</div>
          <h1>知识库</h1>
          <p>上传 PDF、UTF-8 Markdown/TXT 文档，完成解析和向量化后进行相似度检索。</p>
        </div>
        <div className="knowledge-model">Embedding · {selected?.embedding_model ?? "qwen3-embedding:0.6b"} · {selected?.embedding_dimension ?? 512}d</div>
      </div>

      {error && <div className="error-banner">{error}</div>}
      <div className="knowledge-layout">
        <aside className="knowledge-sidebar panel">
          <div className="panel-heading"><div><span className="eyebrow">KNOWLEDGE BASES</span><h2>我的知识库</h2></div><BookOpen size={18} /></div>
          <div className="kb-create"><input value={newName} onChange={(event) => setNewName(event.target.value)} onKeyDown={(event) => { if (event.key === "Enter") void create(); }} placeholder="新知识库名称" /><button onClick={() => void create()} disabled={!newName.trim() || creating} title="创建知识库">{creating ? <LoaderCircle className="spin" size={15} /> : <Plus size={15} />}</button></div>
          <div className="kb-list">{loading ? <div className="loading-line"><LoaderCircle className="spin" size={16} />加载中…</div> : knowledgeBases.length === 0 ? <div className="empty-small">还没有知识库<br />先创建一个开始使用</div> : knowledgeBases.map((item) => <button className={`kb-item ${item.id === selectedId ? "active" : ""}`} key={item.id} onClick={() => void selectKnowledgeBase(item.id)}><strong>{item.name}</strong><span>{item.embedding_dimension} 维 · {item.chunk_strategy}</span></button>)}</div>
        </aside>

        <div className="knowledge-main">
          <div className="knowledge-toolbar panel">
            <div><span className="eyebrow">DOCUMENT INGESTION</span><h2>{selected?.name ?? "请选择知识库"}</h2><p>{selected?.description || "第一版采用请求内同步解析、切分和向量化。"}</p></div>
            <div className="upload-actions"><input ref={fileRef} type="file" accept=".pdf,.md,.markdown,.txt,application/pdf,text/markdown,text/plain" hidden onChange={(event) => chooseFile(event.target.files?.[0])} /><button className="primary-action" disabled={!selectedId || uploading} onClick={() => fileRef.current?.click()}>{uploading ? <LoaderCircle className="spin" size={16} /> : <UploadCloud size={16} />}{uploading ? "上传处理中…" : "选择文件"}</button><span className="upload-hint">支持 PDF / Markdown / TXT</span></div>
          </div>

            <div className={`upload-dropzone panel ${draggingFile ? "dragging" : ""} ${!selectedId ? "disabled" : ""}`} onDragEnter={(event) => { event.preventDefault(); if (selectedId) setDraggingFile(true); }} onDragOver={(event) => event.preventDefault()} onDragLeave={(event) => { event.preventDefault(); setDraggingFile(false); }} onDrop={(event) => { event.preventDefault(); setDraggingFile(false); chooseFile(event.dataTransfer.files?.[0]); }} onClick={() => { if (selectedId && !uploading) fileRef.current?.click(); }} role="button" tabIndex={selectedId ? 0 : -1} onKeyDown={(event) => { if (selectedId && (event.key === "Enter" || event.key === " ")) fileRef.current?.click(); }}><UploadCloud size={23} /><strong>{selectedFile ? selectedFile.name : "拖拽文件到这里，或点击选择"}</strong><span>{selectedFile ? `${formatBytes(selectedFile.size)} · ${selectedFile.type || "浏览器未标注 MIME"}` : "支持 PDF、UTF-8 Markdown/TXT；中文 GB18030 文本会自动转成 UTF-8"}</span></div>

          <div className="document-panel panel"><div className="panel-heading"><div><span className="eyebrow">DOCUMENTS</span><h2>文档列表</h2></div><span className="count-pill">{documents.length} 个</span></div>{!selectedId ? <div className="empty-small">请先创建或选择知识库</div> : documents.length === 0 ? <div className="empty-small">还没有文档，上传一个 PDF、Markdown 或 TXT 文件</div> : <div className="document-list">{documents.map((document) => <div className="document-row" key={document.id}><FileUp size={17} /><div className="document-info"><strong>{document.filename}</strong><span>{formatBytes(document.file_size)} · {document.chunk_count} chunks · {documentStatus(document.status)}</span>{document.error_message && <small>{document.error_message}</small>}</div><span className={`doc-status ${document.status}`}>{documentStatus(document.status)}</span></div>)}</div>}</div>

          <div className="retrieval-panel panel"><div className="panel-heading"><div><span className="eyebrow">VECTOR RETRIEVAL</span><h2>知识库检索</h2></div><span className="count-pill">Top K {topK}</span></div><div className="retrieval-form"><input value={query} onChange={(event) => setQuery(event.target.value)} onKeyDown={(event) => { if (event.key === "Enter") void search(); }} placeholder="输入你要查找的问题或关键词" disabled={!selectedId} /><input className="top-k-input" type="number" min={1} max={50} value={topK} onChange={(event) => setTopK(Math.min(50, Math.max(1, Number(event.target.value) || 1)))} /><button className="primary-action" disabled={!selectedId || !query.trim() || searching} onClick={() => void search()}>{searching ? <LoaderCircle className="spin" size={16} /> : <Search size={16} />}{searching ? "检索中…" : "检索"}</button></div>{retrieval && <div className="retrieval-meta">返回 {retrieval.results.length} 条 · 向量检索 {retrieval.vector_search_ms.toFixed(0)} ms · 重排序：{retrieval.rerank_status === "skipped" ? "已跳过（未配置）" : "已应用"}</div>}{retrieval && retrieval.results.length === 0 ? <div className="empty-small">没有找到足够相似的内容</div> : retrieval && <div className="result-list">{retrieval.results.map((item) => <article className="result-card" key={item.chunk_id}><div className="result-card-head"><strong>{item.filename}</strong><span>#{item.reranked_rank} · {(item.retrieval_score * 100).toFixed(1)}%</span></div><p>{item.content}</p><small>chunk {item.chunk_index} · {item.token_count} tokens</small></article>)}</div>}</div>
          <div className="rag-answer-panel panel"><div className="panel-heading"><div><span className="eyebrow"><MessageCircle size={13} /> GROUNDED ANSWER</span><h2>自然语言知识库问答</h2><p>不需要选择知识库，系统会在你名下的全部知识库中自动检索并把片段组装成上下文交给 Qwen 回答。</p></div><span className="count-pill">自动选择</span></div><div className="rag-answer-form"><textarea value={question} onChange={(event) => setQuestion(event.target.value)} onKeyDown={(event) => { if ((event.metaKey || event.ctrlKey) && event.key === "Enter") void askAllKnowledgeBases(); }} placeholder="例如：西游记中孙悟空第一次大闹天宫的原因是什么？" /><button className="primary-action" disabled={!question.trim() || answering} onClick={() => void askAllKnowledgeBases()}>{answering ? <LoaderCircle className="spin" size={16} /> : <MessageCircle size={16} />}{answering ? "回答生成中…" : "开始问答"}</button></div>{answer && <><div className="rag-answer-meta">{answer.grounded ? "已基于知识库证据回答" : "知识库没有足够依据"} · 来源 {answer.sources.length} 条 · 检索 {answer.timing.retrieval_ms.toFixed(0)} ms · 生成 {answer.timing.generation_ms.toFixed(0)} ms</div><div className="rag-answer-text">{answer.answer}</div>{answer.sources.length > 0 && <div className="rag-answer-sources">{answer.sources.map((source) => <div className="rag-source" key={source.source_id}><strong>[{source.source_id}] {source.filename}</strong><span>chunk {source.chunk_index} · {(source.retrieval_score * 100).toFixed(1)}%</span><p>{source.content_excerpt}</p></div>)}</div>}</>}</div>
        </div>
      </div>
    </section>
  );
}
