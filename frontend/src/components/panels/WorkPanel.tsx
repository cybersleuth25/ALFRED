import { useCallback, useEffect, useRef, useState } from 'react';
import { AnimatePresence, motion, useReducedMotion } from 'motion/react';
import { ArrowSquareOut, CaretRight, Check, Code, Eye, PencilSimple, Stop, TerminalWindow, Trash } from '@phosphor-icons/react';
import PageHeader from '../../ui/PageHeader';

type JobState = 'running' | 'done' | 'failed' | 'stopped' | 'brought in' | 'thrown away';

interface Job {
  number: number;
  name: string;
  task: string;
  state: JobState;
  started: number;
  ended: number | null;
  said: string;
}

interface Step {
  kind: 'look' | 'change' | 'run' | 'say';
  text: string;
  detail?: string;
}

interface ChangedFile {
  name: string;
  new: boolean;
  gone: boolean;
  added: number;
  removed: number;
  lines: string[];
  more: number;
}

interface Work {
  jobs: Job[];
  job: (Job & { steps: Step[]; files: ChangedFile[]; copy: boolean }) | null;
  now?: number;
  showing: { name: string; url: string | null; state: 'starting' | 'shown' | 'failed'; changes: boolean; why?: string } | null;
}

const STATE: Record<JobState, { text: string; tone: string }> = {
  running: { text: 'Working', tone: 'text-accent' },
  done: { text: 'Finished, waiting for you', tone: 'text-ok' },
  failed: { text: "Didn't finish", tone: 'text-danger' },
  stopped: { text: 'Stopped', tone: 'text-warn' },
  'brought in': { text: 'In your project', tone: 'text-ok' },
  'thrown away': { text: 'Thrown away', tone: 'text-ink-3' },
};

/** "public/js/ui.js" is a place for a programmer; "ui.js" is a name. */
function shortName(path: string) {
  return path.split('/').pop() || path;
}

const CODE_KEY = 'alfred_work_code';

const ICON = { look: Eye, change: PencilSimple, run: TerminalWindow };

function took(seconds: number) {
  const s = Math.max(0, Math.round(seconds));
  return s < 60 ? `${s} s` : `${Math.floor(s / 60)} min ${s % 60} s`;
}

function clock(ts: number) {
  const at = new Date(ts * 1000);
  const time = at.toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' });
  return at.toDateString() === new Date().toDateString() ? time : `${at.toLocaleDateString('en-GB', { day: 'numeric', month: 'short' })}, ${time}`;
}

/** What Claude Code is doing, live: its steps on the left, what came of them on the right. */
export default function WorkPanel({ version, personaLabel }: { version: number; personaLabel: string }) {
  const [work, setWork] = useState<Work | null>(null);
  const [picked, setPicked] = useState(0);
  const [failed, setFailed] = useState(false);
  const [note, setNote] = useState<{ text: string; bad: boolean } | null>(null);
  const [seconds, setSeconds] = useState(0);
  const [pressed, setPressed] = useState(0);
  // Off unless asked for: most of the time what changed matters, not the lines that did it
  const [code, setCode] = useState(() => {
    try {
      return localStorage.getItem(CODE_KEY) === 'true';
    } catch {
      return false;
    }
  });
  const toggleCode = () => {
    setCode(!code);
    try {
      localStorage.setItem(CODE_KEY, String(!code));
    } catch {
      // private mode; it just won't be remembered
    }
  };
  const running = work?.job?.state === 'running';
  const starting = work?.showing?.state === 'starting';

  useEffect(() => {
    let gone = false;
    let timer = 0;
    const load = async () => {
      let lively = false;
      try {
        const r = await fetch(`/api/coding?job=${picked}`);
        if (!r.ok) throw new Error(String(r.status));
        const d = (await r.json()) as Work;
        if (gone) return;
        setWork(d);
        setFailed(false);
        lively = d.job?.state === 'running' || d.showing?.state === 'starting';
      } catch {
        if (gone) return;
        setFailed(true);
      }
      // Asked again only after the answer, so a slow disk never piles requests up
      timer = window.setTimeout(load, lively ? 1300 : 8000);
    };
    void load();
    return () => {
      gone = true;
      window.clearTimeout(timer);
    };
  }, [picked, version, pressed]);

  const started = work?.job?.started ?? 0;
  useEffect(() => {
    if (!running) return;
    const tick = () => setSeconds(Date.now() / 1000 - started);
    tick();
    const id = window.setInterval(tick, 1000);
    return () => window.clearInterval(id);
  }, [running, started]);

  // In plain words, the same step twice is one step, and the closing report already stands on the right
  const all = work?.job?.steps ?? [];
  const steps = code ? all : all.filter((s, i) => s.text !== all[i - 1]?.text && !(s.kind === 'say' && !running && i === all.length - 1 && i > 0));

  // A new job takes the page over from an old one being looked at
  const newest = work?.jobs[0]?.number ?? 0;
  const [seenNewest, setSeenNewest] = useState(newest);
  if (newest !== seenNewest) {
    setSeenNewest(newest);
    setPicked(0);
    setNote(null);
  }

  const press = useCallback(
    async (action: string) => {
      setNote(null);
      try {
        const r = await fetch('/api/coding', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ action, job: work?.job?.number ?? 0 }),
        });
        const d = (await r.json()) as { ok?: boolean; asks?: boolean; said?: string; error?: string };
        // When it needs a yes, the approval card asks; saying it twice would only confuse
        if (!d.asks) setNote({ text: d.said || d.error || 'Nothing happened.', bad: !d.ok });
      } catch {
        setNote({ text: `Couldn't reach ${personaLabel}. Check that he's running.`, bad: true });
      }
      setPressed((n) => n + 1);
    },
    [work?.job?.number, personaLabel],
  );

  if (!work) {
    return (
      <div className="px-12 pt-10">
        <PageHeader title="Work" />
        {failed ? <p className="text-[15px] text-ink-2">Couldn't load this. {personaLabel} may still be starting; it tries again by itself.</p> : <div className="skeleton h-4 w-[40%]" />}
      </div>
    );
  }

  const job = work.job;
  if (!job) {
    return (
      <div className="px-12 pt-10">
        <PageHeader title="Work" lede="Coding jobs that Claude Code does for you show up here, step by step, while they happen." />
        <p className="max-w-[60ch] text-[15px] leading-relaxed text-ink-2">Say what you want and where, for example “Add a dark mode to my portfolio”.</p>
      </div>
    );
  }

  const open = job.state === 'done' || job.state === 'failed' || job.state === 'stopped';
  const showing = work.showing?.name === job.name ? work.showing : null;

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="shrink-0 border-b border-line px-10 pb-4 pt-8">
        <div className="flex flex-wrap items-start justify-between gap-x-6 gap-y-5 pr-12 min-[1100px]:flex-nowrap">
          <div className="min-w-[200px] max-w-[70ch] flex-1">
            <h1 className="text-[30px] font-light leading-[1.1] tracking-[-0.035em] text-ink">{job.name}</h1>
            <p className="mt-2 line-clamp-3 select-text text-[15px] leading-relaxed text-ink-2">{job.task}</p>
            <p className="mt-3 text-[13px] text-ink-3">
              <span className={`font-medium ${STATE[job.state].tone}`} role="status">
                {STATE[job.state].text}
              </span>
              <span className="tnum ml-3 inline-block whitespace-nowrap">{running ? took(seconds) : job.ended ? `${clock(job.started)}, took ${took(job.ended - job.started)}` : clock(job.started)}</span>
            </p>
          </div>
          {/* In a row that keeps its place when a job ends: a button must not move under the pointer */}
          <div className="flex shrink-0 flex-wrap items-center gap-2">
            {running && (
              <Button onClick={() => press('stop')} icon={Stop}>
                Stop
              </Button>
            )}
            {job.copy && (
              <Button onClick={() => press('open')} icon={Code}>
                Open in VS Code
              </Button>
            )}
            {showing?.state === 'shown' && (
              <Button onClick={() => press('close')} icon={Stop}>
                Close preview
              </Button>
            )}
            {open && (
              <button
                onClick={() => press('discard')}
                aria-label="Throw the changes away"
                title="Throw the changes away"
                className="press grid h-9 w-9 place-items-center rounded-full border border-line-strong text-ink-3 hover:bg-surface-2 hover:text-danger"
              >
                <Trash size={15} />
              </button>
            )}
            <Button onClick={() => press('show')} icon={ArrowSquareOut} disabled={starting}>
              {starting ? 'Starting it' : 'Show it running'}
            </Button>
            {open && job.files.length > 0 && (
              <Button onClick={() => press('keep')} icon={Check} main>
                Bring it in
              </Button>
            )}
          </div>
        </div>
        {(note || showing?.state === 'failed') && (
          <p role="alert" className={`mt-4 text-[14px] ${note && !note.bad ? 'text-ink-2' : 'text-danger'}`}>
            {note?.text ?? showing?.why}
          </p>
        )}
        {work.jobs.length > 1 && (
          <div className="-mx-3 mt-4 flex gap-1 overflow-x-auto">
            {work.jobs.slice(0, 8).map((j) => (
              <button
                key={j.number}
                onClick={() => {
                  setPicked(j.number);
                  setNote(null);
                }}
                aria-pressed={j.number === job.number}
                title={j.task}
                className={`press shrink-0 rounded-lg px-3 py-1.5 text-[13px] ${j.number === job.number ? 'bg-surface-3 text-ink' : 'text-ink-3 hover:bg-surface-2 hover:text-ink'}`}
              >
                {j.name}, {clock(j.started)}
              </button>
            ))}
          </div>
        )}
      </div>

      <div className="grid min-h-0 flex-1 grid-cols-1 grid-rows-2 lg:grid-cols-[minmax(320px,5fr)_7fr] lg:grid-rows-1">
        <Steps key={job.number} steps={steps} running={running} code={code} />
        <section aria-label="What it changed" className="min-h-0 overflow-y-auto border-t border-line px-8 pb-10 pt-7 lg:border-l lg:border-t-0">
          {!running && job.said && (
            <div className="mb-8">
              <h2 className="text-[15px] font-medium text-ink">What it did</h2>
              <p className="voice mt-2 max-w-[56ch] select-text text-[21px] leading-[1.4] text-ink">{job.said}</p>
            </div>
          )}
          <div className="flex items-center justify-between gap-4">
            <h2 className="text-[15px] font-medium text-ink">{job.files.length ? `${job.files.length} ${job.files.length === 1 ? 'file' : 'files'} changed` : 'Changes'}</h2>
            {job.files.length > 0 && (
              <button onClick={toggleCode} aria-pressed={code} className="press rounded-full px-3 py-1.5 text-[13px] text-ink-3 hover:bg-surface-2 hover:text-ink">
                {code ? 'Hide the code' : 'Show the code'}
              </button>
            )}
          </div>
          {job.files.length === 0 ? (
            <p className="mt-3 max-w-[52ch] text-[14px] leading-relaxed text-ink-3">
              {running
                ? 'Nothing yet. Files appear here as soon as it changes one.'
                : job.state === 'brought in'
                  ? 'The changes are in your project now.'
                  : job.state === 'thrown away'
                    ? 'The changes were thrown away.'
                    : "It didn't change any files."}
            </p>
          ) : !code ? (
            <ul className="mt-3 flex flex-col gap-2">
              {job.files.map((f) => (
                <li key={f.name} className="flex items-baseline gap-3 text-[14px] text-ink-2" title={f.name}>
                  <span className="min-w-0 truncate">{shortName(f.name)}</span>
                  {(f.new || f.gone) && <span className="shrink-0 text-[12px] text-ink-3">{f.new ? 'new' : 'deleted'}</span>}
                </li>
              ))}
            </ul>
          ) : (
            <div className="mt-4 flex flex-col">
              {job.files.map((f, i) => (
                <FileChange key={`${job.number}:${f.name}`} file={f} first={i === 0} />
              ))}
            </div>
          )}
        </section>
      </div>
    </div>
  );
}

function Button({ onClick, icon: Icon, children, main, disabled }: { onClick: () => void; icon: typeof Eye; children: string; main?: boolean; disabled?: boolean }) {
  return (
    <button
      onClick={onClick}
      disabled={disabled}
      className={`press inline-flex h-9 items-center gap-2 rounded-full px-4 text-[13px] disabled:opacity-50 ${
        main ? 'bg-accent font-medium text-accent-ink' : 'border border-line-strong text-ink-2 hover:bg-surface-2 hover:text-ink'
      }`}
    >
      <Icon size={15} weight={main ? 'bold' : 'regular'} />
      {children}
    </button>
  );
}

function Steps({ steps, running, code }: { steps: Step[]; running: boolean; code: boolean }) {
  const reduce = useReducedMotion();
  const box = useRef<HTMLElement>(null);
  // Follows the newest step, unless you scrolled up to read an earlier one
  const follow = useRef(true);
  useEffect(() => {
    if (follow.current && box.current) box.current.scrollTop = box.current.scrollHeight;
  }, [steps.length]);

  return (
    <section
      ref={box}
      aria-label="What it is doing"
      onScroll={(e) => {
        const el = e.currentTarget;
        follow.current = el.scrollHeight - el.scrollTop - el.clientHeight < 60;
      }}
      className="min-h-0 overflow-y-auto px-10 pb-10 pt-7"
    >
      {steps.length === 0 && <p className="text-[14px] text-ink-3">{running ? 'Getting started.' : 'No steps were kept for this one.'}</p>}
      <ol className="flex flex-col gap-3.5">
        <AnimatePresence initial={false}>
          {steps.map((s, i) => {
            const now = running && i === steps.length - 1;
            return (
              <motion.li key={i} initial={reduce ? false : { opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: 0.3, ease: [0.16, 1, 0.3, 1] }}>
                {s.kind === 'say' ? <p className="select-text whitespace-pre-line py-1 text-[15px] leading-relaxed text-ink">{code ? s.text : s.text.split(/\n\s*\n/)[0]}</p> : <Action step={s} now={now} code={code} />}
              </motion.li>
            );
          })}
        </AnimatePresence>
      </ol>
    </section>
  );
}

function Action({ step, now, code }: { step: Step; now: boolean; code: boolean }) {
  const [open, setOpen] = useState(false);
  const Icon = ICON[step.kind as keyof typeof ICON] ?? TerminalWindow;
  const line = (
    <>
      <Icon size={16} className={`mt-[2px] shrink-0 ${now ? 'text-accent' : 'text-ink-3'}`} />
      <span className={`min-w-0 break-words ${now ? 'text-ink' : 'text-ink-2'}`}>{step.text}</span>
    </>
  );
  if (!step.detail || !code) return <p className="flex gap-3 text-[14px] leading-snug">{line}</p>;
  return (
    <div>
      <button onClick={() => setOpen((v) => !v)} aria-expanded={open} title={open ? 'Hide the command' : 'See the command'} className="group flex w-full gap-3 text-left text-[14px] leading-snug">
        {line}
        <CaretRight size={12} className={`mt-1 shrink-0 text-ink-3 transition-transform group-hover:text-ink ${open ? 'rotate-90' : ''}`} />
      </button>
      {open && <pre className="ml-7 mt-2 max-h-60 select-text overflow-auto rounded-lg bg-sunken p-3 font-mono text-[12px] leading-relaxed text-ink-2">{step.detail}</pre>}
    </div>
  );
}

function FileChange({ file, first }: { file: ChangedFile; first: boolean }) {
  const [open, setOpen] = useState(first);
  return (
    <div className="border-t border-line first:border-t-0">
      <button onClick={() => setOpen((v) => !v)} aria-expanded={open} className="flex w-full items-center gap-3 py-3 text-left text-[14px] text-ink-2 hover:text-ink">
        <CaretRight size={13} className={`shrink-0 text-ink-3 transition-transform ${open ? 'rotate-90' : ''}`} />
        <span className="min-w-0 flex-1 truncate font-mono text-[13px]" title={file.name}>
          {file.name}
        </span>
        <span className="tnum shrink-0 text-[12px] text-ink-3">
          {file.new ? 'new file' : file.gone ? 'deleted' : ''}
          {file.added > 0 && <span className="ml-3 text-ok">+{file.added}</span>}
          {file.removed > 0 && <span className="ml-2 text-danger">−{file.removed}</span>}
        </span>
      </button>
      {open && (
        <div className="mb-5 select-text overflow-x-auto rounded-lg bg-sunken py-2 font-mono text-[12px] leading-[1.65]">
          <div className="w-max min-w-full">
            {file.lines.length === 0 && <p className="px-4 text-ink-3">Nothing to read in this one: it's an image or another kind of data.</p>}
            {file.lines.map((l, i) => {
              if (l.startsWith('@@')) return i === 0 ? null : <div key={i} className="my-2 h-px bg-line" />;
              const plus = l.startsWith('+');
              const minus = l.startsWith('-');
              return (
                <div
                  key={i}
                  className={`whitespace-pre px-4 ${
                    plus ? 'bg-[color-mix(in_oklab,var(--ok)_13%,transparent)] text-ink' : minus ? 'bg-[color-mix(in_oklab,var(--danger)_13%,transparent)] text-ink-2' : 'text-ink-3'
                  }`}
                >
                  {l || ' '}
                </div>
              );
            })}
            {file.more > 0 && <p className="px-4 pt-2 text-ink-3">{file.more} more lines. Open it in VS Code to see all of them.</p>}
          </div>
        </div>
      )}
    </div>
  );
}
