import { useCallback, useEffect, useRef, useState } from 'react';
import { AnimatePresence, motion, useReducedMotion } from 'motion/react';
import { ArrowClockwise, Check, Copy, Notepad, Record, Stop } from '@phosphor-icons/react';
import PageHeader from '../../ui/PageHeader';
import Markdown from '../../ui/Markdown';
import ProseSkeleton from '../../ui/ProseSkeleton';
import VoiceLine from '../../ui/VoiceLine';

interface MeetingFile {
  filename: string;
  path: string;
  modified: string;
  size_kb: number;
  title: string;
}

interface MeetingState {
  active: boolean;
  title: string;
  elapsed_seconds: number;
  frame_count?: number;
}

interface MeetingNotetakerProps {
  personaColor: string;
}

function mmss(total: number) {
  const s = Math.max(0, Math.floor(total || 0));
  return `${String(Math.floor(s / 60)).padStart(2, '0')}:${String(s % 60).padStart(2, '0')}`;
}

/** "2026-12-21 16:10" -> "21 Dec, 16:10"; anything unexpected is shown as it came */
function when(modified: string) {
  const d = new Date(modified.replace(' ', 'T'));
  if (Number.isNaN(d.getTime())) return modified;
  return `${d.toLocaleDateString('en-GB', { day: 'numeric', month: 'short' })}, ${d.toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' })}`;
}

export default function MeetingNotetaker({ personaColor }: MeetingNotetakerProps) {
  const reduce = useReducedMotion();
  const [state, setState] = useState<MeetingState>({ active: false, title: '', elapsed_seconds: 0 });
  const [title, setTitle] = useState('');
  const [working, setWorking] = useState<'starting' | 'stopping' | null>(null);
  const [notes, setNotes] = useState('');
  const [loadingNote, setLoadingNote] = useState(false);
  const [history, setHistory] = useState<MeetingFile[]>([]);
  const [selected, setSelected] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const openSeq = useRef(0); // only the latest note request may fill the page

  useEffect(() => {
    const poll = async () => {
      try {
        const r = await fetch('/api/meeting/status');
        if (!r.ok) return;
        const d: MeetingState = await r.json();
        setState(d);
        if (d.active && d.title) setTitle((t) => t || d.title);
      } catch {
        return;
      }
    };
    poll();
    const id = window.setInterval(poll, 2000);
    return () => window.clearInterval(id);
  }, []);

  useEffect(() => {
    if (!state.active) return;
    const id = window.setInterval(() => setState((s) => ({ ...s, elapsed_seconds: s.elapsed_seconds + 1 })), 1000);
    return () => window.clearInterval(id);
  }, [state.active]);

  const fetchHistory = useCallback(async () => {
    try {
      const r = await fetch('/api/meeting/history');
      if (r.ok) setHistory((await r.json()).meetings || []);
    } catch {
      return;
    }
  }, []);

  useEffect(() => {
    fetchHistory();
  }, [fetchHistory]);

  const start = async () => {
    setWorking('starting');
    setError(null);
    try {
      const r = await fetch('/api/meeting/start', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ title: title.trim() || 'General meeting' }),
      });
      if (!r.ok) throw new Error();
      setState((await r.json()).status);
      openSeq.current += 1; // a note still loading must not land on the fresh recording
      setLoadingNote(false);
      setSelected(null);
      setNotes('');
    } catch {
      setError("Recording didn't start. Check the microphone and the backend.");
    } finally {
      setWorking(null);
    }
  };

  const stop = async () => {
    setWorking('stopping');
    setError(null);
    try {
      const r = await fetch('/api/meeting/stop', { method: 'POST' });
      if (!r.ok) throw new Error();
      const d = await r.json();
      setState(d.status);
      openSeq.current += 1;
      setLoadingNote(false);
      setSelected(null);
      setNotes(d.notes || 'No notes were generated for this recording.');
      fetchHistory();
    } catch {
      setError('Stopping failed. The recording may still be running.');
    } finally {
      setWorking(null);
    }
  };

  const open = async (f: MeetingFile) => {
    const seq = ++openSeq.current;
    setSelected(f.filename);
    setLoadingNote(true);
    let text = "This note couldn't be loaded.";
    try {
      const r = await fetch(`/api/meeting/note/${encodeURIComponent(f.filename)}`);
      if (r.ok) text = (await r.json()).content || text;
      else if (r.status === 404) text = 'This note is no longer on disk.';
    } catch {
      // keep the fallback text
    }
    if (seq !== openSeq.current) return; // a newer click (or a new recording) took over
    setNotes(text);
    setLoadingNote(false);
  };

  const copy = async () => {
    if (!notes) return;
    try {
      await navigator.clipboard.writeText(notes);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1800);
    } catch {
      setError("Couldn't copy: the browser blocked clipboard access.");
    }
  };

  const showSkeleton = working === 'stopping' || loadingNote;

  return (
    <div className="flex h-full min-h-0">
      {/* Left: recorder and archive */}
      <div className="flex w-[380px] shrink-0 flex-col border-r border-line">
        <div className="px-8 pb-6 pt-10">
          <PageHeader title="Notes" />
          <div className="-mt-4">
            <label htmlFor="meeting-title" className="text-[13px] text-ink-2">
              What's this meeting about?
            </label>
            <input
              id="meeting-title"
              value={title}
              disabled={state.active}
              onChange={(e) => setTitle(e.target.value)}
              placeholder="Design review with Priya"
              className="mt-2 h-11 w-full rounded-xl border border-line-strong bg-surface px-4 text-[14px] text-ink placeholder:text-ink-3 focus:border-[color-mix(in_oklab,var(--accent)_60%,transparent)] focus:outline-none disabled:opacity-60"
            />

            <div className="mt-5 overflow-hidden rounded-xl border border-line bg-sunken">
              <VoiceLine state={state.active ? 'listening' : 'idle'} halted={false} color={personaColor} className="h-16" />
            </div>

            {!state.active ? (
              <button
                onClick={start}
                disabled={working !== null}
                className="press mt-5 inline-flex w-full items-center justify-center gap-2 rounded-full bg-accent py-3 text-[14px] font-medium text-accent-ink disabled:opacity-60"
              >
                <Record size={16} weight="fill" />
                {working === 'starting' ? 'Starting' : 'Start recording'}
              </button>
            ) : (
              <button
                onClick={stop}
                disabled={working !== null}
                className="press mt-5 inline-flex w-full items-center justify-center gap-3 rounded-full bg-danger py-3 text-[14px] font-medium text-[#1d0b08] disabled:opacity-60"
              >
                <Stop size={16} weight="fill" />
                {working === 'stopping' ? 'Writing the minutes' : 'Stop and write minutes'}
                <span className="tnum font-mono text-[13px] opacity-80">{mmss(state.elapsed_seconds)}</span>
              </button>
            )}
            {error && (
              <p role="alert" className="mt-3 text-[13px] text-danger">
                {error}
              </p>
            )}
          </div>
        </div>

        <div className="flex items-center justify-between border-t border-line px-8 pb-2 pt-5">
          <h2 className="text-[15px] font-medium text-ink">Past meetings</h2>
          <button onClick={fetchHistory} aria-label="Refresh" className="press grid h-8 w-8 place-items-center rounded-full text-ink-3 hover:bg-surface hover:text-ink">
            <ArrowClockwise size={15} />
          </button>
        </div>
        <div className="min-h-0 flex-1 overflow-y-auto px-5 pb-6">
          {history.length === 0 ? (
            <p className="px-3 py-4 text-[14px] text-ink-3">Minutes from your recordings will collect here.</p>
          ) : (
            history.map((f) => {
              const on = selected === f.filename;
              return (
                <button
                  key={f.filename}
                  onClick={() => open(f)}
                  className={`press block w-full rounded-xl px-3 py-3 text-left ${on ? 'bg-surface-2 shadow-[inset_2px_0_0_var(--accent)]' : 'hover:bg-surface'}`}
                >
                  <p className={`truncate text-[14px] ${on ? 'text-ink' : 'text-ink-2'}`}>{f.title}</p>
                  <p className="tnum mt-0.5 text-[12px] text-ink-3">{when(f.modified)}</p>
                </button>
              );
            })
          )}
        </div>
      </div>

      {/* Right: the minutes */}
      <div className="relative min-w-0 flex-1 overflow-y-auto">
        {notes && !showSkeleton && (
          <button
            onClick={copy}
            className="press absolute right-8 top-8 z-10 inline-flex items-center gap-2 rounded-full border border-line-strong bg-bg px-3.5 py-1.5 text-[13px] text-ink-2 hover:text-ink"
          >
            {copied ? <Check size={14} /> : <Copy size={14} />}
            {copied ? 'Copied' : 'Copy markdown'}
          </button>
        )}
        <div className="px-14 py-12">
          <AnimatePresence mode="wait">
            {showSkeleton ? (
              <motion.div key="sk" initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }}>
                <ProseSkeleton lines={9} />
              </motion.div>
            ) : notes ? (
              <motion.div key={selected ?? 'latest'} initial={reduce ? false : { opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0 }}>
                <Markdown>{notes}</Markdown>
              </motion.div>
            ) : (
              <motion.div key="empty" initial={{ opacity: 0 }} animate={{ opacity: 1 }} className="grid min-h-[60vh] place-items-center text-center">
                <div className="max-w-sm">
                  <Notepad size={30} className="mx-auto text-ink-3" />
                  <p className="mt-4 text-[17px] text-ink">{state.active ? 'Listening to the meeting' : 'No minutes open'}</p>
                  <p className="mt-2 text-[14px] leading-relaxed text-ink-2">
                    {state.active
                      ? 'Summary, decisions and action items are written up when you stop.'
                      : 'Record a meeting or lecture, or open one from the list.'}
                  </p>
                </div>
              </motion.div>
            )}
          </AnimatePresence>
        </div>
      </div>
    </div>
  );
}
