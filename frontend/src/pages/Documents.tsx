import { useEffect, useRef, useState, type ChangeEvent, type DragEvent } from 'react';
import { Link, useOutletContext } from 'react-router-dom';
import { apiRequest, errorMessage, type Workspace } from '../lib/api';
import { AccountMenu } from './Workspaces';

type ProcessingState = 'queued' | 'processing' | 'ready' | 'failed';
interface Version {
  id: string; number: number; filename: string; file_type: string; size_bytes: number;
  sha256: string; state: ProcessingState; message: string | null; chunk_count: number;
  chunk_size: number; chunk_overlap: number; embedding_model: string; created_at: string;
}
interface DocumentRecord {
  id: string; workspace_id: string; latest_version: number; active_version: number | null;
  created_at: string; latest: Version;
}
interface Detail extends DocumentRecord { versions: Version[] }
interface DocumentList { items: DocumentRecord[]; corpus_revision: number; total: number }
interface Limits { max_bytes: number; extensions: string[] }
interface Removal { id: string; filename: string; done: boolean }
interface Status { deleted: boolean; cleanup_state: string | null; message: string | null }
const stateStyles: Record<ProcessingState, string> = {
  queued: 'bg-slate-700 text-slate-200', processing: 'bg-sky-400/10 text-sky-200',
  ready: 'bg-emerald-300/10 text-emerald-200', failed: 'bg-rose-400/10 text-rose-200',
};
function Badge({ state }: { state: ProcessingState }) {
  return <span className={`rounded-full px-3 py-1 text-xs capitalize ${stateStyles[state]}`}>{state}</span>;
}
function bytes(size: number) { return `${(size / 1024 / 1024).toFixed(2)} MB`; }

export default function Documents() {
  const workspace = useOutletContext<Workspace>();
  const base = `/api/v1/workspaces/${workspace.id}/documents`;
  const [list, setList] = useState<DocumentList | null>(null);
  const [limits, setLimits] = useState<Limits | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [detail, setDetail] = useState<Detail | null>(null);
  const [page, setPage] = useState(0);
  const [refresh, setRefresh] = useState(0);
  const [error, setError] = useState('');
  const [loadError, setLoadError] = useState('');
  const [busy, setBusy] = useState('');
  const [dragging, setDragging] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [removal, setRemoval] = useState<Removal | null>(null);
  const [cleanupError, setCleanupError] = useState('');
  const uploading = useRef(false);
  const uploadInput = useRef<HTMLInputElement>(null);
  const replaceInput = useRef<HTMLInputElement>(null);

  useEffect(() => {
    const controller = new AbortController();
    apiRequest<Limits>(`${base}/limits`, { signal: controller.signal }).then(setLimits)
      .catch(err => { if (!controller.signal.aborted) setError(errorMessage(err)); });
    return () => controller.abort();
  }, [base, refresh]);

  useEffect(() => {
    const controller = new AbortController();
    let timer: number;
    async function load() {
      try {
        const results = await apiRequest<DocumentList>(`${base}?offset=${page * 20}&limit=20`, { signal: controller.signal });
        if (controller.signal.aborted) return;
        setList(results);
        if (page > 0 && results.items.length === 0) setPage(value => value - 1);
        if (selected) {
          const record = await apiRequest<Detail>(`${base}/${selected}`, { signal: controller.signal });
          if (!controller.signal.aborted) setDetail(record);
        }
        if (!controller.signal.aborted) setLoadError('');
      } catch (err) {
        if (!controller.signal.aborted) { setLoadError(errorMessage(err)); setDetail(null); }
      } finally {
        if (!controller.signal.aborted) timer = window.setTimeout(load, 4000);
      }
    }
    void load();
    return () => { controller.abort(); window.clearTimeout(timer); };
  }, [base, selected, page, refresh]);

  useEffect(() => {
    if (!removal || removal.done) return;
    const controller = new AbortController();
    let timer: number;
    async function poll() {
      try {
        const status = await apiRequest<Status>(`${base}/${removal!.id}/status`, { signal: controller.signal });
        if (controller.signal.aborted) return;
        setCleanupError(status.message ?? '');
        if (status.cleanup_state === 'done') {
          setRemoval(current => current ? { ...current, done: true } : current);
          return;
        }
      } catch (err) { if (!controller.signal.aborted) setCleanupError(errorMessage(err)); }
      if (!controller.signal.aborted) timer = window.setTimeout(poll, 4000);
    }
    void poll();
    return () => { controller.abort(); window.clearTimeout(timer); };
  }, [base, removal?.id, removal?.done]);

  function choose(document: DocumentRecord) {
    setSelected(document.id); setDetail(null); setConfirmDelete(false); setError('');
  }

  async function sendFiles(files: File[], replacing?: string) {
    if (uploading.current || busy || !limits) return;
    uploading.current = true;
    setError('');
    const failures: string[] = [];
    try {
      for (const file of files) {
        const extension = file.name.split('.').pop()?.toLowerCase() ?? '';
        if (!limits.extensions.includes(extension) || file.size > limits.max_bytes || file.size === 0) {
          failures.push(`${file.name}: use a non-empty PDF, DOCX, or TXT up to ${bytes(limits.max_bytes)}.`);
          continue;
        }
        setBusy(`${replacing ? 'Replacing' : 'Uploading'} ${file.name}…`);
        const form = new FormData(); form.append('file', file);
        try {
          const record = await apiRequest<DocumentRecord>(replacing ? `${base}/${replacing}` : base,
            { method: replacing ? 'PUT' : 'POST', body: form }, 120000);
          setSelected(record.id); setDetail(null); setConfirmDelete(false); setPage(0);
        } catch (err) { failures.push(`${file.name}: ${errorMessage(err)}`); }
      }
    } finally {
      setBusy(''); uploading.current = false; setError(failures.join(' ')); setRefresh(value => value + 1);
    }
  }

  function fileChange(event: ChangeEvent<HTMLInputElement>, replacing?: string) {
    const files = Array.from(event.target.files ?? []);
    event.target.value = '';
    void sendFiles(replacing ? files.slice(0, 1) : files, replacing);
  }
  function drop(event: DragEvent<HTMLDivElement>) {
    event.preventDefault(); setDragging(false);
    void sendFiles(Array.from(event.dataTransfer.files));
  }
  async function remove() {
    if (!detail || busy) return;
    setBusy('Deleting document…'); setError('');
    try {
      await apiRequest(`${base}/${detail.id}`, { method: 'DELETE' });
      setRemoval({ id: detail.id, filename: detail.latest.filename, done: false }); setCleanupError('');
      setSelected(null); setDetail(null); setConfirmDelete(false); setRefresh(value => value + 1);
    } catch (err) { setError(errorMessage(err)); }
    finally { setBusy(''); }
  }
  async function retry() {
    if (!detail || busy) return;
    setBusy('Queueing ingestion…'); setError('');
    try {
      await apiRequest(`${base}/${detail.id}/retry`, { method: 'POST' });
      setRefresh(value => value + 1);
    } catch (err) { setError(errorMessage(err)); }
    finally { setBusy(''); }
  }

  return <main className="mx-auto max-w-7xl px-6 py-10">
    <header className="flex flex-wrap items-center justify-between gap-4 border-b border-white/10 pb-6">
      <div><Link to={`/workspaces/${workspace.id}`} className="text-sm text-emerald-300 underline">{workspace.name} / Overview</Link>
        <h1 className="mt-4 text-3xl font-semibold">Documents</h1></div><AccountMenu />
    </header>
    <p className="mt-6 max-w-3xl text-slate-400">Upload your knowledge, follow ingestion, and manage versions. Replacements become searchable only after indexing finishes.</p>
    <div onDragOver={event => { event.preventDefault(); setDragging(true); }} onDragLeave={() => setDragging(false)} onDrop={drop}
      className={`mt-6 rounded-2xl border-2 border-dashed p-8 text-center ${dragging ? 'border-emerald-300 bg-emerald-300/10' : 'border-slate-700 bg-slate-900/50'}`}>
      <h2 className="text-lg font-medium">Drop documents here</h2>
      <p className="mt-2 text-sm text-slate-400">PDF, DOCX, UTF-8 TXT {limits && `· Up to ${bytes(limits.max_bytes)} per file`}</p>
      <button className="button mt-5" disabled={!!busy || !limits} onClick={() => uploadInput.current?.click()}>Choose files</button>
      <input ref={uploadInput} type="file" multiple accept=".pdf,.docx,.txt" className="hidden" aria-label="Upload documents" onChange={event => fileChange(event)} />
      <p className="mt-3 text-xs text-slate-500">Scanned PDFs need OCR before upload. OCR is not included.</p>
    </div>
    {busy && <p role="status" className="mt-4 text-emerald-200">{busy}</p>}
    {error && <p role="alert" className="mt-4 rounded-lg bg-rose-400/10 p-4 text-rose-200">{error}</p>}
    {loadError && <p role="alert" className="mt-4 text-amber-200">{loadError} <button className="underline" onClick={() => setRefresh(value => value + 1)}>Reload</button></p>}
    {removal && <div role="status" className="mt-4 rounded-lg border border-white/10 p-4 text-sm">
      <p>{removal.filename}: {removal.done ? 'Files and vectors deleted.' : 'Removed from search. File and vector cleanup is pending.'}</p>
      {cleanupError && !removal.done && <p className="mt-2 text-amber-200">{cleanupError}</p>}
      {removal.done && <button className="mt-2 underline" onClick={() => setRemoval(null)}>Dismiss</button>}
    </div>}
    <div className="mt-8 grid gap-6 lg:grid-cols-[1fr_1fr]">
      <section aria-labelledby="library-title" className="min-w-0">
        <div className="flex flex-wrap items-center justify-between gap-2"><h2 id="library-title" className="text-xl font-medium">Library {list && `(${list.total})`}</h2><span className="text-xs text-slate-500">Corpus revision {list?.corpus_revision ?? workspace.corpus_revision}</span></div>
        {!list && !loadError && <p role="status" className="mt-4">Loading documents…</p>}
        {list?.total === 0 && <p className="mt-6 text-slate-400">No documents yet. Upload a file to get started.</p>}
        <ul className="mt-4 space-y-3">{list?.items.map(document => <li key={document.id}>
          <button onClick={() => choose(document)} className={`w-full rounded-xl border p-5 text-left ${selected === document.id ? 'border-emerald-300/60 bg-emerald-300/5' : 'border-white/10 hover:bg-white/5'}`}>
            <div className="flex flex-wrap items-center justify-between gap-3"><h3 className="min-w-0 break-all font-medium">{document.latest.filename}</h3><Badge state={document.latest.state} /></div>
            <p className="mt-3 text-xs text-slate-400">Version {document.latest_version} · {bytes(document.latest.size_bytes)} · {document.active_version ? `Searchable v${document.active_version}` : 'Not searchable yet'}</p>
          </button>
        </li>)}</ul>
        {list && list.total > 20 && <div className="mt-4 flex items-center justify-between text-sm">
          <button disabled={page === 0} className="underline disabled:opacity-30" onClick={() => setPage(value => value - 1)}>Previous</button>
          <span>Page {page + 1}</span><button disabled={(page + 1) * 20 >= list.total} className="underline disabled:opacity-30" onClick={() => setPage(value => value + 1)}>Next</button>
        </div>}
      </section>
      <section aria-labelledby="details-title" className="min-w-0 rounded-xl border border-white/10 p-6">
        <h2 id="details-title" className="text-xl font-medium">Document details</h2>
        {!selected && <p className="mt-4 text-sm text-slate-400">Select a document to view its versions and processing details.</p>}
        {selected && !detail && !loadError && <p role="status" className="mt-4">Loading details…</p>}
        {detail && <>
          <h3 className="mt-5 break-all text-lg">{detail.latest.filename}</h3>
          <div className="mt-3"><Badge state={detail.latest.state} /></div>
          {detail.latest.message && <p className="mt-4 rounded-lg bg-white/5 p-3 text-sm text-amber-100">{detail.latest.message}</p>}
          <p className="mt-4 text-sm text-slate-400">{detail.active_version ? `Version ${detail.active_version} is searchable.` : 'No searchable version yet.'} {detail.active_version && detail.active_version !== detail.latest_version ? 'The previous version stays active until this replacement is ready.' : ''}</p>
          <dl className="mt-5 space-y-3 text-sm">
            <div><dt className="text-slate-500">Document ID</dt><dd className="break-all">{detail.id}</dd></div>
            <div><dt className="text-slate-500">SHA-256 · latest version</dt><dd className="break-all font-mono text-xs">{detail.latest.sha256}</dd></div>
            <div><dt className="text-slate-500">Chunks</dt><dd>{detail.latest.chunk_count} · {detail.latest.chunk_size} characters / {detail.latest.chunk_overlap} overlap</dd></div>
            <div><dt className="text-slate-500">Embedding model</dt><dd className="break-all">{detail.latest.embedding_model}</dd></div>
          </dl>
          <div className="mt-6 flex flex-wrap gap-4">
            <button className="button" disabled={!!busy || !limits || ['queued', 'processing'].includes(detail.latest.state)} onClick={() => replaceInput.current?.click()}>Replace file</button>
            {detail.latest.state === 'failed' && <button className="text-sm text-emerald-300 underline disabled:opacity-50" disabled={!!busy} onClick={retry}>Retry ingestion</button>}
            <button className="text-sm text-rose-200 underline disabled:opacity-50" disabled={!!busy} onClick={() => setConfirmDelete(true)}>Delete document</button>
            <input ref={replaceInput} type="file" accept=".pdf,.docx,.txt" className="hidden" aria-label="Replace document file" onChange={event => fileChange(event, detail.id)} />
          </div>
          {confirmDelete && <div className="mt-4 rounded-lg border border-rose-300/30 p-4">
            <p className="text-sm">Delete this document and all of its files and vectors?</p><div className="mt-3 flex gap-5">
              <button disabled={!!busy} className="text-rose-200 underline" onClick={remove}>Confirm deletion</button>
              <button disabled={!!busy} className="underline" onClick={() => setConfirmDelete(false)}>Cancel</button>
            </div>
          </div>}
          <h3 className="mt-8 font-medium">Version history</h3><ul className="mt-3 divide-y divide-white/10">{detail.versions.map(version => <li key={version.id} className="py-4 text-sm">
            <div className="flex flex-wrap justify-between gap-2"><span>v{version.number} {version.number === detail.active_version ? '· active' : ''}</span><Badge state={version.state} /></div>
            <p className="mt-2 break-all text-slate-400">{version.filename} · {new Date(version.created_at).toLocaleString()}</p>
            {version.message && <p className="mt-2 text-xs text-amber-100">{version.message}</p>}
          </li>)}</ul>
        </>}
      </section>
    </div>
  </main>;
}
