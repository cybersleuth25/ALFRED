import { useCallback, useEffect, useRef, useState } from 'react';
import { AnimatePresence, motion, useReducedMotion } from 'motion/react';
import { AppWindow, ArrowClockwise, Bug, ClockCounterClockwise, Monitor, MoonStars, SpeakerHigh, SpeakerSlash, UserList, UserSwitch, X } from '@phosphor-icons/react';
import { DesktopButler } from './components/ButlerMascot';
import DynamicIsland from './components/DynamicIsland';
import SentryDashboard from './components/SentryDashboard';
import FocusPanel from './components/panels/FocusPanel';
import MeetingNotetaker from './components/panels/MeetingNotetaker';
import ResearchViewer from './components/panels/ResearchViewer';
import { PERSONAS, personaLabel, useAlfred } from './lib/useAlfred';
import { TopBar } from './ui/Chrome';
import { NAV, type View } from './ui/nav';
import Scene, { History } from './ui/Scene';
import CommandBar from './ui/CommandBar';
import Palette, { type PaletteItem } from './ui/Palette';
import Orb from './ui/Orb';
import Sheet from './ui/Sheet';
import Facts from './ui/Facts';
import Markdown, { ProseSkeleton } from './ui/Markdown';
import './index.css';

interface ScreenAnalysis {
  success?: boolean;
  analysis?: string;
  window?: { title: string; process: string };
}

interface DebriefData {
  success?: boolean;
  spoken_text?: string;
  error?: string;
  metrics?: {
    focus_minutes?: number;
    study_streak_days?: number;
    completed_tasks?: unknown[];
    security_incidents_count?: number;
  };
}

const SUGGESTIONS = ["What's on my calendar today?", 'Any news on Chikkamagaluru?', 'Play something to focus to', 'Remind me to stretch in an hour'];

function errorText(e: unknown) {
  return e instanceof Error ? e.message : 'Unknown error';
}

function stored(key: string, fallback: boolean) {
  try {
    const v = localStorage.getItem(key);
    return v === null ? fallback : v === 'true';
  } catch {
    return fallback;
  }
}

function store(key: string, value: boolean) {
  try {
    localStorage.setItem(key, String(value));
  } catch {
    // private mode; the preference just won't stick
  }
}

const params = typeof window !== 'undefined' ? new URLSearchParams(window.location.search) : new URLSearchParams();
// The desktop butler's own tiny window (desktop_island.py) renders just him
const IS_MASCOT = params.get('mode') === 'mascot';
const IS_ISLAND = params.get('mode') === 'island' || (typeof window !== 'undefined' && window.location.pathname.includes('/island'));

export function App() {
  return IS_MASCOT ? <DesktopButler /> : <Console />;
}

function Console() {
  const a = useAlfred();
  const reduce = useReducedMotion();
  const [view, setView] = useState<View>('home');
  const [islandVisible, setIslandVisible] = useState(() => stored('alfred_island_visible', true));
  const composerRef = useRef<HTMLInputElement>(null);
  const [historyOpen, setHistoryOpen] = useState(false);
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [factsOpen, setFactsOpen] = useState(false);
  // "What do you know about me?" opens the list as well as answering
  const [factsShown, setFactsShown] = useState(a.factsAsked);
  if (a.factsAsked !== factsShown) {
    setFactsShown(a.factsAsked);
    setFactsOpen(true);
  }

  const [screenOpen, setScreenOpen] = useState(false);
  const [screenMode, setScreenMode] = useState<'general' | 'debug'>('general');
  const [screen, setScreen] = useState<ScreenAnalysis | null>(null);
  const [screenLoading, setScreenLoading] = useState(false);

  const [debriefOpen, setDebriefOpen] = useState(false);
  const [debrief, setDebrief] = useState<DebriefData | null>(null);
  const [debriefLoading, setDebriefLoading] = useState(false);

  // The sentence being spoken right now, when there is one; the finished line only lands after he stops
  const latestCaption = a.caption || (a.transcript.length ? a.transcript[a.transcript.length - 1].text : 'Standing by.');

  const toggleIsland = useCallback(() => {
    setIslandVisible((v) => {
      store('alfred_island_visible', !v);
      return !v;
    });
  }, []);

  // Only the newest request may fill a sheet: "debug" asked right after "general" must not be
  // overwritten when the slower first answer comes back
  const screenSeq = useRef(0);
  const debriefBusy = useRef(false);

  const inspect = useCallback(async (mode: 'general' | 'debug') => {
    const seq = ++screenSeq.current;
    setScreenMode(mode);
    setScreenOpen(true);
    setScreenLoading(true);
    setScreen(null);
    let result: ScreenAnalysis;
    try {
      const r = await fetch('/api/screen/copilot', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ query: 'Analyze my screen', mode }),
      });
      const d = (await r.json()) as ScreenAnalysis & { error?: string };
      // A failed request answers {error}, with no analysis to show
      result = !r.ok || d.error ? { success: false, analysis: `The screen co-pilot failed: ${d.error || r.status}` } : d;
    } catch (e) {
      result = { success: false, analysis: `Couldn't reach the screen co-pilot: ${errorText(e)}` };
    }
    if (seq !== screenSeq.current) return;
    setScreen(result);
    setScreenLoading(false);
  }, []);

  const runDebrief = useCallback(async () => {
    setDebriefOpen(true);
    // The debrief is spoken aloud; a second click while it runs would start it all over again
    if (debriefBusy.current) return;
    debriefBusy.current = true;
    setDebriefLoading(true);
    try {
      const r = await fetch('/api/debrief/run', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ speak: true }),
      });
      setDebrief((await r.json()) as DebriefData);
    } catch (e) {
      setDebrief({ success: false, spoken_text: `The debrief didn't come together: ${errorText(e)}` });
    } finally {
      debriefBusy.current = false;
      setDebriefLoading(false);
    }
  }, []);

  // Keyboard: 1-5 switch views, "/" jumps to the composer
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        setPaletteOpen((v) => !v);
        return;
      }
      const el = e.target as HTMLElement | null;
      if (el && (el.tagName === 'INPUT' || el.tagName === 'TEXTAREA' || el.isContentEditable)) return;
      if (e.metaKey || e.ctrlKey || e.altKey) return;
      if (e.key === 'Escape' && !document.querySelector('[role="dialog"]')) {
        setView('home');
        return;
      }
      // A sheet is modal: the page behind it shouldn't change under it
      if (document.querySelector('[role="dialog"][aria-modal="true"]')) return;
      if (e.key === '/') {
        e.preventDefault();
        setView('home');
        requestAnimationFrame(() => composerRef.current?.focus());
        return;
      }
      const n = Number(e.key);
      if (n >= 1 && n <= NAV.length) setView(NAV[n - 1].id);
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, []);

  const island = (standalone: boolean) => (
    <DynamicIsland
      orbState={a.orbState}
      persona={a.persona}
      latestTranscript={latestCaption}
      onSwitchPersona={a.switchPersona}
      sentryActive={a.sentry?.active}
      approval={a.approval}
      alert={a.alert}
      paused={a.paused}
      onTogglePause={a.togglePause}
      focusState={a.focus}
      meetingState={a.meeting}
      onApprovalExpire={a.dismissApproval}
      standalone={standalone}
      onClose={
        standalone
          ? () => (window.pywebview?.api?.close ? window.pywebview.api.close() : window.close())
          : () => {
              setIslandVisible(false);
              store('alfred_island_visible', false);
            }
      }
    />
  );

  if (IS_ISLAND) {
    return <div className="h-screen w-screen select-none overflow-hidden bg-transparent text-ink">{island(true)}</div>;
  }

  const name = personaLabel(a.persona);

  const paletteItems: PaletteItem[] = [
    ...NAV.map((n, i) => ({ id: `go-${n.id}`, label: `Go to ${n.label}`, hint: String(i + 1), icon: n.icon, run: () => setView(n.id) })),
    { id: 'screen', label: 'Look at my screen', icon: Monitor, run: () => void inspect('general') },
    { id: 'bug', label: 'Find the bug on screen', icon: Bug, run: () => void inspect('debug') },
    { id: 'debrief', label: 'Evening debrief', icon: MoonStars, run: () => void runDebrief() },
    { id: 'history', label: 'Show the conversation so far', icon: ClockCounterClockwise, run: () => setHistoryOpen(true) },
    { id: 'facts', label: `What ${name} knows about you`, icon: UserList, run: () => setFactsOpen(true) },
    ...PERSONAS.filter((x) => x.id !== a.persona.name.toLowerCase()).map((x) => ({ id: `persona-${x.id}`, label: `Switch to ${x.label}`, icon: UserSwitch, run: () => void a.switchPersona(x.id) })),
    { id: 'mute', label: a.halted ? 'Unmute' : 'Mute and stop talking', icon: a.halted ? SpeakerHigh : SpeakerSlash, run: () => void a.toggleHalt() },
    { id: 'notch', label: islandVisible ? 'Hide the notch' : 'Show the notch', icon: AppWindow, run: toggleIsland },
  ];

  return (
    <div className="app-shell relative flex h-[100dvh] w-screen select-none overflow-hidden bg-bg text-ink">
      {islandVisible && island(false)}

      {/* One room. Home is the room itself; a page slides in over it and the orb steps aside into the corner. */}
      <div className="stage-bg absolute inset-0" aria-hidden />

      <div className="relative flex min-w-0 flex-1 flex-col">
        <TopBar
          persona={a.persona}
          orbState={a.orbState}
          halted={a.halted}
          paused={a.paused}
          connected={a.connected}
          health={a.health}
          meeting={a.meeting}
          islandVisible={islandVisible}
          onSwitchPersona={a.switchPersona}
          onToggleHalt={a.toggleHalt}
          onTogglePause={a.togglePause}
          onToggleIsland={toggleIsland}
          onDetachIsland={() => fetch('/api/island/launch', { method: 'POST' }).catch(() => undefined)}
          onOpenNotes={() => setView('notes')}
        />

        {/* The orb, parked: one click brings the room back */}
        {view !== 'home' && (
          <motion.button
            layoutId="orb"
            onClick={() => setView('home')}
            aria-label={`Back to ${name}`}
            title="Back home (Esc)"
            className="absolute left-7 top-2 z-40 h-12 w-12 rounded-full"
            transition={reduce ? { duration: 0 } : { type: 'spring', stiffness: 170, damping: 24 }}
            whileHover={reduce ? undefined : { scale: 1.12 }}
            whileTap={{ scale: 0.94 }}
          >
            <Orb state={a.orbState} halted={a.halted} paused={a.paused} connected={a.connected} color={a.persona.color} />
          </motion.button>
        )}

        <main className="relative min-h-0 flex-1">
          <motion.div
            className="absolute inset-0"
            animate={view === 'home' ? { opacity: 1 } : { opacity: 0 }}
            transition={{ duration: 0.5, ease: [0.16, 1, 0.3, 1] }}
            inert={view !== 'home'}
          >
            <Scene alfred={a} active={view === 'home'} onOpen={setView} />
          </motion.div>

          <AnimatePresence>
            {view !== 'home' && (
              <motion.section
                key={view}
                role="region"
                aria-label={NAV.find((n) => n.id === view)?.label}
                className="glass absolute bottom-[104px] left-6 right-6 top-1 overflow-hidden lg:left-[104px] lg:right-10"
                initial={reduce ? { opacity: 0 } : { opacity: 0, y: 40, scale: 0.975 }}
                animate={{ opacity: 1, y: 0, scale: 1 }}
                exit={reduce ? { opacity: 0 } : { opacity: 0, y: 24, scale: 0.985, transition: { duration: 0.16 } }}
                transition={{ type: 'spring', stiffness: 240, damping: 30 }}
              >
                <button
                  onClick={() => setView('home')}
                  aria-label="Close and go back home"
                  title="Close (Esc)"
                  className="press absolute right-4 top-4 z-20 grid h-9 w-9 place-items-center rounded-full border border-line-strong bg-bg text-ink-3 hover:text-ink"
                >
                  <X size={16} />
                </button>
                {view === 'sentry' && <SentryDashboard sentry={a.sentry} onCommand={a.sendCommand} />}
                {view === 'focus' && <FocusPanel focusState={a.focus} />}
                {view === 'notes' && <MeetingNotetaker personaColor={a.persona.color} />}
                {view === 'research' && <ResearchViewer />}
              </motion.section>
            )}
          </AnimatePresence>
        </main>

        <CommandBar
          ref={composerRef}
          view={view}
          onView={setView}
          recording={a.meeting.active}
          personaLabel={name}
          onSend={a.sendCommand}
          suggestions={view === 'home' && a.transcript.length === 0 ? SUGGESTIONS : []}
          onInspect={inspect}
          onDebrief={runDebrief}
          onHistory={() => setHistoryOpen(true)}
          historyDisabled={a.transcript.length === 0}
          onPalette={() => setPaletteOpen(true)}
        />
      </div>

      <History open={historyOpen} onClose={() => setHistoryOpen(false)} alfred={a} />
      <Facts open={factsOpen} onClose={() => setFactsOpen(false)} personaLabel={name} version={a.factsVersion} />
      <Palette
        open={paletteOpen}
        onClose={() => setPaletteOpen(false)}
        items={paletteItems}
        personaLabel={name}
        onAsk={(text) => void a.sendCommand(text).catch(() => undefined)}
      />

      <Sheet
        open={screenOpen}
        onClose={() => setScreenOpen(false)}
        title={screenMode === 'debug' ? 'The bug on your screen' : "What's on your screen"}
        subtitle={screen?.window ? `${screen.window.title} (${screen.window.process})` : undefined}
        footer={
          <>
            <button
              onClick={() => inspect(screenMode)}
              disabled={screenLoading}
              className="press inline-flex items-center gap-2 rounded-full border border-line-strong px-4 py-2 text-[13px] text-ink-2 hover:text-ink disabled:opacity-50"
            >
              <ArrowClockwise size={14} /> Look again
            </button>
            <button onClick={() => setScreenOpen(false)} className="press rounded-full bg-accent px-5 py-2 text-[13px] font-medium text-accent-ink">
              Done
            </button>
          </>
        }
      >
        {screenLoading ? (
          <div>
            <p className="mb-6 text-[14px] text-ink-2">{name} is taking a screenshot and reading it.</p>
            <ProseSkeleton lines={8} />
          </div>
        ) : (
          <Markdown className="text-[14.5px]">{screen?.analysis || 'Nothing came back from the analysis.'}</Markdown>
        )}
      </Sheet>

      <Sheet
        open={debriefOpen}
        onClose={() => setDebriefOpen(false)}
        title="Evening debrief"
        subtitle="Tasks done, focus logged and anything Sentry saw"
        footer={
          <button onClick={() => setDebriefOpen(false)} className="press rounded-full bg-accent px-5 py-2 text-[13px] font-medium text-accent-ink">
            Done
          </button>
        }
      >
        {debriefLoading ? (
          <div className="flex flex-col gap-3">
            <div className="skeleton h-7 w-[90%]" />
            <div className="skeleton h-7 w-[76%]" />
            <div className="skeleton h-7 w-[60%]" />
            <div className="mt-8 grid grid-cols-2 gap-6">
              {[0, 1, 2, 3].map((i) => (
                <div key={i} className="skeleton h-14" />
              ))}
            </div>
          </div>
        ) : (
          <div>
            <p className="voice text-[26px] leading-[1.3] text-ink">{debrief?.spoken_text || debrief?.error || 'No debrief yet.'}</p>
            {debrief?.metrics && (
              <dl className="mt-10 grid grid-cols-2 gap-x-8 gap-y-6 border-t border-line pt-6">
                {[
                  ['Focused', `${debrief.metrics.focus_minutes ?? 0} min`],
                  ['Study streak', `${debrief.metrics.study_streak_days ?? 0} days`],
                  ['Tasks finished', String(debrief.metrics.completed_tasks?.length ?? 0)],
                  ['Sentry incidents', String(debrief.metrics.security_incidents_count ?? 0)],
                ].map(([k, v]) => (
                  <div key={k}>
                    <dt className="text-[12px] text-ink-3">{k}</dt>
                    <dd className="tnum mt-1 text-[24px] font-light text-ink">{v}</dd>
                  </div>
                ))}
              </dl>
            )}
          </div>
        )}
      </Sheet>
    </div>
  );
}

export default App;
