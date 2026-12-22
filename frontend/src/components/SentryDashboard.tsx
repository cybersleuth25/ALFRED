import { useState } from 'react';
import { motion, useReducedMotion } from 'motion/react';
import { Eye, EyeSlash, Power } from '@phosphor-icons/react';
import PageHeader from '../ui/PageHeader';
import Core from '../ui/Core';

export interface TrackedSubject {
  id: number;
  dwell: string;
  dwell_seconds: number;
  active: boolean;
}

interface SentryState {
  active: boolean;
  threat_level: string;
  threat_score: number;
  persons: number;
  hidden: boolean;
  gesture: string;
  emotion: string;
  unseen_incidents?: string[];
  tracked_subjects?: TrackedSubject[];
}

interface Props {
  sentry: SentryState | null;
  onCommand: (cmd: string) => Promise<void>;
}

const THREAT: Record<string, { word: string; tone: string }> = {
  low: { word: 'Calm', tone: 'text-ok' },
  medium: { word: 'Watchful', tone: 'text-warn' },
  high: { word: 'Alert', tone: 'text-danger' },
};

function Stat({ label, value, tone = 'text-ink' }: { label: string; value: string; tone?: string }) {
  return (
    <div>
      <p className="text-[12px] text-ink-3">{label}</p>
      <p className={`mt-1 text-[17px] first-letter:uppercase ${tone}`}>{value}</p>
    </div>
  );
}

export default function SentryDashboard({ sentry, onCommand }: Props) {
  const reduce = useReducedMotion();
  const [feedFailed, setFeedFailed] = useState(false);
  const [busy, setBusy] = useState(false);
  // Incidents already marked as seen; if the server's list shrinks it was cleared, so show it all again
  const [seenUpTo, setSeenUpTo] = useState(0);

  const run = async (cmd: string) => {
    setBusy(true);
    try {
      await onCommand(cmd);
    } catch {
      // The SSE stream reports the real sentry state; nothing to roll back here
    } finally {
      window.setTimeout(() => setBusy(false), 1200);
    }
  };

  if (!sentry?.active) {
    return (
      <div className="flex h-full max-w-[1200px] flex-col px-12 py-10">
        <PageHeader title="Sentry" />
        <div className="grid flex-1 place-items-center">
          <motion.div
            initial={reduce ? false : { opacity: 0, y: 12 }}
            animate={{ opacity: 1, y: 0 }}
            className="flex max-w-md flex-col items-center text-center"
          >
            <div className="relative h-56 w-56">
              <Core state="idle" halted paused={false} connected color="#8b9096" />
              <div className="absolute inset-0 grid place-items-center">
                <EyeSlash size={28} className="text-ink-3" />
              </div>
            </div>
            <h2 className="mt-6 text-[22px] font-semibold tracking-[-0.02em] text-ink">The camera is off</h2>
            <p className="mt-2 text-[15px] leading-relaxed text-ink-2">
              Turn Sentry on and the webcam keeps an eye on the room. Faces it doesn't recognise are logged, and you're told when you get back.
            </p>
            <button
              onClick={() => run('engage sentry mode')}
              disabled={busy}
              className="press mt-7 inline-flex items-center gap-2 rounded-full bg-accent px-5 py-2.5 text-[14px] font-medium text-accent-ink disabled:opacity-60"
            >
              <Power size={16} weight="bold" />
              {busy ? 'Starting' : 'Turn on Sentry'}
            </button>
            <p className="mt-3 text-[13px] text-ink-3">Or say "engage sentry mode".</p>
          </motion.div>
        </div>
      </div>
    );
  }

  const threat = THREAT[sentry.threat_level] ?? THREAT.low;
  const subjects = sentry.tracked_subjects ?? [];
  const allIncidents = sentry.unseen_incidents ?? [];
  const incidents = allIncidents.length < seenUpTo ? allIncidents : allIncidents.slice(seenUpTo);

  return (
    <div className="h-full max-w-[1400px] overflow-y-auto px-12 py-10">
      <PageHeader
        title="Sentry"
        lede="Watching the room through the webcam."
        aside={
          <button
            onClick={() => run('disengage sentry mode')}
            disabled={busy}
            className="press inline-flex items-center gap-2 rounded-full border border-line-strong px-4 py-2 text-[13px] text-ink-2 hover:text-ink disabled:opacity-60"
          >
            <Power size={15} />
            {busy ? 'Stopping' : 'Turn off'}
          </button>
        }
      />

      <div className="grid grid-cols-1 gap-10 xl:grid-cols-[minmax(0,1.65fr)_minmax(300px,1fr)]">
        <div>
          <div className="relative aspect-video overflow-hidden rounded-[20px] border border-line bg-sunken">
            {!feedFailed ? (
              <img src="/api/camera/feed" alt="Live webcam feed" className="h-full w-full object-cover" onError={() => setFeedFailed(true)} />
            ) : (
              <div className="grid h-full place-items-center text-center">
                <div>
                  <Eye size={26} className="mx-auto text-ink-3" />
                  <p className="mt-3 text-[14px] text-ink-2">The feed isn't coming through.</p>
                  <button onClick={() => setFeedFailed(false)} className="mt-2 text-[13px] text-accent underline underline-offset-4">
                    Try again
                  </button>
                </div>
              </div>
            )}
            {!feedFailed && (
              <span className="absolute left-4 top-4 inline-flex items-center gap-2 rounded-full bg-[rgb(10_10_9/0.7)] px-3 py-1 text-[12px] text-ink backdrop-blur">
                <span className="rec-blink h-1.5 w-1.5 rounded-full bg-danger" />
                Live
              </span>
            )}
            {!feedFailed && (
              <>
                <span aria-hidden className="hud-corner right-3 top-3 border-r border-t" />
                <span aria-hidden className="hud-corner bottom-3 left-3 border-b border-l" />
                <span aria-hidden className="hud-corner bottom-3 right-3 border-b border-r" />
                <p className="tnum absolute bottom-4 left-5 rounded-md bg-[rgb(6_9_11/0.62)] px-2.5 py-1 font-mono text-[12px] text-ink backdrop-blur">
                  {sentry.persons} in view, threat {Math.round(sentry.threat_score)}
                </p>
              </>
            )}
          </div>
          {sentry.gesture && <p className="mt-3 text-[14px] text-ink-2">Gesture seen: <span className="text-ink">{sentry.gesture}</span></p>}
        </div>

        <div className="flex flex-col gap-8">
          <div>
            <p className="text-[12px] text-ink-3">Right now</p>
            <p className={`mt-1 text-[56px] font-light leading-none tracking-[-0.045em] ${threat.tone}`}>{threat.word}</p>
            <p className="tnum mt-3 font-mono text-[13px] text-ink-3">Threat score {Math.round(sentry.threat_score)} / 100</p>
          </div>

          <div className="grid grid-cols-2 gap-x-6 gap-y-5 border-t border-line pt-6">
            <Stat label="People in view" value={String(sentry.persons)} />
            <Stat label="You" value={sentry.hidden ? 'Away' : 'At the desk'} tone={sentry.hidden ? 'text-warn' : 'text-ink'} />
            <Stat label="Expression" value={sentry.emotion || 'Neutral'} />
            <Stat label="Unknown faces" value={String(subjects.length)} />
          </div>

          <div className="border-t border-line pt-6">
            <h2 className="text-[15px] font-medium text-ink">Unknown faces</h2>
            {subjects.length ? (
              <ul className="mt-3 flex flex-col gap-1">
                {subjects.map((s) => (
                  <li key={s.id} className="flex items-center justify-between rounded-xl bg-surface px-4 py-3 text-[14px]">
                    <span className="text-ink">Visitor {s.id}</span>
                    <span className="tnum font-mono text-[13px] text-ink-2">in view {s.dwell}</span>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="mt-2 text-[14px] text-ink-3">Nobody unfamiliar in view.</p>
            )}
          </div>

          {incidents.length > 0 && (
            <div className="border-t border-line pt-6">
              <div className="flex items-center justify-between">
                <h2 className="text-[15px] font-medium text-ink">While you were away</h2>
                <button
                  onClick={async () => {
                    const cleared = await fetch('/api/incidents/clear', { method: 'POST' })
                      .then((r) => r.ok)
                      .catch(() => false);
                    // Cleared on the server: its list restarts from empty, so nothing is hidden locally.
                    // Only if that failed do we hide what is on screen now.
                    setSeenUpTo(cleared ? 0 : allIncidents.length);
                  }}
                  className="text-[13px] text-accent underline-offset-4 hover:underline"
                >
                  Mark as seen
                </button>
              </div>
              <ul className="mt-3 flex flex-col gap-2 text-[14px] leading-relaxed text-ink-2">
                {incidents.slice(-6).map((t, i) => (
                  <li key={i}>{t}</li>
                ))}
              </ul>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
