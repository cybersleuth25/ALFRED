import { useEffect, useMemo, useState } from 'react';
import { AnimatePresence, motion, useReducedMotion } from 'motion/react';
import { Books, MagnifyingGlass } from '@phosphor-icons/react';
import PageHeader from '../../ui/PageHeader';
import Markdown from '../../ui/Markdown';
import ProseSkeleton from '../../ui/ProseSkeleton';

interface DossierMeta {
  filename: string;
  size_bytes: number;
  modified: number;
  title: string;
}

interface Props {
  initialFilename?: string | null;
}

function when(ts: number) {
  return new Date(ts * 1000).toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: 'numeric' });
}

function readingTime(bytes: number) {
  // ~6 bytes a word, ~230 words a minute
  return Math.max(1, Math.round(bytes / 6 / 230));
}

export default function ResearchViewer({ initialFilename }: Props) {
  const reduce = useReducedMotion();
  const [dossiers, setDossiers] = useState<DossierMeta[] | null>(null);
  const [selected, setSelected] = useState<string | null>(initialFilename || null);
  const [content, setContent] = useState('');
  const [loading, setLoading] = useState(false);
  const [query, setQuery] = useState('');

  useEffect(() => {
    fetch('/api/research/dossiers')
      .then((r) => r.json())
      .then((d) => {
        const list: DossierMeta[] = d?.dossiers ?? [];
        setDossiers(list);
        setSelected((cur) => cur ?? list[0]?.filename ?? null);
      })
      .catch(() => setDossiers([]));
  }, []);

  useEffect(() => {
    if (!selected) return;
    let cancelled = false;
    const load = async () => {
      setLoading(true);
      try {
        const d = await (await fetch(`/api/research/dossier/${encodeURIComponent(selected)}`)).json();
        if (!cancelled) setContent(d?.content || "# Couldn't open this one\n\nThe file came back empty.");
      } catch {
        if (!cancelled) setContent("# Couldn't reach the archive\n\nCheck that Alfred's backend is running.");
      } finally {
        if (!cancelled) setLoading(false);
      }
    };
    load();
    return () => {
      cancelled = true;
    };
  }, [selected]);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    return (dossiers ?? []).filter((d) => !q || d.title.toLowerCase().includes(q));
  }, [dossiers, query]);

  const current = dossiers?.find((d) => d.filename === selected);

  return (
    <div className="flex h-full min-h-0">
      <div className="flex w-[360px] shrink-0 flex-col border-r border-line">
        <div className="px-8 pb-5 pt-10">
          <PageHeader title="Research" />
          <div className="relative -mt-4">
            <label htmlFor="research-search" className="sr-only">
              Search research
            </label>
            <MagnifyingGlass size={16} className="pointer-events-none absolute left-3.5 top-1/2 -translate-y-1/2 text-ink-3" />
            <input
              id="research-search"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Search by title"
              className="h-10 w-full rounded-full border border-line-strong bg-surface pl-10 pr-4 text-[14px] text-ink placeholder:text-ink-3 focus:border-[color-mix(in_oklab,var(--accent)_60%,transparent)] focus:outline-none"
            />
          </div>
        </div>
        <div className="min-h-0 flex-1 overflow-y-auto px-5 pb-6">
          {dossiers === null ? (
            <div className="flex flex-col gap-4 px-3 pt-2">
              {[0, 1, 2, 3].map((i) => (
                <div key={i} className="flex flex-col gap-2">
                  <div className="skeleton h-3.5 w-[80%]" />
                  <div className="skeleton h-3 w-[40%]" />
                </div>
              ))}
            </div>
          ) : filtered.length === 0 ? (
            <p className="px-3 py-3 text-[14px] leading-relaxed text-ink-3">
              {dossiers.length ? 'Nothing matches that.' : 'No research yet. Ask Alfred to "research" any topic and the write-up lands here.'}
            </p>
          ) : (
            filtered.map((d) => {
              const on = selected === d.filename;
              return (
                <button key={d.filename} onClick={() => setSelected(d.filename)} className={`press block w-full rounded-xl px-3 py-3 text-left ${on ? 'bg-surface-2 shadow-[inset_2px_0_0_var(--accent)]' : 'hover:bg-surface'}`}>
                  <p className={`line-clamp-2 text-[14px] leading-snug ${on ? 'text-ink' : 'text-ink-2'}`}>{d.title}</p>
                  <p className="mt-1 text-[12px] text-ink-3">
                    {when(d.modified)}, {readingTime(d.size_bytes)} min read
                  </p>
                </button>
              );
            })
          )}
        </div>
      </div>

      <div className="min-w-0 flex-1 overflow-y-auto">
        <div className="mx-auto max-w-[76ch] px-14 py-14">
          <AnimatePresence mode="wait">
            {loading ? (
              <motion.div key="sk" initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }}>
                <ProseSkeleton lines={10} />
              </motion.div>
            ) : content && selected ? (
              <motion.article key={selected} initial={reduce ? false : { opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0 }} transition={{ duration: 0.45, ease: [0.16, 1, 0.3, 1] }}>
                {current && (
                  <p className="mb-6 text-[13px] text-ink-3">
                    {when(current.modified)}, {readingTime(current.size_bytes)} min read
                  </p>
                )}
                <Markdown>{content}</Markdown>
              </motion.article>
            ) : (
              <motion.div key="empty" initial={{ opacity: 0 }} animate={{ opacity: 1 }} className="grid min-h-[60vh] place-items-center text-center">
                <div>
                  <Books size={30} className="mx-auto text-ink-3" />
                  <p className="mt-4 text-[15px] text-ink-2">Pick something from the list to read it.</p>
                </div>
              </motion.div>
            )}
          </AnimatePresence>
        </div>
      </div>
    </div>
  );
}
