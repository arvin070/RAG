import { useEffect, useRef, useState, type FormEvent } from 'react';
import { Link, useNavigate, useOutletContext, useParams } from 'react-router-dom';
import { apiRequest, errorMessage, type Workspace } from '../lib/api';
import { AccountMenu } from './Workspaces';

interface Conversation { id: string; title: string; turn_count: number; updated_at: string }
interface Source {
  label: string; chunk_id: string; document_id: string; version_id: string; version: number;
  filename: string; page: number | null; section: string | null; excerpt: string; score: number;
}
interface Turn {
  id: string; request_id: string; sequence: number; question: string; answer: string;
  sources: Source[]; document_ids: string[] | null; corpus_revision: number; created_at: string;
  model: string;
  cache_status: 'exact_hit' | 'semantic_hit' | 'miss';
  cache_metadata: { created_at?: number; expires_at?: number; similarity?: number; original_model?: string };
  usage_metadata: { request?: { llm_calls?: number; embedding_calls?: number; cache_latency_ms?: number; retrieval_latency_ms?: number | null; generation_latency_ms?: number | null; total_latency_ms?: number } };
  routing_metadata: {
    selected_model?: string; selected_tier?: string; executed_model?: string; executed_tier?: string;
    reason?: string; estimated_request_cost_usd?: number; actual_request_cost_usd?: number;
    fallback_reason?: string | null; workspace_remaining_after_usd?: number; complexity_score?: number;
  };
  context_metadata: {
    insufficient_evidence?: boolean; citation_labels_valid?: boolean;
    retrieval?: { resolution?: string; hybrid_status?: string; reranker?: string; optional_retrieval_ms?: number };
    input_tokens?: number; selected_evidence_tokens?: number; selected_history_tokens?: number;
    selected_chunks?: number; retrieved_chunks?: number; exact_duplicates_removed?: number;
    overlapping_chunks_removed?: number; model_context_limit?: number; reserved_output_tokens?: number;
  };
  deduplication_metadata: { status?: string; waited_ms?: number; singleflight_used?: boolean };
}
interface ConversationDetail extends Conversation { turns: Turn[]; has_more: boolean }
interface ReadyDocument { id: string; filename: string; version: number }
interface PendingQuestion { key: string; id: string }
const cacheLabels = { exact_hit: 'Exact cache hit', semantic_hit: 'Semantic cache hit', miss: 'Cache miss' };


function Answer({ turn }: { turn: Turn }) {
  const labels = new Set(turn.sources.map(source => source.label));
  return <div className="whitespace-pre-wrap break-words leading-7">{turn.answer.split(/(\[S\d+\])/g).map((part, index) => {
    const label = part.slice(1, -1);
    return labels.has(label) && /^\[S\d+\]$/.test(part)
      ? <a key={index} className="text-emerald-300 underline" href={`#source-${turn.id}-${label}`}>{part}</a>
      : <span key={index}>{part}</span>;
  })}</div>;
}

export default function Chat() {
  const workspace = useOutletContext<Workspace>();
  const { conversationId } = useParams();
  const navigate = useNavigate();
  const base = `/api/v1/workspaces/${workspace.id}`;
  const [conversations, setConversations] = useState<Conversation[]>([]);
  const [conversationTotal, setConversationTotal] = useState(0);
  const [listPage, setListPage] = useState(0);
  const [listLoading, setListLoading] = useState(true);
  const [detail, setDetail] = useState<ConversationDetail | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [documents, setDocuments] = useState<ReadyDocument[]>([]);
  const [documentTotal, setDocumentTotal] = useState(0);
  const [documentLimit, setDocumentLimit] = useState(100);
  const [documentsLoading, setDocumentsLoading] = useState(true);
  const [selectedDocuments, setSelectedDocuments] = useState<string[] | null>(null);
  const [question, setQuestion] = useState('');
  const [requestBudget, setRequestBudget] = useState('');
  const [renameTitle, setRenameTitle] = useState('');
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [confirmCacheClear, setConfirmCacheClear] = useState(false);
  const [cacheNotice, setCacheNotice] = useState('');
  const [busy, setBusy] = useState('');
  const [error, setError] = useState('');
  const [loadError, setLoadError] = useState('');
  const [refresh, setRefresh] = useState(0);
  const [listRefresh, setListRefresh] = useState(0);
  const pending = useRef<PendingQuestion | null>(null);
  const operation = useRef<AbortController | null>(null);
  const endOfChat = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const controller = new AbortController();
    setListLoading(true);
    apiRequest<{ items: Conversation[]; total: number }>(`${base}/conversations?offset=${listPage * 30}&limit=30`, { signal: controller.signal })
      .then(result => { setConversations(result.items); setConversationTotal(result.total); })
      .catch(err => { if (!controller.signal.aborted) setLoadError(errorMessage(err)); })
      .finally(() => { if (!controller.signal.aborted) setListLoading(false); });
    return () => controller.abort();
  }, [base, listPage, listRefresh, refresh]);

  useEffect(() => {
    const controller = new AbortController();
    setDocumentsLoading(true);
    async function loadDocuments() {
      const items: ReadyDocument[] = [];
      let total = 0;
      for (let offset = 0; offset < documentLimit; offset += 100) {
        const result = await apiRequest<{ items: ReadyDocument[]; total: number }>(`${base}/chat/documents?offset=${offset}&limit=100`, { signal: controller.signal });
        items.push(...result.items); total = result.total;
        if (items.length >= total || result.items.length === 0) break;
      }
      if (!controller.signal.aborted) { setDocuments(items); setDocumentTotal(total); }
    }
    loadDocuments().catch(err => { if (!controller.signal.aborted) setLoadError(errorMessage(err)); })
      .finally(() => { if (!controller.signal.aborted) setDocumentsLoading(false); });
    return () => controller.abort();
  }, [base, documentLimit, refresh]);

  useEffect(() => {
    const controller = new AbortController();
    operation.current?.abort(); pending.current = null;
    setBusy(''); setDetail(null); setQuestion(''); setRequestBudget(''); setError(''); setLoadError('');
    setSelectedDocuments(null); setConfirmDelete(false);
    if (!conversationId) { setDetailLoading(false); return () => controller.abort(); }
    setDetailLoading(true);
    apiRequest<ConversationDetail>(`${base}/conversations/${conversationId}`, { signal: controller.signal })
      .then(result => {
        setDetail(result); setRenameTitle(result.title);
        setSelectedDocuments(result.turns.at(-1)?.document_ids ?? null);
      }).catch(err => { if (!controller.signal.aborted) setLoadError(errorMessage(err)); })
      .finally(() => { if (!controller.signal.aborted) setDetailLoading(false); });
    return () => { controller.abort(); operation.current?.abort(); };
  }, [base, conversationId, refresh]);

  useEffect(() => { endOfChat.current?.scrollIntoView({ block: 'nearest' }); }, [detail?.turn_count, busy]);

  function startOperation(label: string) {
    if (operation.current && !operation.current.signal.aborted) operation.current.abort();
    const controller = new AbortController(); operation.current = controller;
    setBusy(label); setError(''); return controller;
  }

  async function createConversation() {
    if (busy) return;
    const controller = startOperation('Creating conversation…');
    try {
      const result = await apiRequest<Conversation>(`${base}/conversations`, { method: 'POST', body: JSON.stringify({ title: 'New conversation' }), signal: controller.signal });
      setListPage(0); setListRefresh(value => value + 1); navigate(`/workspaces/${workspace.id}/chat/${result.id}`);
    } catch (err) { if (!controller.signal.aborted) setError(errorMessage(err)); }
    finally { if (!controller.signal.aborted) setBusy(''); }
  }

  async function rename(event: FormEvent) {
    event.preventDefault(); if (!detail || busy || !renameTitle.trim()) return;
    const controller = startOperation('Renaming…');
    try {
      const result = await apiRequest<Conversation>(`${base}/conversations/${detail.id}`, { method: 'PATCH', body: JSON.stringify({ title: renameTitle.trim() }), signal: controller.signal });
      setDetail(current => current ? { ...current, ...result } : current); setListRefresh(value => value + 1);
    } catch (err) { if (!controller.signal.aborted) setError(errorMessage(err)); }
    finally { if (!controller.signal.aborted) setBusy(''); }
  }

  async function remove() {
    if (!detail || busy) return;
    const controller = startOperation('Deleting conversation…');
    try {
      await apiRequest<void>(`${base}/conversations/${detail.id}`, { method: 'DELETE', signal: controller.signal });
      setListPage(0); setListRefresh(value => value + 1); navigate(`/workspaces/${workspace.id}/chat`);
    } catch (err) { if (!controller.signal.aborted) setError(errorMessage(err)); }
    finally { if (!controller.signal.aborted) setBusy(''); }
  }

  async function olderTurns() {
    if (!detail || !detail.turns.length || busy) return;
    const controller = startOperation('Loading older messages…');
    try {
      const result = await apiRequest<ConversationDetail>(`${base}/conversations/${detail.id}?before=${detail.turns[0].sequence}`, { signal: controller.signal });
      setDetail(current => current ? { ...current, turns: [...result.turns, ...current.turns], has_more: result.has_more } : current);
    } catch (err) { if (!controller.signal.aborted) setError(errorMessage(err)); }
    finally { if (!controller.signal.aborted) setBusy(''); }
  }

  async function ask(event: FormEvent) {
    event.preventDefault();
    if (!detail || busy || !question.trim() || selectedDocuments?.length === 0) return;
    const normalizedDocuments = selectedDocuments === null ? null : [...selectedDocuments].sort();
    const parsedBudget = requestBudget.trim() ? Number(requestBudget) : null;
    if (parsedBudget !== null && (!Number.isFinite(parsedBudget) || parsedBudget <= 0)) {
      setError('Request budget must be a positive dollar amount.');
      return;
    }
    const key = JSON.stringify([detail.id, question.trim(), normalizedDocuments, parsedBudget]);
    const pendingRequest = pending.current?.key === key ? pending.current : { key, id: crypto.randomUUID() };
    pending.current = pendingRequest;
    const requestId = pendingRequest.id;
    const controller = startOperation('Checking the cache, then retrieving evidence if needed…');
    try {
      const turn = await apiRequest<Turn>(`${base}/conversations/${detail.id}/questions`, {
        method: 'POST', signal: controller.signal,
        body: JSON.stringify({ request_id: requestId, question: question.trim(), document_ids: normalizedDocuments,
          max_cost_usd: parsedBudget }),
      }, 300000);
      if (controller.signal.aborted) return;
      setDetail(current => current ? { ...current, turn_count: Math.max(current.turn_count, turn.sequence),
        turns: current.turns.some(item => item.id === turn.id) ? current.turns : [...current.turns, turn] } : current);
      setQuestion(''); pending.current = null; setListRefresh(value => value + 1);
    } catch (err) { if (!controller.signal.aborted) setError(errorMessage(err)); }
    finally { if (!controller.signal.aborted) setBusy(''); }
  }

  async function clearCache() {
    if (busy || workspace.role !== 'owner') return;
    const controller = startOperation('Clearing workspace cache…');
    setCacheNotice('');
    try {
      const result = await apiRequest<{ message: string; cleanup_complete: boolean }>(`${base}/cache`,
        { method: 'DELETE', signal: controller.signal });
      if (controller.signal.aborted) return;
      setCacheNotice(result.message + (result.cleanup_complete ? '' : ' Physical cleanup is pending; old entries cannot be reused.'));
      setConfirmCacheClear(false);
    } catch (err) { if (!controller.signal.aborted) setError(errorMessage(err)); }
    finally { if (!controller.signal.aborted) setBusy(''); }
  }

  function toggleDocument(id: string) {
    setSelectedDocuments(current => {
      const selected = current ?? [];
      return selected.includes(id) ? selected.filter(value => value !== id) : [...selected, id];
    });
  }

  return <main className="mx-auto max-w-[1600px] px-5 py-8">
    <header className="flex flex-wrap items-center justify-between gap-4 border-b border-white/10 pb-6">
      <div><Link className="text-sm text-emerald-300 underline" to={`/workspaces/${workspace.id}`}>{workspace.name} / Overview</Link>
        <h1 className="mt-3 text-3xl font-semibold">Document chat</h1></div><AccountMenu />
    </header>
    <div className="mt-6 grid gap-6 xl:grid-cols-[240px_minmax(0,1fr)_260px]">
      <aside className="rounded-xl border border-white/10 p-4">
        <button className="button w-full" disabled={!!busy} onClick={createConversation}>New conversation</button>
        <p className="mt-3 text-xs text-slate-500">Private to you in this workspace.</p>
        {listLoading && <p role="status" className="mt-4 text-sm">Loading conversations…</p>}
        {!listLoading && conversations.length === 0 && <p className="mt-4 text-sm text-slate-400">Start a conversation to ask about your documents.</p>}
        <nav aria-label="Conversations" className="mt-4 space-y-2">{conversations.map(conversation => <Link key={conversation.id}
          to={`/workspaces/${workspace.id}/chat/${conversation.id}`} aria-current={conversationId === conversation.id ? 'page' : undefined}
          className={`block break-words rounded-lg p-3 text-sm ${conversationId === conversation.id ? 'bg-emerald-300/10 text-emerald-200' : 'hover:bg-white/5'}`}>
          {conversation.title}<span className="mt-1 block text-xs text-slate-500">{conversation.turn_count} answers</span>
        </Link>)}</nav>
        {conversationTotal > 30 && <div className="mt-4 flex justify-between text-xs">
          <button disabled={listPage === 0} className="underline disabled:opacity-40" onClick={() => setListPage(value => value - 1)}>Previous</button>
          <button disabled={(listPage + 1) * 30 >= conversationTotal} className="underline disabled:opacity-40" onClick={() => setListPage(value => value + 1)}>Next</button>
        </div>}
      </aside>
      <section className="min-w-0 rounded-xl border border-white/10 p-5" aria-label="Conversation">
        {loadError && <p role="alert" className="mb-4 text-amber-200">{loadError}</p>}
        <button className="mb-4 text-xs text-slate-400 underline disabled:opacity-50" disabled={!!busy} onClick={() => setRefresh(value => value + 1)}>Reload conversation and documents</button>
        {!conversationId && <p className="py-16 text-center text-slate-400">Create or select a conversation. Answers will use evidence from ready document versions.</p>}
        {detailLoading && <p role="status">Loading conversation…</p>}
        {detail && <>
          <form onSubmit={rename} className="flex flex-wrap items-center gap-3">
            <label className="min-w-0 flex-1"><span className="sr-only">Conversation title</span><input className="input mt-0" maxLength={200} required value={renameTitle} onChange={event => setRenameTitle(event.target.value)} disabled={!!busy} /></label>
            <button className="text-sm underline disabled:opacity-50" disabled={!!busy || !renameTitle.trim()}>Rename</button>
            <button type="button" className="text-sm text-rose-200 underline disabled:opacity-50" disabled={!!busy} onClick={() => setConfirmDelete(true)}>Delete</button>
          </form>
          {confirmDelete && <div className="mt-4 rounded-lg border border-rose-300/30 p-4 text-sm">
            <p>Delete this conversation and its saved answers and source excerpts?</p>
            <button className="mt-3 text-rose-200 underline" disabled={!!busy} onClick={remove}>Confirm deletion</button>
            <button className="ml-4 underline" disabled={!!busy} onClick={() => setConfirmDelete(false)}>Cancel</button>
          </div>}
          <div className="mt-6 max-h-[65vh] space-y-6 overflow-y-auto pr-2">
            {detail.has_more && <button className="text-sm text-emerald-300 underline" disabled={!!busy} onClick={olderTurns}>Load older messages</button>}
            {detail.turns.length === 0 && <p className="py-8 text-slate-400">Ask a question about your documents. If evidence is missing, the model is instructed to say so.</p>}
            {detail.turns.map(turn => <article key={turn.id} className="space-y-4">
              <div className="ml-4 rounded-xl bg-white/5 p-4"><p className="mb-2 text-xs text-slate-500">You</p><p className="whitespace-pre-wrap break-words">{turn.question}</p></div>
              <div className="rounded-xl border border-white/10 p-4"><p className="mb-3 text-xs text-emerald-300">RAGBalance</p><Answer turn={turn} />
                <div className="mt-4 flex flex-wrap items-center gap-2 text-xs">
                  <span className={`rounded-full px-3 py-1 ${turn.cache_status === 'miss' ? 'bg-slate-800 text-slate-300' : 'bg-emerald-300/10 text-emerald-200'}`}>
                    {cacheLabels[turn.cache_status] ?? 'Cache miss'}
                  </span>
                  <span className={`rounded-full px-3 py-1 ${turn.deduplication_metadata.status === 'shared' ? 'bg-sky-300/10 text-sky-200' : 'bg-slate-800 text-slate-300'}`}>
                    {turn.deduplication_metadata.status === 'shared' ? 'Shared in-flight generation' : `Dedup: ${turn.deduplication_metadata.status ?? 'not used'}`}
                  </span>
                  <span className="break-all text-slate-500">{turn.cache_status === 'miss' ? 'Model' : 'Original model'}: {turn.model}</span>
                  <span className="rounded-full bg-slate-800 px-3 py-1 text-slate-300">{turn.usage_metadata.request?.total_latency_ms ?? 0} ms</span>
                  <span className="rounded-full bg-slate-800 px-3 py-1 text-slate-300">${(turn.routing_metadata.actual_request_cost_usd ?? 0).toFixed(6)}</span>
                </div>
                {turn.cache_status !== 'miss' && <p className="mt-2 text-xs text-slate-500">
                  Reused answer · No generation call for this turn.
                  {turn.cache_metadata.similarity != null && ` Similarity: ${(turn.cache_metadata.similarity * 100).toFixed(1)}%.`}
                  {turn.cache_metadata.created_at && ` Cached ${new Date(turn.cache_metadata.created_at * 1000).toLocaleString()}.`}
                </p>}
                <details className="mt-3 rounded-lg bg-slate-950/50 p-3 text-xs">
                  <summary className="cursor-pointer text-slate-300">Routing and cost</summary>
                  <dl className="mt-3 space-y-2 text-slate-400">
                    <div><dt className="inline text-slate-500">Selected model: </dt><dd className="inline break-all">{turn.routing_metadata.selected_model ?? turn.model}</dd></div>
                    {turn.routing_metadata.executed_model && turn.routing_metadata.executed_model !== turn.routing_metadata.selected_model &&
                      <div><dt className="inline text-slate-500">Executed model: </dt><dd className="inline break-all">{turn.routing_metadata.executed_model}</dd></div>}
                    <div><dt className="inline text-slate-500">Reason: </dt><dd className="inline">{turn.routing_metadata.reason ?? 'Legacy turn without routing metadata.'}</dd></div>
                    <div><dt className="inline text-slate-500">Estimated maximum: </dt><dd className="inline">${(turn.routing_metadata.estimated_request_cost_usd ?? 0).toFixed(6)}</dd></div>
                    <div><dt className="inline text-slate-500">Recorded cost: </dt><dd className="inline">${(turn.routing_metadata.actual_request_cost_usd ?? 0).toFixed(6)}</dd></div>
                    {turn.routing_metadata.fallback_reason && <div><dt className="inline text-slate-500">Fallback: </dt><dd className="inline">{turn.routing_metadata.fallback_reason}</dd></div>}
                    {turn.routing_metadata.workspace_remaining_after_usd != null && <div><dt className="inline text-slate-500">Workspace budget remaining: </dt><dd className="inline">${turn.routing_metadata.workspace_remaining_after_usd.toFixed(6)}</dd></div>}
                  </dl>
                </details>
                <details className="mt-3 rounded-lg bg-slate-950/50 p-3 text-xs">
                  <summary className="cursor-pointer text-slate-300">Context and retrieval</summary>
                  {turn.context_metadata.insufficient_evidence && <p className="mt-2 text-slate-400">Generation skipped because no usable evidence was available.</p>}
                  {turn.context_metadata.citation_labels_valid === false && <p className="mt-2 text-amber-200">This answer includes a citation label absent from the supplied excerpts.</p>}
                  {turn.context_metadata.retrieval && <p className="mt-2 text-slate-400">
                    Retrieval: {turn.context_metadata.retrieval.hybrid_status ?? 'dense'} · Follow-up context: {turn.context_metadata.retrieval.resolution ?? 'original'} · Ranking: {turn.context_metadata.retrieval.reranker ?? 'dense'} · Optional retrieval: {turn.context_metadata.retrieval.optional_retrieval_ms ?? 0} ms
                  </p>}
                  <dl className="mt-3 space-y-2 text-slate-400">
                    <div><dt className="inline text-slate-500">Input context: </dt><dd className="inline">{turn.context_metadata.input_tokens ?? 0} tokens</dd></div>
                    <div><dt className="inline text-slate-500">Reserved output: </dt><dd className="inline">{turn.context_metadata.reserved_output_tokens ?? 0} tokens</dd></div>
                    <div><dt className="inline text-slate-500">Selected chunks: </dt><dd className="inline">{turn.context_metadata.selected_chunks ?? 0} of {turn.context_metadata.retrieved_chunks ?? 0}</dd></div>
                    <div><dt className="inline text-slate-500">Removed overlap: </dt><dd className="inline">{(turn.context_metadata.exact_duplicates_removed ?? 0) + (turn.context_metadata.overlapping_chunks_removed ?? 0)} chunks</dd></div>
                    {turn.deduplication_metadata.waited_ms != null && <div><dt className="inline text-slate-500">Single-flight wait: </dt><dd className="inline">{turn.deduplication_metadata.waited_ms} ms</dd></div>}
                    <div><dt className="inline text-slate-500">Cache latency: </dt><dd className="inline">{turn.usage_metadata.request?.cache_latency_ms ?? 0} ms</dd></div>
                    {turn.usage_metadata.request?.retrieval_latency_ms != null && <div><dt className="inline text-slate-500">Retrieval latency: </dt><dd className="inline">{turn.usage_metadata.request.retrieval_latency_ms} ms</dd></div>}
                    {turn.usage_metadata.request?.generation_latency_ms != null && <div><dt className="inline text-slate-500">Generation latency: </dt><dd className="inline">{turn.usage_metadata.request.generation_latency_ms} ms</dd></div>}
                  </dl>
                </details>
                <p className="mt-4 text-xs text-slate-500">Corpus revision {turn.corpus_revision} · {new Date(turn.created_at).toLocaleString()}</p>
                <div className="mt-4 space-y-2">{turn.sources.map(source => <details key={source.label} id={`source-${turn.id}-${source.label}`} className="rounded-lg bg-slate-950/70 p-3">
                  <summary className="cursor-pointer break-words text-sm text-emerald-200">[{source.label}] {source.filename} · v{source.version}{source.page !== null ? ` · Page ${source.page}` : source.section ? ` · ${source.section}` : ''}</summary>
                  <p className="mt-3 whitespace-pre-wrap break-words text-sm leading-6 text-slate-300">{source.excerpt}</p>
                </details>)}</div>
                {!turn.sources.length && <p className="mt-3 text-xs text-slate-500">No source excerpts fit the available evidence and context limits.</p>}
              </div>
            </article>)}
            <div ref={endOfChat} />
          </div>
          <form onSubmit={ask} className="mt-6 border-t border-white/10 pt-5">
            <label className="block text-sm">Your question<textarea className="input min-h-28 resize-y" maxLength={8000} required value={question} onChange={event => setQuestion(event.target.value)} disabled={!!busy} placeholder="What do these documents say about…?" /></label>
            {selectedDocuments?.length === 0 && <p className="mt-2 text-sm text-amber-200">Select at least one document, or choose all ready documents.</p>}
            <label className="mt-3 block text-sm">Optional request budget (USD)
              <input className="input" type="number" min="0.000001" max="100" step="0.000001" value={requestBudget}
                onChange={event => setRequestBudget(event.target.value)} disabled={!!busy} placeholder="Use backend default" />
            </label>
            <div className="mt-3 flex items-center justify-between gap-4"><span className="text-xs text-slate-500">{question.length}/8000 characters</span>
              <button className="button" disabled={!!busy || !question.trim() || selectedDocuments?.length === 0}>Ask question</button></div>
          </form>
        </>}
        {busy && <p role="status" className="mt-4 text-sm text-emerald-200">{busy}</p>}
        {error && <p role="alert" className="mt-4 text-sm text-amber-200">{error} Your draft is kept; you can retry.</p>}
      </section>
      <aside className="rounded-xl border border-white/10 p-4">
        <h2 className="font-medium">Document scope</h2>
        <p className="mt-2 text-xs leading-5 text-slate-400">Cache reuse depends on your access, selected documents, current corpus, and conversation context. A cache hit does not mean the answer was verified.</p>
        <p className="mt-2 text-xs leading-5 text-slate-400">Only published, ready versions are searched. Source excerpts are snapshots from when each answer was created.</p>
        <label className="mt-4 flex items-start gap-2 text-sm"><input type="checkbox" className="mt-1" checked={selectedDocuments === null} disabled={!!busy} onChange={event => setSelectedDocuments(event.target.checked ? null : [])} />All ready documents ({documentTotal})</label>
        {selectedDocuments !== null && <p className="mt-2 text-xs text-slate-500">{selectedDocuments.length} selected · maximum 100</p>}
        {documentsLoading && <p role="status" className="mt-4 text-sm">Loading documents…</p>}
        <div className="mt-4 max-h-96 space-y-3 overflow-y-auto">{documents.map(document => <label key={document.id} className="flex gap-2 text-sm">
          <input type="checkbox" className="mt-1" disabled={!!busy || (selectedDocuments !== null && selectedDocuments.length >= 100 && !selectedDocuments.includes(document.id))}
            checked={selectedDocuments?.includes(document.id) ?? false} onChange={() => toggleDocument(document.id)} />
          <span className="min-w-0 break-words">{document.filename}<span className="block text-xs text-slate-500">v{document.version}</span></span>
        </label>)}</div>
        {documents.length < documentTotal && <button className="mt-4 text-sm underline" disabled={documentsLoading} onClick={() => setDocumentLimit(value => value + 100)}>Load more documents</button>}
        {!documentsLoading && documentTotal === 0 && <p className="mt-4 text-sm text-slate-400">No ready documents yet.</p>}
        <Link to={`/workspaces/${workspace.id}/documents`} className="mt-5 block text-sm text-emerald-300 underline">Manage documents</Link>
        {workspace.role === 'owner' && <div className="mt-6 border-t border-white/10 pt-4">
          <button className="text-sm underline disabled:opacity-50" disabled={!!busy} onClick={() => setConfirmCacheClear(true)}>Clear workspace cache</button>
          {confirmCacheClear && <div className="mt-3 text-sm">
            <p>Clear cached answers for everyone in this workspace? Saved conversations will stay.</p>
            <button className="mt-3 text-amber-200 underline" disabled={!!busy} onClick={clearCache}>Confirm clear</button>
            <button className="ml-3 underline" disabled={!!busy} onClick={() => setConfirmCacheClear(false)}>Cancel</button>
          </div>}
        </div>}
        {cacheNotice && <p role="status" className="mt-4 text-sm text-emerald-200">{cacheNotice}</p>}
      </aside>
    </div>
  </main>;
}
