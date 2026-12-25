import { Suspense, lazy, useCallback, useEffect, useRef, useState } from 'react';
import { AnimatePresence, motion, useReducedMotion } from 'motion/react';
import { AppWindow, ArrowClockwise, Bug, ClockCounterClockwise, Monitor, MoonStars, SpeakerHigh, SpeakerSlash, UserList, UserSwitch, X } from '@phosphor-icons/react';
import { DesktopButler } from './components/ButlerMascot';
import DynamicIsland from './components/DynamicIsland';
import { PERSONAS, personaLabel, useAlfred } from './lib/useAlfred';
import { TopBar } from './ui/Chrome';
import { NAV, type View } from './ui/nav';
import Scene, { History } from './ui/Scene';
import CommandBar from './ui/CommandBar';
import Palette, { type PaletteItem } from './ui/Palette';
import Orb from './ui/Orb';
import Sheet from './ui/Sheet';
import Facts from './ui/Facts';
import ProseSkeleton from './ui/ProseSkeleton';
import ApprovalCard from './ui/ApprovalCard';
import { useRoom } from './ui/room';
import './index.css';

// Not needed to paint the room; fetched as soon as it has settled, so the first visit is instant too
const loadPages = {
  sentry: () => import('./components/SentryDashboard'),
  focus: () => import('./components/panels/FocusPanel'),
  notes: () => import('./components/panels/MeetingNotetaker'),
  research: () => import('./components/panels/ResearchViewer'),
  work: () => import('./components/panels/WorkPanel'),
};
const loadMarkdown = () => import('./ui/Markdown');
const SentryDashboard = lazy(loadPages.sentry);
const FocusPanel = lazy(loadPages.focus);
const MeetingNotetaker = lazy(loadPages.notes);
const ResearchViewer = lazy(loadPages.research);
const WorkPanel = lazy(loadPages.work);
const Markdown = lazy(loadMarkdown);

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

const NO_SUGGESTIONS: string[] = [];
const SUGGESTIONS = ["What's on my calendar today?", 'Any news on Chikkamagaluru?', 'Play something to focus to', 'Remind me to stretch in an hour'];

function closeIslandWindow() {
  if (window.pywebview?.api?.close) window.pywebview.api.close();
  else window.close();
}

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

const FLIGHT = { type: 'spring', stiffness: 150, damping: 23, mass: 0.9 } as const;
// The orb's place while a page is open: the centre of the empty square left of the clock
const PARKED = { x: 52, y: 32, size: 76 };

// Pages stand in the order of the bar: going right brings the next one in from the right
const PAGE = {
  enter: (dir: number) => ({ opacity: 0, x: dir * 56 }),
  here: { opacity: 1, x: 0 },
  leave: (dir: number) => ({ opacity: 0, x: dir * -40, transition: { duration: 0.16, ease: [0.4, 0, 1, 1] as const } }),
};
const FADE = { enter: { opacity: 0 }, here: { opacity: 1 }, leave: { opacity: 0, transition: { duration: 0.1 } } };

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
  const room = useRoom();
  const [{ view, dir }, setPlace] = useState<{ view: View; dir: number }>({ view: 'home', dir: 1 });
  const setView = useCallback((next: View) => {
    const at = (v: View) => NAV.findIndex((n) => n.id === v);
    setPlace((cur) => (cur.view === next ? cur : { view: next, dir: at(next) >= at(cur.view) ? 1 : -1 }));
  }, []);
  const [parkHover, setParkHover] = useState(false);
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

  // "Show me where you're working" opens the page; a job that starts opens it only if nothing else is being read
  const [workSeen, setWorkSeen] = useState(a.coding);
  if (a.coding.asked !== workSeen.asked || a.coding.started !== workSeen.started) {
    const asked = a.coding.asked !== workSeen.asked;
    setWorkSeen(a.coding);
    if (asked || view === 'home') setView('work');
  }
  const [working, setWorking] = useState(false);
  useEffect(() => {
    if (IS_ISLAND) return;
    let gone = false;
    fetch('/api/coding')
      .then((r) => (r.ok ? r.json() : null))
      .then((d) => !gone && d && setWorking((d.jobs ?? []).some((j: { state: string }) => j.state === 'running')))
      .catch(() => undefined);
    return () => {
      gone = true;
    };
  }, [a.coding.version, a.connected]);

  const [screenOpen, setScreenOpen] = useState(false);
  const [screenMode, setScreenMode] = useState<'general' | 'debug'>('general');
  const [screen, setScreen] = useState<ScreenAnalysis | null>(null);
  const [screenLoading, setScreenLoading] = useState(false);

  const [debriefOpen, setDebriefOpen] = useState(false);
  const [debrief, setDebrief] = useState<DebriefData | null>(null);
  const [debriefLoading, setDebriefLoading] = useState(false);

  // The sentence being spoken right now, when there is one; the finished line only lands after he stops
  const latestCaption = a.caption || (a.transcript.length ? a.transcript[a.transcript.length - 1].text : '');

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

  useEffect(() => {
    if (IS_ISLAND) return;
    const id = window.setTimeout(() => {
      Object.values(loadPages).forEach((load) => void load());
      void loadMarkdown();
    }, 1800);
    return () => window.clearTimeout(id);
  }, []);

  // Keyboard: 1-6 switch views, "/" jumps to the composer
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
  }, [setView]);

  const hideIsland = useCallback(() => {
    setIslandVisible(false);
    store('alfred_island_visible', false);
  }, []);
  const openHistory = useCallback(() => setHistoryOpen(true), []);
  const openPalette = useCallback(() => setPaletteOpen(true), []);

  const notchHere = islandVisible && !a.notchOut;
  const island = (standalone: boolean) => (
    <DynamicIsland
      orbState={a.orbState}
      persona={a.persona}
      latestTranscript={latestCaption}
      onSwitchPersona={a.switchPersona}
      sentryActive={a.sentry?.active}
      approval={a.approval}
      alert={a.alert}
      halted={a.halted}
      onToggleHalt={a.toggleHalt}
      paused={a.paused}
      onTogglePause={a.togglePause}
      focusState={a.focus}
      meetingState={a.meeting}
      codingVersion={a.coding.version}
      onApprovalExpire={a.dismissApproval}
      standalone={standalone}
      onClose={standalone ? closeIslandWindow : hideIsland}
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

  const home = view === 'home';
  // Behind a sheet or the palette the whole room steps back
  const behind = paletteOpen || historyOpen || factsOpen || screenOpen || debriefOpen;
  const orb = home
    ? { x: room.cx - room.box / 2, y: room.cy - room.box / 2, scale: 1 }
    : { x: PARKED.x - room.box / 2, y: PARKED.y - room.box / 2, scale: (PARKED.size / room.box) * (parkHover ? 1.14 : 1) };

  return (
    <div className="app-shell relative h-[100dvh] w-screen select-none overflow-hidden bg-bg text-ink">
      {notchHere && island(false)}

      <motion.div
        className="absolute inset-0"
        initial={false}
        animate={reduce ? {} : { scale: behind ? 0.975 : 1 }}
        transition={{ type: 'spring', stiffness: 260, damping: 32 }}
      >
        <div className="stage-bg absolute inset-0" aria-hidden />

        {/* One room. Home is the room itself; a page opens over it and the orb steps aside into the corner. */}
        <Scene alfred={a} room={room} active={home} asking={!!a.approval && !notchHere} onOpen={setView} />

        <motion.div
          className="pointer-events-none absolute left-0 top-0 will-change-transform"
          // Over the page while he flies to the corner; under the menus of the top bar when he is home
          style={{ width: room.box, height: room.box, zIndex: home ? 0 : 20 }}
          initial={false}
          animate={orb}
          transition={reduce ? { duration: 0 } : FLIGHT}
        >
          <Orb
            state={a.orbState}
            halted={a.halted}
            paused={a.paused}
            connected={a.connected}
            color={a.persona.color}
            small={!home}
            pulse={`${a.persona.name.toLowerCase()}-${a.connected}`}
          />
        </motion.div>

        <div className="pointer-events-none absolute inset-0 flex flex-col">
          <TopBar
            persona={a.persona}
            orbState={a.orbState}
            halted={a.halted}
            paused={a.paused}
            unreachable={a.unreachable}
            health={a.health}
            meeting={a.meeting}
            islandVisible={islandVisible}
            onSwitchPersona={a.switchPersona}
            onToggleHalt={a.toggleHalt}
            onTogglePause={a.togglePause}
            onToggleIsland={toggleIsland}
            notchOut={a.notchOut}
            onDetachIsland={() => fetch(a.notchOut ? '/api/island/close' : '/api/island/launch', { method: 'POST' }).catch(() => undefined)}
            onOpenNotes={() => setView('notes')}
          />

          {!home && (
            <button
              onClick={() => {
                setParkHover(false);
                setView('home');
              }}
              onPointerEnter={() => setParkHover(true)}
              onPointerLeave={() => setParkHover(false)}
              aria-label={`Back to ${name}`}
              title="Back home (Esc)"
              className="pointer-events-auto absolute left-7 top-2 z-40 h-12 w-12 rounded-full"
            />
          )}

          <main className="relative min-h-0 flex-1">
            <AnimatePresence>
              {!home && (
                <motion.section
                  key="page"
                  role="region"
                  aria-label={NAV.find((n) => n.id === view)?.label}
                  className="panel will-change-[transform,opacity] pointer-events-auto absolute bottom-[104px] left-6 right-6 top-1 overflow-hidden lg:left-[104px] lg:right-10"
                  initial={reduce ? { opacity: 0 } : { opacity: 0, y: 36, scale: 0.98 }}
                  animate={{ opacity: 1, y: 0, scale: 1 }}
                  exit={reduce ? { opacity: 0 } : { opacity: 0, y: 22, scale: 0.985, transition: { duration: 0.18, ease: [0.4, 0, 1, 1] } }}
                  transition={{ type: 'spring', stiffness: 260, damping: 30, opacity: { duration: 0.22 } }}
                >
                  <button
                    onClick={() => setView('home')}
                    aria-label="Close and go back home"
                    title="Close (Esc)"
                    className="press absolute right-4 top-4 z-20 grid h-9 w-9 place-items-center rounded-full border border-line-strong bg-surface text-ink-3 hover:bg-surface-2 hover:text-ink"
                  >
                    <X size={16} />
                  </button>
                  <AnimatePresence initial={false} custom={dir}>
                    <motion.div
                      key={view}
                      className="absolute inset-0 will-change-[transform,opacity]"
                      custom={dir}
                      variants={reduce ? FADE : PAGE}
                      initial="enter"
                      animate="here"
                      exit="leave"
                      transition={{ type: 'spring', stiffness: 300, damping: 34, opacity: { duration: 0.24, delay: 0.05 } }}
                    >
                      <Suspense fallback={null}>
                        {view === 'sentry' && <SentryDashboard sentry={a.sentry} onCommand={a.sendCommand} />}
                        {view === 'focus' && <FocusPanel focusState={a.focus} />}
                        {view === 'notes' && <MeetingNotetaker personaColor={a.persona.color} />}
                        {view === 'research' && <ResearchViewer />}
                        {view === 'work' && <WorkPanel version={a.coding.version} personaLabel={name} />}
                      </Suspense>
                    </motion.div>
                  </AnimatePresence>
                </motion.section>
              )}
            </AnimatePresence>
          </main>
        </div>

        {/* A yes or no he is waiting for. The notch asks; with the notch hidden, this does, on every page. */}
        <div className="pointer-events-none absolute inset-x-0 bottom-[104px] z-30 mx-auto w-full max-w-[640px] px-6">
          <AnimatePresence>
            {a.approval && !notchHere && (
              <ApprovalCard
                key={a.approval.id ?? `${a.approval.tool}:${a.approval.summary}`}
                approval={a.approval}
                personaLabel={name}
                onDecide={a.decideApproval}
                onExpire={a.dismissApproval}
              />
            )}
          </AnimatePresence>
        </div>

        <CommandBar
          ref={composerRef}
          view={view}
          onView={setView}
          recording={a.meeting.active}
          working={working}
          personaLabel={name}
          onSend={a.sendCommand}
          suggestions={home && a.transcript.length === 0 && !(a.approval && !notchHere) && !a.unreachable ? SUGGESTIONS : NO_SUGGESTIONS}
          onInspect={inspect}
          onDebrief={runDebrief}
          onHistory={openHistory}
          historyDisabled={a.transcript.length === 0}
          onPalette={openPalette}
        />
      </motion.div>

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
          <Suspense fallback={<ProseSkeleton lines={8} />}>
            <Markdown className="text-[14.5px]">{screen?.analysis || 'Nothing came back from the analysis.'}</Markdown>
          </Suspense>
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
